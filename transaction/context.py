# qpooler.transaction.context - Transaction context manager
from typing import Optional, List, Tuple

from ..core.exceptions import TransactionError


class TransactionContext:
    """
    Context for executing queries within a transaction.
    Provides automatic commit/rollback and savepoint support.
    """

    def __init__(
        self,
        conn,
        role: str,
        plugin_id: str,
        timeout_seconds: Optional[float] = None,
        policy_engine=None,
    ):
        self._conn = conn
        self._role = role
        self._plugin_id = plugin_id
        self._timeout = timeout_seconds
        self._policy_engine = policy_engine
        self._savepoints: List[str] = []
        self._committed = False
        self._rolled_back = False

    @property
    def role(self) -> str:
        return self._role

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    @property
    def is_active(self) -> bool:
        return not self._committed and not self._rolled_back

    def execute(self, sql: str, params: Optional[Tuple] = None) -> int:
        """
        Execute SQL within transaction.

        Args:
            sql: SQL statement
            params: Query parameters

        Returns:
            Number of affected rows
        """
        self._check_active()
        self._validate_policy(sql)
        return self._conn.execute(sql, params)

    def fetch_all(self, sql: str, params: Optional[Tuple] = None) -> List[Tuple]:
        """Fetch all rows within transaction."""
        self._check_active()
        self._validate_policy(sql)
        return self._conn.fetch_all(sql, params)

    def fetch_one(self, sql: str, params: Optional[Tuple] = None) -> Optional[Tuple]:
        """Fetch single row within transaction."""
        self._check_active()
        self._validate_policy(sql)
        return self._conn.fetch_one(sql, params)

    def _validate_policy(self, sql: str) -> None:
        """Validate SQL against policy if engine provided."""
        if self._policy_engine:
            self._policy_engine.validate(
                sql=sql,
                role=self._role,
                plugin_id=self._plugin_id,
                raise_on_violation=True,
            )

    def savepoint(self, name: str) -> None:
        """
        Create a savepoint.

        Args:
            name: Savepoint name (must be valid SQL identifier)
        """
        self._check_active()
        self._validate_identifier(name)

        self._conn.execute(f"SAVEPOINT {name}")
        self._savepoints.append(name)

    def rollback_to(self, name: str) -> None:
        """
        Rollback to a savepoint.

        Args:
            name: Savepoint name
        """
        self._check_active()
        self._validate_identifier(name)

        if name not in self._savepoints:
            raise TransactionError(
                plugin_id=self._plugin_id,
                operation="rollback_to",
                reason=f"Savepoint '{name}' not found",
            )

        self._conn.execute(f"ROLLBACK TO SAVEPOINT {name}")

        # Remove savepoints after this one
        idx = self._savepoints.index(name)
        self._savepoints = self._savepoints[: idx + 1]

    def release_savepoint(self, name: str) -> None:
        """
        Release a savepoint.

        Args:
            name: Savepoint name
        """
        self._check_active()
        self._validate_identifier(name)

        if name not in self._savepoints:
            raise TransactionError(
                plugin_id=self._plugin_id,
                operation="release_savepoint",
                reason=f"Savepoint '{name}' not found",
            )

        self._conn.execute(f"RELEASE SAVEPOINT {name}")
        self._savepoints.remove(name)

    def _check_active(self) -> None:
        if self._committed:
            raise TransactionError(
                plugin_id=self._plugin_id,
                operation="execute",
                reason="Transaction already committed",
            )
        if self._rolled_back:
            raise TransactionError(
                plugin_id=self._plugin_id,
                operation="execute",
                reason="Transaction already rolled back",
            )

    def _validate_identifier(self, name: str) -> None:
        import re
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", name):
            raise TransactionError(
                plugin_id=self._plugin_id,
                operation="savepoint",
                reason=f"Invalid identifier: {name}",
            )

    def _mark_committed(self) -> None:
        self._committed = True

    def _mark_rolled_back(self) -> None:
        self._rolled_back = True
