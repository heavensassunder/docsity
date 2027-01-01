import tempfile
import threading
import unittest
from unittest.mock import patch

from docsity_app.uploader import (
    LOGIN_URL,
    SECURITY_CHECK_MESSAGE,
    SECURITY_TEXT_MARKERS,
    UPLOAD_URL,
    DocsityUploader,
    SecurityCheckDetected,
    _security_check_reason,
)


class FakeLocator:
    def __init__(self, visible=False):
        self.visible = visible
        self.first = self

    def is_visible(self, timeout=None):
        return self.visible


class FakePage:
    def __init__(self, url=LOGIN_URL, title="Docsity", visible_text=()):
        self.url = url
        self._title = title
        self.visible_text = set(visible_text)
        self.closed = False
        self.timeouts = []

    def title(self):
        return self._title

    def get_by_text(self, text, **kwargs):
        visible = isinstance(text, str) and text in self.visible_text
        return FakeLocator(visible)

    def goto(self, url, **kwargs):
        self.url = url

    def wait_for_timeout(self, milliseconds):
        self.timeouts.append(milliseconds)

    def is_closed(self):
        return self.closed


class SecurityDetectionTests(unittest.TestCase):
    def test_detects_each_specific_screenshot_message(self):
        for marker in SECURITY_TEXT_MARKERS:
            with self.subTest(marker=marker):
                page = FakePage(visible_text={marker})
                self.assertEqual(_security_check_reason(page), marker)

    def test_detects_cloudflare_title_on_docsity_url(self):
        page = FakePage(title="Just a moment...")
        self.assertEqual(_security_check_reason(page), "Just a moment...")

    def test_normal_login_page_is_not_blocked(self):
        page = FakePage(title="Docsity - Login", visible_text={"Log in"})
        self.assertIsNone(_security_check_reason(page))

    def test_login_browser_reports_security_block_and_saves_screenshot(self):
        page = FakePage(visible_text={SECURITY_TEXT_MARKERS[0]})
        logs, pauses = [], []
        with tempfile.TemporaryDirectory() as temporary:
            uploader = DocsityUploader(temporary, logs.append, pause_fn=pauses.append)
            uploader._page = page
            with patch.object(uploader, "_launch"), \
                 patch.object(uploader, "_shot") as screenshot:
                uploader.open_login_browser()
        self.assertIn(SECURITY_CHECK_MESSAGE, logs)
        self.assertEqual(pauses, [SECURITY_CHECK_MESSAGE])
        screenshot.assert_called_once_with(page, "security_check_login")

    def test_login_navigation_error_can_still_detect_security_page(self):
        page = FakePage(visible_text={SECURITY_TEXT_MARKERS[1]})
        pauses = []
        with tempfile.TemporaryDirectory() as temporary:
            uploader = DocsityUploader(temporary, lambda message: None,
                                       pause_fn=pauses.append)
            uploader._page = page
            with patch.object(uploader, "_launch"), \
                 patch.object(uploader, "_shot"), \
                 patch.object(page, "goto", side_effect=RuntimeError("navigation failed")):
                uploader.open_login_browser()
        self.assertEqual(len(pauses), 1)

    def test_login_monitor_can_be_stopped_without_waiting(self):
        page = FakePage()
        with tempfile.TemporaryDirectory() as temporary:
            uploader = DocsityUploader(temporary, lambda message: None)
            uploader._page = page
            stop = threading.Event()
            stop.set()
            with patch.object(uploader, "_launch"):
                uploader.open_login_browser(stop_event=stop)
        self.assertEqual(page.timeouts, [])

    def test_upload_raises_security_pause_instead_of_generic_error(self):
        page = FakePage(
            title="Just a moment...",
            visible_text={SECURITY_TEXT_MARKERS[0]},
        )
        with tempfile.TemporaryDirectory() as temporary:
            uploader = DocsityUploader(temporary, lambda message: None)
            uploader._page = page
            with patch.object(uploader, "_launch"), \
                 patch.object(uploader, "_shot"):
                with self.assertRaises(SecurityCheckDetected) as raised:
                    uploader.upload_document("sample.pdf", {}, test_mode=True)
        self.assertIn("security verification", str(raised.exception))
        self.assertEqual(page.url, UPLOAD_URL)


if __name__ == "__main__":
    unittest.main()
