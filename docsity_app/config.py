"""Configuration handling.

Settings are stored in config.json next to the .exe (or next to run.py when
running from source), so they survive updates and are easy to back up.
"""
import json
import sys
from pathlib import Path


def base_dir() -> Path:
    """Folder where the app lives (exe folder when frozen, project root otherwise)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = base_dir()
CONFIG_PATH = BASE_DIR / "config.json"

DEFAULTS = {
    "input_folder": "",
    "finished_folder": "",
    "ai_provider": "openai",          # openai | anthropic | gemini
    "ai_api_key": "",
    "ai_model": "gpt-4o-mini",        # cheap/fast model recommended for 9000 docs
    "default_price_points": 100,      # Docsity premium points (20-500)
    "price_rules": [],                # optional ordered rules; later matches win
    "academic_year": "2026/2027",
    "document_about": "University",   # University | High School | Licensing & Certifications
    "delay_min_seconds": 15,          # random delay between uploads (anti-bot)
    "delay_max_seconds": 40,
    "compress_enabled": True,
    "compress_target_mb": 25,         # Docsity limit is 30 MB; stay safely below
    "test_mode": False,               # fill the form but never click Upload
    "headless": False,                # keep the browser visible so you can watch
    "max_pages_to_read": 2,           # pages the AI reads for the description
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
