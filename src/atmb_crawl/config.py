import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


# All comments are in English per user's preference.


@dataclass(slots=True)
class CrawlConfig:
    """Configuration for ATMB crawling parameters."""

    state_concurrency: int = 5
    detail_concurrency: int = 10
    smarty_concurrency: int = 10
    states: list[str] | None = None
    max_mailboxes: int | None = None
    delay_ms: int = 0
    out: str = "result/mailboxes.csv"


@dataclass(slots=True)
class SmartyConfig:
    """Configuration for Smarty API credentials."""

    credentials: str = ""


@dataclass(slots=True)
class AppConfig:
    """Complete application configuration."""

    crawl: CrawlConfig = field(default_factory=CrawlConfig)
    smarty: SmartyConfig = field(default_factory=SmartyConfig)


def _load_config_from_file(config_path: Path) -> dict[str, Any]:
    """Load configuration from TOML file."""
    if not config_path.exists():
        return {}

    try:
        with open(config_path, "rb") as f:
            return tomllib.load(f)
    except Exception as e:
        raise RuntimeError(f"Failed to load config file {config_path}: {e}") from e


def _load_config_from_env() -> dict[str, Any]:
    """Load configuration from environment variables."""
    config: dict[str, Any] = {}

    # Crawl settings
    crawl_config: dict[str, Any] = {}
    if val := os.getenv("ATMB_STATE_CONCURRENCY"):
        crawl_config["state_concurrency"] = int(val)
    if val := os.getenv("ATMB_DETAIL_CONCURRENCY"):
        crawl_config["detail_concurrency"] = int(val)
    if val := os.getenv("ATMB_SMARTY_CONCURRENCY"):
        crawl_config["smarty_concurrency"] = int(val)
    if val := os.getenv("ATMB_STATES"):
        crawl_config["states"] = [s.strip() for s in val.split(",") if s.strip()]
    if val := os.getenv("ATMB_MAX_MAILBOXES"):
        crawl_config["max_mailboxes"] = int(val)
    if val := os.getenv("ATMB_DELAY_MS"):
        crawl_config["delay_ms"] = int(val)
    if val := os.getenv("ATMB_OUT"):
        crawl_config["out"] = val

    if crawl_config:
        config["crawl"] = crawl_config

    # Smarty settings
    smarty_config: dict[str, Any] = {}
    if val := os.getenv("CREDENTIALS"):
        smarty_config["credentials"] = val

    if smarty_config:
        config["smarty"] = smarty_config

    return config


def _merge_configs(*configs: dict[str, Any]) -> dict[str, Any]:
    """Merge multiple config dictionaries, with later ones taking precedence."""
    result: dict[str, Any] = {}
    for config in configs:
        for key, value in config.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = _merge_configs(result[key], value)
            else:
                result[key] = value
    return result


def _dict_to_config(config_dict: dict[str, Any]) -> AppConfig:
    """Convert dictionary to AppConfig object."""
    crawl_dict = config_dict.get("crawl", {})
    smarty_dict = config_dict.get("smarty", {})

    crawl_config = CrawlConfig(
        state_concurrency=crawl_dict.get("state_concurrency", 5),
        detail_concurrency=crawl_dict.get("detail_concurrency", 10),
        smarty_concurrency=crawl_dict.get("smarty_concurrency", 10),
        states=crawl_dict.get("states"),
        max_mailboxes=crawl_dict.get("max_mailboxes"),
        delay_ms=crawl_dict.get("delay_ms", 0),
        out=crawl_dict.get("out", "result/mailboxes.csv"),
    )

    smarty_config = SmartyConfig(credentials=smarty_dict.get("credentials", ""))

    return AppConfig(crawl=crawl_config, smarty=smarty_config)


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """
    Load configuration with priority: CLI args > config file > environment variables > defaults.

    Args:
        config_path: Path to config file. If None, looks for 'config.toml' in current directory.

    Returns:
        AppConfig object with merged configuration.
    """
    # Default config file locations to check
    if config_path is None:
        default_paths = [
            Path("config.toml"),
            Path.home() / ".config.toml",
            Path("/etc/config.toml"),
        ]
        config_path = next((p for p in default_paths if p.exists()), None)
    else:
        config_path = Path(config_path)

    # Load from different sources
    env_config = _load_config_from_env()
    file_config = _load_config_from_file(config_path) if config_path else {}

    # Merge configs: env < file (file takes precedence over env)
    merged_config = _merge_configs(env_config, file_config)

    return _dict_to_config(merged_config)


def create_sample_config_file(path: str | Path = "config.toml") -> None:
    """Create a sample configuration file."""
    sample_config = """# ATMB Crawler Configuration File
# This file takes precedence over environment variables

[crawl]
# Concurrency settings
state_concurrency = 5
detail_concurrency = 10
smarty_concurrency = 10

# Crawling filters
# states = ["CA", "NY", "TX"]  # Uncomment to crawl specific states only
# max_mailboxes = 50           # Uncomment to limit mailboxes per state

# Network settings
delay_ms = 0                   # Delay between requests in milliseconds

# Output settings
out = "result/mailboxes.csv"   # Output CSV file path

[smarty]
# Smarty API credentials in format: "ID1=TOKEN1,ID2=TOKEN2,..."
credentials = ""
"""

    with open(path, "w") as f:
        f.write(sample_config)
