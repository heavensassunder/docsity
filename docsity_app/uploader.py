"""Playwright automation of the Docsity seller upload flow.

Flow (as seen in the Docsity UI):
  1. Upload page  -> attach file, tick the copyright declaration, Next
  2. Step 1       -> University / High School / Licensing radio, university
                     search, academic year dropdown, professor (optional), Next
  3. Step 2       -> subject search, document type dropdown, typology radio, Next
  4. Step 3       -> price dropdown (premium points), title (max 90 chars),
                     description (max 1000 chars), Upload
  5. Billing modal (first sale only) -> detected and reported to the user.

The browser profile is stored in ./docsity_profile, so you log in ONCE and
every later run reuses that session. Uses your installed Google Chrome when
available (no extra download needed), otherwise the bundled Chromium.

If Docsity changes its page layout, failures save a screenshot into ./logs
so the exact step that broke is easy to see.
"""
import re
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

UPLOAD_URL = "https://www.docsity.com/en/documents/upload/?flowType=seller"
LOGIN_URL = "https://www.docsity.com/en/users/login/"
SECURITY_CHECK_MESSAGE = (
    "Docsity security verification is blocking the browser. Complete any "
    "verification manually in the open browser; disable browser extensions, "
    "VPN or proxy if Docsity recommends it, then press Start again. The app "
    "cannot bypass this security check. No further files will be processed "
    "until then. If you already clicked Upload, check Docsity before retrying "
    "the current file."
)
SECURITY_TEXT_MARKERS = (
    "Performing security verification",
    "verify you are human",
    "security service to protect against malicious bots",
    "Incompatible browser extension or network configuration",
    "blocked the security verification process",
)


class SecurityCheckDetected(Exception):
    """Docsity's security service is preventing browser automation."""


class NotLoggedIn(Exception):
    """Docsity session is not logged in."""


class BillingModalDetected(Exception):
    """The one-time billing modal appeared (first sale only)."""


class UploadFailed(Exception):
    """A step of the upload flow failed."""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _best_match(options, wanted):
    """Index of the option that best matches `wanted`, or None."""
    w = _norm(wanted)
    if not w or not options:
        return None
    normed = [_norm(o) for o in options]
    for i, n in enumerate(normed):
        if n == w:
            return i
    for i, n in enumerate(normed):
        if w in n or n in w:
            return i
    wt = set(w.split())
    best, best_score = None, 0
    for i, n in enumerate(normed):
        score = len(wt & set(n.split()))
        if score > best_score:
            best, best_score = i, score
    return best if best_score else None


def _security_check_reason(page):
    """Return a specific security-page marker, or None for a normal page."""
    try:
        url = (page.url or "").lower()
        title = (page.title() or "").lower()
        if "docsity.com" in url and "just a moment" in title:
            return "Just a moment..."
        for marker in SECURITY_TEXT_MARKERS:
            try:
                if page.get_by_text(marker, exact=False).first.is_visible(timeout=250):
                    return marker
            except Exception:
                # The page may be navigating while we inspect it.
                pass
    except Exception:
        pass
    return None


class DocsityUploader:
    def __init__(self, base_dir, log_fn, headless: bool = False, pause_fn=None):
        self.base_dir = Path(base_dir)
        self.pause_fn = pause_fn
        self.profile_dir = self.base_dir / "docsity_profile"
        self.screenshot_dir = self.base_dir / "logs"
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        self.log = log_fn
        self.headless = headless
        self._pw = None
        self._ctx = None
        self._page = None

    # ---------------- browser lifecycle ----------------
    def _launch(self):
        if self._page is not None and not self._page.is_closed():
            return
        self.close()
        self._pw = sync_playwright().start()
        kwargs = dict(headless=self.headless,
                      args=["--start-maximized"],
                      viewport={"width": 1366, "height": 900})
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.profile_dir), channel="chrome", **kwargs)
            self.log("Using Google Chrome for automation.")
        except Exception:
            self.log("Google Chrome not found - using bundled Chromium. "
                     "(If this fails, run: playwright install chromium)")
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.profile_dir), **kwargs)
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()

    def close(self):
        for obj, meth in ((self._ctx, "close"), (self._pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, meth)()
            except Exception:
                pass
        self._ctx = self._page = self._pw = None

    def open_login_browser(self, stop_event=None):
        """Open the browser for manual login and report a security block once."""
        self._launch()
        try:
            self._page.goto(LOGIN_URL, wait_until="domcontentloaded")
        except Exception:
            if _security_check_reason(self._page):
                self._report_login_security_check()
                return
            raise
        deadline = time.time() + 10
        while time.time() < deadline:
            if stop_event is not None and stop_event.is_set():
                return
            if self._page.is_closed():
                return
            if _security_check_reason(self._page):
                self._report_login_security_check()
                return
            self._page.wait_for_timeout(500)
        self.log("Browser opened. Log in to Docsity, then close the browser "
                 "window and press Start.")

    # ---------------- small helpers ----------------
    def _report_login_security_check(self):
        self._shot(self._page, "security_check_login")
        self.log(SECURITY_CHECK_MESSAGE)
        if self.pause_fn:
            self.pause_fn(SECURITY_CHECK_MESSAGE)

    def _raise_for_security_check(self, page):
        reason = _security_check_reason(page)
        if reason:
            self._shot(page, "security_check")
            raise SecurityCheckDetected(f"{SECURITY_CHECK_MESSAGE} Detected: {reason}.")

    def _shot(self, page, tag):
        path = self.screenshot_dir / f"{time.strftime('%Y%m%d-%H%M%S')}_{tag}.png"
        try:
            page.screenshot(path=str(path))
            self.log(f"Screenshot saved for debugging: {path.name}")
        except Exception:
            pass

    def _dismiss_banners(self, page):
        for pat in (r"accept all", r"accept", r"got it", r"reject all"):
            try:
                btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
                if btn.is_visible(timeout=800):
                    btn.click()
                    page.wait_for_timeout(500)
                    return
            except Exception:
                pass

    def _check_billing(self, page):
        try:
            if page.get_by_text("Fill in billing information").is_visible(timeout=1500):
                raise BillingModalDetected(
                    "Docsity is asking for billing information (first sale only). "
                    "Fill it in the open browser window, then press Start again.")
        except BillingModalDetected:
            raise
        except Exception:
            pass

    def _next_button(self, page):
        return page.get_by_role("button", name=re.compile(r"^\s*next\s*$", re.I)).first

    def _click_next(self, page):
        btn = self._next_button(page)
        expect(btn).to_be_enabled(timeout=20000)
        btn.click()
        page.wait_for_timeout(1800)

    def _options(self, page):
        loc = page.get_by_role("option")
        if loc.count() == 0:
            loc = page.locator('[role="listbox"] li, [role="listbox"] > *')
        return loc

    def _pick_option(self, page, wanted, what, timeout=10000):
        """Wait for autocomplete/dropdown options and click the best match."""
        opts = self._options(page)
        opts.first.wait_for(state="visible", timeout=timeout)
        texts = opts.all_inner_texts()
        idx = _best_match(texts, wanted)
        if idx is None:
            raise UploadFailed(
                f"No matching {what} for '{wanted}'. Options seen: {texts[:8]}")
        opts.nth(idx).click()
        page.wait_for_timeout(700)

    def _search_and_pick(self, page, input_locator, value, what):
        input_locator.click()
        input_locator.fill("")
        input_locator.press_sequentially(value, delay=40)
        page.wait_for_timeout(1300)
        self._pick_option(page, value, what)

    def _input_after_label(self, page, label_text, tag="input"):
        label = page.get_by_text(label_text, exact=False).first
        return label.locator(f"xpath=following::{tag}[1]")

    def _dropdown_after_label(self, page, label_text):
        label = page.get_by_text(label_text, exact=False).first
        return label.locator("xpath=following::button[1]")

    def _check_radio(self, page, label_text):
        try:
            page.get_by_role("radio", name=label_text).check(timeout=4000)
            return
        except Exception:
            pass
        page.get_by_text(label_text, exact=True).first.click()

    # ---------------- main flow ----------------
    def upload_document(self, file_path, meta: dict, test_mode: bool = False) -> bool:
        """Upload one file with the given metadata. Returns True on success."""
        self._launch()
        page = self._page
        try:
            return self._upload(page, file_path, meta, test_mode)
        except (NotLoggedIn, BillingModalDetected, SecurityCheckDetected):
            raise
        except Exception as e:
            if _security_check_reason(page):
                self._shot(page, "security_check")
                raise SecurityCheckDetected(SECURITY_CHECK_MESSAGE) from e
            self._shot(page, "error")
            raise UploadFailed(str(e)) from e

    def _upload(self, page, file_path, meta, test_mode):
        page.goto(UPLOAD_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        self._raise_for_security_check(page)
        if any(x in page.url for x in ("login", "signin", "signup")):
            raise NotLoggedIn("Docsity session expired - log in in the open "
                              "browser window, then press Start again.")
        self._dismiss_banners(page)
        self._check_billing(page)
        self._raise_for_security_check(page)

        # --- attach the file ---
        page.locator('input[type="file"]').first.set_input_files(str(file_path))
        stem = Path(file_path).stem[:20]
        page.get_by_text(stem, exact=False).first.wait_for(
            state="visible", timeout=30000)
        page.wait_for_timeout(1000)

        # --- copyright declaration ---
        try:
            page.get_by_role("checkbox").first.check(timeout=5000)
        except Exception:
            page.get_by_text("I hereby declare", exact=False).first.click()
        self._click_next(page)

        # --- step 1: document about ---
        page.get_by_text("Document about", exact=False).first.wait_for(
            state="visible", timeout=15000)
        self._check_radio(page, meta.get("document_about", "University"))
        uni = meta.get("university") or ""
        if not uni:
            raise UploadFailed("AI could not determine the university - "
                               "file left for manual review.")
        self._search_and_pick(
            page,
            self._input_after_label(page, "Search for the name of the university"),
            uni, "university")
        year = meta.get("academic_year") or ""
        if year:
            dd = self._dropdown_after_label(page, "Academic Year")
            dd.click()
            page.wait_for_timeout(600)
            self._pick_option(page, year, "academic year")
        self._click_next(page)

        # --- step 2: subject + type ---
        page.get_by_text("Subject", exact=False).first.wait_for(
            state="visible", timeout=15000)
        subject = meta.get("subject") or ""
        if not subject:
            raise UploadFailed("AI could not determine the subject - "
                               "file left for manual review.")
        self._search_and_pick(
            page,
            self._input_after_label(page, "Search for the subject of the document"),
            subject, "subject")
        doc_type = meta.get("doc_type") or ""
        if doc_type:
            dd = self._dropdown_after_label(page, "What type of document is it?")
            dd.click()
            page.wait_for_timeout(600)
            try:
                self._pick_option(page, doc_type, "document type")
            except UploadFailed:
                self.log(f"Document type '{doc_type}' not found - keeping default.")
        typology = meta.get("typology") or ""
        if typology:
            try:
                self._check_radio(page, typology)
            except Exception:
                self.log(f"Typology '{typology}' not found - keeping default.")
        self._click_next(page)

        # --- step 3: price, title, description ---
        page.get_by_text("Set the price", exact=False).first.wait_for(
            state="visible", timeout=15000)
        points = int(meta.get("price_points") or 100)
        dd = self._dropdown_after_label(page, "Set the price of your document")
        dd.click()
        page.wait_for_timeout(600)
        self._pick_option(page, str(points), "price")

        title_input = self._input_after_label(page, "Document's title")
        title_input.fill((meta.get("title") or "")[:90])
        desc_input = self._input_after_label(page, "Description", tag="textarea")
        desc_input.fill((meta.get("description") or "")[:1000])
        page.wait_for_timeout(800)

        if test_mode:
            self._shot(page, "test_mode_filled")
            self.log("TEST MODE: form filled correctly - upload skipped.")
            return True

        upload_btn = page.get_by_role(
            "button", name=re.compile(r"^\s*upload\s*$", re.I)).first
        expect(upload_btn).to_be_enabled(timeout=15000)
        upload_btn.click()

        if self._wait_for_success(page):
            return True
        self._shot(page, "no_success")
        raise UploadFailed("Upload did not confirm success within 120s.")

    def _wait_for_success(self, page, timeout=120) -> bool:
        deadline = time.time() + timeout
        confirm = page.get_by_role(
            "button", name=re.compile(r"^(confirm|yes|publish)\b", re.I))
        while time.time() < deadline:
            self._raise_for_security_check(page)
            # The billing modal can appear after Upload on the first sale.
            self._check_billing(page)
            if "/documents/upload" not in page.url:
                return True
            try:
                if confirm.count() and confirm.first.is_visible(timeout=300):
                    confirm.first.click()
                    page.wait_for_timeout(1500)
                    continue
            except Exception:
                pass
            if page.get_by_text(
                    re.compile(r"success|uploaded successfully|"
                               r"your document has been", re.I)).count():
                return True
            page.wait_for_timeout(2000)
        return False
