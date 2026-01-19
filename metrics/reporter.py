# qpooler.metrics.reporter - Metrics reporting and export
import json
import os
from typing import Optional
from datetime import datetime

from qgis.core import QgsMessageLog, Qgis, QgsApplication

from .collector import metrics


class MetricsReporter:
    """
    Reports and exports metrics to various formats.
    """

    def __init__(self, collector=None):
        self._collector = collector or metrics

    def export_json(self, path: Optional[str] = None) -> str:
        """
        Export metrics to JSON file.

        Args:
            path: Output path. If None, uses default in QGIS profile.

        Returns:
            Path to created file
        """
        if path is None:
            profile_path = QgsApplication.qgisSettingsDirPath()
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = os.path.join(profile_path, f"qpooler_metrics_{timestamp}.json")

        stats = self._collector.get_stats()
        stats["exported_at"] = datetime.now().isoformat()

        with open(path, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2, default=str)

        self._log_info(f"Metrics exported to {path}")
        return path

    def format_summary(self) -> str:
        """
        Format a human-readable summary.

        Returns:
            Formatted string summary
        """
        stats = self._collector.get_stats()

        lines = [
            "=== qpooler Metrics Summary ===",
            f"Uptime: {stats.get('uptime_seconds', 0):.0f}s",
            f"Active Connections: {stats.get('total_connections_active', 0)}",
            f"Total Queries: {stats.get('total_queries', 0)}",
            f"Total Errors: {stats.get('total_errors', 0)}",
            "",
            "--- Top Plugins by Queries ---",
        ]

        top = self._collector.get_top_plugins(by="queries", limit=5)
        for p in top:
            lines.append(
                f"  {p['plugin_id']}: {p['queries_executed']} queries, "
                f"avg {p['avg_query_time_ms']:.1f}ms"
            )

        return "\n".join(lines)

    def log_summary(self) -> None:
        """Log summary to QGIS message log."""
        summary = self.format_summary()
        for line in summary.split("\n"):
            if line.strip():
                self._log_info(line)

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)
