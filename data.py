# data.py ── 数据层 v5.0
import json
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

BASE_DIR = Path(__file__).parent
DATA_FILE = BASE_DIR / "cards_data.json"
CONFIG_FILE = BASE_DIR / "config.json"

DEFAULT_CONFIG = {
    "bit_api_url": "http://127.0.0.1:54345",
    "bit_api_token": "",
    "first_run": True,
}

DEFAULT_DATA = {"cards": []}


def load_data() -> dict:
    if not DATA_FILE.exists():
        return dict(DEFAULT_DATA)
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        if "cards" not in d:
            d["cards"] = []
        return d
    except Exception:
        return dict(DEFAULT_DATA)


def save_data(data: dict, lock=None) -> bool:
    def _write():
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    try:
        if lock:
            with lock:
                return _write()
        return _write()
    except Exception:
        return False


def load_cfg() -> dict:
    if not CONFIG_FILE.exists():
        return dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for k, v in DEFAULT_CONFIG.items():
            if k not in cfg:
                cfg[k] = v
        return cfg
    except Exception:
        return dict(DEFAULT_CONFIG)


def save_cfg(cfg: dict) -> bool:
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def extract_domain(url: str) -> str:
    try:
        parsed = urlparse(url)
        host = parsed.netloc.split(":")[0]
        parts = host.split(".")
        if len(parts) >= 2:
            return "." + ".".join(parts[-2:])
        return "." + host
    except Exception:
        return ""


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def make_card_id() -> str:
    return str(uuid.uuid4())[:8]
