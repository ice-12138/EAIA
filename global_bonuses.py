"""Persistent global bonuses that apply to every hero's base attributes."""

from __future__ import annotations

import math
from typing import Any

GLOBAL_BONUSES_RULE_KEY = "global_hero_bonuses"
GLOBAL_BONUSES_DESCRIPTION = "万神殿等对所有英雄基础属性生效的全局加成；比例字段使用小数存储"

# Values from the current Pantheon screenshot. The UI can update and persist them.
DEFAULT_GLOBAL_BONUSES: dict[str, float] = {
    "attack_pct": 0.14,
    "hp_pct": 0.27,
    "rage_recovery_efficiency": 0.40,
    "crit_dmg": 0.14,
    "atk_speed": 27.0,
    "healing_effect": 0.14,
}

RATIO_FIELDS = (
    "attack_pct",
    "hp_pct",
    "rage_recovery_efficiency",
    "crit_dmg",
    "healing_effect",
)
FLAT_FIELDS = ("atk_speed",)
ALL_FIELDS = RATIO_FIELDS + FLAT_FIELDS


def empty_global_bonuses() -> dict[str, float]:
    return {key: 0.0 for key in ALL_FIELDS}


def _finite_number(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"global bonus {field} must be numeric") from error
    if not math.isfinite(number):
        raise ValueError(f"global bonus {field} must be finite")
    return number


def normalize_global_bonuses(
    value: Any,
    *,
    defaults: dict[str, float] | None = None,
) -> dict[str, float]:
    """Validate and normalize global bonuses while preserving canonical units.

    Ratio fields are stored as decimals (14% -> 0.14); attack speed is stored as
    panel points. Missing fields are filled from ``defaults`` (zero by default).
    """
    source = value if isinstance(value, dict) else {}
    fallback = empty_global_bonuses() if defaults is None else defaults
    result: dict[str, float] = {}
    for field in RATIO_FIELDS:
        number = _finite_number(source.get(field, fallback.get(field, 0.0)), field)
        if number < -0.99 or number > 100.0:
            raise ValueError(f"global bonus {field} must be between -0.99 and 100")
        result[field] = number
    for field in FLAT_FIELDS:
        number = _finite_number(source.get(field, fallback.get(field, 0.0)), field)
        if number < -1000.0 or number > 10000.0:
            raise ValueError(f"global bonus {field} must be between -1000 and 10000")
        result[field] = number
    return result
