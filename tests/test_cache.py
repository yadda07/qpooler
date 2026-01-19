# qpooler.tests.test_cache - Cache manager tests
import unittest
import time


class TestCacheManager(unittest.TestCase):
    """Test cache functionality."""

    def setUp(self):
        # Import here to avoid QGIS dependency in test discovery
        from qpooler.cache.manager import CacheManager
        # Reset singleton for clean tests
        CacheManager._instance = None
        CacheManager._initialized = False
        self.cache = CacheManager()
        self.cache.clear()

    def test_make_key_consistent(self):
        key1 = self.cache.make_key("SELECT * FROM t", (1, 2))
        key2 = self.cache.make_key("SELECT * FROM t", (1, 2))
        self.assertEqual(key1, key2)

    def test_make_key_different_for_different_sql(self):
        key1 = self.cache.make_key("SELECT * FROM t1", None)
        key2 = self.cache.make_key("SELECT * FROM t2", None)
        self.assertNotEqual(key1, key2)

    def test_make_key_different_for_different_params(self):
        key1 = self.cache.make_key("SELECT * FROM t WHERE id=%s", (1,))
        key2 = self.cache.make_key("SELECT * FROM t WHERE id=%s", (2,))
        self.assertNotEqual(key1, key2)

    def test_set_and_get(self):
        self.cache.set("key1", [1, 2, 3])
        result = self.cache.get("key1")
        self.assertEqual(result, [1, 2, 3])

    def test_get_missing_returns_none(self):
        result = self.cache.get("nonexistent")
        self.assertIsNone(result)

    def test_invalidate(self):
        self.cache.set("key1", "value1")
        self.assertTrue(self.cache.invalidate("key1"))
        self.assertIsNone(self.cache.get("key1"))

    def test_invalidate_nonexistent_returns_false(self):
        self.assertFalse(self.cache.invalidate("nonexistent"))

    def test_clear(self):
        self.cache.set("key1", "value1")
        self.cache.set("key2", "value2")
        self.cache.clear()
        self.assertIsNone(self.cache.get("key1"))
        self.assertIsNone(self.cache.get("key2"))

    def test_ttl_expiration(self):
        self.cache.set("key1", "value1", ttl=1)
        self.assertEqual(self.cache.get("key1"), "value1")
        time.sleep(1.1)
        self.assertIsNone(self.cache.get("key1"))

    def test_stats_tracking(self):
        self.cache.set("key1", "value1")
        self.cache.get("key1")  # hit
        self.cache.get("key1")  # hit
        self.cache.get("nonexistent")  # miss

        stats = self.cache.get_stats()
        self.assertEqual(stats["hits"], 2)
        self.assertEqual(stats["misses"], 1)
        self.assertEqual(stats["hit_rate_percent"], 66.7)

    def test_disabled_cache_returns_none(self):
        self.cache.set("key1", "value1")
        self.cache.disable()
        self.assertIsNone(self.cache.get("key1"))
        self.cache.enable()
        self.assertEqual(self.cache.get("key1"), "value1")


if __name__ == "__main__":
    unittest.main()
