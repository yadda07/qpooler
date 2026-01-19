# qpooler.tests.test_sql - SQL helpers tests
import unittest
from qpooler.sql.helpers import SQLHelper
from qpooler.sql.spatial import SpatialHelper
from qpooler.sql.builder import QueryBuilder


class TestSQLHelper(unittest.TestCase):
    """Test SQL helper functions."""

    def test_select_simple(self):
        sql, params = SQLHelper.select("users")
        self.assertEqual(sql, "SELECT * FROM users")
        self.assertEqual(params, ())

    def test_select_with_columns(self):
        sql, params = SQLHelper.select("users", ["id", "name", "email"])
        self.assertEqual(sql, "SELECT id, name, email FROM users")

    def test_select_with_where(self):
        sql, params = SQLHelper.select(
            "users",
            ["id", "name"],
            where="active = %s",
            params=(True,),
        )
        self.assertEqual(sql, "SELECT id, name FROM users WHERE active = %s")
        self.assertEqual(params, (True,))

    def test_select_with_order_limit_offset(self):
        sql, params = SQLHelper.select(
            "users",
            order_by="created_at DESC",
            limit=10,
            offset=20,
        )
        self.assertIn("ORDER BY created_at DESC", sql)
        self.assertIn("LIMIT 10", sql)
        self.assertIn("OFFSET 20", sql)

    def test_insert(self):
        sql, params = SQLHelper.insert(
            "users",
            ["name", "email"],
            ("John", "john@example.com"),
        )
        self.assertEqual(
            sql,
            "INSERT INTO users (name, email) VALUES (%s, %s)"
        )
        self.assertEqual(params, ("John", "john@example.com"))

    def test_insert_returning(self):
        sql, params = SQLHelper.insert(
            "users",
            ["name"],
            ("John",),
            returning="id",
        )
        self.assertIn("RETURNING id", sql)

    def test_update(self):
        sql, params = SQLHelper.update(
            "users",
            ["name", "email"],
            ("Jane", "jane@example.com"),
            "id = %s",
            (1,),
        )
        self.assertEqual(
            sql,
            "UPDATE users SET name = %s, email = %s WHERE id = %s"
        )
        self.assertEqual(params, ("Jane", "jane@example.com", 1))

    def test_delete(self):
        sql, params = SQLHelper.delete("users", "id = %s", (1,))
        self.assertEqual(sql, "DELETE FROM users WHERE id = %s")
        self.assertEqual(params, (1,))

    def test_count(self):
        sql, params = SQLHelper.count("users", "active = %s", (True,))
        self.assertEqual(sql, "SELECT COUNT(*) FROM users WHERE active = %s")

    def test_exists(self):
        sql, params = SQLHelper.exists("users", "email = %s", ("test@example.com",))
        self.assertIn("EXISTS", sql)

    def test_upsert(self):
        sql, params = SQLHelper.upsert(
            "users",
            ["id", "name", "email"],
            (1, "John", "john@example.com"),
            ["id"],
        )
        self.assertIn("ON CONFLICT (id)", sql)
        self.assertIn("DO UPDATE SET", sql)

    def test_batch_insert(self):
        sql, params = SQLHelper.batch_insert(
            "users",
            ["name", "email"],
            [("John", "john@ex.com"), ("Jane", "jane@ex.com")],
        )
        self.assertIn("VALUES (%s, %s), (%s, %s)", sql)
        self.assertEqual(params, ("John", "john@ex.com", "Jane", "jane@ex.com"))


class TestSpatialHelper(unittest.TestCase):
    """Test PostGIS spatial helpers."""

    def test_st_intersects_requires_srid(self):
        sql, params = SpatialHelper.st_intersects(
            "parcelles",
            "geom",
            "POINT(0 0)",
            srid=2154,
        )
        self.assertIn("ST_Intersects", sql)
        self.assertIn("ST_SetSRID", sql)
        self.assertEqual(params[1], 2154)

    def test_st_within_distance(self):
        sql, params = SpatialHelper.st_within_distance(
            "parcelles",
            "geom",
            "POINT(0 0)",
            srid=2154,
            distance=100.0,
        )
        self.assertIn("ST_DWithin", sql)
        self.assertEqual(params[2], 100.0)

    def test_st_bbox(self):
        sql, params = SpatialHelper.st_bbox(
            "parcelles",
            "geom",
            xmin=0, ymin=0, xmax=100, ymax=100,
            srid=2154,
        )
        self.assertIn("ST_MakeEnvelope", sql)
        self.assertIn("&&", sql)  # Uses index
        self.assertEqual(params, (0, 0, 100, 100, 2154))

    def test_st_nearest_uses_knn(self):
        sql, params = SpatialHelper.st_nearest(
            "parcelles",
            "geom",
            "POINT(0 0)",
            srid=2154,
            limit=5,
        )
        self.assertIn("<->", sql)  # KNN operator
        self.assertIn("LIMIT", sql)

    def test_check_srid(self):
        sql, params = SpatialHelper.check_srid("parcelles", "geom")
        self.assertIn("ST_SRID", sql)


class TestQueryBuilder(unittest.TestCase):
    """Test fluent query builder."""

    def test_simple_select(self):
        sql, params = (QueryBuilder()
            .select("id", "name")
            .from_table("users")
            .build())
        self.assertIn("SELECT id, name", sql)
        self.assertIn("FROM users", sql)

    def test_where_clause(self):
        sql, params = (QueryBuilder()
            .select("*")
            .from_table("users")
            .where("active = %s", (True,))
            .build())
        self.assertIn("WHERE active = %s", sql)
        self.assertEqual(params, (True,))

    def test_multiple_where_clauses_and(self):
        sql, params = (QueryBuilder()
            .select("*")
            .from_table("users")
            .where("active = %s", (True,))
            .where("age > %s", (18,))
            .build())
        self.assertIn("WHERE active = %s AND age > %s", sql)
        self.assertEqual(params, (True, 18))

    def test_where_in(self):
        sql, params = (QueryBuilder()
            .select("*")
            .from_table("users")
            .where_in("id", [1, 2, 3])
            .build())
        self.assertIn("id IN (%s, %s, %s)", sql)
        self.assertEqual(params, (1, 2, 3))

    def test_join(self):
        sql, params = (QueryBuilder()
            .select("u.name", "o.total")
            .from_table("users", "u")
            .join("orders o", "o.user_id = u.id")
            .build())
        self.assertIn("INNER JOIN orders o ON o.user_id = u.id", sql)

    def test_left_join(self):
        sql, params = (QueryBuilder()
            .select("*")
            .from_table("users", "u")
            .left_join("orders o", "o.user_id = u.id")
            .build())
        self.assertIn("LEFT JOIN", sql)

    def test_group_by_having(self):
        sql, params = (QueryBuilder()
            .select("user_id", "COUNT(*)")
            .from_table("orders")
            .group_by("user_id")
            .having("COUNT(*) > %s", (5,))
            .build())
        self.assertIn("GROUP BY user_id", sql)
        self.assertIn("HAVING COUNT(*) > %s", sql)

    def test_order_limit_offset(self):
        sql, params = (QueryBuilder()
            .select("*")
            .from_table("users")
            .order_by("created_at DESC")
            .limit(10)
            .offset(20)
            .build())
        self.assertIn("ORDER BY created_at DESC", sql)
        self.assertIn("LIMIT 10", sql)
        self.assertIn("OFFSET 20", sql)

    def test_build_count(self):
        sql, params = (QueryBuilder()
            .select("id", "name")  # Ignored for count
            .from_table("users")
            .where("active = %s", (True,))
            .build_count())
        self.assertIn("SELECT COUNT(*)", sql)
        self.assertNotIn("id, name", sql)

    def test_clone(self):
        base = (QueryBuilder()
            .select("*")
            .from_table("users")
            .where("active = %s", (True,)))

        clone = base.clone().limit(10)
        sql1, _ = base.build()
        sql2, _ = clone.build()

        self.assertNotIn("LIMIT", sql1)
        self.assertIn("LIMIT 10", sql2)

    def test_requires_from_table(self):
        with self.assertRaises(ValueError):
            QueryBuilder().select("*").build()


if __name__ == "__main__":
    unittest.main()
