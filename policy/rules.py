# qpooler.policy.rules - Policy rules definitions
import re
from enum import Enum
from typing import Optional, Set
from dataclasses import dataclass, field


class Role(Enum):
    """Supported access roles."""
    READ = "read"
    WRITE = "write"
    ADMIN = "admin"


# SQL patterns by category
SQL_PATTERNS = {
    "select": re.compile(r"^\s*SELECT\b", re.IGNORECASE),
    "insert": re.compile(r"^\s*INSERT\b", re.IGNORECASE),
    "update": re.compile(r"^\s*UPDATE\b", re.IGNORECASE),
    "delete": re.compile(r"^\s*DELETE\b", re.IGNORECASE),
    "ddl": re.compile(
        r"^\s*(CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE)\b",
        re.IGNORECASE,
    ),
    "transaction": re.compile(
        r"^\s*(BEGIN|COMMIT|ROLLBACK|SAVEPOINT)\b",
        re.IGNORECASE,
    ),
}

# Role permissions
ROLE_PERMISSIONS = {
    Role.READ: {"select"},
    Role.WRITE: {"select", "insert", "update", "delete"},
    Role.ADMIN: {"select", "insert", "update", "delete", "ddl"},
}


@dataclass
class Rule:
    """Base rule class."""
    name: str
    enabled: bool = True

    def validate(self, sql: str, role: Role, plugin_id: str) -> Optional[str]:
        """
        Validate SQL against rule.
        Returns None if valid, error message if violated.
        """
        raise NotImplementedError


@dataclass
class RoleRule(Rule):
    """Enforces role-based SQL restrictions."""
    name: str = "role_enforcement"

    def validate(self, sql: str, role: Role, plugin_id: str) -> Optional[str]:
        if not self.enabled:
            return None

        allowed = ROLE_PERMISSIONS.get(role, set())
        sql_type = self._detect_sql_type(sql)

        if sql_type is None:
            return None

        if sql_type == "transaction":
            return None

        if sql_type not in allowed:
            return f"Role '{role.value}' cannot execute {sql_type.upper()}"

        return None

    def _detect_sql_type(self, sql: str) -> Optional[str]:
        for sql_type, pattern in SQL_PATTERNS.items():
            if pattern.match(sql):
                return sql_type
        return None


@dataclass
class TableRule(Rule):
    """Restricts access to specific tables."""
    name: str = "table_restriction"
    whitelist: Set[str] = field(default_factory=set)
    blacklist: Set[str] = field(default_factory=set)

    # Pattern to extract table names
    _table_pattern: re.Pattern = field(
        default=re.compile(
            r"\b(?:FROM|INTO|UPDATE|TABLE|JOIN)\s+([a-zA-Z_][a-zA-Z0-9_\.]*)",
            re.IGNORECASE,
        ),
        repr=False,
    )

    def validate(self, sql: str, role: Role, plugin_id: str) -> Optional[str]:
        if not self.enabled:
            return None

        tables = self._extract_tables(sql)

        # Blacklist check
        for table in tables:
            if table.lower() in {t.lower() for t in self.blacklist}:
                return f"Table '{table}' is blacklisted"

        # Whitelist check (if whitelist defined)
        if self.whitelist:
            for table in tables:
                if table.lower() not in {t.lower() for t in self.whitelist}:
                    return f"Table '{table}' not in whitelist"

        return None

    def _extract_tables(self, sql: str) -> Set[str]:
        matches = self._table_pattern.findall(sql)
        return {m.split(".")[-1] for m in matches}


@dataclass
class RateLimitRule(Rule):
    """Limits queries per minute per plugin."""
    name: str = "rate_limit"
    max_queries_per_minute: int = 100
    _counters: dict = field(default_factory=dict, repr=False)
    _timestamps: dict = field(default_factory=dict, repr=False)

    def validate(self, sql: str, role: Role, plugin_id: str) -> Optional[str]:
        if not self.enabled:
            return None

        import time
        now = time.time()

        # Init or reset counter
        if plugin_id not in self._timestamps:
            self._timestamps[plugin_id] = now
            self._counters[plugin_id] = 0

        # Reset if minute passed
        if now - self._timestamps[plugin_id] > 60:
            self._timestamps[plugin_id] = now
            self._counters[plugin_id] = 0

        # Increment and check
        self._counters[plugin_id] += 1

        if self._counters[plugin_id] > self.max_queries_per_minute:
            return f"Rate limit exceeded: {self.max_queries_per_minute}/min"

        return None

    def reset(self, plugin_id: Optional[str] = None) -> None:
        if plugin_id:
            self._counters.pop(plugin_id, None)
            self._timestamps.pop(plugin_id, None)
        else:
            self._counters.clear()
            self._timestamps.clear()
