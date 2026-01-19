# qpooler.connections - QGIS PostgreSQL connections reader
"""
Read PostgreSQL connections configured in QGIS.
Connections are stored in QgsSettings under PostgreSQL/connections/.
"""
from typing import Dict, List, Optional

from qgis.core import QgsSettings, QgsMessageLog, Qgis, QgsDataSourceUri


class QgisConnectionReader:
    """
    Reads PostgreSQL connections from QGIS settings.
    """

    PG_PREFIX = "PostgreSQL/connections/"

    def list_connections(self) -> List[str]:
        """
        List all PostgreSQL connection names configured in QGIS.

        Returns:
            List of connection names.
        """
        settings = QgsSettings()
        settings.beginGroup(self.PG_PREFIX)
        names = settings.childGroups()
        settings.endGroup()
        return names

    def get_connection(self, name: str) -> Optional[Dict[str, str]]:
        """
        Get connection parameters for a named connection.

        Args:
            name: Connection name as shown in QGIS Browser.

        Returns:
            Dict with host, port, database, username, etc. or None if not found.
        """
        settings = QgsSettings()
        prefix = f"{self.PG_PREFIX}{name}/"

        if not settings.contains(f"{prefix}host"):
            return None

        return {
            "host": settings.value(f"{prefix}host", ""),
            "port": settings.value(f"{prefix}port", "5432"),
            "database": settings.value(f"{prefix}database", ""),
            "username": settings.value(f"{prefix}username", ""),
            "password": settings.value(f"{prefix}password", ""),
            "sslmode": settings.value(f"{prefix}sslmode", "disable"),
            "service": settings.value(f"{prefix}service", ""),
        }

    def get_dsn(self, name: str) -> Optional[str]:
        """
        Get DSN string for a named connection.

        Args:
            name: Connection name as shown in QGIS Browser.

        Returns:
            DSN string for psycopg2 or None if not found.
        """
        conn = self.get_connection(name)
        if not conn:
            return None

        # Build DSN
        parts = []

        if conn.get("service"):
            parts.append(f"service={conn['service']}")
        else:
            if conn.get("host"):
                parts.append(f"host={conn['host']}")
            if conn.get("port"):
                parts.append(f"port={conn['port']}")
            if conn.get("database"):
                parts.append(f"dbname={conn['database']}")

        if conn.get("username"):
            parts.append(f"user={conn['username']}")
        if conn.get("password"):
            parts.append(f"password={conn['password']}")

        # Normalize sslmode (QGIS uses SslPrefer, psycopg2 wants prefer)
        sslmode = conn.get("sslmode", "")
        if sslmode:
            sslmode_map = {
                "SslDisable": "disable",
                "SslAllow": "allow",
                "SslPrefer": "prefer",
                "SslRequire": "require",
                "SslVerifyCa": "verify-ca",
                "SslVerifyFull": "verify-full",
            }
            sslmode_normalized = sslmode_map.get(sslmode, sslmode.lower())
            if sslmode_normalized and sslmode_normalized != "disable":
                parts.append(f"sslmode={sslmode_normalized}")

        return " ".join(parts) if parts else None

    def get_uri(self, name: str) -> Optional[QgsDataSourceUri]:
        """
        Get QgsDataSourceUri for a named connection.

        Args:
            name: Connection name.

        Returns:
            QgsDataSourceUri or None.
        """
        conn = self.get_connection(name)
        if not conn:
            return None

        uri = QgsDataSourceUri()
        uri.setConnection(
            conn.get("host", ""),
            conn.get("port", "5432"),
            conn.get("database", ""),
            conn.get("username", ""),
            conn.get("password", ""),
        )
        return uri


# Singleton
qgis_connections = QgisConnectionReader()
