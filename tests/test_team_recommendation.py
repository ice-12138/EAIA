import unittest
from unittest.mock import patch

from equipment_models import EquipmentItem, SetDefinition, Slot
from hero_core_service import (
    HeroCoreError,
    _is_complete_set_variant,
    _recommend_team,
    _resolve_priority_metadata,
    _solve_priority_team,
    _solve_total_team,
)


def item(item_id: str, slot: Slot, set_id: str) -> EquipmentItem:
    return EquipmentItem(item_id=item_id, slot=slot, set_id=set_id)


class TeamRecommendationTests(unittest.TestCase):
    def test_complete_set_constraint_requires_left_two_and_right_three(self):
        definitions = {
            "LEFT": SetDefinition("LEFT", "左套", 2, "left", True),
            "RIGHT": SetDefinition("RIGHT", "右套", 3, "right", True),
            "OTHER": SetDefinition("OTHER", "其他", 3, "right", True),
        }
        valid = (
            item("w", Slot.WEAPON, "LEFT"),
            item("a", Slot.ARMOR, "LEFT"),
            item("b", Slot.BRACELET, "RIGHT"),
            item("n", Slot.NECKLACE, "RIGHT"),
            item("r", Slot.RING, "RIGHT"),
        )
        self.assertTrue(_is_complete_set_variant(valid, definitions))

        broken = valid[:-1] + (item("r2", Slot.RING, "OTHER"),)
        self.assertFalse(_is_complete_set_variant(broken, definitions))

    def test_priority_metadata_groups_by_hero_type_and_respects_order(self):
        def core(name, role, category):
            return {"hero": {"id": name, "name": name, "role": role},
                    "recommendation_profile": {"category": category}}

        rows = [
            ("OUT_A", core("输出甲", "战士", "output")),
            ("OUT_B", core("输出乙", "射手", "output")),
            ("TANK", core("坦克", "守护者", "defense")),
            ("HEAL", core("医师", "医师", "support")),
        ]
        metadata = _resolve_priority_metadata(rows, {
            "hero_priorities": {"output": ["OUT_B", "OUT_A"]},
            "priority_protection": "standard",
        })
        by_hero = metadata["by_hero"]
        self.assertEqual(by_hero["OUT_B"]["hero_type"], "output")
        self.assertEqual(by_hero["OUT_B"]["type_priority"], 1)
        self.assertEqual(by_hero["OUT_A"]["type_priority"], 2)
        self.assertEqual(by_hero["TANK"]["hero_type"], "tank")
        self.assertEqual(by_hero["HEAL"]["hero_type"], "healing")
        self.assertEqual(metadata["priorities"]["output"], ["OUT_B", "OUT_A"])

    def test_priority_metadata_rejects_wrong_type_assignment(self):
        output = {"hero": {"id": "A", "name": "A", "role": "战士"},
                  "recommendation_profile": {"category": "output"}}
        tank = {"hero": {"id": "T", "name": "T", "role": "守护者"},
                "recommendation_profile": {"category": "defense"}}
        with self.assertRaises(HeroCoreError):
            _resolve_priority_metadata([("A", output), ("T", tank)], {
                "hero_priorities": {"tank": ["A", "T"]},
            })

    def test_priority_solver_moves_item_when_high_priority_loss_is_small(self):
        output_a = {"hero": {"id": "A", "name": "A", "role": "战士"},
                    "recommendation_profile": {"category": "output"}}
        output_b = {"hero": {"id": "B", "name": "B", "role": "射手"},
                    "recommendation_profile": {"category": "output"}}
        metadata = _resolve_priority_metadata(
            [("A", output_a), ("B", output_b)],
            {"hero_priorities": {"output": ["A", "B"]}, "priority_protection": "standard"},
        )["by_hero"]
        candidates = {
            "A": [
                {"role_score": 100.0, "item_ids": ["shared", "a1"]},
                {"role_score": 99.0, "item_ids": ["a0", "a1"]},
            ],
            "B": [
                {"role_score": 110.0, "item_ids": ["shared", "b1"]},
                {"role_score": 90.0, "item_ids": ["b0", "b1"]},
            ],
        }
        selected, summary = _solve_priority_team(["A", "B"], candidates, metadata)
        self.assertEqual(selected["A"]["role_score"], 99.0)
        self.assertEqual(selected["B"]["role_score"], 110.0)
        self.assertIn("shared", selected["B"]["item_ids"])
        self.assertTrue(summary["search_complete"])
        self.assertEqual(summary["priority_penalty_total"], 0.0)

    def test_priority_solver_protects_key_hero_from_large_loss(self):
        output_a = {"hero": {"id": "A", "name": "A", "role": "战士"},
                    "recommendation_profile": {"category": "output"}}
        output_b = {"hero": {"id": "B", "name": "B", "role": "射手"},
                    "recommendation_profile": {"category": "output"}}
        metadata = _resolve_priority_metadata(
            [("A", output_a), ("B", output_b)],
            {"hero_priorities": {"output": ["A", "B"]}, "priority_protection": "standard"},
        )["by_hero"]
        candidates = {
            "A": [
                {"role_score": 100.0, "item_ids": ["shared", "a1"]},
                {"role_score": 40.0, "item_ids": ["a0", "a1"]},
            ],
            "B": [
                {"role_score": 105.0, "item_ids": ["shared", "b1"]},
                {"role_score": 100.0, "item_ids": ["b0", "b1"]},
            ],
        }
        selected, summary = _solve_priority_team(["A", "B"], candidates, metadata)
        self.assertEqual(selected["A"]["role_score"], 100.0)
        self.assertIn("shared", selected["A"]["item_ids"])
        self.assertEqual(selected["B"]["role_score"], 100.0)
        self.assertTrue(summary["search_complete"])


    def test_priority_team_integration_accepts_output_tank_and_healer(self):
        def fake_single(database_path, hero_payload, progress_callback=None, top_k_override=None):
            hero_id = hero_payload["hero_core_id"]
            definitions = {
                "SUN_WUKONG": ("output", "equivalent_60s_damage", 100.0,
                               ["w1", "a1", "b1", "n1", "r1"]),
                "BROKKIR": ("tank", "role_score", 2.0,
                            ["w2", "a2", "b2", "n2", "r2"]),
                "DOLORES": ("support", "role_score", 0.8,
                            ["w3", "a3", "b3", "n3", "r3"]),
            }
            category, metric, score, item_ids = definitions[hero_id]
            return {
                "hero_name": hero_id,
                "ranking_metric": metric,
                "recommendation_category": category,
                "results": [{"rank": 1, "role_score": score, "item_ids": item_ids}],
            }

        payload = {
            "team": True,
            "hero_core_ids": ["SUN_WUKONG", "BROKKIR", "DOLORES"],
            "hero_priorities": {
                "output": ["SUN_WUKONG"],
                "tank": ["BROKKIR"],
                "healing": ["DOLORES"],
            },
            "team_mode": "priority",
            "team_candidate_pool": 4,
            "priority_protection": "standard",
        }
        with patch("hero_core_service._recommend_single", side_effect=fake_single):
            result = _recommend_team("unused.db", payload)

        self.assertTrue(result["team"])
        self.assertEqual(result["team_mode"], "priority")
        self.assertTrue(result["team_search_complete"])
        self.assertAlmostEqual(result["team_objective_score"], 3.0, places=6)
        self.assertEqual(result["equipment_conflicts"], 0)
        types = {hero["hero_core_id"]: hero["hero_type"] for hero in result["heroes"]}
        self.assertEqual(types, {"SUN_WUKONG": "output", "BROKKIR": "tank", "DOLORES": "healing"})
        self.assertEqual(result["hero_priorities"]["healing"], ["DOLORES"])
        self.assertTrue(all(hero["type_priority"] == 1 for hero in result["heroes"]))

    def test_priority_team_expands_candidates_when_independent_pools_conflict(self):
        def fake_single(database_path, hero_payload, progress_callback=None, top_k_override=None):
            hero_id = hero_payload["hero_core_id"]
            excluded = set(hero_payload.get("exclude_item_ids") or [])
            shared = [] if "shared" in excluded else ["shared"]
            rows = [{
                "role_score": 100.0,
                "item_ids": shared + [f"{hero_id}_w", f"{hero_id}_a", f"{hero_id}_b", f"{hero_id}_n", f"{hero_id}_r"],
            }]
            return {
                "hero_name": hero_id,
                "ranking_metric": "equivalent_60s_damage",
                "recommendation_category": "output",
                "results": rows,
            }

        payload = {
            "team": True,
            "hero_core_ids": ["SUN_WUKONG", "HATSSUT"],
            "hero_priorities": {"output": ["SUN_WUKONG", "HATSSUT"]},
            "team_mode": "priority",
            "team_candidate_pool": 4,
            "priority_protection": "standard",
        }
        with patch("hero_core_service._recommend_single", side_effect=fake_single):
            result = _recommend_team("unused.db", payload)

        self.assertEqual(result["equipment_conflicts"], 0)
        self.assertTrue(result["candidate_expansion"]["used"])
        self.assertGreaterEqual(result["candidate_expansion"]["added_candidates"], 1)
        item_ids = [item for hero in result["heroes"] for item in hero["build"]["item_ids"]]
        self.assertEqual(len(item_ids), len(set(item_ids)))

    def test_total_team_solver_sacrifices_local_best_for_global_score(self):
        candidates = {
            "A": [
                {"role_score": 100.0, "item_ids": ["shared", "a1", "a2", "a3", "a4"]},
                {"role_score": 90.0, "item_ids": ["a0", "a1", "a2", "a3", "a4"]},
            ],
            "B": [
                {"role_score": 95.0, "item_ids": ["shared", "b1", "b2", "b3", "b4"]},
                {"role_score": 30.0, "item_ids": ["b0", "b1", "b2", "b3", "b4"]},
            ],
        }
        selected = _solve_total_team(["A", "B"], candidates)
        self.assertEqual(selected["A"]["role_score"], 90.0)
        self.assertEqual(selected["B"]["role_score"], 95.0)
        self.assertFalse(set(selected["A"]["item_ids"]) & set(selected["B"]["item_ids"]))


if __name__ == "__main__":
    unittest.main()
