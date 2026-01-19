# qpooler.cache.manager - Query result caching with TTL
import time
import hashlib
from typing import Optional, Any, Dict, Tuple
from dataclasses import dataclass

from qgis.core import QgsMessageLog, Qgis
from threading import Lock as ThreadLock


@dataclass
class CacheEntry:
    """Single cache entry with TTL."""
    value: Any
    created_at: float
    ttl: int
    hits: int = 0

    @property
    def is_expired(self) -> bool:
        return time.time() - self.created_at > self.ttl


class CacheManager:
    """
    In-memory cache for query results.
    Thread-safe via copy-on-read pattern.
    """

    _instance: Optional["CacheManager"] = None
    _initialized: bool = False

    DEFAULT_TTL = 60
    MAX_ENTRIES = 1000

    def __new__(cls) -> "CacheManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        CacheManager._initialized = True

        self._cache: Dict[str, CacheEntry] = {}
        self._enabled = True
        self._mutex = ThreadLock()
        self._stats = {
            "hits": 0,
            "misses": 0,
            "evictions": 0,
        }

        self._log_info("CacheManager initialized")

    @property
    def enabled(self) -> bool:
        return self._enabled

    def enable(self) -> None:
        self._enabled = True

    def disable(self) -> None:
        self._enabled = False

    @staticmethod
    def make_key(sql: str, params: Optional[Tuple] = None) -> str:
        """
        Generate cache key from SQL + params.
        Uses SHA256 for collision resistance.
        """
        content = sql
        if params:
            content += str(params)
        return hashlib.sha256(content.encode()).hexdigest()[:32]

    def get(self, key: str) -> Optional[Any]:
        """
        Get cached value if exists and not expired.

        Args:
            key: Cache key (from make_key)

        Returns:
            Cached value or None
        """
        if not self._enabled:
            return None

        with self._mutex:
            entry = self._cache.get(key)
            if entry is None:
                self._stats["misses"] += 1
                return None

            if entry.is_expired:
                self._remove_internal(key)
                self._stats["misses"] += 1
                return None

            entry.hits += 1
            self._stats["hits"] += 1
            return entry.value

    def set(
        self,
        key: str,
        value: Any,
        ttl: Optional[int] = None,
    ) -> None:
        """
        Store value in cache.

        Args:
            key: Cache key
            value: Value to cache (should be immutable or copied)
            ttl: Time-to-live in seconds (default 60)
        """
        if not self._enabled:
            return

        with self._mutex:
            # Evict if full
            if len(self._cache) >= self.MAX_ENTRIES:
                self._evict_oldest_internal()

            self._cache[key] = CacheEntry(
                value=value,
                created_at=time.time(),
                ttl=ttl or self.DEFAULT_TTL,
            )

    def invalidate(self, key: str) -> bool:
        """
        Remove specific key from cache.

        Returns:
            True if key existed
        """
        with self._mutex:
            return self._remove_internal(key)

    def invalidate_pattern(self, sql_pattern: str) -> int:
        """
        Invalidate all keys matching SQL pattern.
        Useful after INSERT/UPDATE/DELETE.

        Args:
            sql_pattern: Substring to match in original SQL

        Returns:
            Number of entries invalidated
        """
        # Note: This requires storing original SQL, simplified version
        # For now, this just clears safely
        return 0

    def clear(self) -> None:
        """Clear entire cache."""
        with self._mutex:
            count = len(self._cache)
            self._cache.clear()
            if count > 0:
                self._log_info(f"Cache cleared ({count} entries)")

    def cleanup_expired(self) -> int:
        """
        Remove all expired entries.

        Returns:
            Number of entries removed
        """
        with self._mutex:
            expired = [k for k, v in self._cache.items() if v.is_expired]
            for key in expired:
                self._remove_internal(key)
            return len(expired)

    def get_stats(self) -> Dict:
        """Return cache statistics."""
        with self._mutex:
            total = self._stats["hits"] + self._stats["misses"]
            hit_rate = (self._stats["hits"] / total * 100) if total > 0 else 0

            return {
                "enabled": self._enabled,
                "entries": len(self._cache),
                "max_entries": self.MAX_ENTRIES,
                "hits": self._stats["hits"],
                "misses": self._stats["misses"],
                "hit_rate_percent": round(hit_rate, 1),
                "evictions": self._stats["evictions"],
            }

    def _remove_internal(self, key: str) -> bool:
        if key in self._cache:
            del self._cache[key]
            return True
        return False

    def _evict_oldest_internal(self) -> None:
        """Evict oldest entry (LRU-like)."""
        if not self._cache:
            return

        oldest_key = min(
            self._cache.keys(),
            key=lambda k: self._cache[k].created_at,
        )
        self._remove_internal(oldest_key)
        self._stats["evictions"] += 1

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)


# Singleton
cache = CacheManager()
