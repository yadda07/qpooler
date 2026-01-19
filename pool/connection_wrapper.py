# qpooler.pool.connection_wrapper - Encapsulation connexion psycopg2
import time
from typing import Optional, List, Tuple

try:
    import psycopg2
    from psycopg2.extensions import connection as PgConnection
except ImportError:
    psycopg2 = None
    PgConnection = None

from qgis.core import QgsMessageLog, Qgis


class ConnectionWrapper:
    """
    Encapsule une connexion psycopg2 avec metadata de tracking.
    Thread-safe via usage exclusif par plugin.
    """

    def __init__(
        self,
        conn: "PgConnection",
        plugin_id: str,
        dsn: str,
    ):
        if conn is None:
            raise ValueError("Connection cannot be None")
        if not plugin_id:
            raise ValueError("plugin_id cannot be empty")

        self._conn = conn
        self._plugin_id = plugin_id
        self._dsn = dsn
        self._created_at = time.time()
        self._last_used_at = time.time()
        self._query_count = 0
        self._in_transaction = False
        self._transaction_started_at: Optional[float] = None  # F7
        self._executing = False
        self._closed = False
        self._query_timeout: int = 0  # F2: 0 = disabled

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    @property
    def created_at(self) -> float:
        return self._created_at

    @property
    def last_used_at(self) -> float:
        return self._last_used_at

    @property
    def query_count(self) -> int:
        return self._query_count

    @property
    def idle_seconds(self) -> float:
        return time.time() - self._last_used_at

    @property
    def in_transaction(self) -> bool:
        return self._in_transaction

    def is_in_transaction_state(self) -> bool:
        """Check actual psycopg2 transaction state (not just internal flag)."""
        if self._conn is None or self._conn.closed:
            return False
        # psycopg2 status: 0=READY, 1=BEGIN, 2=IN_TRANSACTION
        return self._conn.status != 0

    def ensure_out_of_transaction(self) -> None:
        """Force connection out of transaction state (rollback if needed)."""
        if self._conn is None or self._conn.closed:
            return
        if self._conn.status != 0:  # Not READY
            try:
                self._conn.rollback()
            except Exception:
                pass
        self._in_transaction = False
        self._transaction_started_at = None

    @property
    def transaction_duration(self) -> float:
        """F7: Seconds since transaction started (0 if not in transaction)."""
        if self._transaction_started_at is None:
            return 0.0
        return time.time() - self._transaction_started_at

    @property
    def age_seconds(self) -> float:
        """F6: Connection age in seconds."""
        return time.time() - self._created_at

    def set_query_timeout(self, seconds: int) -> None:
        """F2: Set query timeout (0 = disabled)."""
        self._query_timeout = max(0, seconds)

    @property
    def is_executing(self) -> bool:
        """True if query is currently running."""
        return self._executing

    @property
    def is_busy(self) -> bool:
        """True if connection should not be closed (executing or in transaction)."""
        return self._executing or self._in_transaction

    @property
    def is_closed(self) -> bool:
        return self._closed or (self._conn is not None and self._conn.closed)

    def is_valid(self) -> bool:
        """Check if connection is usable."""
        if self._closed or self._conn is None:
            return False
        if self._conn.closed:
            return False
        try:
            with self._conn.cursor() as cur:
                cur.execute("SELECT 1")
            return True
        except (psycopg2.Error, RuntimeError):
            return False

    def touch(self) -> None:
        """Update last_used timestamp."""
        self._last_used_at = time.time()

    def restore_autocommit(self) -> None:
        """Restore autocommit mode after transaction."""
        if self._conn is not None and not self._conn.closed:
            self._conn.autocommit = True
        self._in_transaction = False
        self._transaction_started_at = None

    def execute(
        self,
        sql: str,
        params: Optional[Tuple] = None,
    ) -> int:
        """
        Execute SQL, return rowcount.
        Raises on closed/invalid connection.
        """
        self._check_open()
        self.touch()
        self._query_count += 1

        self._executing = True
        try:
            with self._conn.cursor() as cur:
                self._apply_query_timeout(cur)  # F2
                cur.execute(sql, params)
                return cur.rowcount
        except psycopg2.Error as e:
            self._log_error(f"Execute failed: {e}")
            raise
        finally:
            self._executing = False
            self.touch()

    def fetch_all(
        self,
        sql: str,
        params: Optional[Tuple] = None,
    ) -> List[Tuple]:
        """Fetch all rows."""
        self._check_open()
        self.touch()
        self._query_count += 1

        self._executing = True
        try:
            with self._conn.cursor() as cur:
                self._apply_query_timeout(cur)  # F2
                cur.execute(sql, params)
                return cur.fetchall()
        except psycopg2.Error as e:
            self._log_error(f"Fetch failed: {e}")
            raise
        finally:
            self._executing = False
            self.touch()

    def fetch_one(
        self,
        sql: str,
        params: Optional[Tuple] = None,
    ) -> Optional[Tuple]:
        """Fetch single row."""
        self._check_open()
        self.touch()
        self._query_count += 1

        self._executing = True
        try:
            with self._conn.cursor() as cur:
                self._apply_query_timeout(cur)  # F2
                cur.execute(sql, params)
                return cur.fetchone()
        except psycopg2.Error as e:
            self._log_error(f"Fetch failed: {e}")
            raise
        finally:
            self._executing = False
            self.touch()

    def _apply_query_timeout(self, cur) -> None:
        """F2: Apply query timeout via SET statement_timeout."""
        if self._query_timeout > 0:
            cur.execute(f"SET statement_timeout = {self._query_timeout * 1000}")

    def begin(self) -> None:
        """Begin transaction explicitly."""
        self._check_open()
        if self._in_transaction:
            self._log_warning("Transaction already active")
            return
        
        # Commit any implicit transaction before changing autocommit
        try:
            if self._conn.status != psycopg2.extensions.STATUS_READY:
                self._conn.rollback()
        except psycopg2.Error:
            pass
        
        self._conn.autocommit = False
        self._in_transaction = True
        self._transaction_started_at = time.time()  # F7
        self.touch()

    def commit(self) -> None:
        """Commit current transaction."""
        self._check_open()
        if not self._in_transaction:
            self._log_warning("No active transaction to commit")
            return
        try:
            self._conn.commit()
        finally:
            self._in_transaction = False
            self._transaction_started_at = None  # F7
            self.touch()

    def rollback(self) -> None:
        """Rollback current transaction."""
        self._check_open()
        if not self._in_transaction:
            return
        try:
            self._conn.rollback()
        finally:
            self._in_transaction = False
            self._transaction_started_at = None  # F7
            self.touch()

    def close(self) -> None:
        """Close connection permanently."""
        if self._closed:
            return
        if self._in_transaction:
            self.rollback()
        if self._conn is not None and not self._conn.closed:
            try:
                self._conn.close()
            except (psycopg2.Error, OSError) as e:
                self._log_error(f"Close failed: {e}")
        self._closed = True
        self._log_info("Connection closed")

    def _check_open(self) -> None:
        if self._closed:
            raise RuntimeError(f"Connection closed for plugin '{self._plugin_id}'")
        if self._conn is None or self._conn.closed:
            self._closed = True
            raise RuntimeError(f"Connection lost for plugin '{self._plugin_id}'")

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler] [{self._plugin_id}] {msg}",
            "qpooler",
            Qgis.Info,
        )

    def _log_warning(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler] [{self._plugin_id}] {msg}",
            "qpooler",
            Qgis.Warning,
        )

    def _log_error(self, msg: str) -> None:
        QgsMessageLog.logMessage(
            f"[qpooler] [{self._plugin_id}] {msg}",
            "qpooler",
            Qgis.Critical,
        )

    def __enter__(self) -> "ConnectionWrapper":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None and self._in_transaction:
            self.rollback()
        elif self._in_transaction:
            self.commit()

    def __repr__(self) -> str:
        status = "closed" if self.is_closed else "open"
        return f"<ConnectionWrapper plugin='{self._plugin_id}' status={status} queries={self._query_count}>"
