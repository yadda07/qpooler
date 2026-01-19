# qpooler.safety - Safety guards and graceful degradation
"""
Safety module to prevent crashes and ensure graceful degradation.
All risky operations should go through these guards.
"""
from typing import Any, Callable, TypeVar
from functools import wraps

from qgis.core import QgsMessageLog, Qgis

T = TypeVar("T")


def check_psycopg2() -> bool:
    """Check if psycopg2 is available."""
    try:
        import psycopg2
        return psycopg2 is not None
    except ImportError:
        return False


def safe_import_psycopg2():
    """
    Safely import psycopg2.
    Returns module or None if unavailable.
    """
    try:
        import psycopg2
        return psycopg2
    except ImportError:
        _log_warning("psycopg2 not installed - qpooler disabled")
        return None


def safe_call(
    func: Callable[..., T],
    default: T,
    *args,
    log_errors: bool = True,
    **kwargs,
) -> T:
    """
    Call function safely, return default on any error.

    Args:
        func: Function to call
        default: Default value on error
        *args: Function arguments
        log_errors: Log errors to QgsMessageLog
        **kwargs: Function keyword arguments

    Returns:
        Function result or default
    """
    try:
        return func(*args, **kwargs)
    except Exception as e:
        if log_errors:
            _log_warning(f"Safe call failed: {type(e).__name__}: {e}")
        return default


def graceful_degradation(default_value: Any = None, log: bool = True):
    """
    Decorator for graceful degradation.
    Returns default_value instead of raising exception.

    Usage:
        @graceful_degradation(default_value=[])
        def get_data():
            return db.fetch_all("SELECT ...")
    """
    def decorator(func: Callable[..., T]) -> Callable[..., T]:
        @wraps(func)
        def wrapper(*args, **kwargs) -> T:
            try:
                return func(*args, **kwargs)
            except Exception as e:
                if log:
                    _log_warning(
                        f"{func.__name__} failed: {type(e).__name__}: {e}"
                    )
                return default_value
        return wrapper
    return decorator


def validate_sql(sql: str) -> bool:
    """
    Basic SQL validation to prevent obvious issues.

    Returns:
        True if SQL looks valid, False otherwise.
    """
    if not sql or not isinstance(sql, str):
        return False

    sql_stripped = sql.strip()
    if not sql_stripped:
        return False

    # Check for dangerous patterns
    dangerous = [
        ";;",  # Multiple statements
        "--",  # SQL comments (potential injection)
        "/*",  # Block comments
    ]

    for pattern in dangerous:
        if pattern in sql_stripped:
            _log_warning(f"SQL contains suspicious pattern: {pattern}")
            # Don't block, just warn

    return True


def validate_dsn(dsn: str) -> bool:
    """
    Validate DSN string format.

    Returns:
        True if DSN looks valid.
    """
    if not dsn or not isinstance(dsn, str):
        return False

    # Must contain at least host or service
    dsn_lower = dsn.lower()
    has_host = "host=" in dsn_lower
    has_service = "service=" in dsn_lower

    return has_host or has_service


def validate_plugin_id(plugin_id: str) -> bool:
    """
    Validate plugin ID format.

    Returns:
        True if valid.
    """
    if not plugin_id or not isinstance(plugin_id, str):
        return False

    # Alphanumeric, underscore, hyphen only
    import re
    pattern = r'^[a-zA-Z][a-zA-Z0-9_-]*$'
    return bool(re.match(pattern, plugin_id))


class SafetyReport:
    """Collect and report safety issues."""

    def __init__(self):
        self._issues = []

    def add_issue(self, severity: str, message: str) -> None:
        self._issues.append({"severity": severity, "message": message})

    def check_environment(self) -> dict:
        """Run all safety checks."""
        self._issues = []

        # Check psycopg2
        if not check_psycopg2():
            self.add_issue("CRITICAL", "psycopg2 not installed")

        # Check QGIS
        try:
            version = Qgis.version()
            if not version.startswith("3."):
                self.add_issue("WARNING", f"QGIS version {version} - expected 3.x")
        except (ImportError, AttributeError):
            self.add_issue("CRITICAL", "qgis.core not available")

        return {
            "safe": len([i for i in self._issues if i["severity"] == "CRITICAL"]) == 0,
            "issues": self._issues,
        }


def _log_warning(msg: str) -> None:
    QgsMessageLog.logMessage(f"[qpooler:safety] {msg}", "qpooler", Qgis.Warning)


def _log_info(msg: str) -> None:
    QgsMessageLog.logMessage(f"[qpooler:safety] {msg}", "qpooler", Qgis.Info)


# Singleton
safety = SafetyReport()
