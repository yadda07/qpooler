# qpooler.pool.manager - Pool singleton et gestion connexions
import time
import threading
from typing import Optional, Dict

try:
    import psycopg2
except ImportError:
    psycopg2 = None

from qgis.core import QgsMessageLog, Qgis, QgsApplication
from qgis.PyQt.QtCore import QTimer

# Use threading.Lock for compatibility with Python threads (watchdog)
from threading import Lock as ThreadLock

# Debug logging for deadlock analysis
from ..logs.debug_logger import debug_log

from ..core.exceptions import (
    ConnectionLimitExceeded,
    ConnectionTimeout,
    ConfigurationError,
)
from .connection_wrapper import ConnectionWrapper


class PoolManager:
    """
    Singleton managing all database connections.
    Thread-safe via QMutex.

    Lifecycle:
    - Watchdog thread: PRIMARY mechanism for health checks, timeouts, and maintenance.
      Runs independently of QGIS UI thread to ensure reliability.
    - QTimer: FALLBACK mechanism for simple cleanup if watchdog fails.
    """

    _instance: Optional["PoolManager"] = None
    _initialized: bool = False
    _lock = ThreadLock()

    # Default config (PgBouncer-compatible)
    DEFAULT_CONFIG = {
        "max_connections_per_plugin": 1,
        "max_total_connections": 10,
        "idle_timeout_seconds": 300,
        "connection_timeout_seconds": 30,
        "cleanup_interval_seconds": 60,
        # PgBouncer features
        "server_reset_query": "",  # Disabled - was causing blocking
        "query_timeout_seconds": 0,
        "idle_transaction_timeout_seconds": 0,
        "transaction_timeout_seconds": 0,
        "min_pool_size": 0,
        "reserve_pool_size": 0,
        "server_lifetime_seconds": 3600,
    }

    def __new__(cls) -> "PoolManager":
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._mutex = ThreadLock()
        self._connections: Dict[str, ConnectionWrapper] = {}
        self._config = dict(self.DEFAULT_CONFIG)
        self._dsn: Optional[str] = None
        self._cleanup_timer: Optional[QTimer] = None
        self._shutdown_connected = False

        # Watchdog thread (indépendant de Qt)
        self._watchdog_thread: Optional[threading.Thread] = None
        self._watchdog_stop = threading.Event()
        self._watchdog_running = False

        self._log_info("PoolManager initialized")

    def configure(
        self,
        dsn: str,
        max_per_plugin: Optional[int] = None,
        max_total: Optional[int] = None,
        idle_timeout: Optional[int] = None,
        cleanup_interval: Optional[int] = None,
        # PgBouncer features
        server_reset_query: Optional[str] = None,
        query_timeout: Optional[int] = None,
        idle_transaction_timeout: Optional[int] = None,
        transaction_timeout: Optional[int] = None,
        min_pool_size: Optional[int] = None,
        reserve_pool_size: Optional[int] = None,
        server_lifetime: Optional[int] = None,
    ) -> None:
        """
        Configure pool parameters (PgBouncer-compatible).
        Must be called before first acquire.
        """
        with self._mutex:
            if not dsn:
                raise ConfigurationError("dsn", dsn, "DSN cannot be empty")

            self._dsn = dsn

            if max_per_plugin is not None:
                if max_per_plugin < 1:
                    raise ConfigurationError(
                        "max_per_plugin", max_per_plugin, "Must be >= 1"
                    )
                self._config["max_connections_per_plugin"] = max_per_plugin

            if max_total is not None:
                if max_total < 1:
                    raise ConfigurationError("max_total", max_total, "Must be >= 1")
                self._config["max_total_connections"] = max_total

            if idle_timeout is not None:
                if idle_timeout < 0:
                    raise ConfigurationError(
                        "idle_timeout", idle_timeout, "Must be >= 0"
                    )
                self._config["idle_timeout_seconds"] = idle_timeout

            if cleanup_interval is not None:
                if cleanup_interval < 1:
                    raise ConfigurationError(
                        "cleanup_interval", cleanup_interval, "Must be >= 1"
                    )
                self._config["cleanup_interval_seconds"] = cleanup_interval

            # PgBouncer features config
            if server_reset_query is not None:
                self._config["server_reset_query"] = server_reset_query
            if query_timeout is not None:
                self._config["query_timeout_seconds"] = max(0, query_timeout)
            if idle_transaction_timeout is not None:
                self._config["idle_transaction_timeout_seconds"] = max(0, idle_transaction_timeout)
            if transaction_timeout is not None:
                self._config["transaction_timeout_seconds"] = max(0, transaction_timeout)
            if min_pool_size is not None:
                self._config["min_pool_size"] = max(0, min_pool_size)
            if reserve_pool_size is not None:
                self._config["reserve_pool_size"] = max(0, reserve_pool_size)
            if server_lifetime is not None:
                self._config["server_lifetime_seconds"] = max(0, server_lifetime)

            self._start_cleanup_timer()
            self._start_watchdog()
            self._connect_shutdown_signal()
            self._log_info(f"Configured with DSN: {self._mask_dsn(dsn)}")

    def acquire(
        self,
        plugin_id: str,
        max_retries: int = 3,
    ) -> ConnectionWrapper:
        """
        Acquire connection for plugin with retry logic.
        Returns existing if available, creates new otherwise.
        Raises ConnectionLimitExceeded or ConnectionTimeout.
        """
        if not plugin_id:
            raise ValueError("plugin_id cannot be empty")

        last_error = None
        for attempt in range(max_retries):
            try:
                return self._acquire_internal(plugin_id)
            except ConnectionTimeout as e:
                last_error = e
                if attempt < max_retries - 1:
                    wait_time = 2 ** attempt
                    self._log_info(
                        f"Connection attempt {attempt + 1} failed, retry in {wait_time}s"
                    )
                    time.sleep(wait_time)

        raise last_error

    def _acquire_internal(self, plugin_id: str) -> ConnectionWrapper:
        """Internal acquire without retry."""
        debug_log.call("_acquire_internal", plugin_id=plugin_id)
        
        # Step 1: Check for existing connection under lock
        debug_log.info(f"Step1: checking existing conn for {plugin_id}")
        debug_log.lock_try("pool._mutex", "_acquire_internal:step1")
        with self._mutex:
            debug_log.lock_got("pool._mutex", "_acquire_internal:step1")
            if self._dsn is None:
                debug_log.lock_rel("pool._mutex", "_acquire_internal:step1")
                raise ConfigurationError("dsn", None, "Pool not configured")
            existing_conn = self._connections.get(plugin_id)
            conn_count = len(self._connections)
            debug_log.state("pool", connections=conn_count, has_existing=existing_conn is not None)
        debug_log.lock_rel("pool._mutex", "_acquire_internal:step1")

        # Step 2: Validate existing connection OUTSIDE mutex (can block)
        to_close = None
        if existing_conn is not None:
            debug_log.info(f"Step2: validating existing conn, is_closed={existing_conn.is_closed}")
            if not existing_conn.is_closed:
                existing_conn.touch()
                debug_log.ret("_acquire_internal", "reused existing")
                return existing_conn
            else:
                # Remove invalid connection
                debug_log.info("Step2: existing conn is closed, removing")
                debug_log.lock_try("pool._mutex", "_acquire_internal:step2")
                with self._mutex:
                    debug_log.lock_got("pool._mutex", "_acquire_internal:step2")
                    if plugin_id in self._connections:
                        to_close = self._pop_connection(plugin_id)
                debug_log.lock_rel("pool._mutex", "_acquire_internal:step2")

        # Close invalid connection OUTSIDE lock
        if to_close:
            debug_log.info("Step2b: closing invalid conn outside lock")
            self._close_connection_safe(to_close)

        # Step 3: Check limits under lock
        debug_log.info(f"Step3: checking limits for {plugin_id}")
        debug_log.lock_try("pool._mutex", "_acquire_internal:step3")
        with self._mutex:
            debug_log.lock_got("pool._mutex", "_acquire_internal:step3")
            self._check_limits(plugin_id)
        debug_log.lock_rel("pool._mutex", "_acquire_internal:step3")

        # Step 4: Create connection OUTSIDE mutex (can block 30s)
        debug_log.info(f"Step4: creating new connection for {plugin_id}")
        conn = self._create_connection(plugin_id)
        debug_log.info(f"Step4: connection created for {plugin_id}")

        # Step 5: Register under lock
        debug_log.info(f"Step5: registering connection for {plugin_id}")
        debug_log.lock_try("pool._mutex", "_acquire_internal:step5")
        with self._mutex:
            debug_log.lock_got("pool._mutex", "_acquire_internal:step5")
            # Double-check another thread didn't create it
            if plugin_id in self._connections:
                debug_log.info("Step5: another thread created it, closing ours")
                conn.close()
                result = self._connections[plugin_id]
                debug_log.lock_rel("pool._mutex", "_acquire_internal:step5")
                debug_log.ret("_acquire_internal", "used other thread's conn")
                return result

            self._connections[plugin_id] = conn
            self._log_info(
                f"Created connection for '{plugin_id}' (total: {len(self._connections)})"
            )
        debug_log.lock_rel("pool._mutex", "_acquire_internal:step5")
        debug_log.ret("_acquire_internal", "new connection")
        return conn

    def release(self, plugin_id: str) -> None:
        """
        Mark connection as idle (not closed).
        Runs server_reset_query for session cleanup (PgBouncer F1).
        Connection stays in pool for reuse.
        """
        debug_log.call("release", plugin_id=plugin_id)
        
        # Get connection under lock
        debug_log.lock_try("pool._mutex", "release")
        with self._mutex:
            debug_log.lock_got("pool._mutex", "release")
            conn = self._connections.get(plugin_id)
        debug_log.lock_rel("pool._mutex", "release")
        
        if conn is None:
            debug_log.ret("release", "no connection found")
            return
            
        # SQL operations OUTSIDE mutex
        if conn.in_transaction:
            debug_log.info(f"release: rolling back transaction for {plugin_id}")
            conn.rollback()
        self._run_reset_query(conn)
        conn.touch()
        debug_log.ret("release", "ok")

    def _run_reset_query(self, conn: ConnectionWrapper) -> None:
        """F1: Execute server_reset_query to clean session state."""
        reset_query = self._config.get("server_reset_query", "")
        if not reset_query or conn.is_closed:
            return
        # Ensure connection is out of transaction and restore autocommit
        conn.ensure_out_of_transaction()
        conn.restore_autocommit()
        try:
            conn.execute(reset_query)
        except Exception as e:
            self._log_warning(f"Reset query failed: {e}")

    def close(self, plugin_id: str) -> None:
        """Close and remove connection for plugin."""
        conn = None
        with self._mutex:
            conn = self._pop_connection(plugin_id)
        
        self._close_connection_safe(conn)

    def close_all(self) -> None:
        """Close all connections (shutdown)."""
        conns = []
        with self._mutex:
            plugin_ids = list(self._connections.keys())
            for pid in plugin_ids:
                c = self._pop_connection(pid)
                if c: conns.append(c)
        
        for c in conns:
            self._close_connection_safe(c)
        self._log_info("All connections closed")

    def get_stats(self) -> Dict:
        """Return pool statistics."""
        with self._mutex:
            stats = {
                "total_connections": len(self._connections),
                "max_total": self._config["max_total_connections"],
                "max_per_plugin": self._config["max_connections_per_plugin"],
                "idle_timeout": self._config["idle_timeout_seconds"],
                "configured": self._dsn is not None,
                "plugins": {},
            }
            for pid, conn in self._connections.items():
                stats["plugins"][pid] = {
                    "query_count": conn.query_count,
                    "idle_seconds": conn.idle_seconds,
                    "in_transaction": conn.in_transaction,
                }
            return stats

    def is_configured(self) -> bool:
        """Check if pool is configured with DSN."""
        return self._dsn is not None

    def get_active_count(self) -> int:
        """Return number of active connections."""
        with self._mutex:
            return len(self._connections)

    def cleanup_idle(self) -> int:
        """
        Close connections idle longer than timeout.
        Returns number of connections closed.
        """
        # Step 1: Identify and remove from dict under lock (fast)
        with self._mutex:
            timeout = self._config["idle_timeout_seconds"]
            to_close = []

            for pid, conn in self._connections.items():
                if conn.idle_seconds > timeout and not conn.is_busy:
                    to_close.append((pid, conn))

            # Remove from dict immediately (fast operation)
            for pid, _ in to_close:
                self._connections.pop(pid, None)

        # Step 2: Close connections OUTSIDE mutex (can be slow)
        for pid, conn in to_close:
            try:
                conn.close()
            except Exception as e:
                self._log_error(f"Error closing idle connection {pid}: {e}")

        if to_close:
            self._log_info(f"Cleaned up {len(to_close)} idle connections")

        return len(to_close)

    def _check_limits(self, plugin_id: str) -> None:
        # Per-plugin limit
        plugin_count = sum(
            1 for pid in self._connections if pid.startswith(plugin_id.split(":")[0])
        )
        max_per = self._config["max_connections_per_plugin"]
        if plugin_count >= max_per:
            raise ConnectionLimitExceeded(plugin_id, plugin_count, max_per)

        # Total limit (F5: with reserve pool support)
        total = len(self._connections)
        max_total = self._config["max_total_connections"]
        reserve_size = self._config.get("reserve_pool_size", 0)
        
        # Allow reserve pool connections if configured
        effective_max = max_total + reserve_size
        if total >= effective_max:
            raise ConnectionLimitExceeded(plugin_id, total, effective_max)
        
        # Log if using reserve pool
        if total >= max_total and total < effective_max:
            self._log_warning(f"Using reserve pool: {total - max_total + 1}/{reserve_size}")

    def _create_connection(self, plugin_id: str) -> ConnectionWrapper:
        if psycopg2 is None:
            raise ImportError("psycopg2 not available")

        timeout = self._config["connection_timeout_seconds"]
        try:
            conn = psycopg2.connect(self._dsn, connect_timeout=timeout)
            conn.autocommit = True
            wrapper = ConnectionWrapper(conn, plugin_id, self._dsn)
            
            # F2: Apply query timeout from config
            query_timeout = self._config.get("query_timeout_seconds", 0)
            if query_timeout > 0:
                wrapper.set_query_timeout(query_timeout)
            
            return wrapper
        except psycopg2.OperationalError as e:
            raise ConnectionTimeout(plugin_id, timeout) from e

    def _pop_connection(self, plugin_id: str) -> Optional[ConnectionWrapper]:
        """Remove connection from pool without closing socket. Must be called under lock."""
        return self._connections.pop(plugin_id, None)

    def _close_connection_safe(self, conn: ConnectionWrapper) -> None:
        """Close connection socket safely. Should be called OUTSIDE lock."""
        if conn:
            try:
                conn.close()
            except (OSError, RuntimeError) as e:
                self._log_error(f"Error closing connection: {e}")

    def _start_cleanup_timer(self) -> None:
        """Start Qt timer as backup (may be blocked by main thread)."""
        if self._cleanup_timer is not None:
            return

        interval = self._config["cleanup_interval_seconds"] * 1000
        self._cleanup_timer = QTimer()
        self._cleanup_timer.timeout.connect(self.cleanup_idle)
        self._cleanup_timer.start(interval)

    def _start_watchdog(self) -> None:
        """Start independent watchdog thread."""
        if self._watchdog_running:
            return

        self._watchdog_stop.clear()
        self._watchdog_thread = threading.Thread(
            target=self._watchdog_loop,
            name="qpooler-watchdog",
            daemon=True,
        )
        self._watchdog_running = True
        self._watchdog_thread.start()
        self._log_info("Watchdog thread started")

    def _stop_watchdog(self) -> None:
        """Stop watchdog thread."""
        if not self._watchdog_running:
            return

        self._watchdog_stop.set()
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            self._watchdog_thread.join(timeout=2.0)
        self._watchdog_running = False
        self._log_info("Watchdog thread stopped")

    def _watchdog_loop(self) -> None:
        """
        Independent watchdog loop (PgBouncer-compatible).
        Runs in separate thread, not blocked by Qt main thread.
        """
        debug_log.info("Watchdog loop started")
        interval = self._config["cleanup_interval_seconds"]

        while not self._watchdog_stop.wait(timeout=interval):
            debug_log.info("Watchdog cycle starting")
            try:
                # Health check all connections
                debug_log.info("Watchdog: health_check_all")
                self._health_check_all()

                # Cleanup idle (redundant with QTimer, but guaranteed)
                debug_log.info("Watchdog: cleanup_idle")
                self.cleanup_idle()

                # F3: Check idle transaction timeout
                debug_log.info("Watchdog: check_idle_transaction_timeout")
                self._check_idle_transaction_timeout()

                # F3b: Check active transaction timeout
                debug_log.info("Watchdog: check_transaction_timeout")
                self._check_transaction_timeout()

                # F6: Check server lifetime (connection rotation)
                debug_log.info("Watchdog: check_server_lifetime")
                self._check_server_lifetime()

                # F4: Maintain min pool size (warm connections)
                debug_log.info("Watchdog: maintain_min_pool")
                self._maintain_min_pool()

                debug_log.info("Watchdog cycle completed")

            except Exception as e:
                debug_log.err("_watchdog_loop", e)
                self._log_error(f"Watchdog error: {e}")
        
        debug_log.info("Watchdog loop stopped")

    def _health_check_all(self) -> None:
        """Check health of all connections, reconnect if needed."""
        debug_log.call("_health_check_all")
        
        # Snapshot connections under lock
        debug_log.lock_try("pool._mutex", "_health_check_all:snapshot")
        with self._mutex:
            debug_log.lock_got("pool._mutex", "_health_check_all:snapshot")
            items = list(self._connections.items())
        debug_log.lock_rel("pool._mutex", "_health_check_all:snapshot")

        dead_connections = []

        # Check health OUTSIDE lock
        for pid, conn in items:
            if conn.is_busy:
                continue  # Skip busy connections

            if not self._is_connection_alive(conn):
                dead_connections.append(pid)

        # Remove dead connections under lock
        if dead_connections:
            debug_log.info(f"_health_check_all: found {len(dead_connections)} dead connections")
            to_close_conns = []
            debug_log.lock_try("pool._mutex", "_health_check_all:remove")
            with self._mutex:
                debug_log.lock_got("pool._mutex", "_health_check_all:remove")
                for pid in dead_connections:
                    # Verify it's still there and dead (race condition check)
                    c = self._pop_connection(pid)
                    if c:
                        self._log_info(f"Removing dead connection: {pid}")
                        to_close_conns.append(c)
            debug_log.lock_rel("pool._mutex", "_health_check_all:remove")
            
            for c in to_close_conns:
                self._close_connection_safe(c)
        
        debug_log.ret("_health_check_all", len(dead_connections))

    def _is_connection_alive(self, conn: ConnectionWrapper) -> bool:
        """Quick health check without blocking."""
        # Uses ConnectionWrapper.is_closed which checks underlying connection
        return not conn.is_closed

    def _check_idle_transaction_timeout(self) -> None:
        """F3: Rollback and close connections with idle transactions exceeding timeout."""
        timeout = self._config.get("idle_transaction_timeout_seconds", 0)
        if timeout <= 0:
            return

        # Identify connections to close under lock
        with self._mutex:
            to_process = []
            for pid, conn in self._connections.items():
                if conn.in_transaction and conn.idle_seconds > timeout:
                    to_process.append((pid, conn))

        # Rollback OUTSIDE mutex
        to_close = []
        for pid, conn in to_process:
            self._log_warning(f"Idle transaction timeout: {pid}")
            try:
                conn.rollback()
            except Exception:
                pass
            to_close.append(pid)

        # Remove under lock
        to_close_conns = []
        with self._mutex:
            for pid in to_close:
                c = self._pop_connection(pid)
                if c: to_close_conns.append(c)
        
        for c in to_close_conns:
            self._close_connection_safe(c)

    def _check_transaction_timeout(self) -> None:
        """F3b: Rollback and close connections with active transactions exceeding timeout."""
        timeout = self._config.get("transaction_timeout_seconds", 0)
        if timeout <= 0:
            return

        # Identify connections under lock
        with self._mutex:
            to_process = []
            for pid, conn in self._connections.items():
                if conn.in_transaction and conn.transaction_duration > timeout:
                    to_process.append((pid, conn))

        # Rollback OUTSIDE mutex
        to_close = []
        for pid, conn in to_process:
            self._log_warning(f"Transaction timeout: {pid}")
            try:
                conn.rollback()
            except Exception:
                pass
            to_close.append(pid)

        # Remove under lock
        to_close_conns = []
        with self._mutex:
            for pid in to_close:
                c = self._pop_connection(pid)
                if c: to_close_conns.append(c)
        
        for c in to_close_conns:
            self._close_connection_safe(c)

    def _check_server_lifetime(self) -> None:
        """F6: Close connections that exceeded server_lifetime."""
        lifetime = self._config.get("server_lifetime_seconds", 0)
        if lifetime <= 0:
            return

        # Identify under lock
        with self._mutex:
            to_close = []
            for pid, conn in self._connections.items():
                if not conn.is_busy and conn.age_seconds > lifetime:
                    to_close.append(pid)

        # Close under lock (short operation) -> now outside lock
        if to_close:
            to_close_conns = []
            with self._mutex:
                for pid in to_close:
                    c = self._pop_connection(pid)
                    if c:
                        self._log_info(f"Server lifetime exceeded: {pid}")
                        to_close_conns.append(c)
            
            for c in to_close_conns:
                self._close_connection_safe(c)

    def _maintain_min_pool(self) -> None:
        """F4: Maintain minimum pool size with warm connections."""
        min_size = self._config.get("min_pool_size", 0)
        if min_size <= 0 or self._dsn is None:
            return

        # Check current count under lock
        with self._mutex:
            current = len(self._connections)
            if current >= min_size:
                return
            needed = min_size - current

        # Create connections OUTSIDE mutex (can block)
        for i in range(needed):
            warm_id = f"_warm_{i}_{int(time.time())}"
            try:
                conn = self._create_connection(warm_id)
                # Add to pool under lock
                with self._mutex:
                    self._connections[warm_id] = conn
                self._log_info(f"Warm connection created: {warm_id}")
            except Exception as e:
                self._log_warning(f"Failed to create warm connection: {e}")
                break

    def _connect_shutdown_signal(self) -> None:
        if self._shutdown_connected:
            return
        try:
            QgsApplication.instance().aboutToQuit.connect(self._on_shutdown)
            self._shutdown_connected = True
        except (AttributeError, RuntimeError):
            pass

    def shutdown(self) -> None:
        """
        Fully shutdown the pool.
        Stops watchdog thread, timer, and closes all connections.
        """
        self._log_info("Pool shutdown requested")
        self._stop_watchdog()
        if self._cleanup_timer:
            self._cleanup_timer.stop()
        self.close_all()

    def _on_shutdown(self) -> None:
        self._log_info("QGIS shutdown - closing all connections")
        self.shutdown()

    def _mask_dsn(self, dsn: str) -> str:
        # Hide password in logs
        if "password=" in dsn.lower():
            import re
            return re.sub(r"password=\S+", "password=***", dsn, flags=re.IGNORECASE)
        return dsn

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)

    def _log_warning(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Warning)

    def _log_error(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Critical)


def get_pool() -> PoolManager:
    """Get singleton pool instance."""
    return PoolManager()
