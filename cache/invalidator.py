# qpooler.cache.invalidator - Real-time cache invalidation via PostgreSQL LISTEN/NOTIFY
"""
Listens to PostgreSQL notifications for cache invalidation.
Runs in separate thread to avoid blocking Qt main thread.

Usage:
    1. Create trigger on your tables:
       
       CREATE OR REPLACE FUNCTION notify_cache_invalidation()
       RETURNS TRIGGER AS $$
       BEGIN
           PERFORM pg_notify('qpooler_invalidate', TG_TABLE_NAME);
           RETURN NEW;
       END;
       $$ LANGUAGE plpgsql;
       
       CREATE TRIGGER parcelles_cache_invalidate
       AFTER INSERT OR UPDATE OR DELETE ON parcelles
       FOR EACH STATEMENT EXECUTE FUNCTION notify_cache_invalidation();
    
    2. Enable in qpooler:
       from qpooler.cache import invalidator
       invalidator.start()
"""
import threading
import time
import select
from typing import Optional, Set, Callable

from qgis.core import QgsMessageLog, Qgis

try:
    import psycopg2
    import psycopg2.extensions
except ImportError:
    psycopg2 = None


class CacheInvalidator:
    """
    Listens to PostgreSQL NOTIFY for cache invalidation.
    Non-blocking, runs in dedicated thread.
    """
    
    CHANNEL = "qpooler_invalidate"
    POLL_TIMEOUT = 1.0  # seconds
    
    _instance: Optional["CacheInvalidator"] = None
    _lock = threading.Lock()
    
    def __new__(cls) -> "CacheInvalidator":
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance
    
    def __init__(self):
        if self._initialized:
            return
        self._initialized = True
        
        self._dsn: Optional[str] = None
        self._conn: Optional[psycopg2.extensions.connection] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._running = False
        self._callbacks: Set[Callable[[str], None]] = set()
        self._invalidated_tables: Set[str] = set()
        self._mutex = threading.Lock()
        
        self._log_info("CacheInvalidator initialized")
    
    def configure(self, dsn: str) -> None:
        """Set DSN for listener connection."""
        self._dsn = dsn
    
    def add_callback(self, callback: Callable[[str], None]) -> None:
        """
        Add callback for invalidation events.
        Callback receives table name as argument.
        """
        with self._mutex:
            self._callbacks.add(callback)
    
    def remove_callback(self, callback: Callable[[str], None]) -> None:
        """Remove callback."""
        with self._mutex:
            self._callbacks.discard(callback)
    
    def start(self) -> bool:
        """
        Start listening for notifications.
        Returns True if started, False on error.
        """
        if self._running:
            return True
        
        if not self._dsn:
            self._log_warning("Cannot start: no DSN configured")
            return False
        
        if psycopg2 is None:
            self._log_warning("Cannot start: psycopg2 not available")
            return False
        
        try:
            # Create dedicated connection for LISTEN
            self._conn = psycopg2.connect(self._dsn)
            self._conn.set_isolation_level(
                psycopg2.extensions.ISOLATION_LEVEL_AUTOCOMMIT
            )
            
            # Start LISTEN
            cur = self._conn.cursor()
            cur.execute(f"LISTEN {self.CHANNEL}")
            cur.close()
            
            # Start listener thread
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._listen_loop,
                name="qpooler-invalidator",
                daemon=True
            )
            self._thread.start()
            self._running = True
            
            self._log_info(f"Started listening on channel '{self.CHANNEL}'")
            return True
            
        except Exception as e:
            self._log_error(f"Failed to start: {e}")
            self._cleanup_connection()
            return False
    
    def stop(self) -> None:
        """Stop listening."""
        if not self._running:
            return
        
        self._stop_event.set()
        
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        
        self._cleanup_connection()
        self._running = False
        self._log_info("Stopped listening")
    
    def _listen_loop(self) -> None:
        """
        Main listener loop (runs in separate thread).
        Uses select() to avoid blocking.
        """
        while not self._stop_event.is_set():
            try:
                if self._conn is None or self._conn.closed:
                    break
                
                # Non-blocking poll for notifications
                if select.select([self._conn], [], [], self.POLL_TIMEOUT) == ([], [], []):
                    continue
                
                self._conn.poll()
                
                while self._conn.notifies:
                    notify = self._conn.notifies.pop(0)
                    table_name = notify.payload
                    
                    self._log_info(f"Received invalidation for table: {table_name}")
                    self._handle_invalidation(table_name)
                    
            except Exception as e:
                if not self._stop_event.is_set():
                    self._log_error(f"Listener error: {e}")
                    time.sleep(1.0)  # Avoid tight loop on error
    
    def _handle_invalidation(self, table_name: str) -> None:
        """Process invalidation notification."""
        # Track invalidated tables
        with self._mutex:
            self._invalidated_tables.add(table_name)
            callbacks = list(self._callbacks)
        
        # Call registered callbacks
        for callback in callbacks:
            try:
                callback(table_name)
            except Exception as e:
                self._log_warning(f"Callback error: {e}")
        
        # Default: invalidate cache for this table
        self._invalidate_cache_for_table(table_name)
    
    def _invalidate_cache_for_table(self, table_name: str) -> None:
        """Invalidate cache entries related to table."""
        try:
            from . import cache
            
            # Clear entire cache (simple strategy)
            # Could be optimized to clear only entries matching table
            cache.clear()
            self._log_info(f"Cache cleared due to change in '{table_name}'")
            
        except Exception as e:
            self._log_warning(f"Cache invalidation failed: {e}")
    
    def _cleanup_connection(self) -> None:
        """Close listener connection."""
        if self._conn:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
    
    def get_stats(self) -> dict:
        """Get invalidator statistics."""
        with self._mutex:
            return {
                "running": self._running,
                "channel": self.CHANNEL,
                "invalidated_tables": list(self._invalidated_tables),
                "callbacks_count": len(self._callbacks),
            }
    
    @property
    def is_running(self) -> bool:
        return self._running
    
    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler:invalidator] {msg}", "qpooler", Qgis.Info
        )
    
    def _log_warning(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler:invalidator] {msg}", "qpooler", Qgis.Warning
        )
    
    def _log_error(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler:invalidator] {msg}", "qpooler", Qgis.Critical
        )


# Singleton instance
invalidator = CacheInvalidator()


def start() -> bool:
    """Start cache invalidation listener."""
    return invalidator.start()


def stop() -> None:
    """Stop cache invalidation listener."""
    invalidator.stop()
