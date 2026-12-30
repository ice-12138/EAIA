"""Fast supervised equipment scanning for stable game UI frames.

This module keeps the existing HDC capture and PP-OCRv5 pipeline available as
fallbacks, but optimizes the normal path for the EAIA equipment screen:

* reuse the scanner's current screenshot instead of capturing a fresh baseline
  for every item;
* in supervised mode, accept one post-click frame when the detail panel changed,
  with one recovery frame if the first frame is too early;
* run PP-OCRv5 Mobile recognition directly on fixed fine-grained ROIs in memory,
  avoiding text detection and PNG round-trips on the common path;
* lazily fall back to the original detector+recognizer for low-confidence or
  domain-invalid fields;
* keep OCR on the worker thread while deferring SQLite persistence to the scanner
  thread, preserving SQLite's default same-thread safety contract.
"""

from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Sequence

from PIL import Image

from equipment_regions import SUB_FIELDS, FineEquipmentRecognizer, FineRegion
from equipment_workflow import (
    DEFAULT_EQUIPMENT_COUNT_REGION,
    DEFAULT_DETAIL_REGION,
    EquipmentScanner,
    EquipmentWorkflow,
    GridConfig,
    HdcController,
    OcrEngine,
    OcrResult,
    Region,
    WorkflowError,
    changed,
    stable,
)


class PaddleTextRecognitionV5Mobile:
    """Recognition-only PP-OCRv5 Mobile adapter for already localized text ROIs."""

    def __init__(
        self,
        cache_dir: Path = Path(".paddle_home"),
        *,
        model_name: str = "PP-OCRv5_mobile_rec",
        device: str = "cpu",
        batch_size: int = 10,
        recycle_every_calls: int = 0,
    ):
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if recycle_every_calls < 0:
            raise ValueError("recycle_every_calls must be non-negative")
        cache_dir = cache_dir.resolve()
        cache_dir.mkdir(parents=True, exist_ok=True)
        os.environ["USERPROFILE"] = str(cache_dir)
        os.environ["HOME"] = str(cache_dir)
        self.batch_size = batch_size
        self.model_name = model_name
        self.device = device
        self.recycle_every_calls = int(recycle_every_calls)
        self._predict_calls = 0
        self.reset_count = 0
        self.model = None
        self._initialize_model()

    def _initialize_model(self) -> None:
        try:
            from paddleocr import TextRecognition
        except ImportError as exc:
            raise WorkflowError("PaddleOCR is not installed in the EAIA environment.") from exc
        try:
            self.model = TextRecognition(model_name=self.model_name, device=self.device)
        except Exception as exc:
            raise WorkflowError(f"Unable to initialize {self.model_name}: {exc}") from exc

    def _reset_model(self) -> None:
        import gc

        old_model = self.model
        try:
            # _initialize_model assigns only after successful construction, so a
            # failed reset leaves the previous model available for recovery.
            self._initialize_model()
        except Exception:
            self.model = old_model
            raise
        old_model = None
        self.reset_count = getattr(self, "reset_count", 0) + 1
        gc.collect()

    @staticmethod
    def _result_data(result: object) -> dict:
        if isinstance(result, dict):
            data = result
        else:
            data = getattr(result, "json", None)
            if callable(data):
                data = data()
            if isinstance(data, str):
                data = json.loads(data)
        if not isinstance(data, dict):
            return {}
        nested = data.get("res")
        return nested if isinstance(nested, dict) else data

    def _maybe_recycle_model(self) -> None:
        recycle_every = int(getattr(self, "recycle_every_calls", 0) or 0)
        if recycle_every <= 0:
            return
        calls = int(getattr(self, "_predict_calls", 0))
        if calls < recycle_every:
            return
        try:
            self._reset_model()
        except Exception:
            # Keep serving from the previous model; the normal exception path
            # will attempt another reset if an inference actually fails. Retry
            # the periodic recycle after another full interval instead of
            # rebuilding a potentially large model before every next request.
            self._predict_calls = 0
            return
        self._predict_calls = 0

    def _predict(self, inputs: Sequence[object]) -> list[OcrResult]:
        if not inputs:
            return []
        self._maybe_recycle_model()
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                predictions = list(
                    self.model.predict(
                        input=list(inputs),
                        batch_size=min(self.batch_size, len(inputs)),
                    )
                )
                results = []
                for prediction in predictions:
                    data = self._result_data(prediction)
                    text = str(data.get("rec_text") or "")
                    score = data.get("rec_score")
                    confidence = float(score) if score is not None else None
                    results.append(OcrResult(text, confidence))
                if len(results) != len(inputs):
                    raise WorkflowError(
                        f"{self.model_name} returned {len(results)} results for {len(inputs)} inputs"
                    )
                self._predict_calls = int(getattr(self, "_predict_calls", 0)) + 1
                return results
            except Exception as exc:
                last_error = exc
                if attempt == 0:
                    try:
                        self._reset_model()
                    except Exception as reset_error:
                        # Reuse the still-valid previous model for the final
                        # attempt when rebuilding the native model fails.
                        last_error = WorkflowError(
                            f"{exc}; reinitialization failed: {reset_error}"
                        )
                    else:
                        self._predict_calls = 0
        raise WorkflowError(f"{self.model_name} inference failed after retry: {last_error}") from last_error

    @staticmethod
    def _to_ndarray(image: Image.Image):
        try:
            import numpy as np
        except ImportError as exc:
            raise WorkflowError("numpy is required for in-memory OCR.") from exc
        # PaddleOCR examples commonly consume OpenCV-style BGR arrays.
        rgb = np.asarray(image.convert("RGB"))
        return rgb[:, :, ::-1].copy()

    def recognize(self, image_path: Path) -> OcrResult:
        return self.recognize_many([image_path])[0]

    def recognize_many(self, image_paths: Sequence[Path]) -> list[OcrResult]:
        return self._predict([str(path) for path in image_paths])

    def recognize_image(self, image: Image.Image) -> OcrResult:
        return self.recognize_images([image])[0]

    def recognize_images(self, images: Sequence[Image.Image]) -> list[OcrResult]:
        return self._predict([self._to_ndarray(image) for image in images])


class FastFineEquipmentRecognizer(FineEquipmentRecognizer):
    """Use recognition-only OCR on fixed ROIs with lazy full-OCR fallback."""

    STAT_TERMS = (
        "攻击",
        "生命",
        "防御",
        "暴击",
        "攻速",
        "攻击速度",
        "怒气",
        "能量回复",
        "治疗",
    )
    SLOT_TERMS = ("武器", "护甲", "铠甲", "防具", "胸甲", "手镯", "手环", "项链", "戒指")
    QUALITY_TERMS = (
        "红色",
        "神话",
        "金色",
        "传奇",
        "传说",
        "紫色",
        "史诗",
        "蓝色",
        "稀有",
        "mythic",
        "legendary",
        "epic",
        "rare",
    )

    def __init__(
        self,
        ocr: PaddleTextRecognitionV5Mobile,
        regions: dict[str, dict[str, FineRegion]],
        output_dir: Path,
        *,
        fallback_factory: Callable[[], OcrEngine] | None = None,
        min_confidence: float = 0.55,
        save_debug_crops: bool = False,
        fallback_on_enhancement_level: bool = False,
    ):
        super().__init__(ocr=ocr, regions=regions, output_dir=output_dir, save_debug_crops=save_debug_crops)
        self.fallback_factory = fallback_factory
        self.min_confidence = min_confidence
        self.fallback_on_enhancement_level = fallback_on_enhancement_level
        self._fallback_ocr: OcrEngine | None = None

    def _fallback(self) -> OcrEngine | None:
        if self.fallback_factory is None:
            return None
        if self._fallback_ocr is None:
            self._fallback_ocr = self.fallback_factory()
        return self._fallback_ocr

    def _effect_ocr(self) -> OcrEngine | None:
        return self._fallback()

    @staticmethod
    def _has_number(text: str) -> bool:
        return bool(re.search(r"\d", text))

    def _field_valid(self, name: str, result: OcrResult) -> bool:
        text = result.text.strip()
        if result.confidence is not None and result.confidence < self.min_confidence:
            return False
        if name == "强化等级":
            return bool(re.fullmatch(r"[+＋]?\s*\d{1,2}", text))
        if name == "词条数值":
            return self._has_number(text)
        if name == "装备品质":
            # The fast ROI often recognizes only the generic suffix "装备".
            # Treat that as incomplete so the original full OCR can retry.
            return any(term in text for term in self.QUALITY_TERMS)
        if name == "装备部位":
            return any(term in text for term in self.SLOT_TERMS)
        if name == "主词条与数值":
            return self._has_number(text) and any(term in text for term in self.STAT_TERMS)
        if name == "套装名称":
            return bool(text)
        if name in SUB_FIELDS:
            if not text:
                return True
            return (
                "解锁" in text
                or self._has_number(text)
                or any(term in text for term in self.STAT_TERMS)
            )
        return bool(text)

    def _save_crop(self, image: Image.Image, region: FineRegion, stem: str) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        path = self.output_dir / f"{stem}_{region.name}.png"
        region.ocr_crop(image).save(path)
        return path

    def _fallback_field(
        self,
        image: Image.Image,
        region: FineRegion,
        stem: str,
        current: OcrResult,
    ) -> OcrResult:
        if region.name == "强化等级" and not getattr(
            self, "fallback_on_enhancement_level", False
        ):
            # Full detector+recognizer fallback was triggered for this field
            # on every item but still returned an empty value. Leave it blank
            # for review instead of paying the much larger full-OCR cost.
            return OcrResult("")
        fallback = self._fallback()
        if fallback is None:
            if self.save_debug_crops:
                self._save_crop(image, region, stem)
            return current
        path = self._save_crop(image, region, f"{stem}_fallback")
        result = fallback.recognize(path)
        if region.name == "强化等级":
            return result if self._field_valid(region.name, result) else OcrResult("")
        if result.text.strip():
            return result
        return current

    def _recognize_memory(self, image: Image.Image, regions: Sequence[FineRegion]) -> list[OcrResult]:
        crops = [region.ocr_crop(image) for region in regions]
        results = self.ocr.recognize_images(crops)
        if self.save_debug_crops:
            for region, crop in zip(regions, crops):
                self.output_dir.mkdir(parents=True, exist_ok=True)
                crop.save(self.output_dir / f"debug_{region.name}.png")
        return results

    def _recognize_fields(self, image: Image.Image, regions: list[FineRegion], stem: str) -> list[OcrResult]:
        results = self._recognize_memory(image, regions)
        return [
            result if self._field_valid(region.name, result) else self._fallback_field(image, region, stem, result)
            for region, result in zip(regions, results)
        ]

    def _recognize_exclusive_probe(self, image: Image.Image, stem: str) -> OcrResult:
        # The recognition-only model expects one line. The banner has the
        # target on top and the gold "专属" label beneath it.
        probe = self.regions["exclusive"]["专属标识"]
        split = (probe.top + probe.bottom) // 2
        label = FineRegion(probe.name, probe.left, split + 1, probe.right, probe.bottom)
        badge = self._recognize_memory(image, [label])[0]
        if "专属" not in badge.text:
            if "专" in badge.text or "属" in badge.text:
                return self._fallback_field(image, probe, stem, badge)
            return badge
        target = FineRegion("专属对象", probe.left, probe.top, probe.right, split)
        name = self._recognize_memory(image, [target])[0]
        combined = OcrResult(f"{name.text}\n{badge.text}", name.confidence)
        if not self._field_valid(target.name, name):
            return self._fallback_field(image, probe, stem, combined)
        return combined

    def recognize(self, screenshot: Path, item_id: str) -> dict:
        result = super().recognize(screenshot, item_id)
        result["ocr_mode"] = "recognition_only_with_lazy_fallback"
        return result


class FastEquipmentWorkflow(EquipmentWorkflow):
    """Optimistic supervised capture path with main-thread persistence."""

    def __init__(
        self,
        *args,
        settle_delay: float = 0.06,
        recovery_delay: float = 0.05,
        persistence: Callable[[dict, Path], dict | None] | None = None,
        defer_result_log: bool = False,
        **kwargs,
    ):
        # The parent OCR routine may run in the worker thread. Never let it call
        # the SQLite-backed persistence callback there; keep that callback here
        # and invoke it only after the Future is collected by the scanner thread.
        super().__init__(*args, persistence=None, **kwargs)
        if settle_delay < 0 or recovery_delay < 0:
            raise ValueError("settle delays must be non-negative")
        self.settle_delay = settle_delay
        self.recovery_delay = recovery_delay
        self.main_thread_persistence = persistence
        self.defer_result_log = defer_result_log

    def persist_record(self, record: dict) -> dict | None:
        """Persist one completed OCR record on the caller/scanner thread."""
        if self.main_thread_persistence is None:
            return
        fine_detail = record.get("fine_detail")
        screenshot = record.get("screenshot")
        if fine_detail is None or not screenshot:
            return
        return self.main_thread_persistence(fine_detail, Path(screenshot))

    def capture_item(
        self,
        row: int,
        column: int,
        x: int,
        y: int,
        allow_unchanged: bool = False,
        *,
        before_path: Path | None = None,
        before_image: Image.Image | None = None,
        selection_confirmed: Callable[[Image.Image], bool] | None = None,
    ) -> dict:
        """Capture one item using a reused baseline and normally one post-click frame."""
        self.output_dir.mkdir(parents=True, exist_ok=True)
        if before_path is None:
            before_path = self.capture()
        if before_image is None:
            before_image = Image.open(before_path).convert("RGB")
        before = before_image
        before_detail = self.detail_region.crop(before)
        stem = f"item_r{row:03d}_c{column:02d}_{time.time_ns()}"

        def switched(frame: Image.Image) -> bool:
            return (selection_confirmed is not None and selection_confirmed(frame)) or changed(
                before_detail, self.detail_region.crop(frame)
            )

        # The scanner has already verified the gold selection marker. Re-clicking the
        # currently selected tile cannot improve the detail panel and only forces an
        # unnecessary timeout/round-trip sequence.
        if allow_unchanged:
            return {
                "row": row,
                "column": column,
                "click": {"x": x, "y": y},
                "final_path": before_path,
                "baseline_result": None,
                "stem": stem,
                "fast_path": "reuse_selected",
            }

        click_y = y
        self.click(x, click_y)
        if self.settle_delay:
            time.sleep(self.settle_delay)
        final_path = self.capture()
        current = Image.open(final_path).convert("RGB")
        if not switched(current):
            if self.recovery_delay:
                time.sleep(self.recovery_delay)
            recovery_path = self.capture()
            recovery = Image.open(recovery_path).convert("RGB")
            if not switched(recovery):
                # The last visible row can sit close to the bottom gesture area.
                # Retry inside the same tile, above its center, where the touch
                # is less likely to be consumed by the device navigation area.
                retry_y = max(0, y - 48)
                if retry_y != y:
                    click_y = retry_y
                    self.click(x, click_y)
                    if self.recovery_delay:
                        time.sleep(self.recovery_delay)
                    retry_path = self.capture()
                    retry = Image.open(retry_path).convert("RGB")
                    if switched(retry):
                        final_path = retry_path
                    else:
                        raise WorkflowError(
                            f"Detail panel did not change after clicking row={row}, column={column}"
                        )
                else:
                    raise WorkflowError(
                        f"Detail panel did not change after clicking row={row}, column={column}"
                    )
            else:
                final_path = recovery_path

        return {
            "row": row,
            "column": column,
            "click": {"x": x, "y": click_y},
            "final_path": final_path,
            "baseline_result": None,
            "stem": stem,
            "fast_path": "single_post_click",
        }


class FastEquipmentScanner(EquipmentScanner):
    """Scanner that recognizes and persists one complete row at a time."""

    def __init__(
        self,
        workflow: FastEquipmentWorkflow,
        swipe: Callable[[tuple[int, int], tuple[int, int], int], None],
        grid: GridConfig = GridConfig(),
        *,
        scroll_settle_delay: float = 0.25,
        count_ocr: OcrEngine | None = None,
        count_region: Region = DEFAULT_EQUIPMENT_COUNT_REGION,
        progress_callback: Callable[[dict], None] | None = None,
        detail_swipe: Callable[[tuple[int, int], tuple[int, int], int], None] | None = None,
    ):
        super().__init__(workflow, swipe, grid, count_ocr=count_ocr, count_region=count_region, progress_callback=progress_callback)
        self.scroll_settle_delay = scroll_settle_delay
        self.detail_swipe = detail_swipe

    def _restore_scrolled_set_name(
        self, record: dict, executor: ThreadPoolExecutor, x: int, y: int, current_path: Path, current: Image.Image,
    ) -> Path | None:
        fine = record.get("fine_detail")
        if self.detail_swipe is None or not fine or fine["profile"] != "exclusive":
            return None
        if fine["set_name"]["raw_text"].strip():
            return None

        def selected(image: Image.Image) -> bool:
            return self._slot_selected(image, x, y)

        if not selected(current):
            capture = self.workflow.capture_item(
                record["row"], record["column"], x, y,
                before_path=current_path, before_image=current, selection_confirmed=selected,
            )
            current_path = capture["final_path"]
            with Image.open(current_path) as image:
                if not selected(image.convert("RGB")):
                    return current_path

        # Start inside the right-hand scrollable description, away from buttons.
        self.detail_swipe((2390, 1020), (2390, 1114), 550)
        time.sleep(0.18)
        current_path = self.workflow.capture()
        with Image.open(current_path) as image:
            if not selected(image.convert("RGB")):
                return current_path
        executor.submit(self.workflow.fine_recognizer.recover_set_name, current_path, fine).result()
        return current_path

    def _recover_mutation_effect(
        self,
        record: dict,
        executor: ThreadPoolExecutor,
        x: int,
        y: int,
        current_path: Path,
        current: Image.Image,
    ) -> Path | None:
        fine = record.get("fine_detail")
        if self.detail_swipe is None or not fine:
            return None
        quality = str((fine.get("quality") or {}).get("raw_text") or "")
        if "异化" not in quality:
            return None
        recover = getattr(self.workflow.fine_recognizer, "recover_mutation_effect_name", None)
        if not callable(recover):
            return None

        def selected(image: Image.Image) -> bool:
            return self._slot_selected(image, x, y)

        if not selected(current):
            capture = self.workflow.capture_item(
                record["row"], record["column"], x, y,
                before_path=current_path, before_image=current, selection_confirmed=selected,
            )
            current_path = capture["final_path"]
            with Image.open(current_path) as image:
                current = image.convert("RGB")
            if not selected(current):
                return current_path

        # Finger moves upward so the right-hand detail panel reveals the lower effect block.
        self.detail_swipe((2390, 1010), (2390, 720), 550)
        time.sleep(0.22)
        effect_path = self.workflow.capture()
        with Image.open(effect_path) as image:
            if not selected(image.convert("RGB")):
                return effect_path
        executor.submit(recover, effect_path, fine).result()
        return effect_path

    def _process_rows(
        self,
        logical_start: int,
        screen_rows: Sequence[int],
        initial_column: int = 1,
        record_callback: Callable[[dict, dict | None], None] | None = None,
    ) -> tuple[list[dict], bool]:
        records = []
        current_path = self.workflow.capture()
        with Image.open(current_path) as image:
            current = image.convert("RGB")
        occupied_by_row = {}
        if self.equipment_count is None:
            calibration: dict = {}
            occupied_by_row = self._normalize_occupied_rows({
                row: self._row_occupied_columns(current, self.grid.y_centers[row], calibration)
                for row in screen_rows
            })

        with ThreadPoolExecutor(max_workers=1) as executor:
            for screen_row in screen_rows:
                logical_row = logical_start + screen_row
                first_column = initial_column if screen_row == screen_rows[0] else 1
                if self.equipment_count is None:
                    columns = [column for column in occupied_by_row[screen_row] if column >= first_column]
                else:
                    last_column = min(self.grid.columns, self.equipment_count - (logical_row - 1) * self.grid.columns)
                    columns = range(first_column, last_column + 1)
                if not columns:
                    if first_column > self.grid.columns:
                        continue
                    return records, True

                pending = []
                for column in columns:
                    x = self.grid.x_centers[column - 1]
                    y = self.grid.y_centers[screen_row]
                    self._report_progress(status="scanning", row=logical_row, column=column)

                    def is_selected(frame: Image.Image) -> bool:
                        return self._slot_selected(frame, x, y)

                    captured = self.workflow.capture_item(
                        logical_row, column, x, y,
                        allow_unchanged=is_selected(current),
                        before_path=current_path,
                        before_image=current,
                        selection_confirmed=is_selected,
                    )
                    next_path = captured["final_path"]
                    if next_path != current_path:
                        with Image.open(next_path) as image:
                            current = image.convert("RGB")
                        current_path = next_path
                    pending.append(executor.submit(self.workflow.recognize_captured_item, captured))

                for column, future in zip(columns, pending):
                    self._report_progress(status="scanning", row=logical_row, column=column)
                    record = future.result()
                    x = self.grid.x_centers[column - 1]
                    y = self.grid.y_centers[screen_row]
                    supplemental = self._restore_scrolled_set_name(
                        record, executor, x, y,
                        current_path, current,
                    )
                    if supplemental is not None:
                        current_path = supplemental
                        with Image.open(current_path) as image:
                            current = image.convert("RGB")
                    effect_path = self._recover_mutation_effect(
                        record, executor, x, y, current_path, current,
                    )
                    if effect_path is not None:
                        current_path = effect_path
                        with Image.open(current_path) as image:
                            current = image.convert("RGB")
                    writer = getattr(self.workflow, "write_result_log", None)
                    if callable(writer):
                        writer(record)
                    persisted_result = self.workflow.persist_record(record)
                    self._commit_record(record, record_callback, persisted_result)
                    records.append(record)
        return records, False

    def _list_changed_after_swipe(self, before: Image.Image) -> bool:
        before_grid = self._grid_snapshot(before)
        if self.scroll_settle_delay:
            time.sleep(self.scroll_settle_delay)
        timeout = max(0.0, float(getattr(self.workflow, "timeout", 0.0) or 0.0))
        poll_interval = float(getattr(self.workflow, "poll_interval", 0.0) or 0.0)
        delay = poll_interval if poll_interval > 0 else 0.02
        deadline = time.monotonic() + timeout
        previous = None
        stable_confirmations = 0
        while True:
            current_path = self.workflow.capture()
            with Image.open(current_path) as source:
                current = source.convert("RGB")
            current_grid = self._grid_snapshot(current)
            if previous is not None and stable(previous, current_grid):
                stable_confirmations += 1
                if stable_confirmations >= 2:
                    return changed(before_grid, current_grid)
            else:
                stable_confirmations = 0
            previous = current_grid
            if time.monotonic() >= deadline:
                # The grid never reached two stable samples. Treat the swipe as
                # inconclusive so checkpoint recovery can inspect it again
                # instead of clicking while the inventory may still be moving.
                return False
            time.sleep(delay)


def build_fast_hdc_scanner(
    hdc: str,
    serial: str,
    screen_dir: Path,
    ocr: OcrEngine,
    output_dir: Path,
    detail_region: Region = DEFAULT_DETAIL_REGION,
    grid: GridConfig = GridConfig(),
    fine_recognizer: FineEquipmentRecognizer | None = None,
    persistence: Callable[[dict, Path], None] | None = None,
    *,
    settle_delay: float = 0.06,
    recovery_delay: float = 0.05,
    scroll_settle_delay: float = 0.25,
    count_ocr: OcrEngine | None = None,
    count_region: Region = DEFAULT_EQUIPMENT_COUNT_REGION,
    progress_callback: Callable[[dict], None] | None = None,
) -> FastEquipmentScanner:
    """Build the supervised fast scanner while retaining the HDC capture backend."""
    from screen_capture import ReusableCapture

    controller = HdcController(hdc, serial)
    capture = ReusableCapture(hdc, serial, screen_dir)
    workflow = FastEquipmentWorkflow(
        capture=capture,
        click=controller.click,
        ocr=ocr,
        detail_region=detail_region,
        output_dir=output_dir,
        fine_recognizer=fine_recognizer,
        persistence=persistence,
        verify_baseline_ocr=False,
        enable_coarse_ocr=False,
        settle_delay=settle_delay,
        recovery_delay=recovery_delay,
        defer_result_log=True,
    )
    scanner = FastEquipmentScanner(
        workflow,
        controller.swipe,
        grid,
        scroll_settle_delay=scroll_settle_delay,
        count_ocr=count_ocr,
        count_region=count_region,
        progress_callback=progress_callback,
        detail_swipe=controller.swipe,
    )
    scanner.capture_session = capture
    return scanner
