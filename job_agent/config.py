import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
BASE_RESUME = DATA_DIR / "base_resume.json"
DB_PATH = DATA_DIR / "jobs.sqlite3"


@dataclass
class Config:
    raw: dict

    def get(self, dotted: str, default=None):
        node = self.raw
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def gmail_address(self) -> str:
        return os.environ.get("GMAIL_ADDRESS", "").strip()

    @property
    def gmail_app_password(self) -> str:
        return os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "").strip()


def load_config(path: Path | None = None) -> Config:
    load_dotenv(ROOT / ".env")
    path = path or ROOT / "config.yaml"
    if not path.exists():
        raise SystemExit(f"Missing {path}. Copy config.example.yaml to config.yaml and edit it.")
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    DATA_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)
    return Config(raw)
