import tempfile
import unittest
from pathlib import Path

from equipment_db import EquipmentDatabase
from equipment_upgrade_recommendation import current_level_item
from hero_core_service import recommend_hero_core
from optimizer_projection import OptimizerEquipmentDatabase


class EquipmentUpgradeRecommendationTests(unittest.TestCase):
    SLOTS = (
        ("W0", "weapon", "ATK_FLAT", 300.0, 0),
        ("A16", "armor", "HP_FLAT", 3600.0, 16),
        ("B8", "bracelet", "ATK_PCT", 0.33, 8),
        ("N16", "necklace", "CRIT_RATE", 0.66, 16),
        ("R16", "ring", "CRIT_DMG", 0.72, 16),
    )
    SUB_STATS = (
        (1, "CRIT_RATE", 0.10, 4),
        (2, "CRIT_DMG", 0.20, 8),
        (3, "ATK_SPEED", 30.0, 12),
        (4, "ATK_PCT", 0.08, 16),
    )

    def _database(self, directory: str, *, levels: dict[str, int] | None = None) -> Path:
        path = Path(directory) / "equipment.db"
        database = EquipmentDatabase(path)
        database.initialize()
        try:
            database.connection.execute(
                "INSERT OR IGNORE INTO sets(set_id,set_name,required_pieces,slot_group,output_set) "
                "VALUES ('TEST_NONE','测试无套装',99,NULL,1)"
            )
            for item_id, slot, main_type, main_value, default_level in self.SLOTS:
                level = (levels or {}).get(item_id, default_level)
                database.connection.execute(
                    """INSERT INTO equipment(
                         item_id,slot,set_id,locked,available,slot_id,quality_id,
                         enhancement_level,item_locked
                       ) VALUES (?,?,?,?,?,?,?,?,?)""",
                    (item_id, slot, "TEST_NONE", 0, 1, slot, "mythic_red", level, 0),
                )
                rows = [(item_id, 0, "main", main_type, main_value, 0, 1, None)]
                for index, stat_type, actual, unlock_level in self.SUB_STATS:
                    unlocked = level >= unlock_level
                    rows.append((
                        item_id,
                        index,
                        "sub",
                        stat_type,
                        actual if unlocked else None,
                        0 if unlocked else unlock_level,
                        1 if unlocked else 0,
                        "gold",
                    ))
                database.connection.executemany(
                    """INSERT INTO equipment_stats(
                         item_id,stat_index,stat_source,stat_type,stat_value,
                         unlock_level,is_unlocked,roll_grade_id
                       ) VALUES (?,?,?,?,?,?,?,?)""",
                    rows,
                )
            database.connection.commit()
        finally:
            database.close()
        return path

    @staticmethod
    def _payload() -> dict:
        return {
            "hero_core_id": "SUN_WUKONG",
            "top_k": 1,
            "candidate_per_slot": 1,
            "min_relevant_substats": 0,
            "trials": 1,
            "screening_trials": 1,
            "screening_warmup": 0,
            "screening_measurement": 60,
            "warmup": 0,
            "measurement": 60,
            "upgrade_trials": 1,
            "upgrade_measurement": 60,
            "target_def": 0,
        }

    def test_recommendation_prioritises_underleveled_equipped_items(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(directory)
            result = recommend_hero_core(path, self._payload())

            self.assertNotIn("enhancement_recommendation_error", result)
            model = result["enhancement_recommendation_model"]
            self.assertEqual(model["mode"], "one_item_current_others_at_cap")
            self.assertEqual(model["computed_build_count"], 1)
            self.assertEqual(model["upgrade_item_count"], 2)

            build = result["results"][0]
            recommendations = build["enhancement_recommendations"]
            self.assertEqual({row["item_id"] for row in recommendations}, {"W0", "B8"})
            self.assertEqual({row["target_level"] for row in recommendations}, {16})
            self.assertEqual([row["rank"] for row in recommendations], [1, 2])
            self.assertGreaterEqual(
                recommendations[0]["estimated_gain"], recommendations[1]["estimated_gain"]
            )
            for row in recommendations:
                self.assertLess(row["current_level"], row["target_level"])
                self.assertEqual(row["levels_remaining"], row["target_level"] - row["current_level"])
                self.assertGreaterEqual(row["estimated_gain"], 0.0)
                self.assertEqual(row["metric"], "equivalent_60s_damage")
                self.assertGreater(row["score_if_upgraded"], 0.0)
            self.assertFalse(build["enhancement_recommendation_meta"]["all_at_cap"])

    def test_all_cap_build_reports_no_enhancement_work(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(
                directory,
                levels={item_id: 16 for item_id, *_ in self.SLOTS},
            )
            result = recommend_hero_core(path, self._payload())

            build = result["results"][0]
            self.assertEqual(build["enhancement_recommendations"], [])
            self.assertTrue(build["enhancement_recommendation_meta"]["all_at_cap"])
            self.assertEqual(result["enhancement_recommendation_model"]["upgrade_item_count"], 0)

    def test_current_level_item_keeps_only_observed_unlocked_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(directory)
            database = OptimizerEquipmentDatabase(path)
            try:
                database.initialize()
                projected = database.load_equipment(["B8"])[0]
                report = database.projection_reports["B8"]
                current = current_level_item(projected, report)
            finally:
                database.close()

            self.assertEqual(current.level, 8)
            self.assertEqual(
                [(stat.stat_index, stat.stat_type.value, stat.stat_value) for stat in current.stats],
                [(0, "ATK_PCT", 0.33), (1, "CRIT_RATE", 0.10), (2, "CRIT_DMG", 0.20)],
            )


if __name__ == "__main__":
    unittest.main()
