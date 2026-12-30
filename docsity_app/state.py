"""Progress tracking (progress.json) so runs can resume after a crash/close."""
import json
import threading
from pathlib import Path


class ProgressState:
    def __init__(self, base_dir):
        self.path = Path(base_dir) / "progress.json"
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return {}

    def _save(self) -> None:
        self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    def is_uploaded(self, name: str) -> bool:
        return self._data.get(name, {}).get("status") == "uploaded"

    def mark_uploaded(self, name: str, meta: dict) -> None:
        with self._lock:
            self._data[name] = {"status": "uploaded", "meta": meta}
            self._save()

    def mark_failed(self, name: str, error: str) -> None:
        with self._lock:
            self._data[name] = {"status": "failed", "error": str(error)[:500]}
            self._save()
