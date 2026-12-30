"""Recommend which equipped items should be enhanced toward their level cap.

Recommendation search intentionally evaluates every item at its enhancement
cap so an under-leveled inventory does not hide its best eventual build. That
rank alone does not tell a player which item to enhance first. This module
post-processes a completed build recommendation and measures one counterfactual
per under-leveled equipped item: keep that item at its current observed level
while all other four items remain at their projected cap. The score gap against
the all-cap build is the item's estimated upgrade gain.
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterable

from equipment_models import EquipmentItem, EquipmentStat, StatType
from equipment_recommendation_profile import (
    evaluate_role_build,
    resolve_recommendation_profile,
)
from hero_core_engine import load_core, simulate_average
from optimizer_projection import OptimizerEquipmentDatabase
from support_recommendation import evaluate_support_build, support_uses_simulation

_EVALUATION_MODE = "one_item_current_others_at_cap"
_DEFAULT_TOP_BUILDS = 5
_DEFAULT_TRIALS = 4
_DEFAULT_MEASUREMENT = 120.0
_DEFAULT_WARMUP = 0.0


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _bounded_float(value: Any, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    if not math.isfinite(parsed):
        parsed = default
    return max(minimum, min(parsed, maximum))


def current_level_item(projected_item: EquipmentItem, report: dict[str, Any]) -> EquipmentItem:
    """Rebuild one item with its current-level observable stats.

    Only locked or missing substats are omitted. Main-stat and unlocked
    substat values come from the scan, never from the max-level estimate. This
    keeps the counterfactual grounded in data that exists at the current level.
    """
    current_level = report.get("current_level")
    stats: list[EquipmentStat] = []
    for raw in sorted(
        report.get("stats") or [],
        key=lambda row: int(row.get("stat_index", 0)),
    ):
        actual = raw.get("actual_value")
        if actual is None:
            continue
        stat_index = int(raw.get("stat_index", 0))
        if stat_index != 0 and not bool(raw.get("is_unlocked")):
            continue
        try:
            stat_type = StatType(str(raw.get("stat_type") or "").upper())
        except ValueError:
            continue
        source = str(raw.get("stat_source") or ("main" if stat_index == 0 else "sub"))
        stats.append(
            EquipmentStat(
                item_id=projected_item.item_id,
                stat_source=source,
                stat_type=stat_type,
                stat_value=float(actual),
                stat_index=stat_index,
            )
        )
    return replace(
        projected_item,
        level=None if current_level is None else int(current_level),
        stats=tuple(stats),
    )


def _final_set_map(build: dict[str, Any]) -> dict[str, str]:
    result: dict[str, str] = {}
    for row in build.get("final_set_states") or []:
        if isinstance(row, dict) and row.get("item_id") and row.get("set_id"):
            result[str(row["item_id"])] = str(row["set_id"])
    for row in build.get("ascended_items") or []:
        if isinstance(row, dict) and row.get("item_id") and row.get("to_set_id"):
            result.setdefault(str(row["item_id"]), str(row["to_set_id"]))
    return result


def _target_from_result(result: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    raw_def = payload.get("target_def", result.get("target_def", 0.0))
    target_def = _bounded_float(raw_def, 0.0, 0.0, float("inf"))
    raw_mres = payload.get("target_mres")
    if raw_mres in (None, ""):
        raw_mres = result.get("target_mres")
    target_mres = target_def if raw_mres in (None, "") else _bounded_float(
        raw_mres, target_def, 0.0, float("inf")
    )
    enemy_count = _bounded_int(
        payload.get("enemy_count", result.get("enemy_count", 1)), 1, 1, 999
    )
    return {
        "defense": target_def,
        "mres": target_mres,
        "control_immune": bool(payload.get("control_immune", True)),
        "enemy_count": enemy_count,
    }


def _policy_for(core_id: str, core: dict[str, Any], result: dict[str, Any], payload: dict[str, Any]) -> str:
    policies = payload.get("policies")
    team_policy = policies.get(core_id) if isinstance(policies, dict) else None
    return str(
        team_policy
        or payload.get("policy")
        or result.get("policy")
        or core.get("default_policy")
        or ""
    )


def _score_with_snapshot(
    database: OptimizerEquipmentDatabase,
    *,
    core: dict[str, Any],
    item_ids: list[str],
    items: Iterable[EquipmentItem],
    profile: dict[str, Any],
    target: dict[str, Any],
    policy: str,
    warmup: float,
    measurement: float,
    trials: int,
    seed: int,
) -> tuple[float, str, int, float]:
    category = str(profile.get("category") or "output").lower()
    with database.use_inventory_snapshot(items):
        if category == "output":
            simulation = simulate_average(
                core,
                database=database,
                item_ids=item_ids,
                target=target,
                policy=policy,
                trials=trials,
                warmup=warmup,
                measurement=measurement,
                seed=seed,
            )
            score = float((simulation.get("equivalent_60s") or {}).get("mean", float("nan")))
            return score, "equivalent_60s_damage", trials, measurement
        if category == "support" and profile.get("support_recommendation_mode"):
            evaluation = evaluate_support_build(
                database,
                core,
                item_ids,
                profile,
                target=target,
                policy=policy,
                trials=trials,
                seed=seed,
                seconds=60.0,
            )
            used_trials = trials if support_uses_simulation(profile) else 1
            return float(evaluation.get("role_score", float("nan"))), "role_score", used_trials, 60.0
        evaluation = evaluate_role_build(database, core, item_ids, profile)
        return float(evaluation.get("role_score", float("nan"))), "role_score", 1, 0.0


def _build_targets(
    result: dict[str, Any],
    payload: dict[str, Any],
) -> list[dict[str, Any]]:
    if result.get("team"):
        return [
            {
                "build": hero.get("build"),
                "core_id": str(hero.get("hero_core_id") or ""),
                "hero_name": hero.get("hero_name"),
                "profile": None,
            }
            for hero in (result.get("heroes") or [])
            if isinstance(hero, dict) and isinstance(hero.get("build"), dict)
        ]

    limit = _bounded_int(payload.get("upgrade_top_builds", _DEFAULT_TOP_BUILDS), _DEFAULT_TOP_BUILDS, 0, 20)
    rows = [row for row in (result.get("results") or []) if isinstance(row, dict)]
    return [
        {
            "build": row,
            "core_id": str(result.get("hero_core_id") or payload.get("hero_core_id") or "SUN_WUKONG"),
            "hero_name": result.get("hero_name"),
            "profile": result.get("recommendation_profile"),
        }
        for row in rows[:limit]
    ]


def _recommend_for_build(
    database: OptimizerEquipmentDatabase,
    *,
    build: dict[str, Any],
    projected_items: dict[str, EquipmentItem],
    set_names: dict[str, str],
    core: dict[str, Any],
    profile: dict[str, Any],
    target: dict[str, Any],
    policy: str,
    warmup: float,
    measurement: float,
    trials: int,
    seed: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    item_ids = [str(value) for value in (build.get("item_ids") or []) if value]
    if not item_ids:
        raise ValueError("build has no item_ids")
    final_sets = _final_set_map(build)
    items_by_id: dict[str, EquipmentItem] = {}
    for item_id in item_ids:
        base = projected_items.get(item_id)
        if base is None:
            raise ValueError(f"projected equipment item unavailable: {item_id}")
        items_by_id[item_id] = replace(base, set_id=final_sets.get(item_id, base.set_id))

    resolved_reports = {
        item_id: database.projection_reports.get(item_id)
        for item_id in item_ids
    }
    unresolved = [item_id for item_id, report in resolved_reports.items() if report is None]
    if unresolved:
        raise ValueError("missing equipment projection report: " + ", ".join(sorted(unresolved)))

    candidates: list[tuple[str, int, int]] = []
    missing_levels: list[str] = []
    for item_id in item_ids:
        report = resolved_reports[item_id]
        current_level = report.get("current_level")
        target_level = report.get("projected_level")
        if current_level is None or target_level is None:
            missing_levels.append(item_id)
            continue
        current_value = int(current_level)
        target_value = int(target_level)
        if current_value < target_value:
            candidates.append((item_id, current_value, target_value))

    base_meta: dict[str, Any] = {
        "mode": _EVALUATION_MODE,
        "all_at_cap": not candidates and not missing_levels,
        "evaluated_item_count": len(candidates),
        "missing_level_item_ids": sorted(missing_levels),
    }
    if not candidates:
        return [], base_meta

    baseline_score, metric, used_trials, used_measurement = _score_with_snapshot(
        database,
        core=core,
        item_ids=item_ids,
        items=items_by_id.values(),
        profile=profile,
        target=target,
        policy=policy,
        warmup=warmup,
        measurement=measurement,
        trials=trials,
        seed=seed,
    )
    if not math.isfinite(baseline_score):
        raise ValueError("non-finite baseline score")

    rows: list[dict[str, Any]] = []
    for item_id, current_level, target_level in candidates:
        projected_item = items_by_id[item_id]
        report = resolved_reports[item_id]
        current_item = current_level_item(projected_item, report)
        variation = dict(items_by_id)
        variation[item_id] = current_item
        current_score, _, _, _ = _score_with_snapshot(
            database,
            core=core,
            item_ids=item_ids,
            items=variation.values(),
            profile=profile,
            target=target,
            policy=policy,
            warmup=warmup,
            measurement=measurement,
            trials=trials,
            seed=seed,
        )
        estimated_gain = baseline_score - current_score
        if not math.isfinite(estimated_gain) or estimated_gain < 0.0:
            estimated_gain = 0.0
        rows.append({
            "item_id": item_id,
            "slot": projected_item.slot.value,
            "set_id": projected_item.set_id,
            "set_name": set_names.get(projected_item.set_id, projected_item.set_id),
            "quality_id": projected_item.tier,
            "current_level": current_level,
            "target_level": target_level,
            "levels_remaining": max(0, target_level - current_level),
            "score_if_upgraded": baseline_score,
            "score_at_current_level": current_score,
            "estimated_gain": estimated_gain,
            "estimated_gain_pct": estimated_gain / baseline_score if baseline_score > 0 else 0.0,
            "metric": metric,
            "projection_complete": bool(report.get("projection_complete", False)),
            "uses_current_main_fallback": bool(report.get("uses_current_main_fallback", False)),
        })

    rows.sort(key=lambda row: (-row["estimated_gain"], row["current_level"], row["item_id"]))
    for rank, row in enumerate(rows, 1):
        row["rank"] = rank
    base_meta.update({
        "metric": metric,
        "baseline_score": baseline_score,
        "trials": used_trials,
        "measurement_seconds": used_measurement,
    })
    return rows, base_meta


def attach_enhancement_recommendations(
    database_path: str | Path,
    result: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Attach prioritised enhancement recommendations to a completed result.

    The function is calculation-only: no equipment row is modified and no
    projection estimate is persisted. Existing recommendation payloads remain
    intact, including the separate set-ascension fields.
    """
    if not isinstance(result, dict):
        return result
    if payload.get("include_enhancement_recommendations") is False:
        return result

    targets = _build_targets(result, payload)
    if not targets:
        return result

    default_trials = _bounded_int(
        payload.get("trials", _DEFAULT_TRIALS), _DEFAULT_TRIALS, 1, _DEFAULT_TRIALS
    )
    default_measurement = _bounded_float(
        payload.get("measurement", _DEFAULT_MEASUREMENT),
        _DEFAULT_MEASUREMENT,
        60.0,
        _DEFAULT_MEASUREMENT,
    )
    upgrade_trials = _bounded_int(
        payload.get("upgrade_trials", default_trials), default_trials, 1, 32
    )
    upgrade_measurement = _bounded_float(
        payload.get("upgrade_measurement", default_measurement),
        default_measurement,
        60.0,
        600.0,
    )
    upgrade_warmup = _bounded_float(
        payload.get("upgrade_warmup", payload.get("warmup", _DEFAULT_WARMUP)),
        _DEFAULT_WARMUP,
        0.0,
        120.0,
    )
    seed = _bounded_int(payload.get("seed", 20260828), 20260828, 0, 2**31 - 1)
    target = _target_from_result(result, payload)
    all_item_ids = sorted({
        str(item_id)
        for target_row in targets
        for item_id in ((target_row.get("build") or {}).get("item_ids") or [])
        if item_id
    })

    database = OptimizerEquipmentDatabase(database_path, percentile=0.60)
    computed_builds = 0
    upgrade_item_count = 0
    first_metric: str | None = None
    try:
        database.initialize()
        database.clear_variant_overrides()
        loaded_items = database.load_equipment(all_item_ids)
        projected_items = {item.item_id: item for item in loaded_items}
        set_names = {
            set_id: definition.set_name
            for set_id, definition in database.load_sets().items()
        }

        for target_row in targets:
            build = target_row["build"]
            core_id = target_row["core_id"]
            try:
                core = load_core(core_id)
                profile = target_row.get("profile") or resolve_recommendation_profile(core)
                policy = _policy_for(core_id, core, result, payload)
                recommendations, meta = _recommend_for_build(
                    database,
                    build=build,
                    projected_items=projected_items,
                    set_names=set_names,
                    core=core,
                    profile=profile,
                    target=target,
                    policy=policy,
                    warmup=upgrade_warmup,
                    measurement=upgrade_measurement,
                    trials=upgrade_trials,
                    seed=seed,
                )
            except Exception as error:  # Keep the primary recommendation usable.
                build["enhancement_recommendation_error"] = str(error)
                continue

            build["enhancement_recommendations"] = recommendations
            build["enhancement_recommendation_meta"] = meta
            computed_builds += 1
            upgrade_item_count += len(recommendations)
            first_metric = first_metric or meta.get("metric")

        result["enhancement_recommendation_model"] = {
            "mode": _EVALUATION_MODE,
            "description": (
                "One under-leveled equipped item is scored at its current observable "
                "level while the other four items stay at their projected cap; the "
                "difference from the all-cap baseline is its upgrade gain."
            ),
            "metric": first_metric or "role_score",
            "recommended_build_limit": None if result.get("team") else _bounded_int(
                payload.get("upgrade_top_builds", _DEFAULT_TOP_BUILDS),
                _DEFAULT_TOP_BUILDS,
                0,
                20,
            ),
            "computed_build_count": computed_builds,
            "upgrade_item_count": upgrade_item_count,
            "upgrade_trials": upgrade_trials,
            "upgrade_measurement_seconds": upgrade_measurement,
            "upgrade_warmup_seconds": upgrade_warmup,
            "ascension_recommendations_are_separate": True,
            "equipment_rows_mutated": False,
        }
    finally:
        database.clear_variant_overrides()
        database.close()
    return result
