"""Atomic progress tracking keyed by content, with filename aliases.

Old progress.json files (a filename-to-record mapping) are migrated in memory.
A renamed document keeps the same SHA-256 key, while its old and new names both
resolve to that record. Uploaded is persisted before the Finished move so a
crash cannot make the next run upload the same document again.
"""
import hashlib
import json
import os
import threading
from pathlib import Path


def file_fingerprint(path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class ProgressState:
    def __init__(self, base_dir):
        self.path = Path(base_dir) / "progress.json"
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> dict:
        if not self.path.exists():
            return {"version": 2, "documents": {}, "aliases": {}}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Never replace an unreadable progress file automatically: doing so
            # could destroy the only record of completed uploads.
            raise ValueError(f"Cannot read progress file: {self.path}")
        if isinstance(raw, dict) and isinstance(raw.get("documents"), dict):
            raw.setdefault("aliases", {})
            raw.setdefault("version", 2)
            return raw
        if not isinstance(raw, dict):
            raise ValueError("Progress file must contain a JSON object")

        migrated = {"version": 2, "documents": {}, "aliases": {}}
        for name, old in raw.items():
            if not isinstance(old, dict):
                continue
            key = "legacy:" + hashlib.sha256(str(name).encode("utf-8")).hexdigest()
            record = dict(old)
            record.update(source_name=name, current_name=name,
                          aliases=[name], fingerprint=None)
            migrated["documents"][key] = record
            migrated["aliases"][name] = key
        return migrated

    def _save(self) -> None:
        temporary = self.path.with_suffix(".json.tmp")
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump(self._data, stream, indent=2, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, self.path)

    @staticmethod
    def _key(fingerprint=None, name=None):
        if fingerprint:
            return f"sha256:{fingerprint}"
        return "legacy:" + hashlib.sha256(str(name or "unknown").encode("utf-8")).hexdigest()

    def _get_unlocked(self, name=None, fingerprint=None):
        if fingerprint and f"sha256:{fingerprint}" in self._data["documents"]:
            key = f"sha256:{fingerprint}"
        elif name in self._data["aliases"]:
            key = self._data["aliases"][name]
            record = self._data["documents"].get(key)
            # An old name may now belong to different content. Do not let its
            # uploaded status suppress the new document.
            if fingerprint and record and record.get("fingerprint") not in (None, fingerprint):
                return None
        else:
            return None
        return self._data["documents"][key]

    def get(self, name: str, fingerprint: str = None) -> dict:
        """Return a copy so callers cannot bypass atomic saves."""
        with self._lock:
            record = self._get_unlocked(name, fingerprint)
            return dict(record) if record else None

    def is_uploaded(self, name: str, fingerprint: str = None) -> bool:
        record = self.get(name, fingerprint)
        return bool(record and record.get("status") == "uploaded")

    def _record(self, name, fingerprint=None):
        record = self._get_unlocked(name, fingerprint)
        if record is not None:
            key = (f"sha256:{fingerprint}" if fingerprint and
                   f"sha256:{fingerprint}" in self._data["documents"]
                   else self._data["aliases"][name])
            return key, record
        key = self._key(fingerprint, name)
        record = {
            "status": "pending",
            "source_name": name,
            "current_name": name,
            "aliases": [],
            "fingerprint": fingerprint,
            "finished": False,
        }
        self._data["documents"][key] = record
        return key, record

    def _index(self, key, record):
        aliases = set(record.get("aliases") or [])
        aliases.update(filter(None, (record.get("source_name"), record.get("current_name"))))
        record["aliases"] = sorted(aliases)
        for alias in aliases:
            self._data["aliases"][alias] = key

    def mark_pending(self, name: str, fingerprint: str = None,
                     current_name: str = None, meta: dict = None) -> None:
        with self._lock:
            key, record = self._record(name, fingerprint)
            if record.get("status") != "uploaded":
                record["status"] = "pending"
            record["fingerprint"] = fingerprint or record.get("fingerprint")
            record["current_name"] = current_name or name
            record.setdefault("source_name", name)
            if meta is not None:
                record["meta"] = dict(meta)
            self._index(key, record)
            self._save()

    def mark_uploaded(self, name: str, meta: dict, fingerprint: str = None,
                      current_name: str = None, finished_name: str = None) -> None:
        with self._lock:
            key, record = self._record(name, fingerprint)
            record.update(status="uploaded", fingerprint=fingerprint or record.get("fingerprint"),
                          current_name=current_name or name, meta=dict(meta),
                          finished=bool(record.get("finished")))
            record.setdefault("source_name", name)
            if finished_name:
                record["finished_name"] = finished_name
            self._index(key, record)
            self._save()

    def mark_completed(self, name: str, fingerprint: str = None,
                       current_name: str = None, finished_name: str = None) -> None:
        with self._lock:
            key, record = self._record(name, fingerprint)
            record.update(status="uploaded", finished=True,
                          current_name=current_name or name,
                          finished_name=finished_name)
            self._index(key, record)
            self._save()

    def mark_failed(self, name: str, error: str, fingerprint: str = None,
                    current_name: str = None) -> None:
        with self._lock:
            key, record = self._record(name, fingerprint)
            # A Finished-folder move can fail after the upload succeeded. Never
            # downgrade that document to a status which would trigger re-upload.
            if record.get("status") != "uploaded":
                record["status"] = "failed"
            record.update(error=str(error)[:500],
                          current_name=current_name or name,
                          fingerprint=fingerprint or record.get("fingerprint"))
            self._index(key, record)
            self._save()
