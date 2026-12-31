import json
import os
import sys
from pathlib import Path

from bgsa import __version__
from bgsa.api_contract import API_CONTRACT_VERSION

CLIENT_API_VERSION = API_CONTRACT_VERSION
TEST_BUILD_LABEL = "测试版"


def _packaged_config() -> dict[str, str]:
    if getattr(sys, "frozen", False):
        config_path = Path(sys._MEIPASS) / "bgsa-service-config.json"
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
            service_url = config["service_url"]
            version = config["version"]
        except (OSError, KeyError, TypeError, ValueError) as error:
            raise RuntimeError("The packaged service URL configuration is missing or invalid") from error
        if not isinstance(service_url, str) or not service_url.startswith("https://"):
            raise RuntimeError("Packaged clients require an HTTPS service URL")
        if not isinstance(version, str):
            raise RuntimeError("The packaged client version is invalid")
        return {"service_url": service_url.rstrip("/"), "version": version}

    return {
        "service_url": os.environ.get("BGSA_SERVICE_URL", "http://127.0.0.1:8000").rstrip("/"),
        "version": __version__,
    }


_CONFIG = _packaged_config()
SERVICE_URL = _CONFIG["service_url"]
CLIENT_VERSION = _CONFIG["version"]
