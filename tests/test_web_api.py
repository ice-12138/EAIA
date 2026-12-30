import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from equipment_db import EquipmentDatabase
from equipment_scan_checkpoint import ScanCheckpoint
from official_hero_data import seed_official_hero_catalog
import web_api
from web_api import database_payload, global_bonuses_payload, update_global_bonuses


class WebApiDatabaseTests(unittest.TestCase):
    def test_payloads_are_read_from_sqlite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equipment.db"
            database = EquipmentDatabase(path)
            try:
                database.initialize()
                seed_official_hero_catalog(database.connection)
                database.connection.execute(
                    "INSERT INTO sets(set_id,set_name,required_pieces,slot_group,output_set) VALUES (?,?,?,?,?)",
                    ("API_SET", "API 测试套装", 2, "right3", 1),
                )
                database.connection.commit()
            finally:
                database.close()

            heroes, catalog, equipment = database_payload(path)
            self.assertGreaterEqual(len(heroes["heroes"]), 58)
            self.assertIn("API_SET", {row["set_id"] for row in catalog["sets"]})
            self.assertIn("v_equipment_full", equipment)
            self.assertIsInstance(heroes["skills"][0]["hero_key"], str)

    def test_global_bonuses_api_functions_persist_frontend_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equipment.db"
            database = EquipmentDatabase(path)
            try:
                database.initialize()
            finally:
                database.close()

            payload = global_bonuses_payload(path)
            self.assertAlmostEqual(payload["values"]["attack_pct"], 0.14)
            self.assertEqual(payload["values"]["atk_speed"], 27.0)
            self.assertEqual(payload["attack_speed_model"]["points_per_ratio"], 400.0)

            updated = update_global_bonuses(path, {
                "values": {"attack_pct": 0.25, "atk_speed": 35.0},
            })
            self.assertAlmostEqual(updated["values"]["attack_pct"], 0.25)
            self.assertEqual(updated["values"]["atk_speed"], 35.0)

            reloaded = global_bonuses_payload(path)
            self.assertAlmostEqual(reloaded["values"]["attack_pct"], 0.25)
            self.assertEqual(reloaded["values"]["atk_speed"], 35.0)
            self.assertAlmostEqual(reloaded["values"]["hp_pct"], 0.27)


class WebApiJobTests(unittest.TestCase):
    def test_scan_keeps_stopping_state_and_freezes_elapsed_time(self):
        state = {**web_api._scan_state, "status": "stopping", "started_at": 10.0,
                 "finished_at": None, "session_total": 4, "session_completed": 0}
        with patch.object(web_api, "_scan_state", state):
            web_api._set_scan_state(status="scanning", session_completed=2)
            self.assertEqual(state["status"], "stopping")
            with patch.object(web_api.time, "monotonic", return_value=14.0):
                web_api._set_scan_state(status="stopped")
            with patch.object(web_api.time, "monotonic", return_value=30.0):
                result = web_api.scan_status(include_review=False)
        self.assertEqual(result["session_total"], 4)
        self.assertEqual(result["elapsed_seconds"], 4.0)
        self.assertEqual(result["average_seconds"], 2.0)

    def test_queue_uses_requested_inventory_and_retains_team_name(self):
        database = Path("temporary-inventory.db")
        running = threading.Event()
        release = threading.Event()

        def recommend(path, payload, progress_callback):
            progress_callback({"phase": "screening", "hero_name": "Current Hero"})
            running.set()
            release.wait(timeout=5)
            return {"team": True, "path": str(path)}

        with (patch.object(web_api, "_recommend_jobs", {}),
              patch.object(web_api, "_recommend_queue", []),
              patch.object(web_api, "_recommend_worker", None),
              patch.object(web_api, "recommend_hero_core", side_effect=recommend)):
            job_id = web_api._enqueue_recommendation({"team": True, "hero_name": "Team Roster"}, database)
            worker = web_api._recommend_worker
            try:
                self.assertTrue(running.wait(timeout=5))
                job = web_api.recommend_status()["jobs"][0]
                self.assertEqual(job["mode"], "team")
                self.assertEqual(job["hero_name"], "Team Roster")
                self.assertNotIn("result", job)
                waiting = web_api._enqueue_recommendation({"hero_name": "Next Hero"}, database)
                self.assertEqual(web_api.cancel_recommendation(waiting)["status"], "cancelled")
            finally:
                release.set()
                worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            result = web_api.recommend_status(job_id)["jobs"][0]
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["result"]["path"], str(database))
            self.assertNotIn("result", web_api.recommend_status()["jobs"][0])

    def test_scan_worker_resumes_checkpoint_and_defers_claimed_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database_path = root / "equipment.db"
            checkpoint_path = root / "checkpoint.json"
            checkpoint = ScanCheckpoint.open(
                checkpoint_path,
                database=database_path,
                start_row=1,
                start_column=1,
                end_row=1,
                end_column=2,
                columns=8,
                visible_rows=4,
            )
            checkpoint.commit_record(
                next_row=1,
                next_column=2,
                completed=1,
                item_id="prior-item",
                last_selected_screen_row=0,
                last_selected_column=1,
            )
            builder_calls = []

            class FakeScanner:
                def __init__(self):
                    self.progress_callback = None

                def scan_with_checkpoint(self, state):
                    self.progress_callback(
                        {"status": "scanning", "completed": state.completed}
                    )
                    assert (state.next_row, state.next_column) == (1, 2)
                    state.commit_record(
                        next_row=None,
                        next_column=None,
                        completed=2,
                        item_id="resumed-item",
                        last_selected_screen_row=0,
                        last_selected_column=2,
                        status="completed",
                    )
                    self.progress_callback(
                        {"status": "scanning", "completed": 2, "row": 1, "column": 2}
                    )
                    return []

            def build_scanner(database, result_callback=None, **kwargs):
                builder_calls.append((database.path, result_callback, kwargs))
                return FakeScanner()

            state = {
                **web_api._scan_state,
                "id": "job",
                "status": "starting",
                "completed": 1,
                "total": 2,
                "row": None,
                "column": None,
                "error": None,
                "new_count": 0,
                "duplicate_count": 0,
                "updated_count": 0,
                "session_completed": 1,
                "retry_count": 0,
                "session_total": 2,
                "started_at": 0.0,
                "finished_at": None,
            }
            handler = SimpleNamespace(database=database_path)
            cancel_event = threading.Event()
            with (
                patch.object(web_api, "_scan_state", state),
                patch("run_equipment_scan._build_fast_scanner", side_effect=build_scanner),
            ):
                web_api.EAIARequestHandler._run_scan(
                    handler,
                    "job",
                    1,
                    0,
                    1,
                    2,
                    cancel_event,
                    "serial-1",
                    checkpoint_path,
                )

            self.assertEqual(state["status"], "completed")
            self.assertEqual(state["completed"], 2)
            self.assertEqual(state["session_completed"], 2)
            self.assertEqual(len(builder_calls), 1)
            self.assertTrue(builder_calls[0][2]["defer_claim"])
            self.assertIn("prior-item", builder_calls[0][2]["claimed_ids"])
            saved = ScanCheckpoint.load(checkpoint_path)
            self.assertEqual(saved.completed, 2)
            self.assertEqual(saved.claimed_ids, {"prior-item", "resumed-item"})


if __name__ == "__main__":
    unittest.main()
