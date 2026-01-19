# qpooler.core.exceptions - Hierarchy d'exceptions
from typing import Optional


class QPoolerError(Exception):
    """Base exception for qpooler."""

    def __init__(
        self,
        message: str,
        source: Optional[str] = None,
        cause: Optional[str] = None,
        context: Optional[str] = None,
    ):
        self.source = source
        self.cause = cause
        self.context = context
        full_msg = self._format_message(message)
        super().__init__(full_msg)

    def _format_message(self, message: str) -> str:
        parts = [message]
        if self.source:
            parts.append(f"Source: {self.source}")
        if self.cause:
            parts.append(f"Cause: {self.cause}")
        if self.context:
            parts.append(f"Context: {self.context}")
        return " | ".join(parts)


class ConnectionLimitExceeded(QPoolerError):
    """Raised when max connections reached."""

    def __init__(
        self,
        plugin_id: str,
        current: int,
        limit: int,
        source: Optional[str] = None,
    ):
        self.plugin_id = plugin_id
        self.current = current
        self.limit = limit
        super().__init__(
            message=f"Connection limit exceeded for '{plugin_id}': {current}/{limit}",
            source=source or "PoolManager",
            cause="max_connections_per_plugin reached",
            context=f"plugin={plugin_id}",
        )


class ConnectionTimeout(QPoolerError):
    """Raised when connection acquisition times out."""

    def __init__(
        self,
        plugin_id: str,
        timeout_sec: float,
        source: Optional[str] = None,
    ):
        self.plugin_id = plugin_id
        self.timeout_sec = timeout_sec
        super().__init__(
            message=f"Connection timeout after {timeout_sec}s for '{plugin_id}'",
            source=source or "PoolManager",
            cause="acquisition timeout",
            context=f"plugin={plugin_id}",
        )


class PolicyViolation(QPoolerError):
    """Raised when policy rules violated."""

    def __init__(
        self,
        plugin_id: str,
        role: str,
        violation: str,
        source: Optional[str] = None,
    ):
        self.plugin_id = plugin_id
        self.role = role
        self.violation = violation
        super().__init__(
            message=f"Policy violation for '{plugin_id}' (role={role}): {violation}",
            source=source or "PolicyEngine",
            cause="rule violation",
            context=f"plugin={plugin_id}, role={role}",
        )


class TransactionError(QPoolerError):
    """Raised on transaction failures."""

    def __init__(
        self,
        plugin_id: str,
        operation: str,
        reason: str,
        source: Optional[str] = None,
    ):
        self.plugin_id = plugin_id
        self.operation = operation
        self.reason = reason
        super().__init__(
            message=f"Transaction error for '{plugin_id}': {operation} failed - {reason}",
            source=source or "Transaction",
            cause=operation,
            context=f"plugin={plugin_id}",
        )


class ConfigurationError(QPoolerError):
    """Raised on invalid configuration."""

    def __init__(
        self,
        key: str,
        value: object,
        reason: str,
        source: Optional[str] = None,
    ):
        self.key = key
        self.value = value
        self.reason = reason
        super().__init__(
            message=f"Invalid config '{key}={value}': {reason}",
            source=source or "Config",
            cause="invalid configuration",
            context=f"key={key}",
        )
