"""Device-side equipment clicking and detail OCR workflow primitives."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Protocol, Sequence

from PIL import Image, ImageEnhance, ImageOps, ImageStat

from screen_capture import _run

if TYPE_CHECKING:
    from equipment_regions import FineEquipmentRecognizer


class WorkflowError(RuntimeError):
    """Raised when a click cannot be verified or OCR cannot run."""


@dataclass(frozen=True)
class Region:
    left: int
    top: int
    right: int
    bottom: int

    def crop(self, image: Image.Image) -> Image.Image:
        return image.crop((self.left, self.top, self.right + 1, self.bottom + 1))


# Calibrated from screen_20260825_122242_383 拷贝.jpg at 2720x1260.
DEFAULT_DETAIL_REGION = Region(2007, 238, 2567, 1133)
DEFAULT_EQUIPMENT_COUNT_REGION = Region(1693, 162, 1985, 230)


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float | None = None


class OcrEngine(Protocol):
    def recognize(self, image_path: Path) -> OcrResult: ...


class HdcController:
    """Injects input on the phone through HDC, never through the Windows cursor."""

    def __init__(self, hdc: str, serial: str):
        self.hdc = hdc
        self.serial = serial

    def _input(self, *args: str, attempts: int = 4, retry_delay: float = 0.35) -> None:
        if attempts < 1:
            raise ValueError("attempts must be at least 1")
        if retry_delay < 0:
            raise ValueError("retry_delay must be non-negative")
        last_error: WorkflowError | None = None
        for attempt in range(1, attempts + 1):
            try:
                result = _run((self.hdc, "-t", self.serial, "shell", "uitest", "uiInput", *args), timeout=15)
                if result.returncode == 0:
                    return
                last_error = WorkflowError(
                    result.stderr.strip() or result.stdout.strip() or "HDC input failed"
                )
            except (OSError, subprocess.SubprocessError) as error:
                last_error = WorkflowError(str(error) or "HDC input failed")
            if attempt < attempts:
                time.sleep(retry_delay)
        assert last_error is not None
        raise last_error

    def click(self, x: int, y: int) -> None:
        self._input("click", str(x), str(y))

    def swipe(self, start: tuple[int, int], end: tuple[int, int], velocity: int = 600) -> None:
        # HDC exposes drag as the explicit press-move-release gesture. The
        # post-drag hold is handled by the scanner before result validation.
        self._input("drag", str(start[0]), str(start[1]), str(end[0]), str(end[1]), str(velocity))


def _small_gray(image: Image.Image, size: tuple[int, int] = (64, 64)) -> list[int]:
    gray = ImageOps.grayscale(image).resize(size)
    return list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())


def mean_difference(first: Image.Image, second: Image.Image) -> float:
    """Return the average grayscale difference on two detail crops."""
    a = _small_gray(first)
    b = _small_gray(second)
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def changed(before: Image.Image, after: Image.Image, threshold: float = 0.1) -> bool:
    return mean_difference(before, after) >= threshold


def stable(first: Image.Image, second: Image.Image, threshold: float = 2.0) -> bool:
    return mean_difference(first, second) <= threshold


class TesseractOcr:
    """OCR adapter for a separately installed tesseract executable."""

    def __init__(self, executable: str | None = None, languages: str = "chi_sim+eng"):
        self.executable = executable or shutil.which("tesseract")
        if not self.executable:
            raise WorkflowError("Tesseract is not installed or not on PATH.")
        self.languages = languages

    def recognize(self, image_path: Path) -> OcrResult:
        result = _run((self.executable, str(image_path), "stdout", "--psm", "6", "-l", self.languages), timeout=30)
        if result.returncode != 0:
            raise WorkflowError(result.stderr.strip() or "Tesseract OCR failed")
        return OcrResult(result.stdout.strip())


class PaddleOcrV5Mobile:
    """PP-OCRv5 Mobile adapter for PaddleOCR 3.x."""

    def __init__(
        self,
        cache_dir: Path = Path(".paddle_home"),
        languages: str = "ch",
        *,
        recycle_every_calls: int = 0,
    ):
        if recycle_every_calls < 0:
            raise ValueError("recycle_every_calls must be non-negative")
        cache_dir = cache_dir.resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        # Paddle's legacy dataset cache follows USERPROFILE on Windows.
        os.environ["USERPROFILE"] = str(cache_dir)
        os.environ["HOME"] = str(cache_dir)
        self.languages = languages
        self.recycle_every_calls = int(recycle_every_calls)
        self._predict_calls = 0
        self.reset_count = 0
        self.pipeline = None
        self._initialize_pipeline()

    def _initialize_pipeline(self) -> None:
        try:
            from paddleocr import PaddleOCR
        except ImportError as exc:
            raise WorkflowError("PaddleOCR is not installed in the EAIA environment.") from exc
        try:
            self.pipeline = PaddleOCR(
                lang=self.languages,
                ocr_version="PP-OCRv5",
                text_detection_model_name="PP-OCRv5_mobile_det",
                text_recognition_model_name="PP-OCRv5_mobile_rec",
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                device="cpu",
                # The current EAIA Paddle 3.3.1 + PP-OCRv5 combination raises
                # a PIR/oneDNN runtime error when this is enabled.
                enable_mkldnn=False,
            )
        except Exception as exc:
            raise WorkflowError(f"Unable to initialize PP-OCRv5 Mobile: {exc}") from exc

    def _reset_pipeline(self) -> None:
        import gc

        old_pipeline = self.pipeline
        self.pipeline = None
        try:
            self._initialize_pipeline()
        except Exception:
            self.pipeline = old_pipeline
            raise
        old_pipeline = None
        self.reset_count = getattr(self, "reset_count", 0) + 1
        gc.collect()

    @staticmethod
    def _result_data(result: object) -> dict:
        if isinstance(result, dict):
            return result
        data = getattr(result, "json", None)
        if callable(data):
            data = data()
        if isinstance(data, str):
            return json.loads(data)
        return data if isinstance(data, dict) else {}

    def recognize(self, image_path: Path) -> OcrResult:
        return self.recognize_many([image_path])[0]

    def recognize_many(self, image_paths: Sequence[Path]) -> list[OcrResult]:
        return self._predict([str(path) for path in image_paths])

    def recognize_images(self, images: Sequence[Image.Image]) -> list[OcrResult]:
        import numpy as np

        return self._predict([np.asarray(image.convert("RGB"))[:, :, ::-1].copy() for image in images])

    def _maybe_recycle_pipeline(self) -> None:
        recycle_every = int(getattr(self, "recycle_every_calls", 0) or 0)
        if recycle_every <= 0:
            return
        calls = int(getattr(self, "_predict_calls", 0))
        if calls < recycle_every:
            return
        try:
            self._reset_pipeline()
        except Exception:
            self._predict_calls = 0
            return
        self._predict_calls = 0

    def _predict(self, inputs: Sequence) -> list[OcrResult]:
        if not inputs:
            return []
        self._maybe_recycle_pipeline()
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                predictions = self.pipeline.predict(list(inputs))
                results: list[OcrResult] = []
                for prediction in predictions:
                    data = self._result_data(prediction)
                    if isinstance(data.get("res"), dict):
                        data = data["res"]
                    texts = [str(value) for value in data.get("rec_texts", [])]
                    scores = [float(value) for value in data.get("rec_scores", [])]
                    confidence = sum(scores) / len(scores) if scores else None
                    results.append(OcrResult("\n".join(texts), confidence))
                if len(results) != len(inputs):
                    raise WorkflowError(
                        f"PaddleOCR returned {len(results)} results for {len(inputs)} images"
                    )
                self._predict_calls = int(getattr(self, "_predict_calls", 0)) + 1
                return results
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    try:
                        self._reset_pipeline()
                    except Exception as reset_error:
                        # Keep the previous pipeline available for one final
                        # attempt. A transient native reset failure should not
                        # discard a pipeline that can still serve this request.
                        last_error = WorkflowError(
                            f"{exc}; reinitialization failed: {reset_error}"
                        )
                    else:
                        self._predict_calls = 0
        raise WorkflowError(f"PP-OCRv5 Mobile inference failed after retry: {last_error}") from last_error


class EquipmentWorkflow:
    def __init__(
        self,
        capture: Callable[[], Path],
        click: Callable[[int, int], None],
        ocr: OcrEngine,
        detail_region: Region,
        output_dir: Path,
        poll_interval: float = 0.12,
        timeout: float = 3.0,
        fine_recognizer: "FineEquipmentRecognizer | None" = None,
        persistence: Callable[[dict, Path], None] | None = None,
        # Preserve the strict low-level behavior for direct callers. The HDC
        # builders opt out because the image-difference gate is sufficient.
        verify_baseline_ocr: bool = True,
        enable_coarse_ocr: bool = True,
    ):
        self.capture = capture
        self.click = click
        self.ocr = ocr
        self.detail_region = detail_region
        self.output_dir = output_dir
        self.poll_interval = poll_interval
        self.timeout = timeout
        self.fine_recognizer = fine_recognizer
        self.persistence = persistence
        self.verify_baseline_ocr = verify_baseline_ocr
        self.enable_coarse_ocr = enable_coarse_ocr

    def capture_item(self, row: int, column: int, x: int, y: int, allow_unchanged: bool = False) -> dict:
        """Switch to one item and save a stable detail screenshot without OCR."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        before_path = self.capture()
        before = Image.open(before_path).convert("RGB")
        baseline_result = None
        # The image-difference gate already verifies that the selected detail
        # panel changed. OCRing the old panel adds a full model invocation per
        # item and does not contribute to the final recognition result.
        if not allow_unchanged and self.verify_baseline_ocr:
            baseline_path = self._save_ocr_crop(before, f"baseline_r{row:03d}_c{column:02d}")
            baseline_result = self.ocr.recognize(baseline_path)
        self.click(x, y)

        deadline = time.monotonic() + self.timeout
        previous = None
        final_path = None
        changed_seen = False
        stable_count = 0
        while time.monotonic() < deadline:
            time.sleep(self.poll_interval)
            current_path = self.capture()
            current = Image.open(current_path).convert("RGB")
            current_detail = self.detail_region.crop(current)
            if not changed_seen:
                changed_seen = changed(self.detail_region.crop(before), current_detail)
            elif previous is not None and stable(previous, current_detail):
                stable_count += 1
                # Two consecutive frames (previous and current) are enough;
                # requiring a third frame can exceed the HDC round-trip time.
                if stable_count >= 1:
                    final_path = current_path
                    break
            else:
                stable_count = 0
            previous = current_detail

        if not changed_seen and allow_unchanged:
            # The tapped item was already selected, so its detail panel is the baseline.
            changed_seen = True
            final_path = before_path
        if not changed_seen:
            raise WorkflowError(f"Detail panel did not change after clicking row={row}, column={column}")
        if final_path is None:
            raise WorkflowError(f"Detail panel did not become stable after clicking row={row}, column={column}")

        stem = f"item_r{row:03d}_c{column:02d}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')[:-3]}"
        return {
            "row": row,
            "column": column,
            "click": {"x": x, "y": y},
            "final_path": final_path,
            "baseline_result": baseline_result,
            "stem": stem,
        }

    def recognize_captured_item(self, captured: dict) -> dict:
        """Run OCR and persistence for a screenshot captured by the producer."""
        final_path = captured["final_path"]
        row = captured["row"]
        column = captured["column"]
        stem = captured["stem"]
        baseline_result = captured["baseline_result"]
        crop_path = None
        result = OcrResult("")
        if self.enable_coarse_ocr:
            with Image.open(final_path) as image:
                final_image = image.convert("RGB")
            crop_path = self._save_ocr_crop(final_image, stem)
            result = self.ocr.recognize(crop_path)
        if baseline_result is not None and self._normalize_text(baseline_result.text) == self._normalize_text(result.text):
            raise WorkflowError(f"Detail image changed but OCR text did not change after row={row}, column={column}")
        record = {
            "row": row,
            "column": column,
            "click": captured["click"],
            "detail_region": self.detail_region.__dict__,
            "screenshot": str(final_path.resolve()),
            "ocr_crop": str(crop_path.resolve()) if crop_path is not None else None,
            "ocr_text": result.text,
            "ocr_confidence": result.confidence,
            "baseline_ocr_text": baseline_result.text if baseline_result is not None else None,
            }
        if self.fine_recognizer is not None:
            record["fine_detail"] = self.fine_recognizer.recognize(final_path, stem)
            if self.persistence is not None:
                self.persistence(record["fine_detail"], final_path)
        if not getattr(self, "defer_result_log", False):
            self.write_result_log(record)
        return record

    def write_result_log(self, record: dict) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        with (self.output_dir / "ocr_results.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")

    def process_item(self, row: int, column: int, x: int, y: int, allow_unchanged: bool = False) -> dict:
        captured = self.capture_item(row, column, x, y, allow_unchanged)
        return self.recognize_captured_item(captured)


    def _save_ocr_crop(self, image: Image.Image, stem: str) -> Path:
        crop = self.detail_region.crop(image)
        crop = ImageEnhance.Contrast(ImageOps.grayscale(crop)).enhance(1.8)
        crop = crop.resize((crop.width * 2, crop.height * 2))
        path = self.output_dir / f"{stem}.png"
        crop.save(path)
        return path

    @staticmethod
    def _normalize_text(text: str) -> str:
        return "".join(text.split()).lower()


@dataclass(frozen=True)
class GridConfig:
    """Screen coordinates calibrated from the marked equipment grid."""

    first_x: int = 453
    last_x: int = 1843
    first_y: int = 363
    row_spacing: int = 231
    columns: int = 8
    visible_rows: int = 4
    # The device viewport exposes a partial row at each edge plus four usable
    # row centers. Advance one row at a time and keep three rows overlapped so
    # the final partial row is also scanned.
    overlap_rows: int = 3
    swipe_start: tuple[int, int] = (1200, 950)
    # Calibrated on the device: one equipment row per drag.
    swipe_end: tuple[int, int] = (1200, 754)
    swipe_velocity: int = 200
    slot_width: int = 164
    slot_height: int = 205

    @property
    def x_centers(self) -> tuple[int, ...]:
        step = (self.last_x - self.first_x) / (self.columns - 1)
        return tuple(round(self.first_x + column * step) for column in range(self.columns))

    @property
    def y_centers(self) -> tuple[int, ...]:
        return tuple(self.first_y + row * self.row_spacing for row in range(self.visible_rows))


class EquipmentScanner:
    """Scan all rows by processing new rows after overlapping device-side swipes."""

    def __init__(self, workflow: EquipmentWorkflow, swipe: Callable[[tuple[int, int], tuple[int, int], int], None], grid: GridConfig = GridConfig(), *, count_ocr: OcrEngine | None = None, count_region: Region = DEFAULT_EQUIPMENT_COUNT_REGION, progress_callback: Callable[[dict], None] | None = None):
        self.workflow = workflow
        self.swipe = swipe
        self.grid = grid
        self.count_ocr = count_ocr
        self.count_region = count_region
        self.equipment_count: int | None = None
        self.progress_callback = progress_callback
        self._progress_completed = 0

    def close(self) -> None:
        """Release any per-scan capture resource held by the scanner."""
        session = getattr(self, "capture_session", None)
        closer = getattr(session, "close", None)
        if callable(closer):
            closer()

    def _report_progress(self, **values: object) -> None:
        if self.progress_callback is not None:
            self.progress_callback({"equipment_count": self.equipment_count, **values})

    def _commit_record(
        self,
        record: dict,
        record_callback: Callable[[dict, dict | None], None] | None = None,
        persisted_result: dict | None = None,
    ) -> None:
        self._progress_completed += 1
        if record_callback is not None:
            # Commit the resumable cursor before progress callbacks run. A
            # progress callback may cancel the scan; advancing the checkpoint
            # first prevents the just-persisted item from being scanned twice.
            record_callback(record, persisted_result)
        self._report_progress(
            status="scanning",
            completed=self._progress_completed,
            row=record.get("row"),
            column=record.get("column"),
        )

    def _report_record(self, record: dict) -> None:
        self._commit_record(record)

    @staticmethod
    def _parse_equipment_count(text: str) -> int:
        match = re.search(r"(\d+)\s*/\s*\d+", text or "")
        if not match:
            raise WorkflowError(f"Unable to recognize equipment count m/n: {text!r}")
        return int(match.group(1))

    @staticmethod
    def _equipment_signature(record: dict) -> str:
        """Return a stable identity for a recognized equipment detail."""
        detail = record.get("fine_detail", record)

        def clean(value):
            if isinstance(value, dict):
                return {
                    key: clean(item)
                    for key, item in value.items()
                    if key not in {"item_id", "confidence", "region"}
                }
            if isinstance(value, list):
                return [clean(item) for item in value]
            return value

        return json.dumps(clean(detail), ensure_ascii=False, sort_keys=True)

    def _read_equipment_count(self, image_path: Path) -> int | None:
        if self.count_ocr is None:
            return None
        roi_path = Path(image_path).parent / "equipment_count_roi.png"
        self.count_region.crop(Image.open(image_path).convert("RGB")).save(roi_path)
        result = self.count_ocr.recognize(roi_path)
        return self._parse_equipment_count(result.text)

    def _slot_luma(self, image: Image.Image, x: int, y: int) -> float:
        half_width = self.grid.slot_width // 2
        half_height = self.grid.slot_height // 2
        crop = image.crop((x - half_width, y - half_height, x + half_width, y + half_height))
        mean = ImageStat.Stat(crop).mean
        # Inventory tile colors vary by quality: red tiles have a much lower
        # RGB average than yellow tiles even when both are occupied. Use the
        # strongest channel so color changes do not turn a real tile into an
        # empty slot.
        return max(mean)

    def _grid_snapshot(self, image: Image.Image) -> Image.Image:
        """Build a comparison image from equipment tiles only.

        The surrounding inventory background can animate while the list is
        stationary, so it must not participate in drag-result validation.
        """
        snapshot = Image.new(
            "RGB",
            (
                self.grid.slot_width * self.grid.columns,
                self.grid.slot_height * self.grid.visible_rows,
            ),
        )
        for row, y in enumerate(self.grid.y_centers):
            for column, x in enumerate(self.grid.x_centers):
                half_width = self.grid.slot_width // 2
                half_height = self.grid.slot_height // 2
                crop = image.crop(
                    (x - half_width, y - half_height,
                     x + half_width, y + half_height)
                )
                snapshot.paste(
                    crop,
                    (column * self.grid.slot_width, row * self.grid.slot_height),
                )
        return snapshot

    def _row_occupied_columns(self, image: Image.Image, y: int, calibration: dict) -> list[int]:
        scores = [self._slot_luma(image, x, y) for x in self.grid.x_centers]
        ordered = sorted(scores)
        gaps = [ordered[index + 1] - ordered[index] for index in range(len(ordered) - 1)]
        span = ordered[-1] - ordered[0]
        split_index = max(range(len(gaps)), key=gaps.__getitem__) if gaps else 0
        split_gap = gaps[split_index] if gaps else 0.0

        if "item_level" not in calibration:
            # Use the first row as a reference, but do not assume that every slot
            # is occupied. A large gap separates item tiles from empty placeholders.
            if split_gap >= max(12.0, span * 0.35):
                boundary = (ordered[split_index] + ordered[split_index + 1]) / 2
                occupied = [column for column, score in enumerate(scores, 1) if score > boundary]
                occupied_scores = [score for score in scores if score > boundary]
                calibration["item_level"] = sum(occupied_scores) / len(occupied_scores)
                calibration["item_spread"] = max(occupied_scores) - min(occupied_scores)
                calibration["brightness_gap"] = split_gap
                return occupied

            # With no clear split, retain the old all-occupied behavior for a
            # uniformly filled row. Later rows can still be rejected as empty
            # when their brightness is substantially below this reference.
            calibration["item_level"] = sum(scores) / len(scores)
            calibration["item_spread"] = span
            return list(range(1, len(scores) + 1))

        # Establish a row-local split when the first row was uniformly filled.
        if "brightness_gap" not in calibration and split_gap >= max(12.0, span * 0.35):
            empty_level = ordered[split_index]
            occupied_level = ordered[split_index + 1]
            calibration["empty_level"] = empty_level
            calibration["brightness_gap"] = occupied_level - empty_level
            boundary = (empty_level + occupied_level) / 2
            return [column for column, score in enumerate(scores, 1) if score > boundary]

        if "brightness_gap" in calibration:
            boundary = calibration["item_level"] - calibration["brightness_gap"] / 2
            return [column for column, score in enumerate(scores, 1) if score > boundary]

        # A row with no split and uniformly low brightness is an empty row. This
        # prevents background placeholders from being clicked as equipment.
        empty_threshold = calibration["item_level"] - max(calibration["item_spread"], 12.0) * 1.5
        if max(scores) < empty_threshold:
            return []
        return list(range(1, len(scores) + 1))

    def _slot_selected(self, image: Image.Image, x: int, y: int) -> bool:
        half_width = self.grid.slot_width // 2
        half_height = self.grid.slot_height // 2
        top = y - half_height
        left = max(0, x - half_width + 22)
        right = min(image.width, x + half_width - 35)
        for yy in range(max(0, top - 14), min(top + 5, image.height)):
            gold_pixels = 0
            for xx in range(left, right):
                red, green, blue = image.getpixel((xx, yy))
                if red > 205 and green > 165 and red >= green and red - blue > 28:
                    gold_pixels += 1
            if right > left and gold_pixels >= (right - left) * 0.7:
                return True
        return False

    def _normalize_occupied_rows(
        self, occupied_by_row: dict[int, list[int]]
    ) -> dict[int, list[int]]:
        """Treat every row before the last occupied row as fully populated.

        Equipment is filled left-to-right by row. A dim trailing tile in an
        earlier row must not cause the scanner to skip it when a later row is
        visibly occupied.
        """
        occupied_rows = [row for row, columns in occupied_by_row.items() if columns]
        if not occupied_rows:
            return occupied_by_row
        last_occupied = max(occupied_rows)
        all_columns = list(range(1, len(self.grid.x_centers) + 1))
        for row in occupied_by_row:
            if occupied_by_row[row]:
                # The inventory is filled left-to-right. A dim tile can be
                # misclassified as empty, but a later tile cannot be occupied
                # while an earlier tile is genuinely empty.
                occupied_by_row[row] = list(range(1, max(occupied_by_row[row]) + 1))
            if row <= last_occupied and any(
                occupied_by_row[later_row]
                for later_row in occupied_by_row
                if later_row > row
            ):
                occupied_by_row[row] = all_columns.copy()
        return occupied_by_row

    def _process_rows(
        self,
        logical_start: int,
        screen_rows: Sequence[int],
        initial_column: int = 1,
        record_callback: Callable[[dict, dict | None], None] | None = None,
    ) -> tuple[list[dict], bool]:
        records = []
        reached_empty_row = False
        calibration: dict = {}
        threaded = hasattr(self.workflow, "capture_item") and hasattr(self.workflow, "recognize_captured_item")
        executor = ThreadPoolExecutor(max_workers=1) if threaded else None
        pending: list[Future] = []
        try:
            initial_path = self.workflow.capture()
            initial = Image.open(initial_path).convert("RGB")
            if self.equipment_count is not None:
                occupied_by_row = {
                    screen_row: list(range(1, self.grid.columns + 1))
                    for screen_row in screen_rows
                }
            else:
                occupied_by_row = self._normalize_occupied_rows({
                    screen_row: self._row_occupied_columns(
                        initial, self.grid.y_centers[screen_row], calibration
                    )
                    for screen_row in screen_rows
                })
            for screen_row in screen_rows:
                logical_row = logical_start + screen_row
                first_column = initial_column if screen_row == screen_rows[0] else 1
                current_path = self.workflow.capture()
                current = Image.open(current_path).convert("RGB")
                occupied_columns = occupied_by_row[screen_row]
                if self.equipment_count is not None:
                    expected = min(
                        self.grid.columns,
                        max(0, self.equipment_count - (logical_row - 1) * self.grid.columns),
                    )
                    if screen_row == screen_rows[0]:
                        expected = max(0, expected - first_column + 1)
                    occupied_columns = list(range(first_column, first_column + expected))
                if not occupied_columns:
                    reached_empty_row = True
                    break
                for column, x in enumerate(self.grid.x_centers, 1):
                    if column < first_column:
                        continue
                    if column not in occupied_columns:
                        continue
                    y = self.grid.y_centers[screen_row]
                    # Bounded scans are coordinate-driven. Never use tile
                    # colors to decide whether this position needs a click.
                    allow_unchanged = self.equipment_count is None and self._slot_selected(current, x, y)
                    if not threaded:
                        record = self.workflow.process_item(
                            logical_row, column, x, y, allow_unchanged=allow_unchanged,
                        )
                        records.append(record)
                        self._commit_record(record, record_callback)
                        continue
                    captured = self.workflow.capture_item(
                        logical_row, column, x, y, allow_unchanged=allow_unchanged,
                    )
                    pending.append(executor.submit(self.workflow.recognize_captured_item, captured))
                    # Keep at most two screenshots waiting behind the OCR worker.
                    if len(pending) >= 3:
                        record = pending.pop(0).result()
                        records.append(record)
                        self._commit_record(record, record_callback)
        finally:
            for future in pending:
                record = future.result()
                records.append(record)
                self._commit_record(record, record_callback)
            if executor is not None:
                executor.shutdown(wait=True)
        return records, reached_empty_row

    def _list_changed_after_swipe(self, before: Image.Image) -> bool:
        """Wait for the list to settle before deciding whether the swipe reached a new page."""
        before_grid = self._grid_snapshot(before)
        previous = None
        deadline = time.monotonic() + self.workflow.timeout
        while time.monotonic() < deadline:
            current_path = self.workflow.capture()
            current = Image.open(current_path).convert("RGB")
            current_grid = self._grid_snapshot(current)
            if previous is not None and stable(previous, current_grid):
                return changed(before_grid, current_grid)
            previous = current_grid
            time.sleep(self.workflow.poll_interval)
        return changed(before_grid, previous) if previous is not None else False

    def scan_until_bottom(
        self,
        max_scrolls: int = 100,
        resume_row: int = 1,
        resume_column: int = 0,
        end_row: int = 0,
        end_column: int = 0,
    ) -> list[dict]:
        if resume_row < 1 or resume_column < 0 or resume_column > self.grid.columns:
            raise ValueError("resume position must be a valid 1-based row and 0-8 column")
        if (end_row == 0) != (end_column == 0):
            raise ValueError("end row and column must both be zero or both be set")
        if end_row < 0 or end_column < 0 or end_column > self.grid.columns:
            raise ValueError("end position must be zero or a valid row and 1-8 column")
        if end_row and (end_row - 1) * self.grid.columns + end_column < (resume_row - 1) * self.grid.columns + resume_column + 1:
            raise ValueError("end position must not precede the start position")
        if self.grid.overlap_rows >= self.grid.visible_rows:
            raise ValueError("overlap_rows must be smaller than visible_rows")
        # The scan boundary is supplied by the user. Do not infer the item
        # count from OCR or tile colors.
        if end_row:
            requested_count = (end_row - 1) * self.grid.columns + end_column
            equipment_count = requested_count
        else:
            raise ValueError("end row and column are required; enter the last equipment position")
        self.equipment_count = equipment_count
        self._progress_completed = 0
        if resume_row == 1 and resume_column == 0:
            screen_start, logical_start, first_column, skipped = 0, 1, 1, 0
        else:
            screen_start = min(self.grid.visible_rows - 1, resume_row - 1)
            logical_start = resume_row - screen_start
            first_column = resume_column + 1
            skipped = (resume_row - 1) * self.grid.columns + resume_column
        remaining_count = max(0, equipment_count - skipped) if equipment_count is not None else None
        self._report_progress(status="scanning", completed=0, row=None, column=None, remaining_count=remaining_count)
        if equipment_count is not None and skipped >= equipment_count:
            return [], False
        records, reached_empty_row = self._process_rows(logical_start, range(screen_start, self.grid.visible_rows), first_column)
        if equipment_count is not None:
            total_rows = math.ceil(equipment_count / self.grid.columns)
            rows_after_initial = max(0, total_rows - (logical_start + self.grid.visible_rows - 1))
            for _ in range(min(rows_after_initial, max_scrolls)):
                before_path = self.workflow.capture()
                before = Image.open(before_path).convert("RGB")
                self.swipe(self.grid.swipe_start, self.grid.swipe_end, self.grid.swipe_velocity)
                # The equipment count, rather than a background-sensitive
                # bottom-of-list heuristic, determines the exact swipe count.
                if not self._list_changed_after_swipe(before):
                    raise WorkflowError(f"Equipment grid did not move after swiping at row {logical_start}")
                logical_start += self.grid.visible_rows - self.grid.overlap_rows
                new_records, _ = self._process_rows(logical_start, range(self.grid.overlap_rows, self.grid.visible_rows))
                records.extend(new_records)
            if len(records) != remaining_count:
                raise WorkflowError(f"Scanned {len(records)} of {remaining_count} requested equipment positions")
            return records
        if reached_empty_row:
            return records
        logical_start = 1
        for _ in range(max_scrolls):
            before_path = self.workflow.capture()
            before = Image.open(before_path).convert("RGB")
            self.swipe(self.grid.swipe_start, self.grid.swipe_end, self.grid.swipe_velocity)
            if not self._list_changed_after_swipe(before):
                break
            logical_start += self.grid.visible_rows - self.grid.overlap_rows
            new_records, reached_empty_row = self._process_rows(logical_start, range(self.grid.overlap_rows, self.grid.visible_rows))
            records.extend(new_records)
            if reached_empty_row:
                break
        return records


    def _checkpoint_grid_signature(self, image: Image.Image) -> list[int]:
        return _small_gray(self._grid_snapshot(image), (32, 16))

    @staticmethod
    def _checkpoint_signature_difference(first: Sequence[int], second: Sequence[int]) -> float:
        if not first or not second or len(first) != len(second):
            return float("inf")
        return sum(abs(a - b) for a, b in zip(first, second)) / len(first)

    def _selected_screen_row_for_column(self, image: Image.Image, column: int) -> int | None:
        """Locate the gold selection frame for a column, tolerating small scroll offsets."""
        if column < 1 or column > self.grid.columns:
            return None
        x = self.grid.x_centers[column - 1]
        half_width = self.grid.slot_width // 2
        half_height = self.grid.slot_height // 2
        left = max(0, x - half_width + 22)
        right = min(image.width, x + half_width - 35)
        width = right - left
        if width <= 0:
            return None
        best_score = 0
        best_row = None
        for row, y in enumerate(self.grid.y_centers):
            expected_top = y - half_height
            local_best = 0
            for yy in range(max(0, expected_top - 22), min(image.height, expected_top + 23)):
                gold_pixels = 0
                for xx in range(left, right):
                    red, green, blue = image.getpixel((xx, yy))
                    if red > 205 and green > 165 and red >= green and red - blue > 28:
                        gold_pixels += 1
                local_best = max(local_best, gold_pixels)
            if local_best >= width * 0.7 and local_best > best_score:
                best_score = local_best
                best_row = row
        return best_row

    def _resolve_pending_checkpoint_scroll(self, checkpoint) -> None:
        """Determine whether an interrupted swipe already advanced the list."""
        if not checkpoint.swipe_pending:
            return
        current_path = self.workflow.capture()
        with Image.open(current_path) as source:
            image = source.convert("RGB")
        moved = None
        detected = None
        previous_selected_row = checkpoint.last_selected_screen_row
        if checkpoint.last_selected_column is not None and checkpoint.last_selected_screen_row is not None:
            detected = self._selected_screen_row_for_column(image, int(checkpoint.last_selected_column))
            if detected == int(checkpoint.last_selected_screen_row) - 1:
                moved = True
            elif detected == int(checkpoint.last_selected_screen_row):
                moved = False
            elif detected is not None:
                raise WorkflowError(
                    f"Unexpected inventory scroll: selected row moved from "
                    f"{checkpoint.last_selected_screen_row} to {detected}"
                )
        if moved is None:
            if checkpoint.grid_signature:
                current_signature = self._checkpoint_grid_signature(image)
                moved = self._checkpoint_signature_difference(
                    checkpoint.grid_signature, current_signature
                ) >= 3.0
            else:
                moved = False
        if moved:
            checkpoint.screen_top_row += 1
            if detected is not None:
                checkpoint.last_selected_screen_row = detected
            elif previous_selected_row is not None and int(previous_selected_row) > 0:
                checkpoint.last_selected_screen_row = int(previous_selected_row) - 1
            else:
                checkpoint.last_selected_screen_row = None
        checkpoint.swipe_pending = False
        checkpoint.grid_signature = None
        checkpoint.save()

    def _verify_checkpoint_view_alignment(self, checkpoint) -> None:
        """Refuse to resume if the phone's inventory was moved between runs."""
        if (
            checkpoint.swipe_pending
            or checkpoint.last_selected_column is None
            or checkpoint.last_selected_screen_row is None
        ):
            return
        current_path = self.workflow.capture()
        with Image.open(current_path) as source:
            image = source.convert("RGB")
        detected = self._selected_screen_row_for_column(
            image, int(checkpoint.last_selected_column)
        )
        expected_rows = {int(checkpoint.last_selected_screen_row)}
        if checkpoint.next_row is not None and checkpoint.next_column is not None:
            # A failed click may leave the newly selected item highlighted even
            # though its OCR/persistence never completed, so either the last
            # committed row or the pending cursor row is a valid selection.
            pending_screen_row = int(checkpoint.next_row) - int(checkpoint.screen_top_row)
            if 0 <= pending_screen_row < self.grid.visible_rows:
                expected_rows.add(pending_screen_row)
        if detected is not None and detected not in expected_rows:
            raise WorkflowError(
                f"Phone inventory view moved while the scan was paused: selected row "
                f"{detected}, expected one of {sorted(expected_rows)}"
            )

    def _checkpoint_scroll(self, checkpoint) -> None:
        before_path = self.workflow.capture()
        with Image.open(before_path) as source:
            before = source.convert("RGB")
        checkpoint.mark_scroll_pending(self._checkpoint_grid_signature(before))
        self.swipe(self.grid.swipe_start, self.grid.swipe_end, self.grid.swipe_velocity)
        if not self._list_changed_after_swipe(before):
            # Keep swipe_pending set. A retry can inspect the selection frame to
            # discover whether the swipe actually completed after the capture.
            raise WorkflowError(
                f"Equipment grid did not move after swiping at row {checkpoint.next_row}"
            )
        checkpoint.finish_scroll()

    def scan_with_checkpoint(self, checkpoint) -> list[dict]:
        """Scan from a durable checkpoint, committing cursor state after every item."""
        if int(checkpoint.columns) != self.grid.columns:
            raise ValueError(
                f"checkpoint column count {checkpoint.columns} does not match grid {self.grid.columns}"
            )
        if int(checkpoint.visible_rows) != self.grid.visible_rows:
            raise ValueError(
                f"checkpoint visible row count {checkpoint.visible_rows} does not match grid "
                f"{self.grid.visible_rows}"
            )
        checkpoint.validate()
        total_count = (checkpoint.end_row - 1) * self.grid.columns + checkpoint.end_column
        self.equipment_count = total_count
        self._progress_completed = int(checkpoint.completed)
        if checkpoint.is_complete:
            return []
        self._report_progress(
            status="scanning",
            completed=self._progress_completed,
            row=None,
            column=None,
            remaining_count=max(0, checkpoint.session_total - self._progress_completed),
        )
        self._resolve_pending_checkpoint_scroll(checkpoint)
        self._verify_checkpoint_view_alignment(checkpoint)
        records: list[dict] = []

        def on_record(record: dict, persisted_result: dict | None) -> None:
            row = int(record["row"])
            column = int(record["column"])
            expected = (checkpoint.next_row, checkpoint.next_column)
            if expected != (row, column):
                raise WorkflowError(
                    f"Checkpoint cursor mismatch: expected row={expected[0]}, "
                    f"column={expected[1]}, got row={row}, column={column}"
                )
            row_last_column = checkpoint.end_column if row == checkpoint.end_row else self.grid.columns
            if column < row_last_column:
                next_row, next_column = row, column + 1
            elif row < checkpoint.end_row:
                next_row, next_column = row + 1, 1
            else:
                next_row, next_column = None, None
            status = "completed" if next_row is None else "running"
            fine_detail = record.get("fine_detail")
            persisted_item_id = (
                persisted_result.get("item_id")
                if isinstance(persisted_result, dict)
                else (fine_detail or {}).get("item_id") if isinstance(fine_detail, dict) else None
            )
            checkpoint.commit_record(
                next_row=next_row,
                next_column=next_column,
                completed=int(self._progress_completed),
                item_id=persisted_item_id,
                last_selected_screen_row=row - int(checkpoint.screen_top_row),
                last_selected_column=column,
                status=status,
            )

        while not checkpoint.is_complete:
            next_row = int(checkpoint.next_row)
            next_column = int(checkpoint.next_column)
            visible_start = int(checkpoint.screen_top_row)
            visible_end = visible_start + self.grid.visible_rows - 1
            if next_row < visible_start:
                raise WorkflowError(
                    f"Checkpoint row {next_row} is above the visible inventory window "
                    f"({visible_start}-{visible_end}); the phone view was moved"
                )
            if next_row > visible_end:
                self._checkpoint_scroll(checkpoint)
                continue

            screen_row = next_row - visible_start
            last_visible_row = min(self.grid.visible_rows - 1, checkpoint.end_row - visible_start)
            if screen_row > last_visible_row:
                raise WorkflowError(f"Checkpoint row {next_row} is outside the visible inventory window")
            row_last_column = checkpoint.end_column if next_row == checkpoint.end_row else self.grid.columns
            if next_column < 1 or next_column > row_last_column:
                raise WorkflowError(
                    f"Checkpoint column {next_column} is invalid for row {next_row} (last {row_last_column})"
                )
            screen_rows = range(screen_row, last_visible_row + 1)
            new_records, _ = self._process_rows(
                visible_start,
                screen_rows,
                next_column,
                record_callback=on_record,
            )
            if not new_records:
                raise WorkflowError(
                    f"Checkpoint scan produced no records at row={next_row}, column={next_column}"
                )
            records.extend(new_records)

        if checkpoint.status != "completed":
            checkpoint.status = "completed"
            checkpoint.save()
        return records


def build_hdc_workflow(
    hdc: str,
    serial: str,
    screen_dir: Path,
    ocr: OcrEngine,
    output_dir: Path,
    detail_region: Region = DEFAULT_DETAIL_REGION,
    fine_recognizer: "FineEquipmentRecognizer | None" = None,
    persistence: Callable[[dict, Path], None] | None = None,
    verify_baseline_ocr: bool = False,
    enable_coarse_ocr: bool = False,
) -> EquipmentWorkflow:
    """Build a workflow using HDC screenshots and device-side touch injection."""
    from screen_capture import capture_once

    controller = HdcController(hdc, serial)
    return EquipmentWorkflow(
        capture=lambda: capture_once(hdc, serial, screen_dir),
        click=controller.click,
        ocr=ocr,
        detail_region=detail_region,
        output_dir=output_dir,
        fine_recognizer=fine_recognizer,
        persistence=persistence,
        verify_baseline_ocr=verify_baseline_ocr,
        enable_coarse_ocr=enable_coarse_ocr,
    )


def build_hdc_scanner(
    hdc: str,
    serial: str,
    screen_dir: Path,
    ocr: OcrEngine,
    output_dir: Path,
    detail_region: Region = DEFAULT_DETAIL_REGION,
    grid: GridConfig = GridConfig(),
    fine_recognizer: "FineEquipmentRecognizer | None" = None,
    persistence: Callable[[dict, Path], None] | None = None,
    verify_baseline_ocr: bool = False,
    enable_coarse_ocr: bool = False,
) -> EquipmentScanner:
    """Build the full device-side equipment scanner."""
    workflow = build_hdc_workflow(
        hdc, serial, screen_dir, ocr, output_dir, detail_region, fine_recognizer,
        persistence, verify_baseline_ocr, enable_coarse_ocr,
    )
    controller = HdcController(hdc, serial)
    return EquipmentScanner(workflow, controller.swipe, grid)
