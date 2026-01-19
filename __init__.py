# qpooler - Centralized PostgreSQL connection pool for QGIS plugins
"""
qpooler provides a centralized connection pool for PostgreSQL databases.

Compatibility: QGIS 3.28 LTS - 3.42+

Usage:
    from qpooler import db

    # Configure (once at startup)
    db.configure(dsn="host=localhost dbname=gis user=postgres")
    db.set_plugin_id("my_plugin")

    # Simple queries
    rows = db.fetch_all("SELECT id, name FROM layers WHERE active = %s", (True,))

    # Transactions
    with db.transaction(role="write") as tx:
        tx.execute("INSERT INTO logs (msg) VALUES (%s)", ("hello",))
"""

__version__ = "1.3.0"
__qgis_minimum__ = "3.28"
__qgis_maximum__ = "3.99"

# Public API
from .core.api import db

__all__ = ["db", "__version__"]


def classFactory(iface):
    """QGIS plugin entry point."""
    from .plugin import QPoolerPlugin
    return QPoolerPlugin(iface)
