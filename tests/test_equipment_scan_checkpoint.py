import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from equipment_fast_scan import FastEquipmentScanner
from equipment_scan_checkpoint import ScanCheckpoint
from equipment_workflow import GridConfig, WorkflowError
from run_equipment_scan import default_checkpoint_path, run_resilient_scan


def _grid_image(root: Path, scroll: int, grid: GridConfig) -> Path:
    width = max(grid.x_centers) + 20
    height = max(grid.y_centers) + 20
    image = Image.new("RGB", (width, height), (35 + scroll * 55, 45, 65))
    draw = ImageDraw.Draw(image)
    for row, y in enumerate(grid.y_centers):
        for column, x in enumerate(grid.x_centers):
            shade = 90 + scroll * 45 + row * 17 + column * 9
            draw.rectangle(
                (x - 3, y - 3, x + 3, y + 3),
                fill=(min(250, shade), min(250, shade - 15), 60),
            )
    path = root / f"grid_{scroll}.png"
    if not path.exists():
        image.save(path)
    return path


class _FakeFastWorkflow:
    def __init__(self, root: Path, grid: GridConfig):
        self.root = root
        self.grid = grid
        self.scroll = 0
        self.poller = 0
        self.recognized = []
        self.persisted = []
        self.fine_recognizer = None
        self.poll_interval = 0.001
        self.timeout = 0.05

    def capture(self) -> Path:
        return _grid_image(self.root, self.scroll, self.grid)

    def swipe(self, *_args) -> None:
        self.scroll += 1

    def capture_item(self, row, column, x, y, **kwargs):
        return {
            "row": row,
            "column": column,
            "final_path": self.capture(),
            "stem": f"r{row}c{column}",
            "click": {"x": x, "y": y},
            "baseline_result": None,
        }

    def recognize_captured_item(self, captured):
        self.recognized.append((captured["row"], captured["column"]))
        return {
            "row": captured["row"],
            "column": captured["column"],
            "screenshot": str(captured["final_path"]),
            "fine_detail": {
                "item_id": captured["stem"],
                "profile": "general",
                "quality": {"raw_text": "神话"},
                "slot": {"raw_text": "武器"},
                "primary": {"raw_text": "攻击 10", "value": 10},
                "set_name": {"raw_text": "测试套装"},
                "sub_attributes": [],
            },
        }

    def persist_record(self, record):
        item_id = f"persisted-{record['fine_detail']['item_id']}"
        result = {"item_id": item_id, "import_action": "created"}
        self.persisted.append(item_id)
        return result


class ScanCheckpointTests(unittest.TestCase):
    def test_round_trip_archive_and_normalized_end_of_row_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "checkpoint.json"
            database = root / "equipment.db"
            checkpoint = ScanCheckpoint.open(
                path,
                database=database,
                start_row=2,
                start_column=9,
                end_row=3,
                end_column=2,
                columns=8,
                visible_rows=4,
            )
            self.assertEqual((checkpoint.start_row, checkpoint.start_column), (3, 1))
            self.assertEqual(checkpoint.screen_top_row, 1)
            self.assertEqual(checkpoint.session_total, 2)

            checkpoint.mark_scroll_pending([1, 2, 3])
            checkpoint.finish_scroll()
            checkpoint.commit_record(
                next_row=3,
                next_column=2,
                completed=1,
                item_id="persisted-item",
                last_selected_screen_row=2,
                last_selected_column=1,
            )
            loaded = ScanCheckpoint.load(path)
            self.assertEqual(loaded.screen_top_row, 2)
            self.assertEqual((loaded.next_row, loaded.next_column), (3, 2))
            self.assertEqual(loaded.completed, 1)
            self.assertEqual(loaded.claimed_ids, {"persisted-item"})

            checkpoint.commit_record(
                next_row=None,
                next_column=None,
                completed=2,
                item_id="last-item",
                last_selected_screen_row=2,
                last_selected_column=2,
                status="completed",
            )
            reopened = ScanCheckpoint.open(
                path,
                database=database,
                start_row=2,
                start_column=9,
                end_row=3,
                end_column=2,
                columns=8,
                visible_rows=4,
            )
            self.assertEqual(reopened.completed, 0)
            self.assertEqual(len(list(root.glob("*.bak.json"))), 1)

    def test_commit_record_rolls_back_memory_when_atomic_save_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = ScanCheckpoint.open(
                Path(directory) / "checkpoint.json",
                database=Path(directory) / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=3,
                columns=3,
                visible_rows=1,
            )
            with patch.object(checkpoint, "save", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    checkpoint.commit_record(
                        next_row=1,
                        next_column=2,
                        completed=1,
                        item_id="new-item",
                        last_selected_screen_row=0,
                        last_selected_column=1,
                    )
            self.assertEqual((checkpoint.next_row, checkpoint.next_column), (1, 1))
            self.assertEqual(checkpoint.completed, 0)
            self.assertEqual(checkpoint.claimed_ids, set())

    def test_cancel_after_persistence_commits_cursor_before_progress_callback(self):
        class ScanCancelled(Exception):
            pass

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grid = GridConfig(
                first_x=8,
                last_x=24,
                first_y=20,
                row_spacing=20,
                columns=2,
                visible_rows=1,
                slot_width=4,
                slot_height=4,
            )
            checkpoint_path = root / "checkpoint.json"
            checkpoint = ScanCheckpoint.open(
                checkpoint_path,
                database=root / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=2,
                end_column=2,
                columns=2,
                visible_rows=1,
            )
            workflow = _FakeFastWorkflow(root, grid)

            def cancel_on_second_item(update):
                if (
                    update.get("completed") == 2
                    and update.get("row") == 1
                    and update.get("column") == 2
                ):
                    raise ScanCancelled()

            scanner = FastEquipmentScanner(
                workflow,
                workflow.swipe,
                grid,
                scroll_settle_delay=0,
                progress_callback=cancel_on_second_item,
            )
            with self.assertRaises(ScanCancelled):
                scanner.scan_with_checkpoint(checkpoint)

            saved = ScanCheckpoint.load(checkpoint_path)
            self.assertEqual((saved.next_row, saved.next_column), (2, 1))
            self.assertEqual(saved.completed, 2)
            self.assertEqual(
                saved.claimed_ids,
                {"persisted-r1c1", "persisted-r1c2"},
            )

            # Resume must not click row 1 again, and a pending row change must
            # advance the visible window before row 2 is processed.
            resumed_workflow = _FakeFastWorkflow(root, grid)
            resumed = FastEquipmentScanner(
                resumed_workflow,
                resumed_workflow.swipe,
                grid,
                scroll_settle_delay=0,
            )
            records = resumed.scan_with_checkpoint(saved)
            self.assertEqual(
                resumed_workflow.recognized,
                [(2, 1), (2, 2)],
            )
            self.assertEqual(len(records), 2)
            self.assertTrue(saved.is_complete)
            self.assertEqual(saved.completed, 4)
            self.assertEqual(saved.screen_top_row, 2)

    def test_scan_rejects_cursor_mismatch_instead_of_silently_skipping(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grid = GridConfig(
                first_x=8,
                last_x=24,
                first_y=20,
                row_spacing=20,
                columns=2,
                visible_rows=1,
                slot_width=4,
                slot_height=4,
            )
            checkpoint = ScanCheckpoint.open(
                root / "checkpoint.json",
                database=root / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=2,
                columns=2,
                visible_rows=1,
            )
            workflow = _FakeFastWorkflow(root, grid)
            original = workflow.capture_item

            def wrong_position(row, column, x, y, **kwargs):
                captured = original(row, column, x, y, **kwargs)
                captured["column"] = 2
                return captured

            workflow.capture_item = wrong_position
            scanner = FastEquipmentScanner(
                workflow,
                workflow.swipe,
                grid,
                scroll_settle_delay=0,
            )
            with self.assertRaisesRegex(WorkflowError, "cursor mismatch"):
                scanner.scan_with_checkpoint(checkpoint)
            saved = ScanCheckpoint.load(checkpoint.path)
            self.assertEqual(saved.completed, 0)

    def test_view_alignment_allows_pending_row_after_failed_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            grid = GridConfig(
                first_x=8,
                last_x=24,
                first_y=20,
                row_spacing=20,
                columns=2,
                visible_rows=4,
                slot_width=4,
                slot_height=4,
            )
            checkpoint = ScanCheckpoint.open(
                root / "checkpoint.json",
                database=root / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=5,
                end_column=1,
                columns=2,
                visible_rows=4,
            )
            checkpoint.commit_record(
                next_row=5,
                next_column=1,
                completed=8,
                item_id="last-visible",
                last_selected_screen_row=3,
                last_selected_column=2,
            )
            checkpoint.finish_scroll()
            workflow = _FakeFastWorkflow(root, grid)
            scanner = FastEquipmentScanner(workflow, workflow.swipe, grid)
            scanner._selected_screen_row_for_column = Mock(side_effect=[3, 2, 1])

            # Row 3 is the uncommitted next item left selected by a failed OCR;
            # row 2 is the last committed item. Both are valid resume states.
            scanner._verify_checkpoint_view_alignment(checkpoint)
            scanner._verify_checkpoint_view_alignment(checkpoint)
            with self.assertRaisesRegex(WorkflowError, "view moved"):
                scanner._verify_checkpoint_view_alignment(checkpoint)

    def test_default_checkpoint_path_is_stable_for_same_scope(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "equipment.db"
            first = default_checkpoint_path(database, 1, 0, 2, 8, directory=directory)
            second = default_checkpoint_path(database, 1, 0, 2, 8, directory=directory)
            different = default_checkpoint_path(database, 1, 0, 3, 1, directory=directory)
            self.assertEqual(first, second)
            self.assertNotEqual(first, different)


class ResilientScanTests(unittest.TestCase):
    def test_retry_rebuilds_scanner_and_preserves_checkpoint_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = ScanCheckpoint.open(
                Path(directory) / "checkpoint.json",
                database=Path(directory) / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=3,
                columns=3,
                visible_rows=1,
            )
            attempts = []
            retries = []
            closed = []

            class FlakyScanner:
                def close(self):
                    closed.append(True)

                def scan_with_checkpoint(self, state):
                    attempts.append(state.completed)
                    if len(attempts) == 1:
                        state.completed = 1
                        state.next_row = 1
                        state.next_column = 2
                        state.claimed_ids.add("first")
                        state.save()
                        raise RuntimeError("device disconnected")
                    state.completed = 3
                    state.next_row = None
                    state.next_column = None
                    state.status = "completed"
                    state.save()
                    return [{"row": 1, "column": 2}, {"row": 1, "column": 3}]

            records = run_resilient_scan(
                FlakyScanner,
                checkpoint,
                max_retries=2,
                retry_delay=0,
                on_retry=lambda error, attempt: retries.append((str(error), attempt)),
            )
            self.assertEqual(attempts, [0, 1])
            self.assertEqual(retries, [("device disconnected", 1)])
            self.assertEqual(checkpoint.completed, 3)
            self.assertEqual(len(records), 2)
            self.assertEqual(len(closed), 2)

    def test_repeated_failures_without_progress_use_backoff_then_abort(self):
        with tempfile.TemporaryDirectory() as directory:
            checkpoint = ScanCheckpoint.open(
                Path(directory) / "checkpoint.json",
                database=Path(directory) / "equipment.db",
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=2,
                columns=2,
                visible_rows=1,
            )
            calls = []

            def failing_factory():
                calls.append(True)
                raise RuntimeError("still disconnected")

            with patch("run_equipment_scan.time.sleep") as sleep:
                with self.assertRaisesRegex(RuntimeError, "still disconnected"):
                    run_resilient_scan(
                        failing_factory,
                        checkpoint,
                        max_retries=2,
                        retry_delay=1,
                        max_retry_delay=8,
                    )
            self.assertEqual(len(calls), 3)
            self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, 2])


if __name__ == "__main__":
    unittest.main()
