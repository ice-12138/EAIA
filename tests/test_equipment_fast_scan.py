import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from equipment_fast_scan import (
    FastEquipmentScanner,
    FastEquipmentWorkflow,
    FastFineEquipmentRecognizer,
    PaddleTextRecognitionV5Mobile,
)
from equipment_regions import FineRegion
from equipment_workflow import GridConfig, OcrResult, Region, WorkflowError


class DummyOcr:
    def recognize(self, image_path):
        return OcrResult("unused", 1.0)


class DummyFineRecognizer:
    def __init__(self, thread_ids):
        self.thread_ids = thread_ids

    def recognize(self, screenshot, item_id):
        self.thread_ids.append(threading.get_ident())
        return {
            "item_id": item_id,
            "profile": "general",
            "fully_unlocked": True,
        }


class FastEquipmentScanTests(unittest.TestCase):
    def test_ocr_failure_leaves_preceding_items_committed_with_exact_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            screenshot = Path(directory) / "screen.png"
            Image.new("RGB", (40, 40)).save(screenshot)
            workflow = Mock(spec=FastEquipmentWorkflow)
            workflow.capture = Mock(return_value=screenshot)
            workflow.capture_item.return_value = {"final_path": screenshot}
            first_record = {"row": 1, "column": 1}
            workflow.recognize_captured_item.side_effect = [
                first_record, WorkflowError("OCR failed"), {"row": 1, "column": 3},
            ]
            progress = Mock()
            grid = GridConfig(first_x=8, last_x=32, first_y=20, columns=3, slot_width=6, slot_height=8)
            scanner = FastEquipmentScanner(workflow, Mock(), grid, progress_callback=progress)
            with self.assertRaisesRegex(WorkflowError, "OCR failed"):
                scanner.scan_until_bottom(end_row=1, end_column=3)

            workflow.persist_record.assert_called_once_with(first_record)
            updates = [call.args[0] for call in progress.call_args_list]
            self.assertEqual(updates[-2]["completed"], 1)
            self.assertEqual((updates[-1]["row"], updates[-1]["column"]), (1, 2))

    def test_fast_mutation_effect_recovery_uses_full_ocr_fallback(self):
        class FullOcr:
            def __init__(self):
                self.paths = []

            def recognize(self, path):
                self.paths.append(path)
                return OcrResult("狂热\n攻击速度+20", 0.98)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            screenshot = root / "scrolled.png"
            Image.new("RGB", (2720, 1260), "black").save(screenshot)
            full_ocr = FullOcr()
            recognizer = object.__new__(FastFineEquipmentRecognizer)
            recognizer.ocr = object()
            recognizer.regions = {}
            recognizer.output_dir = root / "out"
            recognizer.fallback_factory = lambda: full_ocr
            recognizer._fallback_ocr = None
            record = {
                "item_id": "r1c3",
                "quality": {"raw_text": "异化神话级装备"},
                "slot": {"raw_text": "异化·幽影反击武器"},
                "set_name": {"raw_text": "幽影反击套装"},
                "mutation_effect_name": None,
            }
            recognizer.recover_mutation_effect_name(screenshot, record)
            self.assertEqual(record["mutation_effect_name"], "狂热")
            self.assertEqual(len(full_ocr.paths), 1)

    def test_scanner_scrolls_for_mutation_effect_and_recovers_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            top_path = root / "top.jpg"
            effect_path = root / "effect.jpg"
            Image.new("RGB", (2720, 1260), "black").save(top_path)
            Image.new("RGB", (2720, 1260), "white").save(effect_path)
            workflow = Mock()
            workflow.capture = Mock(return_value=effect_path)
            workflow.fine_recognizer = Mock()
            workflow.fine_recognizer.recover_mutation_effect_name = Mock()
            swipe = Mock()
            scanner = FastEquipmentScanner(
                workflow, Mock(), GridConfig(),
                scroll_settle_delay=0,
                detail_swipe=swipe,
            )
            scanner._slot_selected = Mock(return_value=True)
            record = {
                "row": 1,
                "column": 1,
                "fine_detail": {"quality": {"raw_text": "异化神话级装备"}},
            }
            with ThreadPoolExecutor(max_workers=1) as executor:
                result = scanner._recover_mutation_effect(
                    record,
                    executor,
                    453,
                    363,
                    top_path,
                    Image.open(top_path).convert("RGB"),
                )
            self.assertEqual(result, effect_path)
            swipe.assert_called_once_with((2390, 1010), (2390, 720), 550)
            workflow.fine_recognizer.recover_mutation_effect_name.assert_called_once()


    def test_generic_quality_text_is_invalid_and_triggers_full_ocr_fallback(self):
        recognizer = object.__new__(FastFineEquipmentRecognizer)
        recognizer.min_confidence = 0.55

        self.assertFalse(
            recognizer._field_valid("装备品质", OcrResult("装备", 0.99))
        )
        self.assertTrue(
            recognizer._field_valid("装备品质", OcrResult("传说级装备", 0.99))
        )

    def test_enhancement_level_skips_full_ocr_fallback_by_default(self):
        fallback_factory = Mock()
        recognizer = object.__new__(FastFineEquipmentRecognizer)
        recognizer.fallback_factory = fallback_factory
        recognizer._fallback_ocr = None
        recognizer.fallback_on_enhancement_level = False
        recognizer.save_debug_crops = False
        image = Image.new("RGB", (40, 40), "black")

        result = recognizer._fallback_field(
            image,
            FineRegion("强化等级", 0, 0, 20, 20),
            "item",
            OcrResult("无法确认", 0.99),
        )

        self.assertEqual(result.text, "")
        fallback_factory.assert_not_called()

    def test_text_recognition_reinitializes_and_retries_after_runtime_error(self):
        class FailingModel:
            def predict(self, **kwargs):
                raise RuntimeError("Unknown exception")

        class WorkingModel:
            def predict(self, **kwargs):
                return [{"rec_text": "攻击加成66%+5%", "rec_score": 0.99}]

        recognizer = object.__new__(PaddleTextRecognitionV5Mobile)
        recognizer.model_name = "PP-OCRv5_mobile_rec"
        recognizer.device = "cpu"
        recognizer.batch_size = 10
        recognizer.model = FailingModel()
        reset_calls = []

        def reset():
            reset_calls.append(True)
            recognizer.model = WorkingModel()

        recognizer._reset_model = reset
        results = recognizer._predict([[1, 2, 3]])
        self.assertEqual(results[0].text, "攻击加成66%+5%")
        self.assertEqual(len(reset_calls), 1)

    def test_text_recognition_recycles_model_after_configured_calls(self):
        class WorkingModel:
            def __init__(self):
                self.calls = 0

            def predict(self, **kwargs):
                self.calls += 1
                return [{"rec_text": "攻击加成66%+5%", "rec_score": 0.99}]

        recognizer = object.__new__(PaddleTextRecognitionV5Mobile)
        recognizer.model_name = "PP-OCRv5_mobile_rec"
        recognizer.device = "cpu"
        recognizer.batch_size = 10
        recognizer.recycle_every_calls = 1
        recognizer._predict_calls = 1
        recognizer.reset_count = 0
        recognizer.model = WorkingModel()

        def reset():
            recognizer.reset_count += 1
            recognizer.model = WorkingModel()

        recognizer._reset_model = reset
        result = recognizer._predict([[1, 2, 3]])[0]
        self.assertEqual(result.text, "攻击加成66%+5%")
        self.assertEqual(recognizer.reset_count, 1)
        self.assertEqual(recognizer.model.calls, 1)
        self.assertEqual(recognizer._predict_calls, 1)

    def test_text_recognition_retries_previous_model_when_reinitialization_fails(self):
        class FlakyModel:
            def __init__(self):
                self.calls = 0

            def predict(self, **kwargs):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("Unknown exception")
                return [{"rec_text": "攻击 +16%", "rec_score": 0.98}]

        recognizer = object.__new__(PaddleTextRecognitionV5Mobile)
        recognizer.model_name = "PP-OCRv5_mobile_rec"
        recognizer.device = "cpu"
        recognizer.batch_size = 10
        recognizer.recycle_every_calls = 0
        recognizer._predict_calls = 0
        recognizer.reset_count = 0
        recognizer.model = FlakyModel()
        attempts = []

        def reset():
            attempts.append(True)
            raise RuntimeError("model load failed")

        recognizer._reset_model = reset
        result = recognizer._predict([[1, 2, 3]])[0]
        self.assertEqual(result.text, "攻击 +16%")
        self.assertEqual(recognizer.model.calls, 2)
        self.assertEqual(len(attempts), 1)

    def test_text_recognition_result_parser_accepts_nested_result(self):
        data = PaddleTextRecognitionV5Mobile._result_data(
            {"res": {"rec_text": "攻击 +16%", "rec_score": 0.97}}
        )
        self.assertEqual(data["rec_text"], "攻击 +16%")
        self.assertEqual(data["rec_score"], 0.97)

    def test_selected_item_reuses_baseline_without_click_or_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = root / "before.jpg"
            Image.new("RGB", (40, 40), "black").save(before)
            captures = []
            clicks = []
            workflow = FastEquipmentWorkflow(
                capture=lambda: captures.append(True) or before,
                click=lambda x, y: clicks.append((x, y)),
                ocr=DummyOcr(),
                detail_region=Region(0, 0, 39, 39),
                output_dir=root / "out",
                poll_interval=0,
                settle_delay=0,
                recovery_delay=0,
                verify_baseline_ocr=False,
                enable_coarse_ocr=False,
            )
            baseline = Image.open(before).convert("RGB")
            captured = workflow.capture_item(
                1,
                1,
                20,
                20,
                allow_unchanged=True,
                before_path=before,
                before_image=baseline,
            )
            self.assertEqual(captured["final_path"], before)
            self.assertEqual(captured["fast_path"], "reuse_selected")
            self.assertEqual(captures, [])
            self.assertEqual(clicks, [])

    def test_changed_item_uses_reused_baseline_and_one_post_click_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = root / "before.jpg"
            after = root / "after.jpg"
            Image.new("RGB", (40, 40), "black").save(before)
            Image.new("RGB", (40, 40), "white").save(after)
            captures = []
            clicks = []

            def capture():
                captures.append(True)
                return after

            workflow = FastEquipmentWorkflow(
                capture=capture,
                click=lambda x, y: clicks.append((x, y)),
                ocr=DummyOcr(),
                detail_region=Region(0, 0, 39, 39),
                output_dir=root / "out",
                poll_interval=0,
                settle_delay=0,
                recovery_delay=0,
                verify_baseline_ocr=False,
                enable_coarse_ocr=False,
            )
            baseline = Image.open(before).convert("RGB")
            captured = workflow.capture_item(
                1,
                2,
                20,
                20,
                before_path=before,
                before_image=baseline,
            )
            self.assertEqual(captured["final_path"], after)
            self.assertEqual(captured["fast_path"], "single_post_click")
            self.assertEqual(len(captures), 1)
            self.assertEqual(clicks, [(20, 20)])

    def test_unchanged_detail_retries_click_above_bottom_row_center(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = root / "before.jpg"
            unchanged = root / "unchanged.jpg"
            after = root / "after.jpg"
            Image.new("RGB", (40, 40), "black").save(before)
            Image.new("RGB", (40, 40), "black").save(unchanged)
            Image.new("RGB", (40, 40), "white").save(after)
            captures = iter([unchanged, unchanged, after])
            clicks = []
            workflow = FastEquipmentWorkflow(
                capture=lambda: next(captures),
                click=lambda x, y: clicks.append((x, y)),
                ocr=DummyOcr(),
                detail_region=Region(0, 0, 39, 39),
                output_dir=root / "out",
                poll_interval=0,
                settle_delay=0,
                recovery_delay=0,
                verify_baseline_ocr=False,
                enable_coarse_ocr=False,
            )
            captured = workflow.capture_item(
                113, 1, 453, 1056,
                before_path=before,
                before_image=Image.open(before).convert("RGB"),
            )
            self.assertEqual(captured["final_path"], after)
            self.assertEqual(captured["click"], {"x": 453, "y": 1008})
            self.assertEqual(clicks, [(453, 1056), (453, 1008)])

    def test_deferred_result_log_can_be_written_after_effect_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            screenshot = root / "screen.jpg"
            output_dir = root / "out"
            output_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 40), "black").save(screenshot)
            workflow = FastEquipmentWorkflow(
                capture=lambda: screenshot,
                click=lambda *_: None,
                ocr=DummyOcr(),
                detail_region=Region(0, 0, 39, 39),
                output_dir=output_dir,
                fine_recognizer=DummyFineRecognizer([]),
                defer_result_log=True,
                poll_interval=0,
                settle_delay=0,
                recovery_delay=0,
                verify_baseline_ocr=False,
                enable_coarse_ocr=False,
            )
            captured = {
                "row": 1,
                "column": 1,
                "click": {"x": 20, "y": 20},
                "final_path": screenshot,
                "baseline_result": None,
                "stem": "deferred_log",
            }
            record = workflow.recognize_captured_item(captured)
            log_path = output_dir / "ocr_results.jsonl"
            self.assertFalse(log_path.exists())
            record["fine_detail"]["mutation_effect_name"] = "苦中作乐"
            workflow.write_result_log(record)
            logged = json.loads(log_path.read_text(encoding="utf-8").strip())
            self.assertEqual(logged["fine_detail"]["mutation_effect_name"], "苦中作乐")

    def test_ocr_runs_in_worker_but_persistence_runs_on_caller_thread(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            screenshot = root / "screen.jpg"
            output_dir = root / "out"
            output_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 40), "black").save(screenshot)
            main_thread_id = threading.get_ident()
            ocr_thread_ids = []
            persistence_thread_ids = []

            workflow = FastEquipmentWorkflow(
                capture=lambda: screenshot,
                click=lambda *_: None,
                ocr=DummyOcr(),
                detail_region=Region(0, 0, 39, 39),
                output_dir=output_dir,
                fine_recognizer=DummyFineRecognizer(ocr_thread_ids),
                persistence=lambda record, path: persistence_thread_ids.append(
                    threading.get_ident()
                ),
                poll_interval=0,
                settle_delay=0,
                recovery_delay=0,
                verify_baseline_ocr=False,
                enable_coarse_ocr=False,
            )
            captured = {
                "row": 1,
                "column": 1,
                "click": {"x": 20, "y": 20},
                "final_path": screenshot,
                "baseline_result": None,
                "stem": "thread_boundary",
            }

            with ThreadPoolExecutor(max_workers=1) as executor:
                record = executor.submit(
                    workflow.recognize_captured_item, captured
                ).result()

            self.assertEqual(persistence_thread_ids, [])
            self.assertEqual(len(ocr_thread_ids), 1)
            self.assertNotEqual(ocr_thread_ids[0], main_thread_id)

            workflow.persist_record(record)
            self.assertEqual(persistence_thread_ids, [main_thread_id])


if __name__ == "__main__":
    unittest.main()
