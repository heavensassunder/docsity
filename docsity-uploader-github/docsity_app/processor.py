"""Pipeline: scan folder -> read PDF -> web search -> AI metadata ->
compress -> upload to Docsity -> move to finished folder.

Progress is saved to progress.json after every file, so a run can be
stopped/closed at any point and resumed later without re-uploading.
"""
import random
import re
import shutil
import threading
import time
from pathlib import Path

from .ai_analyzer import analyze_document
from .compressor import compress_pdf
from .config import BASE_DIR
from .pdf_reader import extract_text, file_size_mb
from .state import ProgressState
from .uploader import (BillingModalDetected, DocsityUploader, NotLoggedIn,
                       UploadFailed)
from .web_search import search_unit_code

UNIT_CODE_RE = re.compile(r"\b([A-Z]{2,5}\s?\d{3,4}[A-Z]?)\b")
DOCSITY_MAX_MB = 30.0


class Processor:
    def __init__(self, cfg: dict, log_fn, progress_fn):
        self.cfg = cfg
        self.log = log_fn
        self.progress = progress_fn
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()  # set == paused
        # Keep the browser open when the user must log in or fill the one-time
        # billing modal manually; the GUI closes it before starting again.
        self.keep_browser_open = False
        self.state = ProgressState(BASE_DIR)
        self.uploader = DocsityUploader(BASE_DIR, log_fn,
                                        headless=cfg.get("headless", False))

    # ---------------- controls (called from the GUI) ----------------
    def request_stop(self):
        self.stop_event.set()
        self.pause_event.clear()

    def set_paused(self, paused: bool):
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()

    # ---------------- main loop ----------------
    def run(self):
        cfg = self.cfg
        in_dir = Path(cfg["input_folder"])
        fin_dir = Path(cfg["finished_folder"])
        in_dir.mkdir(parents=True, exist_ok=True)
        fin_dir.mkdir(parents=True, exist_ok=True)

        files = sorted(p for p in in_dir.iterdir()
                       if p.is_file() and p.suffix.lower() == ".pdf")
        if not files:
            self.log("No PDF files found in the input folder.")
            return

        total = len(files)
        self.log(f"Found {total} PDF file(s). Starting...")
        done = failed = 0

        for i, f in enumerate(files, 1):
            if self.stop_event.is_set():
                self.log("Stopped by user.")
                break
            while self.pause_event.is_set() and not self.stop_event.is_set():
                time.sleep(0.5)
            if self.stop_event.is_set():
                self.log("Stopped by user.")
                break

            if self.state.is_uploaded(f.name):
                self.log(f"[{i}/{total}] Skipping (already uploaded): {f.name}")
                done += 1
                self.progress(done, failed, total, f.name)
                continue

            self.progress(done, failed, total, f.name)
            try:
                self._process_one(f, fin_dir)
                done += 1
            except (BillingModalDetected, NotLoggedIn) as e:
                self.log(str(e))
                self.keep_browser_open = True
                break
            except Exception as e:
                failed += 1
                self.log(f"ERROR on {f.name}: {e}")
                self.state.mark_failed(f.name, str(e))
            self.progress(done, failed, total, f.name)

            if i < total and not self.stop_event.is_set():
                delay = random.uniform(cfg["delay_min_seconds"],
                                       cfg["delay_max_seconds"])
                self.log(f"Waiting {delay:.0f}s before the next file...")
                self._interruptible_sleep(delay)

        if not self.keep_browser_open:
            self.uploader.close()
        self.log(f"Run finished. Uploaded: {done}, Failed: {failed}.")

    def _interruptible_sleep(self, seconds: float):
        end = time.time() + seconds
        while time.time() < end:
            if self.stop_event.is_set():
                return
            time.sleep(0.5)

    # ---------------- one file ----------------
    def _process_one(self, f: Path, fin_dir: Path):
        cfg = self.cfg
        self.log(f"Processing: {f.name}")

        # 1. read the first pages (unit code lives there)
        text = extract_text(f, max_pages=cfg["max_pages_to_read"])
        if len(text.strip()) < 50:
            raise UploadFailed(
                "Could not extract readable text (scanned/image PDF?). "
                "Needs OCR or manual handling.")

        # 2. unit code -> web search -> university
        m = UNIT_CODE_RE.search(text[:2000])
        unit_code = m.group(1) if m else ""
        snippets = ""
        if unit_code:
            self.log(f"Unit code found: {unit_code} - searching the web...")
            snippets = search_unit_code(unit_code)

        # 3. AI metadata (title, description, subject, type, ...)
        meta = analyze_document(
            text=text, filename=f.name, provider=cfg["ai_provider"],
            api_key=cfg["ai_api_key"], model=cfg["ai_model"],
            search_results=snippets)
        self.log(f"AI -> {meta['university']} | {meta['subject']} | "
                 f"{meta['title']}")
        meta["academic_year"] = meta.get("academic_year") or cfg["academic_year"]
        meta["price_points"] = cfg["default_price_points"]
        meta["document_about"] = cfg["document_about"]

        # 4. compress (keep whichever version is smaller)
        upload_path = f
        tmp_path = None
        if cfg["compress_enabled"]:
            comp_dir = BASE_DIR / "compressed"
            comp_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = comp_dir / f.name
            new_size = compress_pdf(f, tmp_path, cfg["compress_target_mb"])
            if new_size < file_size_mb(f):
                upload_path = tmp_path
                self.log(f"Compressed {file_size_mb(f):.1f} MB -> "
                         f"{new_size:.1f} MB")
            else:
                tmp_path.unlink(missing_ok=True)
                tmp_path = None

        if file_size_mb(upload_path) > DOCSITY_MAX_MB:
            raise UploadFailed(
                f"File is {file_size_mb(upload_path):.1f} MB - over Docsity's "
                f"30 MB limit even after compression.")

        # 5. upload
        try:
            self.uploader.upload_document(upload_path, meta,
                                          test_mode=cfg["test_mode"])
        finally:
            if tmp_path is not None and tmp_path.exists() and not cfg["test_mode"]:
                tmp_path.unlink(missing_ok=True)

        if cfg["test_mode"]:
            self.log("TEST MODE: nothing uploaded, file not moved.")
            return

        # 6. move original to finished + record progress
        dest = fin_dir / f.name
        n = 1
        while dest.exists():
            dest = fin_dir / f"{f.stem} ({n}){f.suffix}"
            n += 1
        shutil.move(str(f), str(dest))
        self.state.mark_uploaded(f.name, meta)
        self.log(f"Uploaded OK and moved to finished: {f.name}")
