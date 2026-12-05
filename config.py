"""Environment-specific application configuration."""

import os
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlsplit

from dotenv import dotenv_values


class AppConfig(TypedDict):
    APP_ENV: str
    DEBUG: bool
    DATABASE_PATH: str
    SEED_TEST_DEVICE: bool
    TEST_DEVICE_ID: str
    TEST_DEVICE_API_KEY: str | None
    HOST: str
    PORT: int
    DASHBOARD_PORT: int
    CLOUD_SYNC_ENABLED: bool
    CLOUD_API_URL: str | None
    CLOUD_SYNC_INTERVAL_SECONDS: int | None
    SYNCED_RETENTION_DAYS: int
    REJECTED_RETENTION_DAYS: int
    MQTT_ENABLED: bool
    MQTT_HOST: str | None
    MQTT_PORT: int
    MQTT_USERNAME: str | None
    MQTT_PASSWORD: str | None
    MQTT_CLIENT_ID: str
    MQTT_TOPIC_PREFIX: str


def _as_bool(name: str, value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean value")

def load_config(project_root: Path) -> AppConfig:
    """Load the selected dotenv file, then apply process environment overrides."""
    environment_name = os.getenv("APP_ENV", "development").strip().lower()
    if environment_name not in {"development", "production"}:
        raise ValueError("APP_ENV must be 'development' or 'production'")

    values = {
        **{
            key: value
            for key, value in dotenv_values(project_root / f".env.{environment_name}").items()
            if value is not None
        },
        **os.environ,
    }

    configured_environment = _required(values, "APP_ENV")
    if configured_environment.strip().lower() != environment_name:
        raise ValueError(
            f"APP_ENV in .env.{environment_name} must be '{environment_name}'"
        )

    debug = _as_bool("DEBUG", _required(values, "DEBUG"))
    seed_test_device = _as_bool("SEED_TEST_DEVICE", _required(values, "SEED_TEST_DEVICE"))
    if environment_name == "production" and debug:
        raise ValueError("DEBUG must be false in production")
    if environment_name == "production" and seed_test_device:
        raise ValueError("SEED_TEST_DEVICE must be false in production")
    database_path = _required(values, "DATABASE_PATH")
    if not database_path.strip():
        raise ValueError("DATABASE_PATH cannot be empty")
    database = Path(database_path).expanduser()
    if not database.is_absolute():
        database = project_root / database

    port = _port(_required(values, "PORT"), "PORT")
    dashboard_port = _port(values.get("DASHBOARD_PORT") or "8000", "DASHBOARD_PORT")
    if environment_name == "production" and dashboard_port == port:
        raise ValueError("DASHBOARD_PORT must differ from PORT in production")

    api_key = values.get("TEST_DEVICE_API_KEY", "").strip() or None
    if seed_test_device and not api_key:
        raise ValueError("TEST_DEVICE_API_KEY is required when seeding is enabled")
    device_id = _required(values, "TEST_DEVICE_ID").strip()
    host = _required(values, "HOST").strip()
    if seed_test_device and not device_id:
        raise ValueError("TEST_DEVICE_ID cannot be empty when seeding is enabled")
    if not host:
        raise ValueError("HOST cannot be empty")

    cloud = _cloud_settings(values, environment_name)
    mqtt = _mqtt_settings(values)
    synced_retention_days = _retention_days(values, "SYNCED_RETENTION_DAYS", 7)
    rejected_retention_days = _retention_days(values, "REJECTED_RETENTION_DAYS", 90)

    return {
        "APP_ENV": environment_name,
        "DEBUG": debug,
        "DATABASE_PATH": str(database),
        "SEED_TEST_DEVICE": seed_test_device,
        "TEST_DEVICE_ID": device_id,
        "TEST_DEVICE_API_KEY": api_key,
        "HOST": host,
        "PORT": port,
        "DASHBOARD_PORT": dashboard_port,
        "SYNCED_RETENTION_DAYS": synced_retention_days,
        "REJECTED_RETENTION_DAYS": rejected_retention_days,
        **cloud,
        **mqtt,
    }


def _cloud_settings(values: dict[str, str], environment_name: str) -> dict:
    """Validate Edge Gateway cloud connection settings.

    The Edge Gateway credentials are not settings: they are linked in the dashboard.

    Args:
        values: Environment configuration values.
        environment_name: Selected application environment.

    Returns:
        Validated cloud configuration.

    Raises:
        ValueError: If a required cloud setting is missing
            or invalid.
    """
    enabled = _as_bool(
        "CLOUD_SYNC_ENABLED",
        _required(values, "CLOUD_SYNC_ENABLED"),
    )

    if not enabled:
        return {
            "CLOUD_SYNC_ENABLED": False,
            "CLOUD_API_URL": None,
            "CLOUD_SYNC_INTERVAL_SECONDS": None,
        }

    url = _required(values, "CLOUD_API_URL").strip().rstrip("/")

    try:
        parsed_url = urlsplit(url)
        _ = parsed_url.port  # Reading the port validates it: a non-number or a value above 65535 raises ValueError.
    except ValueError as error:
        raise ValueError("CLOUD_API_URL must be a valid http or https URL") from error

    if (
        parsed_url.scheme not in {"http", "https"}
        or not parsed_url.hostname
        or parsed_url.username is not None
        or parsed_url.password is not None
        or parsed_url.query
        or parsed_url.fragment
    ):
        raise ValueError("CLOUD_API_URL must be a valid http or https URL")

    if environment_name == "production" and parsed_url.scheme != "https":
        raise ValueError("CLOUD_API_URL must use https in production")

    try:
        interval = int(
            _required(values, "CLOUD_SYNC_INTERVAL_SECONDS")
        )
    except ValueError as error:
        raise ValueError(
            "CLOUD_SYNC_INTERVAL_SECONDS must be an integer"
        ) from error

    if interval < 1:
        raise ValueError(
            "CLOUD_SYNC_INTERVAL_SECONDS must be at least 1"
        )

    return {
        "CLOUD_SYNC_ENABLED": True,
        "CLOUD_API_URL": url,
        "CLOUD_SYNC_INTERVAL_SECONDS": interval,
    }


def _mqtt_settings(values: dict[str, str]) -> dict:
    """Validate the connection of the Edge with the MQTT broker of the station (ADR-0022).

    ``MQTT_ENABLED`` is optional and off by default, so an Edge without a broker
    keeps receiving the telemetry over HTTP only. When it is on, the host and
    the credentials of the ``qualitrack-edge`` account are required.

    Args:
        values: Environment configuration values.

    Returns:
        Validated MQTT configuration.

    Raises:
        ValueError: If a required MQTT setting is missing or invalid.
    """
    enabled_setting = values.get("MQTT_ENABLED")
    enabled = bool(enabled_setting and enabled_setting.strip()) and _as_bool("MQTT_ENABLED", enabled_setting)
    port = _port(values.get("MQTT_PORT") or "1883", "MQTT_PORT")
    client_id = (values.get("MQTT_CLIENT_ID") or "").strip() or "qualitrack-edge"
    topic_prefix = (values.get("MQTT_TOPIC_PREFIX") or "").strip() or "qualitrack"
    if any(character in topic_prefix for character in "/+#"):
        raise ValueError("MQTT_TOPIC_PREFIX must be one topic level without '/', '+' or '#'")
    if not enabled:
        return {
            "MQTT_ENABLED": False,
            "MQTT_HOST": None,
            "MQTT_PORT": port,
            "MQTT_USERNAME": None,
            "MQTT_PASSWORD": None,
            "MQTT_CLIENT_ID": client_id,
            "MQTT_TOPIC_PREFIX": topic_prefix,
        }
    settings = {}
    for name in ("MQTT_HOST", "MQTT_USERNAME", "MQTT_PASSWORD"):
        settings[name] = (values.get(name) or "").strip()
        if not settings[name]:
            raise ValueError(f"{name} is required when MQTT_ENABLED is true")
    return {
        "MQTT_ENABLED": True,
        "MQTT_PORT": port,
        "MQTT_CLIENT_ID": client_id,
        "MQTT_TOPIC_PREFIX": topic_prefix,
        **settings,
    }


def _port(value: str, name: str) -> int:
    """Return a TCP port or report why ``value`` is not one."""
    try:
        port = int(value)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if not 1 <= port <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535")
    return port


def _retention_days(values: dict[str, str], name: str, default: int) -> int:
    """Return the days the Edge keeps a synchronized or rejected record, ``default`` when unset."""
    setting = values.get(name)
    if setting is None or not setting.strip():
        return default
    try:
        days = int(setting)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer") from error
    if days < 1:
        raise ValueError(f"{name} must be at least 1")
    return days


def _required(values: dict[str, str], name: str) -> str:
    """Return a configured value or report the missing environment setting."""
    try:
        return values[name]
    except KeyError as error:
        raise ValueError(f"{name} must be set in the selected dotenv file or environment") from error
