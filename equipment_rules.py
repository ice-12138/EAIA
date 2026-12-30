"""Configurable shared game formulas and accounting rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from global_bonuses import GLOBAL_BONUSES_RULE_KEY, empty_global_bonuses, normalize_global_bonuses


# Community-compiled total-speed nodes, keyed by the hero's naked attack
# interval. Total speed includes the 100-point white base, Pantheon and gear.
# The data is intentionally configurable in game_rules because hero animation
# frames can shift individual breakpoints.
DEFAULT_ATTACK_SPEED_THRESHOLDS: dict[str, tuple[tuple[float, float], ...]] = {
    "2.00": ((243.0, 1.3), (290.0, 1.2), (351.0, 1.1), (434.0, 1.0), (555.0, 0.9)),
    "2.40": ((375.0, 1.3), (451.0, 1.2), (555.0, 1.1)),
    "2.50": ((415.0, 1.3), (501.0, 1.2)),
    "2.60": ((286.0, 1.6), (330.0, 1.5), (385.0, 1.4), (458.0, 1.3), (555.0, 1.2)),
    "3.00": ((308.0, 1.8), (351.0, 1.7), (403.0, 1.6), (469.0, 1.5), (555.0, 1.4)),
    "3.50": ((351.0, 2.0), (395.0, 1.9), (448.0, 1.8), (515.0, 1.7)),
    "5.00": ((381.0, 2.8), (415.0, 2.7), (454.0, 2.6), (501.0, 2.5), (555.0, 2.4)),
}


def _parse_thresholds(raw: Any) -> tuple[tuple[float, float], ...]:
    if raw is None:
        return ()
    if isinstance(raw, dict):
        if any(key in raw for key in ("speed", "min_speed", "total_speed")):
            raw = [raw]
        else:
            raw = list(raw.values())
    if not isinstance(raw, (list, tuple)):
        return ()
    points: list[tuple[float, float]] = []
    for item in raw:
        if isinstance(item, dict):
            speed = item.get("speed", item.get("min_speed", item.get("total_speed")))
            interval = item.get("interval", item.get("attack_interval"))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            speed, interval = item[0], item[1]
        else:
            continue
        try:
            speed_value = float(speed)
            interval_value = float(interval)
        except (TypeError, ValueError):
            continue
        if speed_value >= 0.0 and interval_value > 0.0:
            points.append((speed_value, interval_value))
    points.sort(key=lambda entry: entry[0])
    return tuple(points)


def _parse_threshold_catalog(raw: Any) -> dict[str, tuple[tuple[float, float], ...]]:
    if not isinstance(raw, dict):
        return dict(DEFAULT_ATTACK_SPEED_THRESHOLDS)
    result: dict[str, tuple[tuple[float, float], ...]] = {}
    for key, value in raw.items():
        try:
            base_interval = float(key)
        except (TypeError, ValueError):
            continue
        points = _parse_thresholds(value)
        if points:
            result[f"{base_interval:.2f}"] = points
    return result or dict(DEFAULT_ATTACK_SPEED_THRESHOLDS)


@dataclass(frozen=True)
class GameRules:
    crit_rate_cap: float = 1.0
    defense_constant: float = 100.0
    attack_interval_base: float = 1.0
    # The community-calibrated rate is about +25% attacks per 100 extra speed,
    # so 400 attack-speed points correspond to a +100% frequency ratio.
    attack_speed_points_per_ratio: float = 400.0
    attack_speed_thresholds: dict[str, tuple[tuple[float, float], ...]] = field(
        default_factory=lambda: dict(DEFAULT_ATTACK_SPEED_THRESHOLDS)
    )
    global_hero_bonuses: dict[str, float] = field(default_factory=empty_global_bonuses)

    @classmethod
    def from_mapping(cls, values: dict[str, object]) -> "GameRules":
        raw_bonuses = values.get(GLOBAL_BONUSES_RULE_KEY)
        bonuses = (
            normalize_global_bonuses(raw_bonuses)
            if isinstance(raw_bonuses, dict)
            else empty_global_bonuses()
        )
        rate = float(values.get("attack_speed_points_per_ratio", 400.0))
        if rate <= 0.0:
            raise ValueError("attack_speed_points_per_ratio must be positive")
        return cls(
            crit_rate_cap=float(values.get("crit_rate_cap", 1.0)),
            defense_constant=float(values.get("defense_constant", 100.0)),
            attack_interval_base=float(values.get("attack_interval_base", 1.0)),
            attack_speed_points_per_ratio=rate,
            attack_speed_thresholds=_parse_threshold_catalog(values.get("attack_speed_thresholds")),
            global_hero_bonuses=bonuses,
        )

    def compose_attack(self, base: float, flat: float, pct: float) -> float:
        return (base + flat) * (1.0 + pct)

    def crit(self, raw_rate: float) -> tuple[float, float]:
        return min(raw_rate, self.crit_rate_cap), max(0.0, raw_rate - self.crit_rate_cap)

    def defense_multiplier(self, defense: float) -> float:
        return 1.0 if defense <= 0 else self.defense_constant / (self.defense_constant + defense)

    def apply_global_bonuses(
        self,
        *,
        base_atk: float,
        atk: float,
        base_hp: float,
        hp: float,
        crit_dmg: float,
        atk_speed: float,
        rage_regen: float,
        healing_effect: float,
    ) -> dict[str, float]:
        """Apply account-wide Pantheon bonuses to a hero panel.

        Attack and HP bonuses are based on the white base values, matching the
        observed formula where Pantheon attack is added before later in-battle
        attack buffs. Rage efficiency and healing effect are additive panel
        ratios; attack speed is stored in panel points.
        """
        bonuses = self.global_hero_bonuses
        return {
            "atk": atk + base_atk * float(bonuses.get("attack_pct", 0.0)),
            "hp": hp + base_hp * float(bonuses.get("hp_pct", 0.0)),
            "crit_dmg": crit_dmg + float(bonuses.get("crit_dmg", 0.0)),
            "atk_speed": atk_speed + float(bonuses.get("atk_speed", 0.0)),
            "rage_regen": rage_regen + float(bonuses.get("rage_recovery_efficiency", 0.0)),
            "healing_effect": healing_effect + float(bonuses.get("healing_effect", 0.0)),
        }

    def _thresholds_for_interval(self, base_interval: float):
        key = f"{float(base_interval):.2f}"
        points = self.attack_speed_thresholds.get(key)
        if points:
            return points
        for candidate, values in self.attack_speed_thresholds.items():
            try:
                if abs(float(candidate) - float(base_interval)) <= 0.011:
                    return values
            except (TypeError, ValueError):
                continue
        return ()

    def attack_interval(
        self,
        base_interval: float | None,
        attack_speed: float,
        *,
        base_attack_speed: float | None = None,
        thresholds: Any = None,
    ) -> float:
        """Return effective attack interval with configurable speed breakpoints.

        When ``base_attack_speed`` is supplied, ``attack_speed`` is the total
        panel value, including the white 100-point base and global bonuses.
        Without a base, the legacy interpretation treats the value as bonus
        points. The model follows the continuous estimate below the first
        node, then uses the last reached breakpoint interval.
        """
        base = max(1e-9, float(base_interval or self.attack_interval_base))
        scale = max(1e-9, self.attack_speed_points_per_ratio)
        total_speed: float | None = None
        base_speed = 0.0
        if base_attack_speed is None:
            bonus_points = float(attack_speed)
        else:
            base_speed = max(0.0, float(base_attack_speed))
            total_speed = float(attack_speed)
            bonus_points = total_speed - base_speed
        continuous = base / max(0.01, 1.0 + bonus_points / scale)
        if base_attack_speed is None or base_speed <= 0.0 or bonus_points < 0.0:
            return continuous

        points = _parse_thresholds(thresholds) if thresholds is not None else self._thresholds_for_interval(base)
        points = tuple(point for point in points if point[0] > base_speed)
        if not points:
            return continuous

        if total_speed < points[0][0]:
            return max(points[0][1], min(base, continuous))

        current_index = 0
        for index, (speed, _interval) in enumerate(points):
            if total_speed + 1e-9 >= speed:
                current_index = index
            else:
                break
        # Between published nodes the conservative breakpoint model holds the
        # last reached interval. This prevents the optimizer from paying for a
        # small speed roll that does not cross the hero's next attack cycle.
        return points[current_index][1]
