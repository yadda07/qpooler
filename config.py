# qpooler.config - Configuration management
import os
import json
from typing import Optional, Dict, Any

from qgis.core import QgsMessageLog, Qgis, QgsApplication


class Config:
    """
    Configuration manager for qpooler.
    Loads from JSON file in user profile.
    """

    DEFAULT_CONFIG = {
        "default_dsn": "",
        "max_connections_per_plugin": 1,
        "max_total_connections": 10,
        "idle_timeout_seconds": 300,
        "connection_timeout_seconds": 30,
        "cleanup_interval_seconds": 60,
        "log_level": "INFO",
        "cache_enabled": False,
        "cache_ttl_seconds": 60,
        # PgBouncer-style features
        "server_reset_query": "DISCARD ALL",
        "query_timeout_seconds": 0,
        "idle_transaction_timeout_seconds": 0,
        "transaction_timeout_seconds": 0,
        "min_pool_size": 0,
        "reserve_pool_size": 0,
        "server_lifetime_seconds": 3600,
        # Policy features
        "policy_table_whitelist": [],
        "policy_table_blacklist": [],
        "policy_rate_limit_per_min": 0,
    }

    def __init__(self):
        self._config: Dict[str, Any] = dict(self.DEFAULT_CONFIG)
        self._config_path: Optional[str] = None
        self._loaded = False

    @property
    def config_path(self) -> str:
        if self._config_path is None:
            profile_path = QgsApplication.qgisSettingsDirPath()
            self._config_path = os.path.join(profile_path, "qpooler.json")
        return self._config_path

    def load(self) -> bool:
        """
        Load config from JSON file.
        Returns True if loaded, False if using defaults.
        """
        if not os.path.exists(self.config_path):
            self._log_info("No config file, using defaults")
            return False

        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                user_config = json.load(f)

            for key, value in user_config.items():
                if key in self.DEFAULT_CONFIG:
                    self._config[key] = value
                else:
                    self._log_warning(f"Unknown config key: {key}")

            self._loaded = True
            self._log_info(f"Config loaded from {self.config_path}")
            return True

        except json.JSONDecodeError as e:
            self._log_error(f"Invalid JSON in config: {e}")
            return False
        except OSError as e:
            self._log_error(f"Cannot read config: {e}")
            return False

    def save(self) -> bool:
        """Save current config to JSON file."""
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=2)
            self._log_info(f"Config saved to {self.config_path}")
            return True
        except OSError as e:
            self._log_error(f"Cannot save config: {e}")
            return False

    def get(self, key: str, default: Any = None) -> Any:
        """Get config value."""
        return self._config.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Set config value (in memory only)."""
        if key not in self.DEFAULT_CONFIG:
            self._log_warning(f"Setting unknown config key: {key}")
        self._config[key] = value

    @property
    def dsn(self) -> str:
        return self._config.get("default_dsn", "")

    @property
    def max_per_plugin(self) -> int:
        return self._config.get("max_connections_per_plugin", 1)

    @property
    def max_total(self) -> int:
        return self._config.get("max_total_connections", 10)

    @property
    def idle_timeout(self) -> int:
        return self._config.get("idle_timeout_seconds", 300)

    @property
    def cleanup_interval(self) -> int:
        return self._config.get("cleanup_interval_seconds", 60)

    @property
    def cache_enabled(self) -> bool:
        return self._config.get("cache_enabled", False)

    @property
    def policy_table_whitelist(self) -> list:
        return self._config.get("policy_table_whitelist", [])

    @property
    def policy_table_blacklist(self) -> list:
        return self._config.get("policy_table_blacklist", [])

    @property
    def policy_rate_limit(self) -> int:
        return self._config.get("policy_rate_limit_per_min", 0)

    def as_dict(self) -> Dict[str, Any]:
        """Return copy of config dict."""
        return dict(self._config)

    def _log_info(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Info)

    def _log_warning(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Warning)

    def _log_error(self, msg: str) -> None:
        QgsMessageLog.logMessage(f"[qpooler] {msg}", "qpooler", Qgis.Critical)


# Singleton
config = Config()
