import os
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
import requests

# Pfad-Ermittlung relativ zu dieser Datei
_CORE_DIR = Path(__file__).resolve().parent
_APP_DIR = _CORE_DIR.parent
_ROOT_DIR = _APP_DIR.parent


class Settings(BaseSettings):

    # Pydantic liest die .env Datei automatisch aus dem Root-Verzeichnis
    model_config = SettingsConfigDict(
        env_file=os.path.join(_ROOT_DIR, ".env"),
        env_file_encoding="utf-8",
        extra="ignore"
    )

    # -----------------------------------------
    # Application & Paths
    # -----------------------------------------
    APPS_VERSION: str = ""
    PROJECT_NAME: str = "Bosch Dishwasher Dashboard"
    API_V1_STR: str = "/api/v1"
    DATA_HOSTNAME: str = Field(default="Docker App", env="DATA_HOSTNAME")
    ATTRIBUTION: str = Field(default="Data provided by home-connect-mqtt", env="ATTRIBUTION")
    LOG_LEVEL: str = Field(default="INFO", env="LOG_LEVEL")
    DEVICES_FILENAME: str = "devices.json"

    ROOT_DIR: str = str(_ROOT_DIR)
    DATA_DIR: str = os.path.join(str(_ROOT_DIR), "data")
    CONFIG_DIR: str = os.path.join(str(_APP_DIR), "config")
    DB_PATH: str = os.path.join(DATA_DIR, "dishwasher.db")

    FRONTEND_DIR: str = os.path.join(str(_ROOT_DIR), "frontend")

    COSTS_YAML: str = ""
    COSTS_URL: str = "http://localhost/config/energiepreise.yaml"
    FALLBACK_STROM: float = 0.23
    FALLBACK_WASSER: float = 6.07

    @property
    def getDate(self) -> Any:
        """Gibt die originale getDate-Funktion aus den utils zurück."""
        from app.core.utils import getDate
        return getDate

    @property
    def getTimestamp(self) -> Any:
        """Gibt die originale getTimestamp-Funktion aus den utils zurück."""
        from app.core.utils import getTimestamp
        return getTimestamp

    @property
    def DEBUG(self) -> bool:
        return self.LOG_LEVEL.upper() == "DEBUG"

    # KORREKTUR: Eigenschaft hinzugefügt, um den Fehler 'has no attribute DEVICES' zu beheben
    @property
    def DEVICES(self) -> dict:
        """Abwärtskompatibilität für alte Skripte, die app_config.DEVICES erwarten."""
        return self.load_devices()

    # -----------------------------------------
    # MQTT
    # -----------------------------------------
    MQTT_HOST: str = Field(default="localhost", env="MQTT_HOST")
    MQTT_PORT: int = Field(default=1883, env="MQTT_PORT")
    MQTT_TOPIC_BASE: str = Field(default="bosch-dishwasher", env="MQTT_TOPIC_BASE")
    MQTT_KEEPALIVE: int = Field(default=60, env="MQTT_KEEPALIVE")
    HEARTBEAT_TIME: int = Field(default=60, env="HEARTBEAT_TIME")

    MQTT_USER: str = Field(default="", env="MQTT_USER")
    MQTT_PASS: str = Field(default="", env="MQTT_PASS")

    @property
    def MQTT_AUTH(self) -> Any:
        if self.MQTT_USER and self.MQTT_USER.strip() != "":
            return {"username": self.MQTT_USER.strip(), "password": self.MQTT_PASS.strip()}
        return None

    # -----------------------------------------
    # Home Assistant Discovery
    # -----------------------------------------
    HA_DISCOVERY: bool = Field(default=True, env="HA_DISCOVERY")
    HA_DISCOVERY_PREFIX: str = Field(default="homeassistant", env="HA_DISCOVERY_PREFIX")
    HA_SCHEMA_FILE: str = "schemalist.yaml"
    HA_DISCOVERY_FILE: str = "discovery.yaml"

    # -----------------------------------------
    # Dashboard & Forecasts
    # -----------------------------------------
    DASHBOARD_PORT: int = Field(default=5021, env="DASHBOARD_PORT")
    DASHBOARD_LIVE_DAYS: int = Field(default=14, env="DASHBOARD_LIVE_DAYS")
    FORECAST_ENERGY_MAX_KWH: float = Field(default=1.05, env="FORECAST_ENERGY_MAX_KWH")
    FORECAST_WATER_MAX_L: float = Field(default=13.0, env="FORECAST_WATER_MAX_L")

    # -----------------------------------------
    # Sessions & Sensors
    # -----------------------------------------
    SAVE_SESSIONS: bool = Field(default=True, env="SAVE_SESSIONS")
    SESSIONS_DIR: str = Field(default="./data/sessions", env="SESSIONS_DIR")
    SESSIONS_KEEP: int = Field(default=10, env="SESSIONS_KEEP")

    SENSOR_WATER_URL: str = Field(default="", env="SENSOR_WATER_URL")
    SENSOR_ENERGY_URL: str = Field(default="", env="SENSOR_ENERGY_URL")
    SENSOR_POWER_URL: str = Field(default="", env="SENSOR_POWER_URL")

    # -----------------------------------------
    # Webhooks
    # -----------------------------------------
    HA_WEBHOOK_URL: str = Field(default="", env="HA_WEBHOOK_URL")
    HA_WEBHOOK_ID: str = Field(default="", env="HA_WEBHOOK_ID")

    # -----------------------------------------
    # Hilfsfunktionen für externe Dateien
    # -----------------------------------------
    def load_devices(self) -> dict:
        """Lädt die Gerätekonfiguration (devices.yaml) und injiziert ENV-Credentials."""
        yaml_path = os.path.join(self.CONFIG_DIR, "devices.yaml")
        if not os.path.isfile(yaml_path):
            return {}

        with open(yaml_path, "r", encoding="utf8") as f:
            devices = yaml.safe_load(f) or {}

        for brand_name, brand_data in devices.items():
            if isinstance(brand_data, dict):
                brand_data["email"] = os.getenv(f"{brand_name.upper()}_EMAIL", "")
                brand_data["password"] = os.getenv(f"{brand_name.upper()}_PASSWORD", "")
                # Injektion der abgeleiteten Werte für HA Discovery
                brand_lower = brand_name.lower()
                brand_data["brandname"] = brand_lower
                brand_data["deviceid"] = f"{brand_lower}-{brand_data.get('name', 'unknown')}"
                brand_data["discovery_prefix"] = self.HA_DISCOVERY_PREFIX
                brand_data["ha_schema"] = os.path.join(self.CONFIG_DIR, self.HA_SCHEMA_FILE)
                brand_data["ha_items"] = os.path.join(self.CONFIG_DIR, self.HA_DISCOVERY_FILE)

        return devices

    def load_costs(self) -> dict:
        """Lädt Tarife primär lokal (COSTS_YAML), Fallback per HTTP (COSTS_URL) und mappt auf App-Format."""
        fallback = {
            "strom": self.FALLBACK_STROM,
            "wasser": self.FALLBACK_WASSER,
        }
        all_costs = None

        # 1. Versuch: Lokale Datei über COSTS_YAML
        yaml_path_str = (self.COSTS_YAML or "").strip().strip('"').strip("'")
        if yaml_path_str:
            yaml_path = Path(yaml_path_str)
            if not yaml_path.is_absolute():
                yaml_path = _ROOT_DIR / yaml_path

            if yaml_path.is_file():
                try:
                    all_costs = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
                except Exception as e:
                    print(f"Warnung: Konnte lokale Tarifdatei '{yaml_path}' nicht lesen ({e}). Versuche HTTP-Fallback.")

        # 2. Versuch (Fallback): HTTP-Request über COSTS_URL
        if all_costs is None:
            url = (self.COSTS_URL or "").strip().strip('"').strip("'")
            if not url:
                return fallback
            try:
                response = requests.get(url, timeout=3)
                response.raise_for_status()
                all_costs = yaml.safe_load(response.text) or {}
            except Exception as e:
                print(f"Warnung: Konnte Tarife nicht per HTTP laden ({e}). Nutze Fallback.")
                return fallback

        # Nur numerische Jahres-Schlüssel berücksichtigen (ignoriert z.B. 'perioden')
        jahre = [k for k in all_costs.keys() if isinstance(k, int)]
        if not jahre:
            return fallback

        year = datetime.now().year
        raw_data = all_costs[year] if year in jahre else all_costs[max(jahre)]

        # Mapping von 'se' (aus energiepreise.yaml) auf 'strom' (für die App)
        return {
            "strom": float(raw_data.get("se", raw_data.get("strom", self.FALLBACK_STROM))),
            "wasser": float(raw_data.get("wasser", self.FALLBACK_WASSER)),
        }

    def load_lang(self) -> dict:
        """Liest die UI-Texte aus app/config/lang/de.yaml."""
        path = os.path.join(self.CONFIG_DIR, "lang", "de.yaml")
        if not os.path.exists(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)


# Instanziierung des singletons für die gesamte App
settings = Settings()

# --- MODUL-EXPORT-PROXIES FÜR COMPATIBILITY ---
DEVICES = settings.DEVICES
MQTT_TOPIC_BASE = settings.MQTT_TOPIC_BASE
MQTT_HOST = settings.MQTT_HOST
MQTT_PORT = settings.MQTT_PORT
MQTT_KEEPALIVE = settings.MQTT_KEEPALIVE
MQTT_AUTH = settings.MQTT_AUTH
DATADIR = settings.DATA_DIR
CONFIG_DIR = settings.CONFIG_DIR
DB_PATH = settings.DB_PATH
SESSIONS_DIR = settings.SESSIONS_DIR
SAVE_SESSIONS = settings.SAVE_SESSIONS
SESSIONS_KEEP = settings.SESSIONS_KEEP
APPS_VERSION = settings.APPS_VERSION
HA_DISCOVERY_PREFIX = settings.HA_DISCOVERY_PREFIX
DEBUG = settings.DEBUG
