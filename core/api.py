# qpooler.core.api - Public API facade
import time
from typing import Optional, List, Tuple, Dict
from contextlib import contextmanager

from .exceptions import QPoolerError, TransactionError
from ..transaction.context import TransactionContext
from ..logs.debug_logger import debug_log


class DatabaseAPI:
    """
    Facade publique pour l'acces base de donnees.
    Point d'entree unique pour tous les plugins.
    """

    def __init__(self):
        self._pool = None
        self._default_plugin_id: Optional[str] = None

    def configure(
        self,
        dsn: str,
        max_per_plugin: int = 1,
        max_total: int = 10,
        idle_timeout: int = 300,
        cleanup_interval: int = 60,
    ) -> None:
        """
        Configure le pool de connexions.

        Args:
            dsn: PostgreSQL connection string
            max_per_plugin: Max connections per plugin (default 1)
            max_total: Max total connections (default 10)
            idle_timeout: Idle timeout in seconds (default 300)
            cleanup_interval: Cleanup timer interval in seconds (default 60)
        """
        from ..pool.manager import get_pool

        self._pool = get_pool()
        self._pool.configure(
            dsn=dsn,
            max_per_plugin=max_per_plugin,
            max_total=max_total,
            idle_timeout=idle_timeout,
            cleanup_interval=cleanup_interval,
        )

    def configure_policy(
        self,
        table_whitelist: List[str] = None,
        table_blacklist: List[str] = None,
        rate_limit_per_min: int = 0,
    ) -> None:
        """
        Configure policy engine rules.

        Args:
            table_whitelist: List of allowed tables
            table_blacklist: List of forbidden tables
            rate_limit_per_min: Max queries per minute per plugin
        """
        self._get_policy().configure(
            table_whitelist=table_whitelist,
            table_blacklist=table_blacklist,
            rate_limit_per_min=rate_limit_per_min,
        )

    def configure_from_qgis(
        self,
        connection_name: str,
        max_per_plugin: int = 1,
        max_total: int = 10,
        idle_timeout: int = 300,
        cleanup_interval: int = 60,
    ) -> None:
        """
        Configure le pool depuis une connexion QGIS existante.

        Args:
            connection_name: Nom de la connexion PostgreSQL dans QGIS
            max_per_plugin: Max connections per plugin (default 1)
            max_total: Max total connections (default 10)
            idle_timeout: Idle timeout in seconds (default 300)
            cleanup_interval: Cleanup timer interval in seconds (default 60)

        Raises:
            ConfigurationError: Si la connexion n'existe pas.
        """
        from ..connections import qgis_connections
        from .exceptions import ConfigurationError

        dsn = qgis_connections.get_dsn(connection_name)
        if not dsn:
            available = qgis_connections.list_connections()
            raise ConfigurationError(
                key="connection_name",
                value=connection_name,
                reason=f"Not found in QGIS. Available: {available}",
                source="DatabaseAPI.configure_from_qgis",
            )

        self.configure(
            dsn=dsn,
            max_per_plugin=max_per_plugin,
            max_total=max_total,
            idle_timeout=idle_timeout,
            cleanup_interval=cleanup_interval,
        )

    def list_qgis_connections(self) -> List[str]:
        """
        Liste les connexions PostgreSQL configurees dans QGIS.

        Returns:
            Liste des noms de connexions.
        """
        from ..connections import qgis_connections
        return qgis_connections.list_connections()

    def set_plugin_id(self, plugin_id: str) -> None:
        """Set default plugin_id for subsequent calls."""
        if not plugin_id:
            raise ValueError("plugin_id cannot be empty")
        self._default_plugin_id = plugin_id

    def _get_plugin_id(self, plugin_id: Optional[str]) -> str:
        pid = plugin_id or self._default_plugin_id
        if not pid:
            raise QPoolerError(
                "No plugin_id specified",
                source="DatabaseAPI",
                cause="plugin_id not set",
                context="Call set_plugin_id() or pass plugin_id parameter",
            )
        return pid

    def _get_pool(self):
        if self._pool is None:
            from ..pool.manager import get_pool
            self._pool = get_pool()
        return self._pool

    def _get_metrics(self):
        from ..metrics.collector import metrics
        return metrics

    def _get_policy(self):
        from ..policy.engine import policy_engine
        return policy_engine

    def _get_cache(self):
        from ..cache.manager import cache
        return cache

    def execute(
        self,
        sql: str,
        params: Optional[Tuple] = None,
        plugin_id: Optional[str] = None,
        role: str = "write",
    ) -> int:
        """
        Execute SQL statement.

        Args:
            sql: SQL query
            params: Query parameters (tuple)
            plugin_id: Plugin identifier (optional if set_plugin_id called)
            role: Access role ('read', 'write', 'admin')

        Returns:
            Number of affected rows
        """
        pid = self._get_plugin_id(plugin_id)
        debug_log.call("api.execute", plugin_id=pid, role=role, sql_len=len(sql))
        
        debug_log.info(f"api.execute: validating policy for {pid}")
        self._get_policy().validate(sql, role, pid)
        debug_log.policy_op("validate", sql=sql, role=role, result="OK")

        pool = self._get_pool()
        metrics = self._get_metrics()
        
        debug_log.info(f"api.execute: acquiring connection for {pid}")
        acquire_start = time.time()
        conn = pool.acquire(pid)
        acquire_time = (time.time() - acquire_start) * 1000
        debug_log.perf("pool.acquire", acquire_time, f"plugin={pid}")

        start = time.time()
        try:
            debug_log.info(f"api.execute: executing SQL for {pid}")
            result = conn.execute(sql, params)
            duration = (time.time() - start) * 1000
            debug_log.sql("EXECUTE", sql, params, pid, duration)
            debug_log.perf("conn.execute", duration, f"rows={result}")
            
            # Record metrics (non-blocking)
            try:
                metrics.record_query(pid, duration, success=True)
                debug_log.metrics_op("record_query", pid, f"duration={duration:.2f}ms")
            except Exception:
                pass
            
            # Cache invalidation on write (non-blocking)
            if role in ("write", "admin"):
                try:
                    debug_log.info(f"api.execute: clearing cache after write")
                    self._get_cache().clear()
                    debug_log.cache_op("clear")
                except Exception:
                    pass
            
            debug_log.ret("api.execute", result)
            return result
        except Exception as e:
            duration = (time.time() - start) * 1000
            debug_log.err("api.execute", e)
            debug_log.sql("EXECUTE_FAILED", sql, params, pid, duration)
            try:
                metrics.record_query(pid, duration, success=False)
                metrics.record_error(pid, type(e).__name__)
            except Exception:
                pass
            raise
        finally:
            debug_log.info(f"api.execute: releasing connection for {pid}")
            release_start = time.time()
            pool.release(pid)
            release_time = (time.time() - release_start) * 1000
            debug_log.perf("pool.release", release_time, f"plugin={pid}")

    def fetch_all(
        self,
        sql: str,
        params: Optional[Tuple] = None,
        plugin_id: Optional[str] = None,
        role: str = "read",
        use_cache: bool = False,
        cache_ttl: int = 60,
    ) -> List[Tuple]:
        """
        Execute query and fetch all rows.

        Args:
            sql: SELECT query
            params: Query parameters (tuple)
            plugin_id: Plugin identifier
            role: Access role (default 'read')
            use_cache: Enable result caching
            cache_ttl: Cache TTL in seconds

        Returns:
            List of rows (tuples)
        """
        pid = self._get_plugin_id(plugin_id)
        debug_log.call("api.fetch_all", plugin_id=pid, role=role, use_cache=use_cache)
        
        self._get_policy().validate(sql, role, pid)
        debug_log.policy_op("validate", sql=sql, role=role, result="OK")

        # Check cache first
        cache = self._get_cache()
        if use_cache:
            cache_key = cache.make_key(sql, params)
            cached = cache.get(cache_key)
            if cached is not None:
                debug_log.cache_op("get", cache_key, hit=True)
                debug_log.ret("api.fetch_all", f"cache_hit rows={len(cached)}")
                return cached
            debug_log.cache_op("get", cache_key, hit=False)

        pool = self._get_pool()
        metrics = self._get_metrics()
        
        debug_log.info(f"api.fetch_all: acquiring connection for {pid}")
        acquire_start = time.time()
        conn = pool.acquire(pid)
        acquire_time = (time.time() - acquire_start) * 1000
        debug_log.perf("pool.acquire", acquire_time, f"plugin={pid}")

        start = time.time()
        try:
            debug_log.info(f"api.fetch_all: executing SQL for {pid}")
            result = conn.fetch_all(sql, params)
            duration = (time.time() - start) * 1000
            debug_log.sql("FETCH_ALL", sql, params, pid, duration)
            debug_log.perf("conn.fetch_all", duration, f"rows={len(result)}")
            
            # Record metrics (non-blocking)
            try:
                metrics.record_query(pid, duration, success=True)
            except Exception:
                pass
            
            # Store in cache
            if use_cache:
                try:
                    cache.set(cache_key, result, cache_ttl)
                    debug_log.cache_op("set", cache_key)
                except Exception:
                    pass
            
            debug_log.ret("api.fetch_all", f"rows={len(result)}")
            return result
        except Exception as e:
            duration = (time.time() - start) * 1000
            debug_log.err("api.fetch_all", e)
            debug_log.sql("FETCH_ALL_FAILED", sql, params, pid, duration)
            try:
                metrics.record_query(pid, duration, success=False)
                metrics.record_error(pid, type(e).__name__)
            except Exception:
                pass
            raise
        finally:
            debug_log.info(f"api.fetch_all: releasing connection for {pid}")
            pool.release(pid)

    def fetch_one(
        self,
        sql: str,
        params: Optional[Tuple] = None,
        plugin_id: Optional[str] = None,
        role: str = "read",
        use_cache: bool = False,
        cache_ttl: int = 60,
    ) -> Optional[Tuple]:
        """
        Execute query and fetch single row.

        Args:
            sql: SELECT query
            params: Query parameters (tuple)
            plugin_id: Plugin identifier
            role: Access role (default 'read')
            use_cache: Enable result caching
            cache_ttl: Cache TTL in seconds

        Returns:
            Single row (tuple) or None
        """
        pid = self._get_plugin_id(plugin_id)
        self._get_policy().validate(sql, role, pid)

        # Check cache first
        cache = self._get_cache()
        if use_cache:
            cache_key = cache.make_key(sql, params)
            cached = cache.get(cache_key)
            if cached is not None:
                return cached

        pool = self._get_pool()
        metrics = self._get_metrics()
        conn = pool.acquire(pid)

        start = time.time()
        try:
            result = conn.fetch_one(sql, params)
            duration = (time.time() - start) * 1000
            
            # Record metrics (non-blocking)
            try:
                metrics.record_query(pid, duration, success=True)
            except Exception:
                pass
            
            # Store in cache
            if use_cache and result is not None:
                try:
                    cache.set(cache_key, result, cache_ttl)
                except Exception:
                    pass
            
            return result
        except Exception as e:
            duration = (time.time() - start) * 1000
            try:
                metrics.record_query(pid, duration, success=False)
                metrics.record_error(pid, type(e).__name__)
            except Exception:
                pass
            raise
        finally:
            pool.release(pid)

    @contextmanager
    def transaction(
        self,
        role: str = "write",
        plugin_id: Optional[str] = None,
    ):
        """
        Context manager for transactions.

        Args:
            role: Transaction role ('read' or 'write')
            plugin_id: Plugin identifier

        Yields:
            TransactionContext for executing queries

        Example:
            with db.transaction(role="write") as tx:
                tx.execute("INSERT INTO ...")
        """
        pid = self._get_plugin_id(plugin_id)
        pool = self._get_pool()
        conn = pool.acquire(pid)

        try:
            conn.begin()
            # Pass policy engine for validation
            yield TransactionContext(
                conn, 
                role, 
                pid, 
                policy_engine=self._get_policy()
            )
            conn.commit()

            # Invalidate cache on write transaction
            if role in ("write", "admin"):
                self._get_cache().clear()

        except Exception as e:
            conn.rollback()
            if isinstance(e, QPoolerError):
                raise
            raise TransactionError(
                plugin_id=pid,
                operation="transaction",
                reason=str(e),
            ) from e
        finally:
            pool.release(pid)

    def status(self) -> Dict:
        """
        Diagnostic complet de qpooler.

        Returns:
            Dict avec pool, metrics, cache, connections.
        """
        from ..connections import qgis_connections

        pool = self._get_pool()
        pool_stats = pool.get_stats()

        return {
            "configured": pool.is_configured(),
            "default_plugin_id": self._default_plugin_id,
            "qgis_connections": qgis_connections.list_connections(),
            "pool": {
                "active_connections": pool.get_active_count(),
                "max_per_plugin": pool_stats.get("max_per_plugin", 1),
                "max_total": pool_stats.get("max_total", 10),
                "plugins": pool_stats.get("plugins", {}),
            },
            "metrics": self._get_metrics().get_stats(),
            "cache": self._get_cache().get_stats(),
        }

    def test_connection(self) -> bool:
        """
        Test que la connexion fonctionne.

        Returns:
            True si OK, False sinon.
        """
        try:
            result = self.fetch_one("SELECT 1", plugin_id="qpooler_test")
            return result == (1,)
        except Exception:
            return False

    def get_stats(self) -> Dict:
        """Return pool and metrics statistics."""
        return {
            "pool": self._get_pool().get_stats(),
            "metrics": self._get_metrics().get_stats(),
        }

    def get_metrics(self) -> Dict:
        """Return metrics statistics."""
        return self._get_metrics().get_stats()

    def get_violations(self, plugin_id: Optional[str] = None):
        """Return policy violations."""
        return self._get_policy().get_violations(plugin_id)

    def close_all(self) -> None:
        """Close all connections (cleanup)."""
        if self._pool:
            self._pool.close_all()


# Singleton instance
db = DatabaseAPI()
