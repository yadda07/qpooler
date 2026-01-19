# qpooler.metrics.collector - Metrics collection
import time
from typing import Optional, Dict, List
from dataclasses import dataclass, field
from collections import defaultdict

from qgis.core import QgsMessageLog, Qgis
from threading import Lock as ThreadLock


@dataclass
class PluginMetrics:
    """Metrics for a single plugin."""
    connections_opened: int = 0
    connections_closed: int = 0
    queries_executed: int = 0
    queries_failed: int = 0
    total_query_time_ms: float = 0.0
    query_times: List[float] = field(default_factory=list)
    errors_by_type: Dict[str, int] = field(default_factory=lambda: defaultdict(int))
    first_activity: Optional[float] = None
    last_activity: Optional[float] = None

    @property
    def connections_active(self) -> int:
        return max(0, self.connections_opened - self.connections_closed)

    @property
    def avg_query_time_ms(self) -> float:
        if self.queries_executed == 0:
            return 0.0
        return self.total_query_time_ms / self.queries_executed

    @property
    def query_percentiles(self) -> Dict[str, float]:
        if not self.query_times:
            return {"p50": 0, "p90": 0, "p99": 0}

        sorted_times = sorted(self.query_times)
        n = len(sorted_times)

        def percentile(p: float) -> float:
            idx = int(n * p / 100)
            return sorted_times[min(idx, n - 1)]

        return {
            "p50": percentile(50),
            "p90": percentile(90),
            "p99": percentile(99),
        }


class MetricsCollector:
    """
    Collects and aggregates metrics for qpooler.
    Thread-safe singleton.
    """

    _instance: Optional["MetricsCollector"] = None
    _initialized: bool = False

    def __new__(cls) -> "MetricsCollector":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        MetricsCollector._initialized = True

        self._plugins: Dict[str, PluginMetrics] = {}
        self._global_start = time.time()
        self._max_query_history = 1000
        self._mutex = ThreadLock()

        self._log_info("MetricsCollector initialized")

    def _get_plugin(self, plugin_id: str) -> PluginMetrics:
        if plugin_id not in self._plugins:
            self._plugins[plugin_id] = PluginMetrics()
        return self._plugins[plugin_id]

    def _touch(self, plugin_id: str) -> None:
        pm = self._get_plugin(plugin_id)
        now = time.time()
        if pm.first_activity is None:
            pm.first_activity = now
        pm.last_activity = now

    def record_connection_opened(self, plugin_id: str) -> None:
        """Record a new connection opened."""
        self._touch(plugin_id)
        self._get_plugin(plugin_id).connections_opened += 1

    def record_connection_closed(self, plugin_id: str) -> None:
        """Record a connection closed."""
        self._touch(plugin_id)
        self._get_plugin(plugin_id).connections_closed += 1

    def record_query(
        self,
        plugin_id: str,
        duration_ms: float,
        success: bool = True,
    ) -> None:
        """
        Record a query execution.

        Args:
            plugin_id: Plugin identifier
            duration_ms: Query duration in milliseconds
            success: Whether query succeeded
        """
        with self._mutex:
            self._touch(plugin_id)
            pm = self._get_plugin(plugin_id)

            pm.queries_executed += 1
            pm.total_query_time_ms += duration_ms

            # Track history (limited)
            if len(pm.query_times) < self._max_query_history:
                pm.query_times.append(duration_ms)

            if not success:
                pm.queries_failed += 1

    def record_error(self, plugin_id: str, error_type: str) -> None:
        """
        Record an error.

        Args:
            plugin_id: Plugin identifier
            error_type: Error class name or type
        """
        with self._mutex:
            self._touch(plugin_id)
            self._get_plugin(plugin_id).errors_by_type[error_type] += 1

    def get_stats(self, plugin_id: Optional[str] = None) -> Dict:
        """
        Get metrics statistics.

        Args:
            plugin_id: If provided, return stats for this plugin only

        Returns:
            Dictionary with metrics
        """
        if plugin_id:
            pm = self._plugins.get(plugin_id)
            if pm is None:
                return {}
            return self._format_plugin_stats(plugin_id, pm)

        # Global stats
        stats = {
            "uptime_seconds": time.time() - self._global_start,
            "total_plugins": len(self._plugins),
            "total_connections_active": sum(
                pm.connections_active for pm in self._plugins.values()
            ),
            "total_queries": sum(
                pm.queries_executed for pm in self._plugins.values()
            ),
            "total_errors": sum(
                pm.queries_failed for pm in self._plugins.values()
            ),
            "plugins": {},
        }

        for pid, pm in self._plugins.items():
            stats["plugins"][pid] = self._format_plugin_stats(pid, pm)

        return stats

    def _format_plugin_stats(self, plugin_id: str, pm: PluginMetrics) -> Dict:
        return {
            "plugin_id": plugin_id,
            "connections_active": pm.connections_active,
            "connections_total": pm.connections_opened,
            "queries_executed": pm.queries_executed,
            "queries_failed": pm.queries_failed,
            "avg_query_time_ms": round(pm.avg_query_time_ms, 2),
            "percentiles": pm.query_percentiles,
            "errors_by_type": dict(pm.errors_by_type),
            "first_activity": pm.first_activity,
            "last_activity": pm.last_activity,
        }

    def get_top_plugins(self, by: str = "queries", limit: int = 10) -> List[Dict]:
        """
        Get top plugins by metric.

        Args:
            by: 'queries', 'errors', 'time'
            limit: Max results

        Returns:
            List of plugin stats sorted by metric
        """
        if not self._plugins:
            return []

        key_funcs = {
            "queries": lambda kv: kv[1].queries_executed,
            "errors": lambda kv: kv[1].queries_failed,
            "time": lambda kv: kv[1].total_query_time_ms,
        }

        key_func = key_funcs.get(by, key_funcs["queries"])
        sorted_plugins = sorted(
            self._plugins.items(),
            key=key_func,
            reverse=True,
        )

        return [
            self._format_plugin_stats(pid, pm)
            for pid, pm in sorted_plugins[:limit]
        ]

    def reset(self, plugin_id: Optional[str] = None) -> None:
        """Reset metrics."""
        if plugin_id:
            self._plugins.pop(plugin_id, None)
        else:
            self._plugins.clear()
            self._global_start = time.time()

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)


# Singleton instance
metrics = MetricsCollector()
