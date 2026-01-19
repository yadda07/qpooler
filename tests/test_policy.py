# qpooler.tests.test_policy - Policy engine tests
import unittest
from qpooler.policy.rules import (
    Role,
    RoleRule,
    TableRule,
    RateLimitRule,
    SQL_PATTERNS,
)


class TestSQLPatterns(unittest.TestCase):
    """Test SQL pattern detection."""

    def test_select_pattern(self):
        self.assertIsNotNone(SQL_PATTERNS["select"].match("SELECT * FROM t"))
        self.assertIsNotNone(SQL_PATTERNS["select"].match("  select id from t"))
        self.assertIsNone(SQL_PATTERNS["select"].match("INSERT INTO t"))

    def test_insert_pattern(self):
        self.assertIsNotNone(SQL_PATTERNS["insert"].match("INSERT INTO t VALUES (1)"))
        self.assertIsNone(SQL_PATTERNS["insert"].match("SELECT * FROM t"))

    def test_update_pattern(self):
        self.assertIsNotNone(SQL_PATTERNS["update"].match("UPDATE t SET x=1"))
        self.assertIsNone(SQL_PATTERNS["update"].match("SELECT * FROM t"))

    def test_delete_pattern(self):
        self.assertIsNotNone(SQL_PATTERNS["delete"].match("DELETE FROM t WHERE id=1"))
        self.assertIsNone(SQL_PATTERNS["delete"].match("SELECT * FROM t"))

    def test_ddl_pattern(self):
        self.assertIsNotNone(SQL_PATTERNS["ddl"].match("CREATE TABLE t (id int)"))
        self.assertIsNotNone(SQL_PATTERNS["ddl"].match("DROP TABLE t"))
        self.assertIsNotNone(SQL_PATTERNS["ddl"].match("ALTER TABLE t ADD col int"))
        self.assertIsNotNone(SQL_PATTERNS["ddl"].match("TRUNCATE t"))
        self.assertIsNone(SQL_PATTERNS["ddl"].match("SELECT * FROM t"))


class TestRoleRule(unittest.TestCase):
    """Test role-based SQL validation."""

    def setUp(self):
        self.rule = RoleRule()

    def test_read_allows_select(self):
        result = self.rule.validate("SELECT * FROM t", Role.READ, "test_plugin")
        self.assertIsNone(result)

    def test_read_blocks_insert(self):
        result = self.rule.validate("INSERT INTO t VALUES (1)", Role.READ, "test_plugin")
        self.assertIsNotNone(result)
        self.assertIn("cannot execute INSERT", result)

    def test_read_blocks_update(self):
        result = self.rule.validate("UPDATE t SET x=1", Role.READ, "test_plugin")
        self.assertIsNotNone(result)

    def test_read_blocks_delete(self):
        result = self.rule.validate("DELETE FROM t", Role.READ, "test_plugin")
        self.assertIsNotNone(result)

    def test_read_blocks_ddl(self):
        result = self.rule.validate("DROP TABLE t", Role.READ, "test_plugin")
        self.assertIsNotNone(result)

    def test_write_allows_select(self):
        result = self.rule.validate("SELECT * FROM t", Role.WRITE, "test_plugin")
        self.assertIsNone(result)

    def test_write_allows_insert(self):
        result = self.rule.validate("INSERT INTO t VALUES (1)", Role.WRITE, "test_plugin")
        self.assertIsNone(result)

    def test_write_allows_update(self):
        result = self.rule.validate("UPDATE t SET x=1", Role.WRITE, "test_plugin")
        self.assertIsNone(result)

    def test_write_allows_delete(self):
        result = self.rule.validate("DELETE FROM t WHERE id=1", Role.WRITE, "test_plugin")
        self.assertIsNone(result)

    def test_write_blocks_ddl(self):
        result = self.rule.validate("DROP TABLE t", Role.WRITE, "test_plugin")
        self.assertIsNotNone(result)

    def test_admin_allows_ddl(self):
        result = self.rule.validate("DROP TABLE t", Role.ADMIN, "test_plugin")
        self.assertIsNone(result)

    def test_disabled_rule_allows_all(self):
        self.rule.enabled = False
        result = self.rule.validate("DROP TABLE t", Role.READ, "test_plugin")
        self.assertIsNone(result)


class TestTableRule(unittest.TestCase):
    """Test table-based restrictions."""

    def test_blacklist_blocks_table(self):
        rule = TableRule(blacklist={"secret_table", "passwords"})
        result = rule.validate("SELECT * FROM secret_table", Role.READ, "test")
        self.assertIsNotNone(result)
        self.assertIn("blacklisted", result)

    def test_blacklist_allows_other_tables(self):
        rule = TableRule(blacklist={"secret_table"})
        result = rule.validate("SELECT * FROM public_table", Role.READ, "test")
        self.assertIsNone(result)

    def test_whitelist_allows_table(self):
        rule = TableRule(whitelist={"allowed_table"})
        result = rule.validate("SELECT * FROM allowed_table", Role.READ, "test")
        self.assertIsNone(result)

    def test_whitelist_blocks_other_tables(self):
        rule = TableRule(whitelist={"allowed_table"})
        result = rule.validate("SELECT * FROM other_table", Role.READ, "test")
        self.assertIsNotNone(result)
        self.assertIn("not in whitelist", result)


class TestRateLimitRule(unittest.TestCase):
    """Test rate limiting."""

    def test_under_limit_passes(self):
        rule = RateLimitRule(max_queries_per_minute=10)
        for _ in range(10):
            result = rule.validate("SELECT 1", Role.READ, "test")
            self.assertIsNone(result)

    def test_over_limit_fails(self):
        rule = RateLimitRule(max_queries_per_minute=5)
        for _ in range(5):
            rule.validate("SELECT 1", Role.READ, "test")

        result = rule.validate("SELECT 1", Role.READ, "test")
        self.assertIsNotNone(result)
        self.assertIn("Rate limit exceeded", result)

    def test_reset_clears_counter(self):
        rule = RateLimitRule(max_queries_per_minute=2)
        rule.validate("SELECT 1", Role.READ, "test")
        rule.validate("SELECT 1", Role.READ, "test")
        rule.reset("test")

        result = rule.validate("SELECT 1", Role.READ, "test")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
