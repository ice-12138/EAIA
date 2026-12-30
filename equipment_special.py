"""Classify the special labels visible on equipment without applying bonuses."""

import re
import unicodedata
from functools import cache

from official_hero_data import _payload


def _label(text: str) -> str:
    return re.sub(r"[\s·•:：~～]+", "", unicodedata.normalize("NFKC", text))


@cache
def _exclusive_names() -> tuple[set[str], set[str]]:
    heroes = _payload()["heroes"]
    factions = {_label(name) for row in heroes for name in re.split(r"[/、,，]", row[3] or "") if name}
    # Verified from the equipment banner. This hero is absent from the codex.
    return {_label(row[1]) for row in heroes} | {"诺克图恩"}, factions


def equipment_special(record: dict) -> dict:
    """Read both current and legacy OCR records, leaving unknown targets open."""
    quality = record.get("quality") or ""
    title = record.get("slot") or ""
    quality = quality.get("raw_text") or "" if isinstance(quality, dict) else quality
    title = title.get("raw_text") or "" if isinstance(title, dict) else title
    probe = _label(record.get("exclusive_probe_text") or "")
    exclusive_kind = None
    exclusive_target = None
    team_exclusive_name = record.get("team_exclusive_name")
    if isinstance(team_exclusive_name, dict):
        team_exclusive_name = team_exclusive_name.get("raw_text")
    team_exclusive_name = _label(str(team_exclusive_name or "")) or None
    if record.get("profile") == "exclusive":
        if team_exclusive_name:
            exclusive_target = team_exclusive_name
        elif "专属" in probe:
            exclusive_target = probe.split("专属", 1)[0] or None
        target_key = _label(exclusive_target or "")
        heroes, factions = _exclusive_names()
        exclusive_kind = "unknown"
        if target_key in factions:
            exclusive_kind = "faction"
        elif target_key in heroes:
            exclusive_kind = "hero"
    team_exclusive_name = team_exclusive_name or exclusive_target
    mutation_effect_name = record.get("mutation_effect_name")
    if isinstance(mutation_effect_name, dict):
        mutation_effect_name = mutation_effect_name.get("raw_text")
    mutation_effect_name = str(mutation_effect_name or "").strip() or None
    return {
        "exclusive_kind": exclusive_kind,
        "exclusive_target": exclusive_target,
        "team_exclusive_name": team_exclusive_name,
        "mutation_effect_name": mutation_effect_name,
        "is_ancient": "上古" in quality or _label(title).startswith("上古"),
        "is_variant": "异化" in quality or _label(title).startswith("异化"),
    }
