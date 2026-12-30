"""HTTP API for inventory, scanning, and recommendation in EAIA.

The browser receives JSON responses, but every response is assembled from the
SQLite database at request time.  This keeps the frontend independent from
generated JSON exports and makes OCR updates visible after a page refresh.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from data_manager import (
    DataManagerError,
    clear_equipment,
    create_resource,
    delete_equipment,
    delete_resource,
    list_equipment,
    list_resource,
    initialize_equipment_calculability,
    invalidate_equipment_calculability,
    resource_catalog,
    reset_equipment_availability,
    save_equipment,
    set_equipment_availability,
    update_resource,
)
from equipment_db import EquipmentDatabase
from global_bonuses import DEFAULT_GLOBAL_BONUSES, GLOBAL_BONUSES_RULE_KEY
from hero_core_engine import HeroCoreError
from hero_core_service import (
    hero_core_catalog,
    hero_core_codex_payload,
    hero_core_detail,
    import_hero_core,
    recommend_hero_core,
    simulate_hero_core,
)
from official_hero_data import seed_official_hero_catalog
from screen_capture import CaptureError, choose_target, find_hdc, list_targets


ROOT = Path(__file__).resolve().parent
DEFAULT_DATABASE = ROOT / "data" / "equipment.db"
FRONTEND_DIST = ROOT / "frontend" / "dist"

_scan_lock = threading.Lock()
_scan_cancel_event = None
_scan_state = {
    "id": None, "status": "idle", "completed": 0, "total": None,
    "row": None, "column": None, "error": None, "started_at": None,
    "new_count": 0, "duplicate_count": 0, "updated_count": 0,
    "session_completed": 0, "retry_count": 0,
    "session_total": None, "finished_at": None,
}

_recommend_lock = threading.Lock()
_recommend_jobs: OrderedDict[str, dict] = OrderedDict()
_recommend_queue: list[str] = []
_recommend_worker: threading.Thread | None = None


class ScanCancelled(Exception):
    """Raised at a safe item boundary when the user stops a scan."""


def _scan_review_items(database: Path, *, scan_error: str | None = None, row: object = None, column: object = None) -> list[dict]:
    """Return OCR records that need a human review after a scan."""
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        records = connection.execute(
            """SELECT e.item_id, e.set_id, s.set_name, er.profile,
                      er.set_name_text, er.slot_text, er.primary_text,
                      er.quality_text
                 FROM equipment e
                 LEFT JOIN sets s ON s.set_id=e.set_id
                 LEFT JOIN equipment_recognition er ON er.item_id=e.item_id
                WHERE e.set_id LIKE 'OCR_%'
                   OR (er.item_id IS NOT NULL AND trim(coalesce(er.slot_text, '')) = '')
                   OR (er.item_id IS NOT NULL AND trim(coalesce(er.primary_text, '')) = '')
                ORDER BY e.item_id"""
        ).fetchall()
        result = []
        for record in records:
            issues = []
            if str(record["set_id"] or "").startswith("OCR_"):
                issues.append("unmatched_set")
            if not str(record["slot_text"] or "").strip():
                issues.append("missing_slot")
            if not str(record["primary_text"] or "").strip():
                issues.append("missing_primary")
            result.append({
                "item_id": record["item_id"], "profile": record["profile"],
                "set_name": record["set_name"] or record["set_name_text"] or "未识别",
                "set_name_text": record["set_name_text"],
                "slot_text": record["slot_text"], "primary_text": record["primary_text"],
                "issues": issues,
            })
        if scan_error:
            result.append({
                "item_id": None, "profile": None, "set_name": None,
                "issues": ["scan_error"], "error": scan_error,
                "row": row, "column": column,
            })
        return result
    finally:
        connection.close()


def scan_status(database: Path = DEFAULT_DATABASE, *, include_review: bool = True) -> dict:
    with _scan_lock:
        state = _scan_state.copy()
    started_at = state.pop("started_at")
    finished_at = state.pop("finished_at")
    elapsed = ((finished_at or time.monotonic()) - started_at) if started_at else 0.0
    completed = state["session_completed"]
    state["elapsed_seconds"] = round(elapsed, 2)
    state["average_seconds"] = round(elapsed / completed, 2) if completed else None
    state["review_items"] = []
    if include_review and finished_at is not None:
        state["review_items"] = _scan_review_items(
            database, scan_error=state["error"] if state["status"] == "failed" else None,
            row=state["row"], column=state["column"],
        )
    return state


def _set_scan_state(**values: object) -> None:
    with _scan_lock:
        if values.get("status") in {"completed", "stopped", "failed"}:
            values["finished_at"] = time.monotonic()
        elif _scan_state["status"] == "stopping":
            values.pop("status", None)
        _scan_state.update(values)


def recommend_status(job_id: str | None = None) -> dict:
    with _recommend_lock:
        jobs = []
        for job in _recommend_jobs.values():
            item = {key: value for key, value in job.items() if key not in {"payload", "result", "started_at", "finished_at", "database"}}
            started_at = job.get("started_at")
            item["elapsed_seconds"] = round((job.get("finished_at") or time.monotonic()) - started_at, 2) if started_at else 0.0
            # Keep queue polling lightweight. Attach the potentially large result
            # only when the caller explicitly requests that completed job.
            if job.get("status") == "completed" and job_id and job.get("id") == job_id:
                item["result"] = job.get("result")
            jobs.append(item)
        return {"jobs": jobs, "active_id": next((x for x in _recommend_queue if _recommend_jobs[x]["status"] in {"starting", "screening", "refining"}), None)}


def _set_recommend_state(job_id: str, **values: object) -> None:
    with _recommend_lock:
        if job_id in _recommend_jobs:
            if values.get("status") in {"completed", "failed"}:
                values["finished_at"] = time.monotonic()
            _recommend_jobs[job_id].update(values)


def _report_recommend_progress(job_id: str, update: dict) -> None:
    progress = dict(update)
    if "hero_name" in progress:
        progress["progress_hero_name"] = progress.pop("hero_name")
    progress["status"] = progress.get("phase", "screening")
    _set_recommend_state(job_id, **progress)


def _recommend_worker_loop() -> None:
    global _recommend_worker
    while True:
        with _recommend_lock:
            job_id = next((x for x in _recommend_queue if _recommend_jobs[x]["status"] == "queued"), None)
            if job_id is None:
                _recommend_worker = None
                return
            job = _recommend_jobs[job_id]
            job["status"] = "starting"
            job["started_at"] = time.monotonic()
            payload = dict(job["payload"])
            database = job["database"]
        try:
            result = recommend_hero_core(database, payload,
                                         progress_callback=lambda update: _report_recommend_progress(job_id, update))
            _set_recommend_state(job_id, status="completed", phase=None, error=None, result=result)
        except Exception as error:
            _set_recommend_state(job_id, status="failed", phase=None, error=str(error), result=None)
        finally:
            with _recommend_lock:
                if job_id in _recommend_queue:
                    _recommend_queue.remove(job_id)


def _enqueue_recommendation(payload: dict, database: Path = DEFAULT_DATABASE) -> str:
    global _recommend_worker
    job_id = uuid.uuid4().hex
    with _recommend_lock:
        _recommend_jobs[job_id] = {
            "id": job_id, "hero_name": str(payload.get("hero_name") or payload.get("hero_core_id") or "—"),
            "mode": "team" if payload.get("team") or payload.get("hero_core_ids") else "single",
            "status": "queued", "phase": "queued", "completed": 0, "total": None,
            "overall_completed": 0, "overall_total": None, "error": None, "result": None,
            "started_at": None, "queued_at": time.monotonic(), "payload": dict(payload), "database": database,
        }
        _recommend_queue.append(job_id)
        if _recommend_worker is None or not _recommend_worker.is_alive():
            _recommend_worker = threading.Thread(target=_recommend_worker_loop, daemon=True)
            _recommend_worker.start()
    return job_id


def cancel_recommendation(job_id: str) -> dict:
    with _recommend_lock:
        job = _recommend_jobs.get(job_id)
        if job is None:
            raise ValueError("recommendation job not found")
        if job["status"] != "queued":
            raise ValueError("only queued recommendation jobs can be deleted")
        job["status"] = "cancelled"
        job["phase"] = None
        if job_id in _recommend_queue:
            _recommend_queue.remove(job_id)
        return {key: value for key, value in job.items() if key not in {"payload", "result", "started_at", "queued_at", "database"}}

CATALOG_TABLES = (
    "equipment_categories", "equipment_slots", "set_tiers", "gear_qualities",
    "stat_roll_grades", "stat_definitions", "stat_category_map",
    "stat_slot_rules", "stat_value_ranges", "main_stat_max_values",
    "sets", "set_effects", "ocr_aliases", "set_evolutions",
    "special_effect_definitions", "v_set_catalog",
)
EQUIPMENT_TABLES = ("v_equipment_full", "equipment", "equipment_stats", "equipment_recognition")

_PERCENT_STAT_NAMES = {"攻击加成", "生命加成", "防御加成", "暴击率", "暴击伤害", "怒气回复", "治疗效果", "治疗加成"}


def _display_stat_name(value: object) -> object:
    """Remove OCR'd numeric values/units and unlock markers from stat labels."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = re.sub(r"[+-]?\d+(?:\.\d+)?", "", text)
    text = text.replace("解锁", "").replace("%", "")
    text = "".join(text.split())
    return text or None


def _display_stat_value(name: object, value: object) -> object:
    """Format overview values with the unit implied by the stat label."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    label = str(name or "").strip()
    if label in _PERCENT_STAT_NAMES:
        if number.is_integer():
            return f"{int(number)}%"
        return f"{number:g}%"
    if number.is_integer():
        return str(int(number))
    return f"{number:g}"


def _format_equipment_overview(rows: list[dict]) -> list[dict]:
    """Prepare the UI-facing overview without changing database value semantics."""
    result = []
    for row in rows:
        row = dict(row)
        for name_key, value_key in (
            ("main_stat_name", "main_stat_value"),
            ("sub_stat_1_name", "sub_stat_1_value"),
            ("sub_stat_2_name", "sub_stat_2_value"),
            ("sub_stat_3_name", "sub_stat_3_value"),
            ("sub_stat_4_name", "sub_stat_4_value"),
        ):
            row[name_key] = _display_stat_name(row.get(name_key))
            row[value_key] = _display_stat_value(row.get(name_key), row.get(value_key))
        result.append(row)
    return result


def rows(connection: sqlite3.Connection, source: str) -> list[dict]:
    """Read an allowlisted table or view as JSON-compatible dictionaries."""
    result = connection.execute(f'SELECT * FROM "{source}"')
    return [dict(row) for row in result.fetchall()]


def _hero_payload(connection: sqlite3.Connection) -> dict:
    heroes = rows(connection, "official_hero_catalog")
    skills = rows(connection, "official_skill_catalog")
    for skill in skills:
        if skill["value_json"]:
            try:
                skill["value_json"] = json.loads(skill["value_json"])
            except json.JSONDecodeError:
                pass
    heroes, skills = _merge_hero_core_codex(heroes, skills)
    return {"heroes": heroes, "skills": skills}


def _catalog_payload(connection: sqlite3.Connection) -> dict:
    return {table: rows(connection, table) for table in CATALOG_TABLES}


def _equipment_payload(connection: sqlite3.Connection) -> dict:
    equipment = {table: rows(connection, table) for table in EQUIPMENT_TABLES}
    equipment["v_equipment_full"] = _format_equipment_overview(equipment["v_equipment_full"])
    return equipment


_DATABASE_READERS = {"/api/heroes": _hero_payload, "/api/catalog": _catalog_payload, "/api/equipment": _equipment_payload}


def global_bonuses_payload(database: Path) -> dict:
    """Return the persistent all-hero Pantheon bonuses for frontend editing."""
    db = EquipmentDatabase(database)
    try:
        db.initialize()
        values = db.load_global_bonuses()
        rules = db.load_rules()
        return {
            "values": values,
            "defaults": dict(DEFAULT_GLOBAL_BONUSES),
            "rule_key": GLOBAL_BONUSES_RULE_KEY,
            "attack_speed_model": {
                "points_per_ratio": float(rules.get("attack_speed_points_per_ratio", 400.0)),
                "threshold_base_intervals": sorted((rules.get("attack_speed_thresholds") or {}).keys()),
                "source": "community_breakpoint_table",
            },
        }
    finally:
        db.close()


def update_global_bonuses(database: Path, payload: dict) -> dict:
    """Validate and persist global bonuses edited from the frontend."""
    values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
    db = EquipmentDatabase(database)
    try:
        db.initialize()
        saved = db.save_global_bonuses(values)
        return {"values": saved, "rule_key": GLOBAL_BONUSES_RULE_KEY}
    finally:
        db.close()


def database_payload(database: Path) -> tuple[dict, dict, dict]:
    """Return hero, dictionary, and equipment payloads from one DB snapshot."""
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("BEGIN")
        return _hero_payload(connection), _catalog_payload(connection), _equipment_payload(connection)
    finally:
        connection.close()


def _merge_hero_core_codex(heroes: list[dict], skills: list[dict]) -> tuple[list[dict], list[dict]]:
    core_payload = hero_core_codex_payload()
    hero_map = {str(row["hero_key"]): dict(row) for row in heroes}
    for row in core_payload["heroes"]:
        key = str(row["hero_key"])
        hero_map[key] = {**hero_map.get(key, {}), **row}
    skill_map = {(str(row["hero_key"]), str(row["skill_key"])): dict(row) for row in skills}
    for row in core_payload["skills"]:
        key = (str(row["hero_key"]), str(row["skill_key"]))
        skill_map[key] = {**skill_map.get(key, {}), **row}
    return (
        sorted(hero_map.values(), key=lambda row: str(row.get("hero_name") or row.get("hero_key"))),
        sorted(skill_map.values(), key=lambda row: (str(row.get("hero_key")), str(row.get("skill_key")))),
    )


def _managed_resource(path: str) -> str | None:
    prefix = "/api/manage/resource/"
    return unquote(path.removeprefix(prefix)) if path.startswith(prefix) else None


class EAIARequestHandler(SimpleHTTPRequestHandler):
    """Serve API responses and the built frontend from the same origin."""

    database = DEFAULT_DATABASE
    frontend_root = FRONTEND_DIST

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(self.frontend_root), **kwargs)

    def _send_json(self, payload: object, status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        payload = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("JSON request body must be an object")
        return payload

    def _send_user_error(self, error: Exception) -> None:
        self._send_json({"error": str(error)}, HTTPStatus.BAD_REQUEST)

    def do_GET(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path.startswith("/api/"):
            try:
                if path == "/api/health":
                    self._send_json({"status": "ok", "database": str(self.database), "hero_core": True, "data_management": True})
                elif path == "/api/device/check":
                    hdc = find_hdc()
                    targets = list_targets(hdc)
                    target = choose_target(hdc, targets=targets)
                    self._send_json({"connected": True, "serial": target, "targets": targets})
                elif path == "/api/scan/status":
                    query = parse_qs(urlparse(self.path).query)
                    self._send_json(scan_status(self.database, include_review=query.get("review") != ["0"]))
                elif path == "/api/hero-core/recommend/status":
                    requested_job_id = parse_qs(urlparse(self.path).query).get("job_id", [None])[0]
                    self._send_json(recommend_status(requested_job_id))
                elif path == "/api/global-bonuses":
                    self._send_json(global_bonuses_payload(self.database))
                elif path == "/api/hero-cores":
                    self._send_json(hero_core_catalog())
                elif path.startswith("/api/hero-cores/"):
                    self._send_json(hero_core_detail(unquote(path.removeprefix("/api/hero-cores/"))))
                elif path == "/api/manage/resources":
                    self._send_json(resource_catalog())
                elif path == "/api/manage/equipment":
                    self._send_json(list_equipment(self.database))
                elif _managed_resource(path) is not None:
                    self._send_json(list_resource(self.database, _managed_resource(path)))
                elif path in _DATABASE_READERS:
                    connection = sqlite3.connect(self.database)
                    connection.row_factory = sqlite3.Row
                    try:
                        connection.execute("BEGIN")
                        payload = _DATABASE_READERS[path](connection)
                    finally:
                        connection.close()
                    self._send_json(payload)
                else:
                    self._send_json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
            except HeroCoreError as error:
                self._send_json({"error": str(error)}, HTTPStatus.NOT_FOUND)
            except DataManagerError as error:
                self._send_user_error(error)
            except (sqlite3.Error, OSError, CaptureError) as error:
                self._send_json({"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return

        if path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802 - required by BaseHTTPRequestHandler
        global _scan_cancel_event
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            if path == "/api/scan/stop":
                requested_id = self._read_json().get("id")
                with _scan_lock:
                    if requested_id is not None and requested_id != _scan_state["id"]:
                        response = ({"error": "scan has changed"}, HTTPStatus.CONFLICT)
                    else:
                        if _scan_state["status"] in {"starting", "scanning"}:
                            _scan_state["status"] = "stopping"
                            if _scan_cancel_event is not None:
                                _scan_cancel_event.set()
                        response = None
                if response is None:
                    self._send_json(scan_status(self.database, include_review=requested_id is None))
                else:
                    self._send_json(*response)
                return
            if path == "/api/hero-core/simulate":
                self._send_json(simulate_hero_core(self.database, self._read_json()))
                return
            if path == "/api/hero-core/recommend":
                self._send_json(recommend_hero_core(self.database, self._read_json()))
                return
            if path == "/api/hero-core/recommend/start":
                job_id = _enqueue_recommendation(self._read_json(), self.database)
                self._send_json({"id": job_id, "status": "queued"}, HTTPStatus.ACCEPTED)
                return
            if path == "/api/hero-core/recommend/cancel":
                payload = self._read_json()
                self._send_json(cancel_recommendation(str(payload.get("id") or "")))
                return
            if path in {"/api/hero-core/import", "/api/hero-cores/import"}:
                self._send_json(import_hero_core(self._read_json()), HTTPStatus.CREATED)
                return
            if path == "/api/manage/equipment":
                payload = self._read_json()
                self._send_json(save_equipment(self.database, payload.get("values") or payload), HTTPStatus.CREATED)
                return
            if path == "/api/manage/equipment/availability":
                payload = self._read_json()
                self._send_json(set_equipment_availability(
                    self.database, payload.get("item_ids"), payload.get("available", False)
                ))
                return
            if path == "/api/manage/equipment/reset-availability":
                self._send_json(reset_equipment_availability(self.database))
                return
            resource = _managed_resource(path)
            if resource is not None:
                payload = self._read_json()
                self._send_json(create_resource(self.database, resource, payload.get("values") or payload), HTTPStatus.CREATED)
                return
        except (HeroCoreError, DataManagerError, TypeError, ValueError, json.JSONDecodeError, sqlite3.IntegrityError) as error:
            self._send_user_error(error)
            return
        except (sqlite3.Error, OSError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        if path != "/api/scan/start":
            self._send_json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
            return
        try:
            payload = self._read_json()
            serial = str(payload.get("serial") or "").strip() or None
            resume_row = int(payload.get("resume_row", payload.get("start_row", 1)))
            if "resume_column" in payload:
                resume_column = int(payload["resume_column"])
            else:
                resume_column = int(payload.get("start_column", 1)) - 1
            end_row = int(payload.get("end_row", 0))
            end_column = int(payload.get("end_column", 0))
            if resume_row < 1 or resume_column < 0 or resume_column > 8:
                raise ValueError
            if end_row < 1 or end_column < 1 or end_column > 8:
                raise ValueError
            if end_row and (end_row - 1) * 8 + end_column < (resume_row - 1) * 8 + resume_column + 1:
                raise ValueError
        except (TypeError, ValueError, json.JSONDecodeError):
            self._send_json({"error": "请填写有效的起始和终止行列，终止位置不能早于起始位置"}, HTTPStatus.BAD_REQUEST)
            return
        from equipment_scan_checkpoint import ScanCheckpoint
        from run_equipment_scan import default_checkpoint_path

        with _scan_lock:
            if _scan_state["status"] in {"starting", "scanning", "stopping"}:
                self._send_json({"error": "scan already running"}, HTTPStatus.CONFLICT)
                return
            checkpoint_path = default_checkpoint_path(
                self.database, resume_row, resume_column, end_row, end_column
            )
            try:
                checkpoint = ScanCheckpoint.open(
                    checkpoint_path,
                    database=self.database,
                    start_row=resume_row,
                    start_column=resume_column + 1,
                    end_row=end_row,
                    end_column=end_column,
                    columns=8,
                    visible_rows=4,
                    restart=bool(payload.get("restart", False)),
                )
            except (OSError, ValueError) as error:
                self._send_json({"error": str(error)}, HTTPStatus.CONFLICT)
                return
            job_id = uuid.uuid4().hex
            cancel_event = threading.Event()
            _scan_cancel_event = cancel_event
            skipped = (resume_row - 1) * 8 + resume_column
            _scan_state.update({"id": job_id, "status": "starting", "completed": skipped + checkpoint.completed,
                                "total": (end_row - 1) * 8 + end_column, "row": None, "column": None, "error": None,
                                "new_count": 0, "duplicate_count": 0, "updated_count": 0,
                                "session_completed": checkpoint.completed, "finished_at": None,
                                "retry_count": 0,
                                "session_total": (end_row - resume_row) * 8 + end_column - resume_column,
                                "started_at": time.monotonic()})
        thread = threading.Thread(
            target=self._run_scan,
            args=(job_id, resume_row, resume_column, end_row, end_column, cancel_event, serial, checkpoint_path),
            daemon=True,
        )
        thread.start()
        self._send_json(scan_status(self.database), HTTPStatus.ACCEPTED)

    def do_PATCH(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            payload = self._read_json()
            if path == "/api/global-bonuses":
                self._send_json(update_global_bonuses(self.database, payload))
                return
            if path == "/api/manage/equipment":
                original = str(payload.get("original_item_id") or "")
                if not original:
                    raise DataManagerError("缺少原装备ID")
                self._send_json(save_equipment(self.database, payload.get("values") or {}, original_item_id=original))
                return
            resource = _managed_resource(path)
            if resource is not None:
                self._send_json(update_resource(self.database, resource, payload.get("key") or {}, payload.get("values") or {}))
                return
            self._send_json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except (DataManagerError, TypeError, ValueError, json.JSONDecodeError, sqlite3.IntegrityError) as error:
            self._send_user_error(error)
        except (sqlite3.Error, OSError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        try:
            payload = self._read_json()
            if path == "/api/manage/equipment/all":
                self._send_json(clear_equipment(self.database))
                return
            if path == "/api/manage/equipment":
                self._send_json(delete_equipment(self.database, str(payload.get("item_id") or "")))
                return
            resource = _managed_resource(path)
            if resource is not None:
                self._send_json(delete_resource(self.database, resource, payload.get("key") or {}))
                return
            self._send_json({"error": "unknown endpoint"}, HTTPStatus.NOT_FOUND)
        except (DataManagerError, TypeError, ValueError, json.JSONDecodeError, sqlite3.IntegrityError) as error:
            self._send_user_error(error)
        except (sqlite3.Error, OSError) as error:
            self._send_json({"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def _run_scan(
        self,
        job_id: str,
        resume_row: int,
        resume_column: int,
        end_row: int,
        end_column: int,
        cancel_event: threading.Event,
        serial: str | None = None,
        checkpoint_path: Path | None = None,
    ) -> None:
        from equipment_scan_checkpoint import ScanCheckpoint
        from run_equipment_scan import _build_fast_scanner, default_checkpoint_path, run_resilient_scan

        checkpoint = None
        try:
            database = EquipmentDatabase(self.database)
            database.initialize()
            try:
                if checkpoint_path is None:
                    checkpoint_path = default_checkpoint_path(
                        self.database, resume_row, resume_column, end_row, end_column
                    )
                checkpoint = ScanCheckpoint.open(
                    checkpoint_path,
                    database=self.database,
                    start_row=resume_row,
                    start_column=resume_column + 1,
                    end_row=end_row,
                    end_column=end_column,
                    columns=8,
                    visible_rows=4,
                )
                skipped = (resume_row - 1) * 8 + resume_column
                total_count = (end_row - 1) * 8 + end_column

                def progress(update: dict) -> None:
                    normalized = dict(update)
                    equipment_count = normalized.pop("equipment_count", None)
                    if equipment_count is not None:
                        normalized["total"] = equipment_count
                    if "completed" in normalized:
                        normalized["session_completed"] = int(normalized["completed"])
                        normalized["completed"] = skipped + normalized["session_completed"]
                    if cancel_event.is_set() and not checkpoint.is_complete:
                        if "completed" in normalized:
                            normalized.pop("status", None)
                            _set_scan_state(id=job_id, **normalized)
                        raise ScanCancelled()
                    _set_scan_state(id=job_id, **normalized)

                def import_result(result: dict) -> None:
                    action = result.get("import_action")
                    if action != "duplicate":
                        invalidate_equipment_calculability(self.database, result["item_id"])
                    key = {"created": "new_count", "duplicate": "duplicate_count", "updated": "updated_count"}.get(action)
                    if key:
                        with _scan_lock:
                            _scan_state[key] += 1

                def make_scanner():
                    scanner = _build_fast_scanner(
                        database,
                        import_result,
                        serial=serial,
                        claimed_ids=checkpoint.claimed_ids,
                        defer_claim=True,
                    )
                    scanner.progress_callback = progress
                    return scanner

                def on_retry(error: Exception, attempt: int) -> None:
                    if cancel_event.is_set():
                        raise ScanCancelled()
                    checkpoint.status = "running"
                    checkpoint.save()
                    _set_scan_state(id=job_id, status="scanning", error=None, retry_count=attempt)

                progress({"status": "scanning"})
                run_resilient_scan(
                    make_scanner,
                    checkpoint,
                    max_retries=5,
                    retry_delay=1.0,
                    max_retry_delay=8.0,
                    on_retry=on_retry,
                    fatal_exceptions=(ScanCancelled,),
                )
                _set_scan_state(
                    status="completed",
                    completed=skipped + checkpoint.completed,
                    session_completed=checkpoint.completed,
                    total=total_count,
                    row=None,
                    column=None,
                    error=None,
                    retry_count=0,
                )
            finally:
                database.close()
        except ScanCancelled:
            if checkpoint is not None and checkpoint.is_complete:
                checkpoint.status = "completed"
                checkpoint.save()
                _set_scan_state(
                    id=job_id,
                    status="completed",
                    completed=skipped + checkpoint.completed,
                    session_completed=checkpoint.completed,
                    total=total_count,
                    row=None,
                    column=None,
                    error=None,
                )
            elif checkpoint is not None:
                checkpoint.status = "stopped"
                checkpoint.save()
                _set_scan_state(id=job_id, status="stopped", error=None)
            else:
                _set_scan_state(id=job_id, status="stopped", error=None)
        except Exception as error:
            if checkpoint is not None and checkpoint.is_complete:
                checkpoint.status = "completed"
                checkpoint.save()
                _set_scan_state(
                    id=job_id,
                    status="completed",
                    completed=skipped + checkpoint.completed,
                    session_completed=checkpoint.completed,
                    total=total_count,
                    row=None,
                    column=None,
                    error=None,
                )
            elif checkpoint is not None:
                checkpoint.status = "failed"
                checkpoint.save()
                _set_scan_state(id=job_id, status="failed", error=str(error))
            else:
                _set_scan_state(id=job_id, status="failed", error=str(error))

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} - {format % args}")


def create_server(host: str = "127.0.0.1", port: int = 8000, database: Path = DEFAULT_DATABASE) -> ThreadingHTTPServer:
    database = Path(database).resolve()
    initializer = EquipmentDatabase(database)
    try:
        initializer.initialize()
        seed_official_hero_catalog(initializer.connection)
    finally:
        initializer.close()
    initialize_equipment_calculability(database)
    EAIARequestHandler.database = database
    EAIARequestHandler.frontend_root = FRONTEND_DIST
    return ThreadingHTTPServer((host, port), EAIARequestHandler)


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the EAIA frontend and SQLite-backed API")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    server = create_server(args.host, args.port, args.database)
    print(f"EAIA web server: http://{args.host}:{args.port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
