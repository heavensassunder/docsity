"""PDF -> AI metadata/filename -> compress -> Docsity -> Finished pipeline."""
import json
import random
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .ai_analyzer import analyze_document
from .compressor import compress_pdf
from .config import BASE_DIR
from .filenames import metadata_filename, rename_pdf, unique_path
from .pdf_reader import extract_text, file_size_mb
from .pricing import select_price
from .state import ProgressState, file_fingerprint
from .uploader import (BillingModalDetected, DocsityUploader, NotLoggedIn,
                       SecurityCheckDetected, UploadFailed)
from .web_search import search_unit_code

DOCSITY_MAX_BYTES = 30_000_000


class Processor:
    def __init__(self, cfg: dict, log_fn, progress_fn, base_dir=None, pause_fn=None):
        self.cfg = cfg
        self.log = log_fn
        self.progress = progress_fn
        self.pause_fn = pause_fn
        self.base_dir = Path(base_dir or BASE_DIR)
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()
        self.keep_browser_open = False
        self.state = ProgressState(self.base_dir)
        self.uploader = DocsityUploader(self.base_dir, log_fn,
                                        headless=cfg.get("headless", False))
        self.test_previews = []

    def request_stop(self):
        self.stop_event.set()
        self.pause_event.clear()

    def set_paused(self, paused: bool):
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()

    def run(self):
        cfg = self.cfg
        in_dir = Path(cfg["input_folder"])
        fin_dir = Path(cfg["finished_folder"])
        in_dir.mkdir(parents=True, exist_ok=True)
        fin_dir.mkdir(parents=True, exist_ok=True)
        if in_dir.resolve() == fin_dir.resolve():
            raise UploadFailed("Input and Finished folders must be different")

        files = sorted(p for p in in_dir.iterdir()
                       if p.is_file() and p.suffix.lower() == ".pdf")
        if not files:
            self.log("No PDF files found in the input folder.")
            return

        total = len(files)
        self.log(f"Found {total} PDF file(s). Starting...")
        done = failed = 0
        for i, path in enumerate(files, 1):
            if self.stop_event.is_set():
                self.log("Stopped by user.")
                break
            while self.pause_event.is_set() and not self.stop_event.is_set():
                time.sleep(0.5)
            if self.stop_event.is_set():
                self.log("Stopped by user.")
                break

            fingerprint = file_fingerprint(path)
            record = self.state.get(path.name, fingerprint)
            if record and record.get("status") == "uploaded":
                self.log(f"[{i}/{total}] Skipping (already uploaded): {path.name}")
                if not cfg["test_mode"] and not record.get("finished"):
                    # The upload was recorded, but the process stopped before
                    # the Finished move. Complete only the local move.
                    try:
                        self._move_to_finished(path, fin_dir, record)
                        self.log(f"Completed interrupted Finished move: {path.name}")
                    except Exception as error:
                        failed += 1
                        self.log(f"ERROR finishing {path.name}: {error}")
                        self.state.mark_failed(path.name, str(error), fingerprint,
                                               current_name=path.name)
                done += 1
                self.progress(done, failed, total, path.name)
                continue

            self.progress(done, failed, total, path.name)
            try:
                self._process_one(path, fin_dir, fingerprint)
                done += 1
            except (BillingModalDetected, NotLoggedIn, SecurityCheckDetected) as error:
                self.log(str(error))
                self.keep_browser_open = True
                if self.pause_fn:
                    self.pause_fn(str(error))
                break
            except Exception as error:
                failed += 1
                self.log(f"ERROR on {path.name}: {error}")
                if not cfg["test_mode"]:
                    self.state.mark_failed(path.name, str(error), fingerprint,
                                           current_name=path.name)
            self.progress(done, failed, total, path.name)

            if i < total and not self.stop_event.is_set():
                delay = random.uniform(cfg["delay_min_seconds"],
                                       cfg["delay_max_seconds"])
                self.log(f"Waiting {delay:.0f}s before the next file...")
                self._interruptible_sleep(delay)

        if self.keep_browser_open:
            self.log("Run paused. Complete the manual action and press Start again.")
        else:
            self.uploader.close()
            label = "Checked" if cfg["test_mode"] else "Uploaded"
            self.log(f"Run finished. {label}: {done}, Failed: {failed}.")

    def _interruptible_sleep(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end:
            if self.stop_event.is_set():
                return
            time.sleep(0.5)

    def _process_one(self, path: Path, fin_dir: Path, fingerprint: str):
        cfg = self.cfg
        original_name = path.name
        self.log(f"Processing: {original_name}")
        text = extract_text(path, max_pages=cfg.get("max_pages_to_read", 2))
        if len(text.strip()) < 50:
            raise UploadFailed("Could not extract readable text (scanned/image PDF?). "
                               "Needs OCR or manual handling.")

        # The unit code comes from page one. Search evidence is kept separate
        # from the document text so the AI can assess its reliability.
        unit_code = _unit_code_from_text(text.split("\f", 1)[0])
        snippets = ""
        if unit_code:
            self.log(f"Unit code found: {unit_code} - searching the web...")
            snippets = search_unit_code(unit_code)

        meta = analyze_document(
            text=text, filename=original_name, provider=cfg["ai_provider"],
            api_key=cfg["ai_api_key"], model=cfg["ai_model"],
            search_results=snippets)
        meta["academic_year"] = meta.get("academic_year") or cfg["academic_year"]
        meta["price_points"] = select_price(meta, cfg["default_price_points"],
                                            cfg.get("price_rules") or [])
        meta["document_about"] = cfg.get("document_about", "University")
        proposed_name = metadata_filename(meta, original_name)
        meta["proposed_filename"] = proposed_name
        self.log(f"AI title ({len(meta['title'])} chars): {meta['title']}")
        self.log(f"AI description ({len(meta['description'])} chars): "
                 f"{meta['description']}")
        self.log(f"AI filename: {proposed_name}")

        test_dir = self.base_dir / "test_uploads"
        upload_path = path
        if cfg["test_mode"]:
            # Exercise file selection with the proposed name without renaming
            # or moving the user's source document.
            test_dir.mkdir(parents=True, exist_ok=True)
            upload_path = unique_path(test_dir, proposed_name)
            staged_path = upload_path
            shutil.copy2(path, upload_path)
            meta["filename"] = upload_path.name
            self._save_preview(original_name, fingerprint, meta, snippets)
        else:
            self.state.mark_pending(original_name, fingerprint,
                                    current_name=path.name, meta=meta)
            reserved = list(fin_dir.iterdir())
            destination = unique_path(path.parent, proposed_name, reserved, keep=path)
            path = rename_pdf(path, destination)
            meta["filename"] = path.name
            self.state.mark_pending(original_name, fingerprint,
                                    current_name=path.name, meta=meta)
            self.log(f"Renamed before upload: {original_name} -> {path.name}")
            upload_path = path

        temporary = None
        try:
            if cfg["compress_enabled"]:
                compressed_dir = self.base_dir / "compressed"
                compressed_dir.mkdir(parents=True, exist_ok=True)
                temporary = unique_path(compressed_dir, upload_path.name)
                new_size = compress_pdf(upload_path, temporary,
                                        cfg["compress_target_mb"])
                if temporary.stat().st_size < upload_path.stat().st_size:
                    self.log(f"Compressed {file_size_mb(upload_path):.2f} MB -> "
                             f"{new_size:.2f} MB")
                    upload_path = temporary
                else:
                    temporary.unlink(missing_ok=True)
                    temporary = None

            if upload_path.stat().st_size > DOCSITY_MAX_BYTES:
                raise UploadFailed(
                    f"File is {file_size_mb(upload_path):.2f} MiB - over Docsity's "
                    "30,000,000-byte limit even after compression.")

            self.uploader.upload_document(upload_path, meta,
                                          test_mode=cfg["test_mode"])
            if cfg["test_mode"]:
                self.log("TEST MODE: nothing uploaded, source PDF unchanged and "
                         "nothing moved to Finished.")
                return

            # Persist success before touching the source file. If the process
            # stops here, the next run completes the move without re-uploading.
            self.state.mark_uploaded(original_name, meta, fingerprint,
                                     current_name=path.name)
            self._move_to_finished(path, fin_dir, self.state.get(
                path.name, fingerprint))
            self.log(f"Uploaded OK and moved to Finished: {path.name}")
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            if cfg["test_mode"]:
                staged_path.unlink(missing_ok=True)

    def _move_to_finished(self, path: Path, fin_dir: Path, record: dict):
        if record and record.get("finished"):
            return
        destination = unique_path(fin_dir, path.name)
        shutil.move(str(path), str(destination))
        self.state.mark_completed(record.get("source_name") or path.name,
                                  record.get("fingerprint"),
                                  current_name=path.name,
                                  finished_name=destination.name)

    def _save_preview(self, source_name, fingerprint, meta, snippets):
        log_dir = self.base_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "source_name": source_name,
            "fingerprint_sha256": fingerprint,
            **meta,
            "title_length": len(meta.get("title") or ""),
            "description_length": len(meta.get("description") or ""),
            "web_search_results": snippets,
        }
        self.test_previews.append(record)
        path = log_dir / "test_mode_previews.jsonl"
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
            stream.flush()


def _unit_code_from_text(text: str):
    """A narrow page-one fallback; AI analysis remains the primary extractor."""
    import re
    match = re.search(r"\b[A-Z]{2,5}\s?\d{3,4}[A-Z]?\b", text[:2000], re.I)
    return re.sub(r"\s+", " ", match.group(0)).upper() if match else ""
