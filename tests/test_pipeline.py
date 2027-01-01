import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docsity_app import processor as processor_module
from docsity_app.ai_analyzer import SYSTEM_PROMPT, analyze_document
from docsity_app.filenames import metadata_filename, sanitize_filename, unique_path
from docsity_app.pricing import select_price
from docsity_app.state import ProgressState, file_fingerprint
from docsity_app.uploader import SecurityCheckDetected, UploadFailed


def make_pdf(path: Path, unit="NURS 6531", marker="one"):
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), f"{unit} EXAMPREP 2026 COMPREHENSIVE REVIEW GUIDE {marker}")
    page2 = doc.new_page()
    page2.insert_text((72, 72), f"Page two: cardiovascular, pharmacology and {marker} review.")
    doc.new_page()
    doc.save(path)
    doc.close()


def metadata_for(text, filename, **kwargs):
    return {
        "unit_code": "NURS 6531",
        "university": "Example University",
        "subject": "Nursing",
        "title": "NURS 6531 Nursing Exam Prep — Comprehensive Review Guide",
        "description": "A comprehensive nursing exam preparation guide covering cardiovascular and pharmacological concepts. Based on the supplied review material.",
        "doc_type": "Guides",
        "typology": "Exams",
        "academic_year": "2026/2027",
        "filename": "NURS_6531_Nursing_Exam_Prep_2026.pdf",
    }


class FakeUploader:
    def __init__(self, fail_first=False):
        self.calls = []
        self.fail_first = fail_first

    def upload_document(self, path, meta, test_mode=False):
        self.calls.append({"path": Path(path), "name": Path(path).name,
                           "meta": dict(meta), "test_mode": test_mode,
                           "contents": Path(path).read_bytes()})
        if self.fail_first and len(self.calls) == 1:
            raise UploadFailed("simulated browser interruption")
        return True

    def close(self):
        pass


class FilenameTests(unittest.TestCase):
    def test_windows_characters_reserved_names_and_extension(self):
        self.assertEqual(sanitize_filename('CON: NURS/6531? "*".pdf'),
                         "CON_NURS_6531.pdf")
        self.assertEqual(sanitize_filename("CON.pdf"), "_CON.pdf")
        self.assertEqual(sanitize_filename("NUL"), "_NUL.pdf")
        self.assertEqual(sanitize_filename("NURS 6531 Nursing Guide.pdf"),
                         "NURS_6531_Nursing_Guide.pdf")
        self.assertEqual(sanitize_filename("NURS 6531 Nursing Guide"),
                         "NURS_6531_Nursing_Guide.pdf")
        self.assertEqual(sanitize_filename("NURS 6531 Nursing Guide...   "),
                         "NURS_6531_Nursing_Guide.pdf")

    def test_long_name_and_ai_fallback(self):
        name = sanitize_filename("NURS 6531 " + "A" * 300)
        self.assertLessEqual(len(Path(name).stem), 120)
        self.assertTrue(name.endswith(".pdf"))
        fallback = metadata_filename({"unit_code": "NURS 6531", "subject": "Nursing",
                                      "doc_type": "Guides", "academic_year": "2026/2027"},
                                     "TILA (4291).pdf")
        self.assertEqual(fallback, "NURS_6531_Nursing_Guides_2026.pdf")

    def test_duplicate_is_case_insensitive_and_can_keep_current_name(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            original = folder / "NURS_6531_Nursing_Exam_Prep_2026.pdf"
            original.touch()
            self.assertEqual(unique_path(folder, original.name, keep=original), original)
            self.assertEqual(unique_path(folder, original.name).name,
                             "NURS_6531_Nursing_Exam_Prep_2026 (2).pdf")
            self.assertEqual(unique_path(folder, original.name.upper()).name,
                             "NURS_6531_NURSING_EXAM_PREP_2026 (2).pdf")


class ProgressTests(unittest.TestCase):
    def test_renaming_and_fingerprint_aliases_survive_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = ProgressState(temporary)
            fingerprint = "a" * 64
            state.mark_pending("TILA (4291).pdf", fingerprint, current_name="TILA (4291).pdf")
            state.mark_pending("TILA (4291).pdf", fingerprint,
                               current_name="NURS_6531_Nursing_Exam_Prep_2026.pdf")
            state.mark_uploaded("TILA (4291).pdf", {"title": "NURS 6531"}, fingerprint,
                                current_name="NURS_6531_Nursing_Exam_Prep_2026.pdf")
            resumed = ProgressState(temporary)
            self.assertTrue(resumed.is_uploaded("TILA (4291).pdf", fingerprint))
            self.assertTrue(resumed.is_uploaded("NURS_6531_Nursing_Exam_Prep_2026.pdf", fingerprint))
            self.assertFalse(resumed.get("any-name.pdf", fingerprint)["finished"])
            resumed.mark_completed("NURS_6531_Nursing_Exam_Prep_2026.pdf", fingerprint,
                                   finished_name="NURS_6531_Nursing_Exam_Prep_2026.pdf")
            self.assertTrue(ProgressState(temporary).is_uploaded("TILA (4291).pdf", fingerprint))

    def test_legacy_progress_is_migrated(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "progress.json"
            path.write_text(json.dumps({"old.pdf": {"status": "uploaded", "meta": {}}}))
            state = ProgressState(temporary)
            self.assertTrue(state.is_uploaded("old.pdf"))


class AnalyzerAndPricingTests(unittest.TestCase):
    def test_ai_requests_filename_and_enforces_docsity_lengths(self):
        raw = json.dumps({
            "unit_code": "NURS 6531", "university": "Example University",
            "subject": "Nursing", "title": "T" * 120,
            "description": "D" * 1200,
            "filename": "NURS_6531_Nursing_Exam_Prep_2026.pdf",
            "doc_type": "Guides", "typology": "Exams", "academic_year": "2026/2027",
        })
        with patch("docsity_app.ai_analyzer._call_provider", return_value=raw) as call:
            result = analyze_document("NURS 6531 EXAMPREP", "TILA (4291).pdf",
                                      "openai", "unused", "model")
        self.assertEqual(len(result["title"]), 90)
        self.assertEqual(len(result["description"]), 1000)
        self.assertEqual(result["filename"], "NURS_6531_Nursing_Exam_Prep_2026.pdf")
        self.assertIn('"filename"', SYSTEM_PROMPT)

    def test_last_matching_custom_rule_wins(self):
        meta = {"unit_code": "NURS 6531", "doc_type": "Guides"}
        rules = [{"unit_code": "NURS 6531", "price_points": 120},
                 {"doc_type": "Guides", "price_points": 180}]
        self.assertEqual(select_price(meta, 100, rules), 180)
        self.assertEqual(select_price(meta, 100, []), 100)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.input_dir = self.root / "input"
        self.finished_dir = self.root / "finished"
        self.input_dir.mkdir()
        self.cfg = {
            "input_folder": str(self.input_dir), "finished_folder": str(self.finished_dir),
            "ai_provider": "openai", "ai_api_key": "unused", "ai_model": "model",
            "default_price_points": 100, "price_rules": [], "academic_year": "2026/2027",
            "document_about": "University", "delay_min_seconds": 0,
            "delay_max_seconds": 0, "compress_enabled": True, "compress_target_mb": 25,
            "test_mode": False, "headless": True, "max_pages_to_read": 2,
        }
        self.logs = []

    def tearDown(self):
        self.temporary.cleanup()

    def make_processor(self, uploader):
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "search_unit_code", return_value="Example University course page"):
            return processor_module.Processor(self.cfg, self.logs.append,
                                              lambda *args: None, base_dir=self.root)

    def test_test_mode_uses_proposed_name_but_preserves_source(self):
        source = self.input_dir / "TILA (4291).pdf"
        make_pdf(source)
        original_hash = file_fingerprint(source)
        self.cfg["test_mode"] = True
        uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for), \
             patch.object(processor_module, "search_unit_code", return_value="Example University"):
            self.make_processor(uploader).run()
        self.assertEqual(source.name, "TILA (4291).pdf")
        self.assertEqual(file_fingerprint(source), original_hash)
        self.assertEqual(list(self.finished_dir.iterdir()), [])
        self.assertEqual(list((self.root / "test_uploads").iterdir()), [])
        self.assertEqual(list((self.root / "compressed").iterdir()), [])
        self.assertEqual(uploader.calls[0]["name"], "NURS_6531_Nursing_Exam_Prep_2026.pdf")
        self.assertTrue(uploader.calls[0]["test_mode"])
        previews = (self.root / "logs" / "test_mode_previews.jsonl").read_text().splitlines()
        preview = json.loads(previews[0])
        self.assertEqual(preview["source_name"], "TILA (4291).pdf")
        self.assertEqual(preview["filename"], "NURS_6531_Nursing_Exam_Prep_2026.pdf")
        self.assertEqual(preview["title"], uploader.calls[0]["meta"]["title"])
        self.assertLessEqual(preview["title_length"], 90)
        self.assertLessEqual(preview["description_length"], 1000)

    def test_test_mode_never_completes_an_old_finished_move(self):
        source = self.input_dir / "already.pdf"
        make_pdf(source)
        fingerprint = file_fingerprint(source)
        state = ProgressState(self.root)
        state.mark_uploaded("already.pdf", {"title": "old"}, fingerprint,
                            current_name="already.pdf")
        self.cfg["test_mode"] = True
        uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=uploader):
            self.make_processor(uploader).run()
        self.assertTrue(source.exists())
        self.assertEqual(list(self.finished_dir.iterdir()), [])
        self.assertEqual(uploader.calls, [])

    def test_live_rename_upload_finished_and_resume(self):
        source = self.input_dir / "TILA (4291).pdf"
        make_pdf(source)
        fingerprint = file_fingerprint(source)
        uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for):
            self.make_processor(uploader).run()
        expected = "NURS_6531_Nursing_Exam_Prep_2026.pdf"
        self.assertEqual(uploader.calls[0]["name"], expected)
        self.assertFalse(source.exists())
        self.assertTrue((self.finished_dir / expected).exists())
        state = ProgressState(self.root)
        self.assertTrue(state.is_uploaded("TILA (4291).pdf", fingerprint))
        self.assertTrue(state.is_uploaded(expected, fingerprint))

        resumed_uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=resumed_uploader), \
             patch.object(processor_module, "analyze_document", side_effect=AssertionError("must not run")):
            self.make_processor(resumed_uploader).run()
        self.assertEqual(resumed_uploader.calls, [])

    def test_interrupted_finished_move_is_not_uploaded_again(self):
        make_pdf(self.input_dir / "TILA (4291).pdf")
        uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for), \
             patch.object(processor_module.Processor, "_move_to_finished",
                          side_effect=UploadFailed("simulated interruption")):
            self.make_processor(uploader).run()
        self.assertEqual(len(uploader.calls), 1)

        resumed_uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=resumed_uploader), \
             patch.object(processor_module, "analyze_document", side_effect=AssertionError("must not run")):
            self.make_processor(resumed_uploader).run()
        self.assertEqual(resumed_uploader.calls, [])
        self.assertTrue((self.finished_dir / "NURS_6531_Nursing_Exam_Prep_2026.pdf").exists())

    def test_failure_after_rename_resumes_renamed_file(self):
        make_pdf(self.input_dir / "TILA (4291).pdf")
        failing = FakeUploader(fail_first=True)
        with patch.object(processor_module, "DocsityUploader", return_value=failing), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for):
            self.make_processor(failing).run()
        renamed = self.input_dir / "NURS_6531_Nursing_Exam_Prep_2026.pdf"
        self.assertTrue(renamed.exists())

        resumed = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=resumed), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for):
            self.make_processor(resumed).run()
        self.assertEqual(resumed.calls[0]["name"], renamed.name)
        self.assertTrue((self.finished_dir / renamed.name).exists())

    def test_duplicate_ai_names_get_safe_suffixes(self):
        make_pdf(self.input_dir / "first.pdf", marker="first")
        make_pdf(self.input_dir / "second.pdf", marker="second")
        uploader = FakeUploader()
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for):
            self.make_processor(uploader).run()
        self.assertEqual([call["name"] for call in uploader.calls], [
            "NURS_6531_Nursing_Exam_Prep_2026.pdf",
            "NURS_6531_Nursing_Exam_Prep_2026 (2).pdf",
        ])
        self.assertEqual(len(list(self.finished_dir.iterdir())), 2)

    def test_security_check_stops_batch_without_marking_file_failed(self):
        first = self.input_dir / "first.pdf"
        second = self.input_dir / "second.pdf"
        first.write_bytes(b"first")
        second.write_bytes(b"second")
        uploader = FakeUploader()
        pauses = []
        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module.Processor, "_process_one",
                          side_effect=SecurityCheckDetected("security blocked")) as process:
            instance = processor_module.Processor(
                self.cfg, self.logs.append, lambda *args: None,
                base_dir=self.root, pause_fn=pauses.append)
            instance.run()
        self.assertEqual(process.call_count, 1)
        self.assertTrue(instance.keep_browser_open)
        self.assertEqual(pauses, ["security blocked"])
        self.assertIsNone(instance.state.get("first.pdf"))

    def test_larger_compressed_copy_is_discarded(self):
        source = self.input_dir / "TILA (4291).pdf"
        make_pdf(source)
        uploader = FakeUploader()

        def larger_compression(src, dst, target):
            data = Path(src).read_bytes()
            Path(dst).write_bytes(data + b"larger")
            return Path(dst).stat().st_size / (1024 * 1024)

        with patch.object(processor_module, "DocsityUploader", return_value=uploader), \
             patch.object(processor_module, "analyze_document", side_effect=metadata_for), \
             patch.object(processor_module, "compress_pdf", side_effect=larger_compression):
            self.make_processor(uploader).run()
        self.assertEqual(len(uploader.calls), 1)
        self.assertNotIn("Compressed", "\n".join(self.logs))
        self.assertEqual(list((self.root / "compressed").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
