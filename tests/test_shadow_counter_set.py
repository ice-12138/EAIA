import tempfile
import unittest
from pathlib import Path

from equipment_db import EquipmentDatabase
from equipment_models import EffectType, EquipmentItem, EquipmentStat, Slot, StatType
from equipment_recommendation_prefilter import prefilter_equipment
from equipment_set_variants import load_optimizer_set_effects
from global_bonuses import ALL_FIELDS
from hero_core_engine import HeroCoreSimulator

SHADOW_SET_ID = "set_wicked_vengeance"


def _core():
    return {
        "schema_version": "1.0",
        "core_version": "shadow-counter-test",
        "hero": {
            "id": "SHADOW_TEST",
            "name": "幽影测试",
            "base_stats": {
                "atk": 100.0,
                "hp": 1000.0,
                "crit_rate": 0.0,
                "crit_dmg": 1.5,
                "atk_speed": 100.0,
                "attack_interval": 2.0,
            },
        },
        "resources": {},
        "state": {},
        "buffs": {},
        "summons": {},
        "skills": {
            "basic": {
                "id": "basic",
                "name": "普攻",
                "kind": "basic",
                "coefficient": 1.0,
                "hit_count": 1,
                "can_crit": False,
                "tags": ["basic_attack", "physical"],
            }
        },
        "triggers": [],
        "policies": {},
        "default_policy": "",
    }


def _insert_piece(database, item_id, slot, set_id):
    database.connection.execute(
        """INSERT INTO equipment(
             item_id,slot,set_id,locked,available,slot_id,quality_id,enhancement_level,item_locked
           ) VALUES (?,?,?,?,?,?,?,?,?)""",
        (item_id, slot, set_id, 0, 1, slot, "mythic_red", 16, 0),
    )
    database.connection.executemany(
        """INSERT INTO equipment_stats(
             item_id,stat_index,stat_source,stat_type,stat_value,unlock_level,is_unlocked,roll_grade_id,estimate_override
           ) VALUES (?,?,?,?,?,?,?,?,?)""",
        [
            (item_id, 0, "main", "ATK_FLAT", 0.0, 0, 1, None, None),
            (item_id, 1, "sub", "ATK_PCT", 0.10, 0, 1, None, None),
            (item_id, 2, "sub", "CRIT_RATE", 0.05, 0, 1, None, None),
        ],
    )


class ShadowCounterSetTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db = EquipmentDatabase(Path(self.temp_dir.name) / "equipment.db")
        self.db.initialize()
        self.db.save_global_bonuses({field: 0.0 for field in ALL_FIELDS})

    def tearDown(self):
        self.db.close()
        self.temp_dir.cleanup()

    def test_current_screenshot_definition_has_correct_metadata_and_effects(self):
        row = self.db.connection.execute(
            "SELECT * FROM sets WHERE set_id=?", (SHADOW_SET_ID,)
        ).fetchone()
        self.assertEqual(row["set_name"], "幽影反击")
        self.assertEqual(row["required_pieces"], 2)
        self.assertEqual(row["slot_group"], "left")
        self.assertEqual(row["category_id"], "output")
        self.assertEqual(row["output_set"], 1)
        self.assertEqual(row["set_tier_id"], "T3")

        effects = {
            effect.effect_id: effect for effect in load_optimizer_set_effects(self.db)
        }
        crit_damage = effects["eff_wicked_cd"]
        self.assertEqual(crit_damage.effect_type, EffectType.CRIT_DMG)
        self.assertEqual(crit_damage.trigger, "always")
        self.assertAlmostEqual(crit_damage.value, 0.40)
        attack = effects["eff_wicked_atk"]
        self.assertEqual(attack.effect_type, EffectType.ATK_PCT)
        self.assertEqual(attack.trigger, "always")
        self.assertAlmostEqual(attack.value, 0.10)
        alias = self.db.connection.execute(
            "SELECT canonical_text FROM ocr_aliases WHERE entity_type='set' AND entity_key=? AND alias_text='邪恶复仇'",
            (SHADOW_SET_ID,),
        ).fetchone()
        self.assertIsNotNone(alias)
        self.assertEqual(alias["canonical_text"], "幽影反击")

    def test_output_prefilter_keeps_verified_shadow_counter_items(self):
        items = [
            EquipmentItem(
                item_id="W",
                slot=Slot.WEAPON,
                set_id=SHADOW_SET_ID,
                stats=(
                    EquipmentStat("W", "sub", StatType.ATK_PCT, 0.20, 1),
                    EquipmentStat("W", "sub", StatType.CRIT_RATE, 0.10, 2),
                ),
            ),
            EquipmentItem(
                item_id="A",
                slot=Slot.ARMOR,
                set_id=SHADOW_SET_ID,
                stats=(
                    EquipmentStat("A", "sub", StatType.ATK_PCT, 0.20, 1),
                    EquipmentStat("A", "sub", StatType.CRIT_DMG, 0.20, 2),
                ),
            ),
        ]
        kept, report = prefilter_equipment(
            self.db,
            {"recommendation_profile": {"category": "output"}},
            items,
        )
        self.assertEqual([item.item_id for item in kept], ["W", "A"])
        self.assertEqual(report["removed_item_count"], 0)

    def test_two_pieces_activate_verified_crit_damage_and_attack(self):
        _insert_piece(self.db, "W", "weapon", SHADOW_SET_ID)
        _insert_piece(self.db, "A", "armor", SHADOW_SET_ID)
        self.db.connection.commit()
        simulator = HeroCoreSimulator(
            _core(),
            database=self.db,
            item_ids=["W", "A"],
            warmup=0.0,
            measurement=0.1,
        )
        self.assertIn(SHADOW_SET_ID, simulator.active_sets)
        self.assertAlmostEqual(simulator.panel["crit_dmg"], 1.9, places=9)
        self.assertAlmostEqual(simulator.panel["atk"], 130.0, places=9)


if __name__ == "__main__":
    unittest.main()
