# qpooler.plugin - QGIS plugin lifecycle
from qgis.core import QgsMessageLog, Qgis

from .config import config
from .core.api import db
from .pool.manager import get_pool
from .connections import qgis_connections
from .cache.invalidator import invalidator


class QPoolerPlugin:
    """
    QGIS plugin class handling lifecycle.
    Minimal UI - qpooler is a service plugin.
    """

    def __init__(self, iface):
        self._iface = iface
        self._initialized = False

    def initGui(self) -> None:
        """Called when plugin is loaded."""
        try:
            config.load()

            # Priority: 1) DSN from config file 2) QGIS connections
            if config.dsn:
                db.configure(
                    dsn=config.dsn,
                    max_per_plugin=config.max_per_plugin,
                    max_total=config.max_total,
                    idle_timeout=config.idle_timeout,
                    cleanup_interval=config.cleanup_interval,
                )
                
                # Configure Policy Engine
                db.configure_policy(
                    table_whitelist=config.policy_table_whitelist,
                    table_blacklist=config.policy_table_blacklist,
                    rate_limit_per_min=config.policy_rate_limit,
                )
                
                self._log_info("Pool configured from qpooler.json")
                
                # Start cache invalidation listener (non-blocking thread)
                invalidator.configure(config.dsn)
                if invalidator.start():
                    self._log_info("Cache invalidator started (LISTEN/NOTIFY)")
            else:
                # List available QGIS connections
                connections = qgis_connections.list_connections()
                if connections:
                    self._log_info(f"QGIS PostgreSQL connections: {connections}")
                    self._log_info("Use db.configure_from_qgis('connection_name')")
                else:
                    self._log_info("No PostgreSQL connections in QGIS")

            self._initialized = True
            self._log_info("qpooler initialized")

        except (OSError, RuntimeError, ValueError) as e:
            self._log_error(f"Init failed: {e}")

    def unload(self) -> None:
        """Called when plugin is unloaded."""
        try:
            # Stop cache invalidator first
            invalidator.stop()
            
            # Then shutdown pool
            pool = get_pool()
            pool.shutdown()
            self._log_info("qpooler unloaded")
        except (OSError, RuntimeError) as e:
            self._log_error(f"Unload error: {e}")

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)

    def _log_error(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Critical)
