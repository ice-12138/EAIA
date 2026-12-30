"""V2.2 equipment dictionary schema and seed data support."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path


V22_SCHEMA = """
CREATE TABLE IF NOT EXISTS equipment_categories (
 category_id TEXT PRIMARY KEY, category_name TEXT NOT NULL UNIQUE, description TEXT, sort_order INTEGER
);
CREATE TABLE IF NOT EXISTS equipment_slots (
 slot_id TEXT PRIMARY KEY, slot_name TEXT NOT NULL UNIQUE, slot_group TEXT NOT NULL CHECK(slot_group IN ('left','right')),
 set_piece_group INTEGER, sort_order INTEGER, notes TEXT
);
CREATE TABLE IF NOT EXISTS set_tiers (
 set_tier_id TEXT PRIMARY KEY, set_tier_name TEXT NOT NULL UNIQUE, tier_rank INTEGER NOT NULL, notes TEXT
);
CREATE TABLE IF NOT EXISTS gear_qualities (
 quality_id TEXT PRIMARY KEY, quality_name TEXT NOT NULL UNIQUE, quality_rank INTEGER NOT NULL,
 max_enhancement_level INTEGER, has_special_roll_rule INTEGER NOT NULL DEFAULT 0 CHECK(has_special_roll_rule IN (0,1)), notes TEXT
);
CREATE TABLE IF NOT EXISTS stat_roll_grades (
 roll_grade_id TEXT PRIMARY KEY, roll_grade_name TEXT NOT NULL UNIQUE, grade_rank INTEGER NOT NULL,
 is_max_grade INTEGER NOT NULL DEFAULT 0 CHECK(is_max_grade IN (0,1)), notes TEXT
);
CREATE TABLE IF NOT EXISTS stat_definitions (
 stat_type TEXT PRIMARY KEY, stat_name TEXT NOT NULL UNIQUE, stat_family TEXT, unit_type TEXT, stack_mode TEXT,
 can_main_stat INTEGER NOT NULL DEFAULT 0 CHECK(can_main_stat IN (0,1)), can_sub_stat INTEGER NOT NULL DEFAULT 0 CHECK(can_sub_stat IN (0,1)),
 ocr_priority INTEGER NOT NULL DEFAULT 0, description TEXT, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS stat_category_map (
 stat_type TEXT NOT NULL REFERENCES stat_definitions(stat_type), category_id TEXT NOT NULL REFERENCES equipment_categories(category_id),
 relevance_weight REAL NOT NULL DEFAULT 1.0, notes TEXT, PRIMARY KEY(stat_type, category_id)
);
CREATE TABLE IF NOT EXISTS stat_slot_rules (
 slot_id TEXT NOT NULL REFERENCES equipment_slots(slot_id), stat_source TEXT NOT NULL CHECK(stat_source IN ('main','sub')),
 stat_type TEXT NOT NULL REFERENCES stat_definitions(stat_type), allowed INTEGER NOT NULL DEFAULT 1 CHECK(allowed IN (0,1)),
 version TEXT, notes TEXT, PRIMARY KEY(slot_id, stat_source, stat_type)
);
CREATE TABLE IF NOT EXISTS stat_value_ranges (
 range_id INTEGER PRIMARY KEY AUTOINCREMENT, stat_type TEXT NOT NULL REFERENCES stat_definitions(stat_type), stat_source TEXT NOT NULL CHECK(stat_source IN ('main','sub')),
 quality_id TEXT REFERENCES gear_qualities(quality_id), roll_grade_id TEXT REFERENCES stat_roll_grades(roll_grade_id), slot_id TEXT REFERENCES equipment_slots(slot_id),
 set_tier_id TEXT REFERENCES set_tiers(set_tier_id), min_value REAL, max_value REAL, mean_value REAL, median_value REAL,
 observed_min REAL, observed_max REAL, sample_count INTEGER NOT NULL DEFAULT 0, distribution_type TEXT, data_source TEXT, game_version TEXT,
 confidence REAL CHECK(confidence IS NULL OR confidence BETWEEN 0 AND 1), range_status TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS stat_roll_probabilities (
 probability_id INTEGER PRIMARY KEY AUTOINCREMENT, quality_id TEXT NOT NULL REFERENCES gear_qualities(quality_id), stat_type TEXT REFERENCES stat_definitions(stat_type),
 set_tier_id TEXT REFERENCES set_tiers(set_tier_id), roll_grade_id TEXT NOT NULL REFERENCES stat_roll_grades(roll_grade_id), probability REAL NOT NULL CHECK(probability BETWEEN 0 AND 1),
 sample_count INTEGER NOT NULL DEFAULT 0, data_source TEXT, game_version TEXT, confidence REAL CHECK(confidence IS NULL OR confidence BETWEEN 0 AND 1), enabled_in_optimizer INTEGER NOT NULL DEFAULT 0, notes TEXT
);
CREATE TABLE IF NOT EXISTS main_stat_max_values (
 quality_id TEXT NOT NULL REFERENCES gear_qualities(quality_id), slot_scope TEXT NOT NULL, stat_type TEXT NOT NULL REFERENCES stat_definitions(stat_type),
 max_enhancement_level INTEGER NOT NULL, max_value_at_level_cap REAL, observed_max REAL, confirmation_count INTEGER NOT NULL DEFAULT 0,
 value_status TEXT NOT NULL CHECK(value_status IN ('unknown','provisional','verified','conflict')), data_source TEXT, game_version TEXT,
 confidence REAL CHECK(confidence IS NULL OR confidence BETWEEN 0 AND 1), notes TEXT, PRIMARY KEY(quality_id, slot_scope, stat_type)
);
CREATE TABLE IF NOT EXISTS set_evolutions (
 from_set_id TEXT NOT NULL, to_set_id TEXT NOT NULL, material_type TEXT, notes TEXT, PRIMARY KEY(from_set_id, to_set_id)
);
CREATE TABLE IF NOT EXISTS special_effect_definitions (
 special_effect_id TEXT PRIMARY KEY, special_type TEXT NOT NULL, special_name TEXT NOT NULL, category_id TEXT REFERENCES equipment_categories(category_id),
 effect_type TEXT, stat_type TEXT REFERENCES stat_definitions(stat_type), value_min REAL, value_max REAL, known_value TEXT, trigger TEXT, duration REAL, condition TEXT, game_version TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS equipment_special_effects (
 item_id TEXT NOT NULL REFERENCES equipment(item_id) ON DELETE CASCADE, special_effect_id TEXT NOT NULL REFERENCES special_effect_definitions(special_effect_id),
 rolled_value REAL, target_hero_id TEXT, target_faction_id TEXT, PRIMARY KEY(item_id, special_effect_id)
);
CREATE TABLE IF NOT EXISTS ocr_aliases (
 alias_id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_key TEXT NOT NULL, canonical_text TEXT NOT NULL, alias_text TEXT NOT NULL,
 normalized_alias TEXT, locale TEXT NOT NULL DEFAULT 'zh-CN', priority INTEGER NOT NULL DEFAULT 0, source TEXT, active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), notes TEXT
);
CREATE TABLE IF NOT EXISTS ocr_import_queue (
 import_id INTEGER PRIMARY KEY AUTOINCREMENT, source_ref TEXT, raw_ocr_text TEXT, parsed_json TEXT, overall_confidence REAL,
 validation_status TEXT NOT NULL DEFAULT 'pending' CHECK(validation_status IN ('pending','pass','warning','reject')), linked_item_id TEXT REFERENCES equipment(item_id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS ocr_correction_log (
 correction_id INTEGER PRIMARY KEY AUTOINCREMENT, import_id INTEGER NOT NULL REFERENCES ocr_import_queue(import_id), entity_type TEXT, raw_text TEXT,
 predicted_key TEXT, corrected_key TEXT NOT NULL, confidence_before REAL, user_confirmed INTEGER NOT NULL DEFAULT 1 CHECK(user_confirmed IN (0,1)),
 promote_to_alias INTEGER NOT NULL DEFAULT 0 CHECK(promote_to_alias IN (0,1)), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


V22_ALTER_COLUMNS = {
    "heroes": {
        "hero_class": "TEXT", "hp_base": "REAL", "def_base": "REAL", "rage_regen_base": "REAL NOT NULL DEFAULT 0",
        "healing_effect_base": "REAL NOT NULL DEFAULT 0", "notes": "TEXT",
    },
    "sets": {
        "set_tier_id": "TEXT", "category_id": "TEXT", "active": "INTEGER NOT NULL DEFAULT 1", "game_version": "TEXT", "notes": "TEXT",
    },
    "set_effects": {
        "effect_category_id": "TEXT", "stat_type": "TEXT", "mechanic_class": "TEXT", "game_version": "TEXT", "notes": "TEXT",
        "enabled_in_optimizer": "INTEGER NOT NULL DEFAULT 1",
    },
    "equipment": {
        "slot_id": "TEXT", "quality_id": "TEXT", "enhancement_level": "INTEGER NOT NULL DEFAULT 0", "item_locked": "INTEGER NOT NULL DEFAULT 0",
        "equipped_hero_id": "TEXT", "source": "TEXT", "created_at": "TEXT", "updated_at": "TEXT", "notes": "TEXT", "is_ancient": "INTEGER NOT NULL DEFAULT 0",
    },
    "equipment_stats": {
        "stat_index": "INTEGER NOT NULL DEFAULT 0", "unlock_level": "INTEGER NOT NULL DEFAULT 0", "is_unlocked": "INTEGER NOT NULL DEFAULT 1",
        "roll_grade_id": "TEXT", "estimate_override": "REAL", "value_confidence": "REAL NOT NULL DEFAULT 1.0", "notes": "TEXT",
    },
    "scenarios": {
        "target_count_default": "INTEGER", "target_count_user_input": "INTEGER NOT NULL DEFAULT 0", "targets_stationary": "INTEGER NOT NULL DEFAULT 1", "targets_immortal": "INTEGER NOT NULL DEFAULT 1",
    },
    "game_rules": {"game_version": "TEXT", "source": "TEXT", "confidence": "REAL", "updated_at": "TEXT"},
    "main_stat_max_values": {"max_enhancement_level": "INTEGER", "observed_max": "REAL", "confidence": "REAL", "notes": "TEXT"},
    "stat_value_ranges": {
        "stat_source": "TEXT", "quality_id": "TEXT", "slot_id": "TEXT", "set_tier_id": "TEXT", "min_value": "REAL",
        "max_value": "REAL", "mean_value": "REAL", "median_value": "REAL", "distribution_type": "TEXT", "game_version": "TEXT",
        "confidence": "REAL", "notes": "TEXT",
    },
}


def ensure_v22_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(V22_SCHEMA)
    for table, columns in V22_ALTER_COLUMNS.items():
        existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, declaration in columns.items():
            if name not in existing:
                connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
    connection.executescript("""
    CREATE VIEW IF NOT EXISTS v_set_catalog AS
      SELECT s.set_id, s.set_name, s.set_tier_id, s.required_pieces, s.slot_group, s.category_id,
             e.effect_id, e.effect_type, e.stat_type, e.value, e.applies_to, e.trigger, e.enabled_in_optimizer
      FROM sets s LEFT JOIN set_effects e ON e.set_id = s.set_id;
    DROP VIEW IF EXISTS v_equipment_full;
    CREATE VIEW v_equipment_full AS
      SELECT e.item_id, COALESCE(e.slot_id, e.slot) AS slot_id, e.set_id, COALESCE(e.quality_id, e.tier) AS quality_id,
             e.level, e.enhancement_level, e.available, s.set_name, s.category_id, es.stat_index, es.stat_source,
             COALESCE(es.stat_type, '') AS stat_type, es.stat_value, es.is_unlocked, es.estimate_override, es.value_confidence,
             er.main_stat_name, er.main_stat_value, er.sub_stat_1_name, er.sub_stat_1_value,
             er.sub_stat_2_name, er.sub_stat_2_value, er.sub_stat_3_name, er.sub_stat_3_value,
             er.sub_stat_4_name, er.sub_stat_4_value
      FROM equipment e LEFT JOIN sets s ON s.set_id = e.set_id
      LEFT JOIN equipment_stats es ON es.item_id = e.item_id
      LEFT JOIN equipment_recognition er ON er.item_id = e.item_id;
    """)


def _verified_effect(
    effect_id: str,
    *,
    effect_type: str,
    value: float,
    stat_type: str | None,
    applies_to: str = "self",
    trigger: str = "passive",
    duration: float = 0.0,
    max_stacks: int = 1,
    stack_rule: str = "add",
    condition: str | None = None,
    category: str = "output",
    mechanic_class: str = "direct",
    requires_dot: int = 0,
    approximate: int = 0,
    enabled_in_optimizer: int = 1,
    notes: str | None = None,
    game_version: str = "CN-2026-12",
) -> dict[str, object]:
    """Build one verified set-effect row for the correction payload."""
    return {
        "effect_id": effect_id,
        "effect_type": effect_type,
        "value": float(value),
        "applies_to": applies_to,
        "trigger": trigger,
        "duration": float(duration),
        "max_stacks": max_stacks,
        "stack_rule": stack_rule,
        "proc_chance": 1.0,
        "internal_cd": 0.0,
        "condition": condition,
        "approximate": approximate,
        "requires_dot": requires_dot,
        "enabled_in_v1_1": 1,
        "effect_category_id": category,
        "stat_type": stat_type,
        "mechanic_class": mechanic_class,
        "game_version": game_version,
        "notes": notes,
        "enabled_in_optimizer": enabled_in_optimizer,
    }


VERIFIED_SET_DEFINITIONS = {
    "set_bloodflame_dragonborn": {
        "set_name": "赤炎龙裔",
        "required_pieces": 2,
        "slot_group": "left",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "inf",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：∞标识二件套；攻击+30%，成功附加灼烧后伤害+1%，持续8秒，最多10次。",
        "aliases": [("血炎龙裔", "旧名称"), ("血焰龙裔", "历史资料别名")],
        "placeholder_set_ids": ["OCR_fcecb5df367f02a1"],
        "effects": [
            _verified_effect(
                "eff_bloodflame_atk", effect_type="stat_mod", value=0.30,
                stat_type="atk_pct", notes="攻击+30%",
            ),
            _verified_effect(
                "eff_bloodflame_burn", effect_type="damage_mult", value=0.01,
                stat_type="damage_bonus", applies_to="all",
                trigger="on_apply_burn_success", duration=8.0, max_stacks=10,
                condition="burn-related", mechanic_class="buff", requires_dot=1,
                enabled_in_optimizer=0,
                notes="每次成功为敌人附加灼烧时，伤害+1%，持续8秒，最多叠加10次",
            ),
        ],
    },
    "set_wicked_vengeance": {
        "set_name": "幽影反击",
        "required_pieces": 2,
        "slot_group": "left",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶左侧二件套；暴击伤害+40%，攻击+10%。",
        "aliases": [("邪恶复仇", "旧名称")],
        "placeholder_set_ids": ["OCR_f8742cee1b9f8299"],
        "effects": [
            _verified_effect(
                "eff_wicked_cd", effect_type="stat_mod", value=0.40,
                stat_type="crit_dmg", notes="暴击伤害+40%",
            ),
            _verified_effect(
                "eff_wicked_atk", effect_type="stat_mod", value=0.10,
                stat_type="atk_pct", notes="攻击+10%",
            ),
        ],
    },
    "set_curse": {
        "set_name": "秘咒",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T1",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：一阶右侧三件套；攻击范围内每有一个敌人伤害+6%，最多5层。",
        "aliases": [("诅咒", "旧名称")],
        "placeholder_set_ids": ["OCR_9ea627f060fabaa4"],
        "effects": [
            _verified_effect(
                "eff_curse_damage", effect_type="damage_mult", value=0.06,
                stat_type="damage_bonus", applies_to="all",
                trigger="enemy_in_range", max_stacks=5,
                condition='{"per_enemy_in_range":true}',
                notes="攻击范围内每有一个敌人，伤害+6%，最多增加5次",
            ),
        ],
    },
    "set_fatality": {
        "set_name": "精准",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T1",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：一阶右侧三件套；攻击+3%，无视目标12%的防御和魔抗。",
        "aliases": [("致命", "旧名称")],
        "effects": [
            _verified_effect(
                "eff_fatality_atk", effect_type="stat_mod", value=0.03,
                stat_type="atk_pct", notes="攻击+3%",
            ),
            _verified_effect(
                "eff_fatality_pen", effect_type="stat_mod", value=0.12,
                stat_type="penetration", applies_to="all",
                condition='{"ignore_def":0.12,"ignore_mres":0.12}',
                notes="无视目标12%的防御和魔抗",
            ),
        ],
    },
    "set_hells_lament": {
        "set_name": "烈焰长啸",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶右侧三件套；终结技开启后伤害+35%、暴击伤害+50%，持续20秒。",
        "aliases": [("地狱哀嚎", "旧名称"), ("地狱哀号", "旧资料别名"), ("地狱哀豪", "OCR常见误写")],
        "placeholder_set_ids": [
            "OCR_aeae5a2dee1c4334",
            "OCR_9a5046f8fe2b3efd",
            "OCR_f8fbddf9a156cbc8",
        ],
        "effects": [
            _verified_effect(
                "eff_hell_damage", effect_type="damage_mult", value=0.35,
                stat_type="damage_bonus", applies_to="all", trigger="on_ultimate",
                duration=20.0, stack_rule="refresh",
                notes="终结技开启后，伤害+35%，持续20秒",
            ),
            _verified_effect(
                "eff_hell_cd", effect_type="stat_mod", value=0.50,
                stat_type="crit_dmg", applies_to="self", trigger="on_ultimate",
                duration=20.0, stack_rule="refresh",
                notes="终结技开启后，暴击伤害+50%，持续20秒",
            ),
        ],
    },
    "set_resolute_prayer": {
        "set_name": "圣祷决意",
        "required_pieces": 2,
        "slot_group": "left",
        "category_id": "healing",
        "output_set": 0,
        "set_tier_id": "inf",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：∞标识二件套；治疗效果+30，攻击+10%。",
        "effects": [
            _verified_effect(
                "eff_resolute_prayer_heal", effect_type="stat_mod", value=30.0,
                stat_type="healing_effect", category="healing", mechanic_class="heal",
                enabled_in_optimizer=0, notes="治疗效果+30",
            ),
            _verified_effect(
                "eff_resolute_prayer_atk", effect_type="stat_mod", value=0.10,
                stat_type="atk_pct", category="output", notes="攻击+10%",
            ),
        ],
    },
    "set_piercing_verdict": {
        "set_name": "穿锋天谴",
        "required_pieces": 2,
        "slot_group": "left",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "inf",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：∞标识二件套；攻击+30%，穿透+3%。",
        "effects": [
            _verified_effect(
                "eff_piercing_verdict_atk", effect_type="stat_mod", value=0.30,
                stat_type="atk_pct", notes="攻击+30%",
            ),
            _verified_effect(
                "eff_piercing_verdict_pen", effect_type="stat_mod", value=0.03,
                stat_type="penetration", applies_to="all",
                condition='{"ignore_def":0.03,"ignore_mres":0.03}',
                notes="穿透+3%",
            ),
        ],
    },
    "set_calamity_echo": {
        "set_name": "灾厄回响",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶右侧三件套；施放持续伤害时暴击伤害+20%持续3秒，同时伤害+5%最多10层且永久。",
        "effects": [
            _verified_effect(
                "eff_calamity_echo_cd", effect_type="stat_mod", value=0.20,
                stat_type="crit_dmg", trigger="on_apply_dot", duration=3.0,
                stack_rule="refresh", mechanic_class="buff", requires_dot=1,
                enabled_in_optimizer=0,
                notes="施放持续伤害时，暴击伤害+20%，持续3秒",
            ),
            _verified_effect(
                "eff_calamity_echo_damage", effect_type="damage_mult", value=0.05,
                stat_type="damage_bonus", applies_to="all", trigger="on_apply_dot",
                max_stacks=10, mechanic_class="buff", requires_dot=1,
                enabled_in_optimizer=0,
                notes="施放持续伤害时，伤害+5%，最多叠加10次，持续时间永久",
            ),
        ],
    },
    "set_blood_oath_gale": {
        "set_name": "血誓狂岚",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶右侧三件套；40次单体伤害后伤害+40%，80次后穿透+15%。",
        "effects": [
            _verified_effect(
                "eff_blood_oath_gale_damage", effect_type="damage_mult", value=0.40,
                stat_type="damage_bonus", applies_to="all",
                trigger="after_40_single_damage_events",
                condition='{"counter":"single_target_damage_events","threshold":40}',
                mechanic_class="buff", enabled_in_optimizer=0,
                notes="对敌人造成40次单体伤害后，伤害+40%",
            ),
            _verified_effect(
                "eff_blood_oath_gale_pen", effect_type="stat_mod", value=0.15,
                stat_type="penetration", applies_to="all",
                trigger="after_80_single_damage_events",
                condition='{"counter":"single_target_damage_events","threshold":80}',
                mechanic_class="buff", enabled_in_optimizer=0,
                notes="对敌人造成80次单体伤害后，穿透+15%",
            ),
        ],
    },
    "set_twilight_glory": {
        "set_name": "薄暮荣光",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "healing",
        "output_set": 0,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶右侧三件套；攻击间隔-10%，终结技开启后治疗量+30%持续10秒。",
        "effects": [
            _verified_effect(
                "eff_twilight_glory_interval", effect_type="stat_mod", value=40.0,
                stat_type="atk_speed", approximate=1,
                notes="攻击间隔-10%；按当前攻速换算规则近似为+40攻速点",
            ),
            _verified_effect(
                "eff_twilight_glory_heal", effect_type="stat_mod", value=30.0,
                stat_type="healing_effect", trigger="on_ultimate", duration=10.0,
                stack_rule="refresh", category="healing", mechanic_class="heal",
                enabled_in_optimizer=0,
                notes="终结技开启后，治疗量+30%，持续10秒",
            ),
        ],
    },
    "set_oathbound_bastion": {
        "set_name": "誓仇壁垒",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "defense",
        "output_set": 0,
        "set_tier_id": "T3",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：三阶右侧三件套；进入战斗防御力+30%，同源受击每次减伤+2%最多20%。",
        "effects": [
            _verified_effect(
                "eff_oathbound_bastion_def", effect_type="stat_mod", value=0.30,
                stat_type="def_pct", trigger="on_deploy", category="defense",
                notes="进入战斗后，防御力+30%",
            ),
            _verified_effect(
                "eff_oathbound_bastion_dr", effect_type="stat_mod", value=0.02,
                stat_type="damage_reduction", trigger="on_attacked", max_stacks=10,
                condition='{"same_attacker":true}', category="defense",
                enabled_in_optimizer=0,
                notes="受到来自同一敌人的伤害时，每次减伤提升2%，最多减20%",
            ),
        ],
    },
    "set_night_terror": {
        "set_name": "梦魇",
        "required_pieces": 3,
        "slot_group": "right",
        "category_id": "output",
        "output_set": 1,
        "set_tier_id": "T1",
        "game_version": "CN-2026-12",
        "notes": "2026-12-30国服套装规则截图确认：一阶右侧三件套；暴击后伤害+25%，持续3秒。",
        "aliases": [("梦魔", "OCR常见误写")],
        "placeholder_set_ids": ["OCR_1ab48d8a9aa18b6c"],
        "effects": [
            _verified_effect(
                "eff_night_damage", effect_type="damage_mult", value=0.25,
                stat_type="damage_bonus", applies_to="all", trigger="on_crit",
                duration=3.0, stack_rule="refresh", mechanic_class="buff",
                notes="暴击后，伤害+25%，持续3秒",
            ),
        ],
    },
}


def _stable_ocr_set_id(name: str) -> str:
    return "OCR_" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:16]


def _upsert_verified_alias(connection: sqlite3.Connection, set_id: str, set_name: str, alias_text: str, note: str) -> None:
    row = connection.execute(
        "SELECT alias_id FROM ocr_aliases WHERE entity_type='set' AND entity_key=? AND alias_text=? LIMIT 1",
        (set_id, alias_text),
    ).fetchone()
    normalized = alias_text.casefold()
    if row is None:
        connection.execute(
            """INSERT INTO ocr_aliases(
                   entity_type, entity_key, canonical_text, alias_text, normalized_alias,
                   locale, priority, source, active, notes
               ) VALUES ('set', ?, ?, ?, ?, ?, 10, 'manual', 1, ?)""",
            (set_id, set_name, alias_text, normalized, "zh-CN", note),
        )
    else:
        connection.execute(
            """UPDATE ocr_aliases
                  SET canonical_text=?, normalized_alias=?, active=1, notes=?
                WHERE alias_id=?""",
            (set_name, normalized, note, row[0]),
        )


def _apply_verified_set_corrections(connection: sqlite3.Connection) -> None:
    for set_id, definition in VERIFIED_SET_DEFINITIONS.items():
        set_name = str(definition["set_name"])
        game_version = str(definition["game_version"])
        existing = connection.execute("SELECT set_name, game_version FROM sets WHERE set_id=?", (set_id,)).fetchone()
        needs_refresh = (
            existing is None
            or str(existing[0] or "") != set_name
            or str(existing[1] or "") != game_version
        )
        if existing is None:
            connection.execute(
                """INSERT INTO sets(
                       set_id, set_name, required_pieces, slot_group, output_set,
                       set_tier_id, category_id, active, game_version, notes
                   ) VALUES (?,?,?,?,?,?,?,1,?,?)""",
                (
                    set_id, set_name, definition["required_pieces"], definition["slot_group"],
                    definition["output_set"], definition["set_tier_id"], definition["category_id"],
                    game_version, definition["notes"],
                ),
            )
        elif needs_refresh:
            connection.execute(
                """UPDATE sets
                      SET set_name=?, required_pieces=?, slot_group=?, output_set=?,
                          set_tier_id=?, category_id=?, active=1, game_version=?, notes=?
                    WHERE set_id=?""",
                (
                    set_name, definition["required_pieces"], definition["slot_group"],
                    definition["output_set"], definition["set_tier_id"], definition["category_id"],
                    game_version, definition["notes"], set_id,
                ),
            )
        if needs_refresh:
            connection.execute("DELETE FROM set_effects WHERE set_id=?", (set_id,))
        available_columns = {info[1] for info in connection.execute("PRAGMA table_info(set_effects)")}
        for effect in definition.get("effects", []):
            payload = {"set_id": set_id, **effect}
            columns = [column for column in payload if column in available_columns]
            values = [payload[column] for column in columns]
            quoted = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
            placeholders = ",".join("?" for _ in columns)
            verb = "INSERT" if needs_refresh else "INSERT OR IGNORE"
            connection.execute(
                f"{verb} INTO set_effects ({quoted}) VALUES ({placeholders})",
                values,
            )
        placeholder_ids = list(definition.get("placeholder_set_ids", []))
        stable_placeholder_id = _stable_ocr_set_id(set_name)
        if stable_placeholder_id != set_id and stable_placeholder_id not in placeholder_ids:
            placeholder_ids.append(stable_placeholder_id)
        for placeholder_id in placeholder_ids:
            if placeholder_id == set_id:
                continue
            if connection.execute("SELECT 1 FROM sets WHERE set_id=?", (placeholder_id,)).fetchone() is None:
                continue
            connection.execute("UPDATE equipment SET set_id=? WHERE set_id=?", (set_id, placeholder_id))
            connection.execute("UPDATE set_evolutions SET from_set_id=? WHERE from_set_id=?", (set_id, placeholder_id))
            connection.execute("UPDATE set_evolutions SET to_set_id=? WHERE to_set_id=?", (set_id, placeholder_id))
            connection.execute("DELETE FROM sets WHERE set_id=?", (placeholder_id,))
        connection.execute(
            "UPDATE ocr_aliases SET canonical_text=? WHERE entity_type='set' AND entity_key=?",
            (set_name, set_id),
        )
        for alias_text, note in definition.get("aliases", []):
            _upsert_verified_alias(connection, set_id, set_name, alias_text, note)


def seed_v22_defaults(connection: sqlite3.Connection, data_path: str | Path | None = None) -> None:
    """Seed packaged V2.2 data exported from the design document."""
    path = Path(data_path) if data_path else Path(__file__).with_name("equipment_v22_seed.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    tables = {
        "equipment_categories": data.get("equipment_categories", []), "equipment_slots": data.get("equipment_slots", []),
        "set_tiers": data.get("set_tiers", []), "gear_qualities": data.get("gear_qualities", []), "stat_roll_grades": data.get("stat_roll_grades", []),
        "stat_definitions": data.get("stat_definitions", []), "stat_category_map": data.get("stat_category_map", []), "stat_slot_rules": data.get("stat_slot_rules", []),
        "stat_value_ranges": data.get("stat_value_ranges", []), "main_stat_max_values": data.get("main_stat_max_values", []),
        "sets": data.get("sets", []), "set_effects": data.get("set_effects", []), "ocr_aliases": data.get("ocr_aliases", []),
        "set_evolutions": data.get("set_evolutions", []), "special_effect_definitions": data.get("special_effect_definitions", []),
    }
    for table, rows in tables.items():
        available = {info[1] for info in connection.execute(f"PRAGMA table_info({table})")}
        for source_row in rows:
            row = {key: value for key, value in source_row.items() if key in available}
            if not row:
                continue
            if table == "main_stat_max_values":
                if "max_enhancement_level" in available:
                    row.setdefault("max_enhancement_level", 16)
                if "updated_at" in available:
                    row.setdefault("updated_at", "2026-08-25")
                if "data_source" in available:
                    row.setdefault("data_source", "dictionary_v22")
            if table == "stat_value_ranges":
                if "updated_at" in available:
                    row.setdefault("updated_at", "2026-08-25")
                if "range_status" in available:
                    row.setdefault("range_status", "unknown")
                if "data_source" in available:
                    row.setdefault("data_source", "pending_measurement")
            columns = list(row)
            values = [None if value in ("", "NULL", "null") else value for value in row.values()]
            placeholders = ",".join("?" for _ in columns)
            quoted_columns = ",".join('"' + column.replace('"', '""') + '"' for column in columns)
            connection.execute(f"INSERT OR IGNORE INTO {table} ({quoted_columns}) VALUES ({placeholders})", values)
            if table == "main_stat_max_values" and row.get("max_value_at_level_cap") is not None:
                connection.execute(
                    "UPDATE main_stat_max_values SET max_value_at_level_cap=? WHERE quality_id=? AND slot_scope=? AND stat_type=? AND max_value_at_level_cap IS NULL",
                    (row["max_value_at_level_cap"], row.get("quality_id"), row.get("slot_scope"), row.get("stat_type")),
                )
    connection.executemany(
        "INSERT OR IGNORE INTO game_rules(rule_key, rule_value, value_type, description, game_version, source) VALUES (?, ?, ?, ?, ?, ?)",
        [("max_hero_level", "60", "number", "当前英雄等级上限", "CN-2026-08", "manual"),
         ("hero_level_mode", "fixed_max", "string", "装备优化只计算满级英雄", "CN-2026-08", "manual"),
         ("attack_speed_points_per_ratio", "400", "number", "攻击速度点数换算：每100额外攻速约提升25%攻击频率；总攻速包含基础100、全局加成与装备", "CN-2026-12", "community"),
         ("use_darkfall", "false", "boolean", "V2.2暂不计算暗陨宝石", "CN-2026-08", "manual")],
    )
    _apply_verified_set_corrections(connection)
