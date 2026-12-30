import math
import tempfile
import unittest
from pathlib import Path

from equipment_db import EquipmentDatabase
from equipment_rules import GameRules
from global_bonuses import DEFAULT_GLOBAL_BONUSES
from hero_core_engine import HeroCoreSimulator


def _core():
    return {
        "schema_version": "1.0",
        "core_version": "global-bonus-test",
        "hero": {
            "id": "GLOBAL_TEST",
            "name": "Global Test",
            "damage_type": "physical",
            "base_stats": {
                "atk": 1000.0,
                "hp": 10000.0,
                "def": 500.0,
                "crit_rate": 0.0,
                "crit_dmg": 1.5,
                "atk_speed": 100.0,
                "attack_interval": 2.6,
                "rage_regen": 0.0,
                "healing_effect": 0.0,
            },
        },
        "resources": {},
        "state": {},
        "buffs": {},
        "summons": {},
        "skills": {
            "basic": {
                "id": "basic",
                "name": "basic",
                "kind": "basic",
                "coefficient": 1.0,
                "hit_count": 1,
                "can_crit": True,
                "initial_cooldown": 0.0,
                "target_cap": 1,
                "tags": ["basic_attack", "physical"],
            },
        },
        "triggers": [],
        "policies": {},
        "default_policy": "",
    }


class GlobalBonusTests(unittest.TestCase):
    def test_fresh_database_seeds_pantheon_defaults_and_persists_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "equipment.db"
            database = EquipmentDatabase(path)
            try:
                database.initialize()
                self.assertEqual(database.load_global_bonuses(), DEFAULT_GLOBAL_BONUSES)
                saved = database.save_global_bonuses({"attack_pct": 0.20, "atk_speed": 40.0})
                self.assertAlmostEqual(saved["attack_pct"], 0.20)
                self.assertAlmostEqual(saved["hp_pct"], 0.27)
                self.assertEqual(saved["atk_speed"], 40.0)
            finally:
                database.close()

            reopened = EquipmentDatabase(path)
            try:
                reopened.initialize()
                persisted = reopened.load_global_bonuses()
                self.assertAlmostEqual(persisted["attack_pct"], 0.20)
                self.assertEqual(persisted["atk_speed"], 40.0)
            finally:
                reopened.close()

    def test_rules_apply_base_scaled_attack_and_hp_plus_other_panel_stats(self):
        rules = GameRules.from_mapping({
            "global_hero_bonuses": {
                "attack_pct": 0.14,
                "hp_pct": 0.27,
                "rage_recovery_efficiency": 0.40,
                "crit_dmg": 0.14,
                "atk_speed": 27.0,
                "healing_effect": 0.14,
            },
        })
        panel = rules.apply_global_bonuses(
            base_atk=1000.0,
            atk=1200.0,
            base_hp=10000.0,
            hp=12000.0,
            crit_dmg=1.50,
            atk_speed=100.0,
            rage_regen=0.10,
            healing_effect=0.05,
        )
        self.assertAlmostEqual(panel["atk"], 1340.0)
        self.assertAlmostEqual(panel["hp"], 14700.0)
        self.assertAlmostEqual(panel["crit_dmg"], 1.64)
        self.assertAlmostEqual(panel["atk_speed"], 127.0)
        self.assertAlmostEqual(panel["rage_regen"], 0.50)
        self.assertAlmostEqual(panel["healing_effect"], 0.19)

    def test_herocore_panel_and_attack_interval_use_global_bonuses(self):
        with tempfile.TemporaryDirectory() as directory:
            database = EquipmentDatabase(Path(directory) / "equipment.db")
            try:
                database.initialize()
                simulator = HeroCoreSimulator(
                    _core(), database=database, item_ids=[], warmup=0.0, measurement=1.0
                )
                self.assertAlmostEqual(simulator.panel["atk"], 1140.0)
                self.assertAlmostEqual(simulator.panel["hp"], 12700.0)
                self.assertAlmostEqual(simulator.panel["crit_dmg"], 1.64)
                self.assertEqual(simulator.panel["atk_speed"], 127.0)
                self.assertAlmostEqual(simulator.panel["rage_regen"], 0.40)
                self.assertAlmostEqual(simulator.panel["healing_effect"], 0.14)
                self.assertAlmostEqual(
                    simulator.panel["attack_interval"], 2.6 / (1.0 + 27.0 / 400.0), places=9
                )
            finally:
                database.close()

    def test_validation_rejects_non_finite_values(self):
        database_path = Path(tempfile.gettempdir()) / "eaia-global-validation.db"
        database = EquipmentDatabase(database_path)
        try:
            database.initialize()
            with self.assertRaises(ValueError):
                database.save_global_bonuses({"attack_pct": math.nan})
        finally:
            database.close()
            database_path.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
