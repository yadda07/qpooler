# qpooler.policy.engine - Policy enforcement engine
from typing import List, Optional, Dict
from dataclasses import dataclass, field

from qgis.core import QgsMessageLog, Qgis
from qgis.PyQt.QtCore import QMutex, QMutexLocker

from ..core.exceptions import PolicyViolation
from .rules import Rule, Role, RoleRule, TableRule, RateLimitRule


@dataclass
class Violation:
    """Record of a policy violation."""
    plugin_id: str
    role: str
    sql_preview: str
    rule_name: str
    message: str
    timestamp: float = field(default_factory=lambda: __import__("time").time())


class PolicyEngine:
    """
    Validates SQL queries against configured rules.
    Thread-safe, singleton pattern.
    """

    _instance: Optional["PolicyEngine"] = None
    _initialized: bool = False

    def __new__(cls) -> "PolicyEngine":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._rules: List[Rule] = []
        self._violations: Dict[str, List[Violation]] = {}
        self._enabled = True
        self._mutex = QMutex()

        # Default rules
        self.register_rule(RoleRule())

        self._log_info("PolicyEngine initialized")

    @property
    def enabled(self) -> bool:
        return self._enabled

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    def configure(
        self,
        table_whitelist: List[str] = None,
        table_blacklist: List[str] = None,
        rate_limit_per_min: int = 0,
    ) -> None:
        """
        Configure policy rules.

        Args:
            table_whitelist: List of allowed tables (empty = all allowed)
            table_blacklist: List of forbidden tables
            rate_limit_per_min: Max queries per minute per plugin (0 = disabled)
        """
        # Table Rule
        if table_whitelist or table_blacklist:
            rule = TableRule(
                whitelist=set(table_whitelist or []),
                blacklist=set(table_blacklist or []),
            )
            self.register_rule(rule)
        else:
            self.unregister_rule("table_restriction")

        # Rate Limit Rule
        if rate_limit_per_min > 0:
            rule = RateLimitRule(max_queries_per_minute=rate_limit_per_min)
            self.register_rule(rule)
        else:
            self.unregister_rule("rate_limit")

    def register_rule(self, rule: Rule) -> None:
        """Add a rule to the engine."""
        with QMutexLocker(self._mutex):
            # Replace if same name exists
            self._rules = [r for r in self._rules if r.name != rule.name]
            self._rules.append(rule)
        self._log_info(f"Rule registered: {rule.name}")

    def unregister_rule(self, name: str) -> bool:
        """Remove a rule by name."""
        with QMutexLocker(self._mutex):
            before = len(self._rules)
            self._rules = [r for r in self._rules if r.name != name]
            return len(self._rules) < before

    def validate(
        self,
        sql: str,
        role: str,
        plugin_id: str,
        raise_on_violation: bool = True,
    ) -> bool:
        """
        Validate SQL against all rules.
        """
        if not self._enabled:
            return True

        # Parse role
        try:
            role_enum = Role(role.lower())
        except ValueError as exc:
            if raise_on_violation:
                raise PolicyViolation(
                    plugin_id=plugin_id,
                    role=role,
                    violation=f"Invalid role: {role}",
                ) from exc
            return False

        # Snapshot rules under lock to allow safe iteration
        with QMutexLocker(self._mutex):
            rules_snapshot = list(self._rules)

        # Check all rules
        for rule in rules_snapshot:
            if not rule.enabled:
                continue

            error = rule.validate(sql, role_enum, plugin_id)
            if error:
                violation = Violation(
                    plugin_id=plugin_id,
                    role=role,
                    sql_preview=sql[:100] + "..." if len(sql) > 100 else sql,
                    rule_name=rule.name,
                    message=error,
                )
                self._record_violation(violation)

                if raise_on_violation:
                    raise PolicyViolation(
                        plugin_id=plugin_id,
                        role=role,
                        violation=error,
                    )
                return False

        return True

    def get_violations(
        self,
        plugin_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Violation]:
        """Get recorded violations."""
        with QMutexLocker(self._mutex):
            if plugin_id:
                return list(self._violations.get(plugin_id, [])[-limit:])

            # All violations
            all_v = []
            for v_list in self._violations.values():
                all_v.extend(v_list)
            all_v.sort(key=lambda v: v.timestamp, reverse=True)
            return all_v[:limit]

    def clear_violations(self, plugin_id: Optional[str] = None) -> None:
        """Clear violation records."""
        with QMutexLocker(self._mutex):
            if plugin_id:
                self._violations.pop(plugin_id, None)
            else:
                self._violations.clear()

    def get_rules(self) -> List[str]:
        """List registered rule names."""
        with QMutexLocker(self._mutex):
            return [r.name for r in self._rules]

    def _record_violation(self, violation: Violation) -> None:
        with QMutexLocker(self._mutex):
            if violation.plugin_id not in self._violations:
                self._violations[violation.plugin_id] = []

            # Keep last 100 per plugin
            self._violations[violation.plugin_id].append(violation)
            if len(self._violations[violation.plugin_id]) > 100:
                self._violations[violation.plugin_id] = self._violations[
                    violation.plugin_id
                ][-100:]

        self._log_warning(
            f"[{violation.plugin_id}] Policy violation: {violation.message}"
        )

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)

    def _log_warning(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Warning)


# Singleton instance
policy_engine = PolicyEngine()
