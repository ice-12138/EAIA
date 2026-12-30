"""Run row-by-row equipment scanning with on-device capture and OCR."""

from __future__ import annotations

import argparse
import hashlib
import time
from contextlib import closing
from pathlib import Path
from time import perf_counter

from equipment_capture_session import CaptureSession, OfflineEquipmentRecognizer, build_capture_only_hdc_scanner
from equipment_db import EquipmentDatabase
from equipment_scan_checkpoint import ScanCheckpoint
from equipment_fast_scan import (
    FastEquipmentWorkflow,
    FastFineEquipmentRecognizer,
    PaddleTextRecognitionV5Mobile,
)
from equipment_regions import FineEquipmentRecognizer, load_fine_regions
from equipment_workflow import DEFAULT_DETAIL_REGION, PaddleOcrV5Mobile, build_hdc_scanner
from screen_capture import choose_target, find_hdc


CACHE_DIR = Path(".paddle_home")
SESSION_ROOT = Path("captures/equipment_sessions")


def _persistence(
    database: EquipmentDatabase,
    result_callback=None,
    *,
    claimed_ids: set[str] | None = None,
    claim_on_persist: bool = True,
):
    if claimed_ids is None:
        claimed_ids = set()

    def persist(record, screenshot):
        result = database.upsert_recognized_equipment(record, source_screenshot=screenshot, claimed_ids=claimed_ids)
        if claim_on_persist:
            claimed_ids.add(result["item_id"])
        if result_callback is not None:
            result_callback(result)
        return result

    return persist


def _build_offline_recognizer(
    database: EquipmentDatabase,
    session: CaptureSession,
    result_callback=None,
) -> OfflineEquipmentRecognizer:
    """Initialize PaddleOCR only after the device capture session has ended."""
    regions = load_fine_regions(Path("captures"))
    recognition_ocr = PaddleTextRecognitionV5Mobile(cache_dir=CACHE_DIR, recycle_every_calls=250)
    fine_output = session.path / "fine_ocr"
    ocr_output = session.path / "ocr_results"
    ocr_output.mkdir(parents=True, exist_ok=True)
    fine = FastFineEquipmentRecognizer(
        ocr=recognition_ocr,
        regions=regions,
        output_dir=fine_output,
        # Full detector+recognizer remains a lazy field-level fallback.
        fallback_factory=lambda: PaddleOcrV5Mobile(cache_dir=CACHE_DIR, recycle_every_calls=100),
        min_confidence=0.55,
        save_debug_crops=False,
    )
    claimed_ids: set[str] = set()
    workflow = FastEquipmentWorkflow(
        capture=lambda: (_ for _ in ()).throw(
            RuntimeError("offline OCR must not request a device screenshot")
        ),
        click=lambda *_: (_ for _ in ()).throw(
            RuntimeError("offline OCR must not send device input")
        ),
        ocr=recognition_ocr,
        detail_region=DEFAULT_DETAIL_REGION,
        output_dir=ocr_output,
        fine_recognizer=fine,
        persistence=_persistence(database, result_callback, claimed_ids=claimed_ids),
        verify_baseline_ocr=False,
        enable_coarse_ocr=False,
        settle_delay=0,
        recovery_delay=0,
    )
    return OfflineEquipmentRecognizer(workflow, session, claimed_ids=claimed_ids)


def _build_fast_scanner(
    database: EquipmentDatabase,
    result_callback=None,
    *,
    hdc: str | None = None,
    serial: str | None = None,
    screen_dir: Path = Path("captures/scan_run5"),
    output_dir: Path = Path("ocr_results_run5"),
    fine_output_dir: Path = Path("fine_ocr_results"),
    claimed_ids: set[str] | None = None,
    defer_claim: bool = False,
):
    """Build the default scanner with recognition completed after each row."""
    hdc = find_hdc(hdc)
    serial = choose_target(hdc, serial)
    recognition_ocr = PaddleTextRecognitionV5Mobile(
        cache_dir=CACHE_DIR,
        recycle_every_calls=250,
    )
    fine = FastFineEquipmentRecognizer(
        ocr=recognition_ocr,
        regions=load_fine_regions(Path("captures")),
        output_dir=fine_output_dir,
        # Full detector+recognizer remains a lazy field-level fallback.
        fallback_factory=lambda: PaddleOcrV5Mobile(
            cache_dir=CACHE_DIR,
            recycle_every_calls=100,
        ),
        min_confidence=0.55,
        save_debug_crops=False,
    )
    from equipment_fast_scan import build_fast_hdc_scanner
    return build_fast_hdc_scanner(
        hdc=hdc,
        serial=serial,
        screen_dir=screen_dir,
        ocr=recognition_ocr,
        output_dir=output_dir,
        fine_recognizer=fine,
        persistence=_persistence(
            database,
            result_callback,
            claimed_ids=claimed_ids,
            claim_on_persist=not defer_claim,
        ),
        settle_delay=0.06,
        recovery_delay=0.05,
        scroll_settle_delay=0.5,
    )


def default_checkpoint_path(
    database: str | Path,
    resume_row: int,
    resume_column: int,
    end_row: int,
    end_column: int,
    *,
    directory: str | Path = Path("captures/scan_checkpoints"),
) -> Path:
    """Return a stable checkpoint path for one database and scan range."""
    scope = f"{Path(database).resolve()}|{resume_row}|{resume_column}|{end_row}|{end_column}"
    digest = hashlib.sha1(scope.encode("utf-8")).hexdigest()[:16]
    return Path(directory) / f"scan_{digest}.json"


def run_resilient_scan(
    scanner_factory,
    checkpoint: ScanCheckpoint,
    *,
    max_retries: int = 5,
    retry_delay: float = 1.0,
    max_retry_delay: float = 8.0,
    on_retry=None,
    fatal_exceptions: tuple[type[BaseException], ...] = (),
) -> list[dict]:
    """Run a checkpointed scan, rebuilding the scanner after recoverable errors.

    Progress is measured in persisted equipment records. A failure after new
    progress resets the consecutive-failure counter, so occasional runtime
    faults during a long scan do not exhaust the retry budget.
    """
    if max_retries < 0:
        raise ValueError("max_retries must be non-negative")
    if retry_delay < 0 or max_retry_delay < 0:
        raise ValueError("retry delays must be non-negative")
    records: list[dict] = []
    consecutive_failures = 0
    while not checkpoint.is_complete:
        before = int(checkpoint.completed)
        scanner = None
        try:
            scanner = scanner_factory()
            records.extend(scanner.scan_with_checkpoint(checkpoint) or [])
        except fatal_exceptions:
            raise
        except Exception as error:
            if checkpoint.is_complete:
                checkpoint.status = "completed"
                checkpoint.save()
                break
            if int(checkpoint.completed) > before:
                consecutive_failures = 0
            consecutive_failures += 1
            checkpoint.status = "running"
            checkpoint.save()
            if consecutive_failures > max_retries:
                raise
            if on_retry is not None:
                on_retry(error, consecutive_failures)
            delay = min(
                max_retry_delay,
                retry_delay * (2 ** max(0, consecutive_failures - 1)),
            )
            if delay > 0:
                time.sleep(delay)
            continue
        finally:
            closer = getattr(scanner, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass
        if int(checkpoint.completed) <= before:
            raise RuntimeError(
                "checkpoint scanner returned without completing any new equipment items"
            )
        consecutive_failures = 0
    return records


def _build_legacy_scanner(database: EquipmentDatabase, result_callback=None):
    """Keep the original coupled scanner available for explicit compatibility use."""
    hdc = find_hdc()
    serial = choose_target(hdc)
    ocr = PaddleOcrV5Mobile(cache_dir=CACHE_DIR, recycle_every_calls=100)
    fine = FineEquipmentRecognizer(
        ocr=ocr,
        regions=load_fine_regions(Path("captures")),
        output_dir=Path("fine_ocr_results"),
    )
    return build_hdc_scanner(
        hdc=hdc,
        serial=serial,
        screen_dir=Path("captures/scan_run5"),
        ocr=ocr,
        output_dir=Path("ocr_results_run5"),
        fine_recognizer=fine,
        persistence=_persistence(database, result_callback),
        enable_coarse_ocr=False,
        count_ocr=ocr,
    )


def _run_capture_only(resume_row: int, resume_column: int, end_row: int, end_column: int, *, hdc: str | None, serial: str | None) -> int:
    hdc = find_hdc(hdc)
    scanner = build_capture_only_hdc_scanner(
        hdc=hdc,
        serial=choose_target(hdc, serial),
        session_root=SESSION_ROOT,
        settle_delay=0.06,
        recovery_delay=0.05,
        scroll_settle_delay=0.5,
    )
    started = perf_counter()
    try:
        captures = scanner.scan_until_bottom(
            resume_row=resume_row,
            resume_column=resume_column,
            end_row=end_row,
            end_column=end_column,
        )
    except Exception as error:
        scanner.session.mark_capture_interrupted(str(error))
        raise
    scanner.session.mark_capture_complete(len(captures))
    elapsed = perf_counter() - started
    print(
        f"CAPTURE_COMPLETE session={scanner.session.path} frames={len(captures)} "
        f"elapsed_s={elapsed:.3f} phone_released=true",
        flush=True,
    )
    return 0


def _run_offline_session(
    database: EquipmentDatabase,
    session_path: Path,
) -> int:
    session = CaptureSession.load(session_path)
    recognizer = _build_offline_recognizer(database, session)
    started = perf_counter()
    records = recognizer.recognize()
    elapsed = perf_counter() - started
    print(
        f"OCR_COMPLETE session={session.path} records={len(records)} "
        f"elapsed_s={elapsed:.3f} device_access=false",
        flush=True,
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Capture equipment screenshots first, then recognize them offline."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--capture-only",
        action="store_true",
        help="Only capture a durable session; do not initialize OCR.",
    )
    mode.add_argument(
        "--recognize-session",
        type=Path,
        help="Recognize an existing capture session without accessing the phone.",
    )
    parser.add_argument("--resume-row", type=int, default=1)
    parser.add_argument("--resume-column", type=int, default=0)
    parser.add_argument("--end-row", type=int)
    parser.add_argument("--end-column", type=int)
    parser.add_argument("--hdc")
    parser.add_argument("--serial")
    parser.add_argument(
        "--checkpoint",
        type=Path,
        help="Checkpoint file for automatic resume (default: per database and scan range).",
    )
    parser.add_argument(
        "--restart-checkpoint",
        action="store_true",
        help="Archive an existing checkpoint and start the requested range from scratch.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=5,
        help="Consecutive scanner failures tolerated without progress before aborting.",
    )
    args = parser.parse_args()

    if args.recognize_session is not None:
        with closing(EquipmentDatabase(Path("data/equipment.db"))) as database:
            database.initialize()
            return _run_offline_session(database, args.recognize_session)

    if args.resume_row < 1 or args.resume_column < 0 or args.resume_column > 8:
        parser.error("resume position must be a valid 1-based row and 0-8 column")
    if not args.end_row or not args.end_column or args.end_row < 1 or not 1 <= args.end_column <= 8:
        parser.error("end position must be a valid 1-based row and 1-8 column")
    if (args.end_row - 1) * 8 + args.end_column < (args.resume_row - 1) * 8 + args.resume_column + 1:
        parser.error("end position must not precede the start position")

    if args.capture_only:
        return _run_capture_only(args.resume_row, args.resume_column, args.end_row, args.end_column, hdc=args.hdc, serial=args.serial)

    database_path = Path("data/equipment.db")
    checkpoint_path = args.checkpoint or default_checkpoint_path(
        database_path,
        args.resume_row,
        args.resume_column,
        args.end_row,
        args.end_column,
    )
    checkpoint = ScanCheckpoint.open(
        checkpoint_path,
        database=database_path,
        start_row=args.resume_row,
        start_column=args.resume_column + 1,
        end_row=args.end_row,
        end_column=args.end_column,
        columns=8,
        visible_rows=4,
        restart=args.restart_checkpoint,
    )
    database = EquipmentDatabase(database_path)
    database.initialize()
    try:
        print("SCAN_MODE=resumable_row_by_row_ocr", flush=True)
        print(
            f"CHECKPOINT={checkpoint.path} completed={checkpoint.completed} "
            f"next={checkpoint.next_row}:{checkpoint.next_column}",
            flush=True,
        )

        def make_scanner():
            return _build_fast_scanner(
                database,
                hdc=args.hdc,
                serial=args.serial,
                claimed_ids=checkpoint.claimed_ids,
                defer_claim=True,
            )

        def retry_notice(error: Exception, attempt: int) -> None:
            print(f"SCAN_RETRY attempt={attempt} error={error}", flush=True)

        started = perf_counter()
        completed_before = checkpoint.completed
        run_resilient_scan(
            make_scanner,
            checkpoint,
            max_retries=args.max_retries,
            on_retry=retry_notice,
        )
        elapsed = perf_counter() - started
        session_records = checkpoint.completed - completed_before
        rate = session_records / elapsed if elapsed > 0 else 0.0
        average_item_time = elapsed / session_records if session_records else 0.0
        print(
            f"SCAN_COMPLETE mode=resumable_row_by_row_ocr session_records={session_records} "
            f"total_completed={checkpoint.completed} elapsed_s={elapsed:.3f} "
            f"items_per_s={rate:.3f} average_item_s={average_item_time:.3f}",
            flush=True,
        )
        return 0
    finally:
        database.close()


if __name__ == "__main__":
    raise SystemExit(main())
