"""Compatibility facade adding team allocation and complete-set-only recommendation.

The historical implementation remains in ../hero_core_service.py. A package
takes import precedence over the sibling module, so this facade can extend the
public API without duplicating or rewriting the stable legacy implementation.
"""
from __future__ import annotations

import heapq
import importlib.util
import math
import sys
from itertools import product
from pathlib import Path
from typing import Any, Callable

from equipment_upgrade_recommendation import attach_enhancement_recommendations
from support_recommendation import (
    AUTO_UTILITY,
    evaluate_support_build,
    is_support_profile,
    normalize_support_recommendation_mode,
    resolve_support_profile,
    support_uses_simulation,
)

_LEGACY_PATH = Path(__file__).resolve().parent.parent / "hero_core_service.py"
_SPEC = importlib.util.spec_from_file_location("_eaia_hero_core_service_legacy", _LEGACY_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise ImportError(f"Unable to load legacy HeroCore service: {_LEGACY_PATH}")
_legacy = importlib.util.module_from_spec(_SPEC)
sys.modules.setdefault(_SPEC.name, _legacy)
_SPEC.loader.exec_module(_legacy)

hero_core_catalog = _legacy.hero_core_catalog
hero_core_detail = _legacy.hero_core_detail
hero_core_codex_payload = _legacy.hero_core_codex_payload
import_hero_core = _legacy.import_hero_core
simulate_hero_core = _legacy.simulate_hero_core

_SLOTS = _legacy._SLOTS
_LEFT_SLOT_ORDER = _legacy._LEFT_SLOT_ORDER
_RIGHT_SLOT_ORDER = _legacy._RIGHT_SLOT_ORDER
_DEFAULT_LEFT_GROUP_CANDIDATES = _legacy._DEFAULT_LEFT_GROUP_CANDIDATES
_DEFAULT_RIGHT_GROUP_CANDIDATES = _legacy._DEFAULT_RIGHT_GROUP_CANDIDATES
_DEFAULT_SCREENING_TRIALS = _legacy._DEFAULT_SCREENING_TRIALS

HeroCoreError = _legacy.HeroCoreError
EquipmentItem = _legacy.EquipmentItem
OptimizerEquipmentDatabase = _legacy.OptimizerEquipmentDatabase


def __getattr__(name: str):
    return getattr(_legacy, name)


def _group_is_complete_set(items, *, slot_order, expected_group, definitions) -> bool:
    if len(items) != len(slot_order):
        return False
    by_slot = {item.slot.value: item for item in items}
    if set(by_slot) != set(slot_order):
        return False
    set_ids = {item.set_id for item in items}
    if len(set_ids) != 1:
        return False
    definition = definitions.get(next(iter(set_ids)))
    if definition is None:
        return False
    if str(definition.slot_group or "").lower() != expected_group:
        return False
    return int(definition.required_pieces) == len(slot_order)


def _is_complete_set_variant(items, definitions) -> bool:
    by_slot = {item.slot.value: item for item in items}
    if set(by_slot) != set(_SLOTS):
        return False
    left = tuple(by_slot[slot] for slot in _LEFT_SLOT_ORDER)
    right = tuple(by_slot[slot] for slot in _RIGHT_SLOT_ORDER)
    return _group_is_complete_set(
        left, slot_order=_LEFT_SLOT_ORDER, expected_group="left", definitions=definitions
    ) and _group_is_complete_set(
        right, slot_order=_RIGHT_SLOT_ORDER, expected_group="right", definitions=definitions
    )


def _group_can_reach_complete_set(
    physical_items, *, slot_order, expected_group, definitions, evolutions, set_names
) -> bool:
    for variant_items, _ in _legacy.iter_ascension_variants(physical_items, evolutions, set_names):
        if _group_is_complete_set(
            tuple(variant_items),
            slot_order=slot_order,
            expected_group=expected_group,
            definitions=definitions,
        ):
            return True
    return False


def _support_evaluation_count(profile, requested_trials):
    return max(1, int(requested_trials)) if support_uses_simulation(profile) else 1


def _screen_physical_build(
    *, core, database, physical_items, evolutions, set_names, definitions,
    target, policy, seed, warmup, measurement, screening_trials,
    recommendation_profile, sets_only,
):
    best_score = float("-inf")
    best_ascensions = 10**9
    evaluations = 0
    category = recommendation_profile.get("category", "output")
    try:
        for variant_items, ascensions in _legacy.iter_ascension_variants(
            physical_items, evolutions, set_names
        ):
            if sets_only and not _is_complete_set_variant(tuple(variant_items), definitions):
                continue
            database.set_variant_overrides(_legacy._variant_overrides(physical_items, variant_items))
            if category == "output":
                scores = []
                for trial_index in range(max(1, int(screening_trials))):
                    trial = _legacy.HeroCoreSimulator(
                        core,
                        database=database,
                        item_ids=[item.item_id for item in physical_items],
                        target=target,
                        policy=policy,
                        seed=seed + trial_index,
                        warmup=warmup,
                        measurement=measurement,
                    ).run()
                    scores.append(trial.total_damage / measurement * 60.0)
                    evaluations += 1
                score = sum(scores) / len(scores)
            elif category == "support" and recommendation_profile.get("support_recommendation_mode"):
                requested_trials = _support_evaluation_count(recommendation_profile, screening_trials)
                evaluation = evaluate_support_build(
                    database,
                    core,
                    [item.item_id for item in physical_items],
                    recommendation_profile,
                    target=target,
                    policy=policy,
                    trials=requested_trials,
                    seed=seed,
                    seconds=60.0,
                )
                score = float(evaluation["role_score"])
                evaluations += requested_trials
            else:
                evaluation = _legacy.evaluate_role_build(
                    database, core, [item.item_id for item in physical_items], recommendation_profile
                )
                score = float(evaluation["role_score"])
                evaluations += 1
            if score > best_score or (score == best_score and len(ascensions) < best_ascensions):
                best_score, best_ascensions = score, len(ascensions)
    finally:
        database.clear_variant_overrides()
    return best_score, evaluations


def _refine_physical_build(
    *, core, database, item_ids, evolutions, set_names, definitions, target,
    policy, trials, warmup, measurement, seed, recommendation_profile, sets_only,
):
    database.clear_variant_overrides()
    physical_items = tuple(database.load_equipment(list(item_ids)))
    if len(physical_items) != len(item_ids):
        raise HeroCoreError("one or more shortlisted equipment items became unavailable")
    best_row = None
    best_key = None
    evaluations = 0
    category = recommendation_profile.get("category", "output")
    try:
        for variant_items, ascensions in _legacy.iter_ascension_variants(
            physical_items, evolutions, set_names
        ):
            if sets_only and not _is_complete_set_variant(tuple(variant_items), definitions):
                continue
            database.set_variant_overrides(_legacy._variant_overrides(physical_items, variant_items))
            active_sets = _legacy._active_set_ids(database, variant_items)
            serialized_ascensions = _legacy._serialize_ascensions(ascensions)
            common = {
                "item_ids": list(item_ids),
                "active_sets": active_sets,
                "active_set_names": [set_names.get(set_id, set_id) for set_id in active_sets],
                "ascended_items": serialized_ascensions,
                "upgrade_recommendations": serialized_ascensions,
                "uses_ascension": bool(ascensions),
                "final_set_states": _legacy._serialize_final_set_states(variant_items, set_names),
                "equipment_projection": database.projection_summary(item_ids),
                "sets_only": bool(sets_only),
            }
            if category == "output":
                result = _legacy.simulate_average(
                    core,
                    database=database,
                    item_ids=list(item_ids),
                    target=target,
                    policy=policy,
                    trials=trials,
                    warmup=warmup,
                    measurement=measurement,
                    seed=seed,
                )
                score = float(result["equivalent_60s"]["mean"])
                row = {
                    **common,
                    **result,
                    "role_score": score,
                    "role_metrics": {"damage_60s": score},
                    "role_contributions": {"damage_60s": score},
                    "evaluation_mode": "hero_core_damage_simulation",
                }
                evaluations += max(1, int(trials))
            elif category == "support" and recommendation_profile.get("support_recommendation_mode"):
                requested_trials = _support_evaluation_count(recommendation_profile, trials)
                evaluation = evaluate_support_build(
                    database,
                    core,
                    list(item_ids),
                    recommendation_profile,
                    target=target,
                    policy=policy,
                    trials=requested_trials,
                    seed=seed,
                    seconds=60.0,
                )
                score = float(evaluation["role_score"])
                utility_std = float((evaluation.get("utility_60s") or {}).get("std", 0.0))
                row = {
                    **common,
                    **evaluation,
                    "equivalent_60s": {
                        "mean": score,
                        "std": utility_std,
                        "semantic": "support_role_score_compatibility_alias",
                    },
                }
                evaluations += requested_trials
            else:
                evaluation = _legacy.evaluate_role_build(
                    database, core, list(item_ids), recommendation_profile
                )
                score = float(evaluation["role_score"])
                row = {
                    **common,
                    **evaluation,
                    "equivalent_60s": {
                        "mean": score,
                        "std": 0.0,
                        "semantic": "role_score_compatibility_alias",
                    },
                }
                evaluations += 1
            key = (score, -len(ascensions), "|".join(item.set_id for item in variant_items))
            if best_key is None or key > best_key:
                best_key, best_row = key, row
    finally:
        database.clear_variant_overrides()
    if best_row is None:
        if sets_only:
            raise HeroCoreError("仅完整套装模式下，该装备组合无法形成左2件+右3件完整套装")
        raise HeroCoreError("no equipment set variant could be evaluated")
    return best_row, evaluations


def _recommend_single(database_path, payload, progress_callback=None, *, top_k_override=None):
    core_id = str(payload.get("hero_core_id") or "SUN_WUKONG")
    core = _legacy.load_core(core_id)
    try:
        recommendation_profile = _legacy.resolve_recommendation_profile(core)
        support_mode = None
        if is_support_profile(recommendation_profile) and payload.get("support_recommendation_mode") not in (None, ""):
            support_mode = normalize_support_recommendation_mode(payload.get("support_recommendation_mode"))
            recommendation_profile = resolve_support_profile(core, recommendation_profile, support_mode)
    except (TypeError, ValueError) as error:
        raise HeroCoreError(f"recommendation_profile 无效: {error}") from error

    requested_top = top_k_override if top_k_override is not None else payload.get("top_k", 5)
    top_k = max(1, min(int(requested_top), 128 if top_k_override is not None else 20))
    candidate_per_slot = max(1, min(int(payload.get("candidate_per_slot", 5)), 8))
    left_group_candidates = max(1, min(int(payload.get(
        "left_group_candidates", _DEFAULT_LEFT_GROUP_CANDIDATES)), 64))
    right_group_candidates = max(1, min(int(payload.get(
        "right_group_candidates", _DEFAULT_RIGHT_GROUP_CANDIDATES)), 128))
    refine_trials = max(1, min(int(payload.get("trials", 32)), 256))
    screening_trials = max(1, min(int(payload.get(
        "screening_trials", _DEFAULT_SCREENING_TRIALS)), 16))
    target_def, target_mres, enemy_count, target = _legacy._target_from_payload(payload)
    raw_min = payload.get("min_relevant_substats")
    if raw_min in (None, ""):
        min_relevant_substats = None
    else:
        try:
            min_relevant_substats = max(0, min(int(raw_min), 4))
        except (TypeError, ValueError) as error:
            raise HeroCoreError("min_relevant_substats must be an integer from 0 to 4") from error
    policy = str(payload.get("policy") or core.get("default_policy") or "")
    seed = int(payload.get("seed", 20260828))
    sets_only = bool(payload.get("sets_only", False))
    excluded = {str(value) for value in (payload.get("exclude_item_ids") or []) if value}

    database = OptimizerEquipmentDatabase(database_path, percentile=0.60)
    try:
        database.initialize()
        database.clear_variant_overrides()
        projected_items = [item for item in database.snapshot_inventory() if item.item_id not in excluded]
        prefilter_core = core
        if support_mode:
            prefilter_core = dict(core)
            prefilter_core["recommendation_profile"] = {
                **(core.get("recommendation_profile") or {}),
                **recommendation_profile,
            }
        all_items, prefilter_report = _legacy.prefilter_equipment(
            database, prefilter_core, projected_items, min_relevant_substats=min_relevant_substats
        )
        by_slot = {slot: [] for slot in _SLOTS}
        for item in all_items:
            if item.slot.value in by_slot:
                by_slot[item.slot.value].append(item)
        missing = [slot for slot, values in by_slot.items() if not values]
        if missing:
            detail = ""
            if prefilter_report.get("policy_implemented"):
                threshold = prefilter_report.get("min_relevant_substats", 0)
                detail = (
                    f"；当前{prefilter_report.get('category')}初筛仅保留"
                    f"{'/'.join(prefilter_report.get('set_categories') or [])}类套装"
                    f"且要求至少{threshold}条相关副词条"
                )
            if excluded:
                detail += f"；另有{len(excluded)}件装备已被团队其他英雄占用"
            raise HeroCoreError("初筛后缺少可用装备部位: " + ", ".join(missing) + detail)

        candidates, set_candidate_bonuses = _legacy._select_set_aware_candidates(
            database, by_slot, candidate_per_slot, recommendation_profile
        )
        per_slot_cartesian = 1
        for values in candidates.values():
            per_slot_cartesian *= len(values)
        evolutions = _legacy.load_set_evolutions(database)
        set_names = _legacy.load_set_names(database)
        definitions = database.load_sets()
        effect_scores = _legacy._set_effect_scores(database, recommendation_profile)
        group_pruning_applied = bool(prefilter_report.get("policy_implemented"))
        left_limit = left_group_candidates if group_pruning_applied else 10**9
        right_limit = right_group_candidates if group_pruning_applied else 10**9
        left_builds, left_raw = _legacy._select_group_build_candidates(
            candidates, _LEFT_SLOT_ORDER, left_limit,
            definitions=definitions, effect_scores=effect_scores, evolutions=evolutions,
            set_names=set_names, recommendation_profile=recommendation_profile,
        )
        right_builds, right_raw = _legacy._select_group_build_candidates(
            candidates, _RIGHT_SLOT_ORDER, right_limit,
            definitions=definitions, effect_scores=effect_scores, evolutions=evolutions,
            set_names=set_names, recommendation_profile=recommendation_profile,
        )
        if sets_only:
            left_builds = [build for build in left_builds if _group_can_reach_complete_set(
                tuple(build), slot_order=_LEFT_SLOT_ORDER, expected_group="left",
                definitions=definitions, evolutions=evolutions, set_names=set_names)]
            right_builds = [build for build in right_builds if _group_can_reach_complete_set(
                tuple(build), slot_order=_RIGHT_SLOT_ORDER, expected_group="right",
                definitions=definitions, evolutions=evolutions, set_names=set_names)]
            if not left_builds:
                raise HeroCoreError("仅完整套装模式下没有可用的左侧2件套")
            if not right_builds:
                raise HeroCoreError("仅完整套装模式下没有可用的右侧3件套")
        combinations = len(left_builds) * len(right_builds)

        def report(**update):
            if progress_callback is not None:
                progress_callback(update)

        report(phase="screening", completed=0, total=combinations,
               overall_completed=0, overall_total=combinations)
        keep = max(top_k * (2 if top_k_override is not None else 4), 16)
        screening_heap = []
        screening_warmup = max(0.0, float(payload.get("screening_warmup", 60.0)))
        screening_measurement = max(1.0, float(payload.get("screening_measurement", 240.0)))
        variant_evaluations_screened = 0
        for completed, (left_build, right_build) in enumerate(product(left_builds, right_builds), 1):
            physical_items = tuple(left_build + right_build)
            item_ids = tuple(item.item_id for item in physical_items)
            score, variant_count = _screen_physical_build(
                core=core, database=database, physical_items=physical_items,
                evolutions=evolutions, set_names=set_names, definitions=definitions,
                target=target, policy=policy, seed=seed, warmup=screening_warmup,
                measurement=screening_measurement, screening_trials=screening_trials,
                recommendation_profile=recommendation_profile, sets_only=sets_only,
            )
            variant_evaluations_screened += variant_count
            if score != float("-inf"):
                entry = (score, "|".join(item_ids), item_ids)
                if len(screening_heap) < keep:
                    heapq.heappush(screening_heap, entry)
                elif entry > screening_heap[0]:
                    heapq.heapreplace(screening_heap, entry)
            report(phase="screening", completed=completed, total=combinations,
                   overall_completed=completed, overall_total=combinations)
        shortlisted = sorted(screening_heap, reverse=True)
        if not shortlisted:
            raise HeroCoreError("没有满足当前条件的装备组合" +
                                ("（已启用仅完整套装）" if sets_only else ""))
        refined = []
        report(phase="refining", completed=0, total=len(shortlisted),
               overall_completed=combinations, overall_total=combinations + len(shortlisted))
        variant_evaluations_refined = 0
        for completed, (_, _, item_ids) in enumerate(shortlisted, 1):
            row, variant_count = _refine_physical_build(
                core=core, database=database, item_ids=item_ids, evolutions=evolutions,
                set_names=set_names, definitions=definitions, target=target, policy=policy,
                trials=refine_trials, warmup=float(payload.get("warmup", 120.0)),
                measurement=float(payload.get("measurement", 600.0)), seed=seed,
                recommendation_profile=recommendation_profile, sets_only=sets_only,
            )
            refined.append(row)
            variant_evaluations_refined += variant_count
            report(phase="refining", completed=completed, total=len(shortlisted),
                   overall_completed=combinations + completed,
                   overall_total=combinations + len(shortlisted))
        refined.sort(key=lambda row: (float(row["role_score"]), "|".join(row["item_ids"])), reverse=True)
        results = refined[:top_k]
        best = float(results[0]["role_score"]) if results else 0.0
        for rank, row in enumerate(results, 1):
            row["rank"] = rank
            score = float(row["role_score"])
            row["delta_vs_best"] = (best - score) / best if best else 0.0
        reduction = 1.0 - (combinations / per_slot_cartesian) if per_slot_cartesian else 0.0
        category = recommendation_profile.get("category", "output")
        support_simulation = bool(support_mode and support_uses_simulation(recommendation_profile))
        if category == "output":
            ranking_metric = "equivalent_60s_damage"
        elif category == "support" and support_mode:
            ranking_metric = "support_auto_utility" if support_mode == AUTO_UTILITY else "support_manual_priority"
        else:
            ranking_metric = "role_score"
        return {
            "hero_core_id": core_id,
            "hero_name": core["hero"]["name"],
            "hero_role": core["hero"].get("role"),
            "recommendation_category": category,
            "recommendation_profile": recommendation_profile,
            "support_recommendation_mode": support_mode,
            "ranking_metric": ranking_metric,
            "policy": policy,
            "target_def": target_def,
            "target_mres": target_mres,
            "enemy_count": enemy_count,
            "candidate_per_slot": candidate_per_slot,
            "min_relevant_substats": prefilter_report.get("min_relevant_substats"),
            "candidate_pruning": "set_aware",
            "candidate_protection": "baseline_plus_all_feasible_set_representatives",
            "search_strategy": "left_right_group_pruning" if group_pruning_applied else "set_aware_cartesian",
            "group_pruning_applied": group_pruning_applied,
            "sets_only": sets_only,
            "sets_only_semantic": "left_2_piece_and_right_3_piece_complete_sets" if sets_only else "disabled",
            "excluded_item_count": len(excluded),
            "equipment_prefilter": prefilter_report,
            "set_candidate_bonus_count": len(set_candidate_bonuses),
            "set_candidate_bonuses": dict(sorted(set_candidate_bonuses.items())),
            "per_slot_candidate_counts": {slot: len(candidates[slot]) for slot in _SLOTS},
            "pre_group_combinations": per_slot_cartesian,
            "left_group_candidates": {"raw": left_raw, "kept": len(left_builds),
                "limit": left_group_candidates if group_pruning_applied else left_raw},
            "right_group_candidates": {"raw": right_raw, "kept": len(right_builds),
                "limit": right_group_candidates if group_pruning_applied else right_raw},
            "group_pruning_reduction": reduction,
            "combinations_screened": combinations,
            "screening_trials": screening_trials if (category == "output" or support_simulation) else 1,
            "variant_simulations_screened": variant_evaluations_screened,
            "variant_simulations_refined": variant_evaluations_refined,
            "variant_evaluations_screened": variant_evaluations_screened,
            "variant_evaluations_refined": variant_evaluations_refined,
            "refine_trials": refine_trials if (category == "output" or support_simulation) else 1,
            "global_hero_bonuses": database.load_global_bonuses(),
            "attack_speed_model": {
                "points_per_ratio": float(database.load_rules().get("attack_speed_points_per_ratio", 400.0)),
                "threshold_mode": "step_threshold_table",
                "threshold_base_intervals": sorted((database.load_rules().get("attack_speed_thresholds") or {}).keys()),
            },
            "equipment_projection": {
                "mode": "max_enhancement_p60",
                "locked_substat_percentile": 0.60,
                "projected_item_count": len(database.projection_reports),
                "prefiltered_item_count": len(all_items),
                "excluded_item_count": len(database.projection_exclusions),
                "excluded_items": dict(sorted(database.projection_exclusions.items())),
            },
            "set_model": {"complete_set_constraint": sets_only},
            "results": results,
        }
    finally:
        database.clear_variant_overrides()
        database.close()


_TEAM_HERO_TYPES = ("output", "tank", "healing", "support")
_TEAM_TYPE_ALIASES = {
    "output": "output", "damage": "output", "dps": "output",
    "tank": "tank", "defense": "tank", "defender": "tank",
    "healing": "healing", "healer": "healing", "heal": "healing",
    "support": "support", "buff": "support", "utility": "support",
}
_HEAL_ROLE_MARKERS = ("医师", "治疗", "奶妈", "healer", "medic")
_TANK_ROLE_MARKERS = ("守护者", "坦克", "tank", "guardian", "defender")
_SUPPORT_ROLE_MARKERS = ("战术家", "辅助", "support", "tactician")
_PRIORITY_PROTECTION_PRESETS = {
    "relaxed": {"tolerance": 0.08, "rank_step": 0.08, "penalty": 2.0, "penalty_step": 0.75},
    "standard": {"tolerance": 0.02, "rank_step": 0.05, "penalty": 4.0, "penalty_step": 1.5},
    "strict": {"tolerance": 0.0, "rank_step": 0.03, "penalty": 8.0, "penalty_step": 3.0},
}


def _normalize_team_hero_type(value):
    normalized = str(value or "").strip().lower()
    return _TEAM_TYPE_ALIASES.get(normalized)


def _team_hero_type(core, profile=None):
    role = str((core.get("hero") or {}).get("role") or "").strip().casefold()
    if any(marker in role for marker in _HEAL_ROLE_MARKERS):
        return "healing"
    if any(marker in role for marker in _TANK_ROLE_MARKERS):
        return "tank"
    if any(marker in role for marker in _SUPPORT_ROLE_MARKERS):
        return "support"
    category = (profile or {}).get("category")
    return _normalize_team_hero_type(category) or "output"


def _validate_team_heroes(hero_core_ids, *, allow_non_output=False):
    if len(hero_core_ids) < 2:
        raise HeroCoreError("团队推荐至少需要选择2名英雄")
    if len(hero_core_ids) > 10:
        raise HeroCoreError("团队推荐当前最多支持10名英雄")
    if len(set(hero_core_ids)) != len(hero_core_ids):
        raise HeroCoreError("团队推荐不能重复选择同一名英雄")
    rows = []
    for core_id in hero_core_ids:
        core = _legacy.load_core(core_id)
        profile = _legacy.resolve_recommendation_profile(core)
        if not allow_non_output and _team_hero_type(core, profile) != "output":
            raise HeroCoreError(
                f"{core['hero']['name']} 当前不是输出类英雄；旧团队模式仅支持 output，请使用 priority 模式"
            )
        rows.append((core_id, core))
    return rows


def _priority_protection_settings(value):
    preset_name = "standard"
    overrides = {}
    if value is None or value == "":
        pass
    elif isinstance(value, str):
        preset_name = value.strip().lower()
    elif isinstance(value, dict):
        preset_name = str(value.get("preset") or "standard").strip().lower()
        for key in ("tolerance", "rank_step", "penalty", "penalty_step"):
            if value.get(key) is not None:
                overrides[key] = value[key]
    else:
        raise HeroCoreError("priority_protection 必须是 relaxed/standard/strict 或参数对象")
    if preset_name not in _PRIORITY_PROTECTION_PRESETS:
        raise HeroCoreError("priority_protection 必须是 relaxed、standard 或 strict")
    settings = {"preset": preset_name, **_PRIORITY_PROTECTION_PRESETS[preset_name]}
    try:
        for key, raw in overrides.items():
            number = float(raw)
            if not math.isfinite(number):
                raise ValueError
            settings[key] = number
    except (TypeError, ValueError) as error:
        raise HeroCoreError("priority_protection 参数必须是有限数字") from error
    settings["tolerance"] = max(0.0, min(1.0, settings["tolerance"]))
    settings["rank_step"] = max(0.0, min(1.0, settings["rank_step"]))
    settings["penalty"] = max(0.0, settings["penalty"])
    settings["penalty_step"] = max(0.0, settings["penalty_step"])
    return settings


def _normalize_team_type_weights(payload):
    raw = payload.get("hero_type_weights", payload.get("type_weights"))
    weights = {hero_type: 1.0 for hero_type in _TEAM_HERO_TYPES}
    if raw is None:
        return weights
    if not isinstance(raw, dict):
        raise HeroCoreError("hero_type_weights 必须是类型权重对象")
    for raw_type, raw_weight in raw.items():
        hero_type = _normalize_team_hero_type(raw_type)
        if hero_type is None:
            raise HeroCoreError(f"未知英雄类型权重: {raw_type}")
        try:
            weight = float(raw_weight)
        except (TypeError, ValueError) as error:
            raise HeroCoreError(f"{hero_type} 类型权重必须是数字") from error
        if not math.isfinite(weight) or weight < 0:
            raise HeroCoreError(f"{hero_type} 类型权重必须是非负有限数字")
        weights[hero_type] = weight
    return weights


def _resolve_priority_metadata(hero_rows, payload):
    hero_types = {}
    hero_names = {}
    for core_id, core in hero_rows:
        profile = _legacy.resolve_recommendation_profile(core)
        hero_types[core_id] = _team_hero_type(core, profile)
        hero_names[core_id] = str((core.get("hero") or {}).get("name") or core_id)

    ordered_by_type = {hero_type: [] for hero_type in _TEAM_HERO_TYPES}
    seen = set()
    provided = payload.get("hero_priorities")
    if provided is not None:
        if not isinstance(provided, dict):
            raise HeroCoreError("hero_priorities 必须是按英雄类型分组的对象")
        for raw_type, raw_ids in provided.items():
            hero_type = _normalize_team_hero_type(raw_type)
            if hero_type is None:
                raise HeroCoreError(f"未知英雄类型: {raw_type}")
            if not isinstance(raw_ids, (list, tuple)):
                raise HeroCoreError(f"{hero_type} 优先级必须是英雄ID数组")
            for raw_id in raw_ids:
                core_id = str(raw_id)
                if core_id not in hero_types:
                    raise HeroCoreError(f"英雄优先级中包含未选择的英雄: {raw_id}")
                if core_id in seen:
                    raise HeroCoreError(f"英雄优先级中重复出现: {raw_id}")
                if hero_types[core_id] != hero_type:
                    raise HeroCoreError(
                        f"{hero_names[core_id]} 属于 {hero_types[core_id]}，不能放入 {hero_type} 优先级"
                    )
                ordered_by_type[hero_type].append(core_id)
                seen.add(core_id)
    for core_id, _ in hero_rows:
        if core_id not in seen:
            ordered_by_type[hero_types[core_id]].append(core_id)
            seen.add(core_id)

    protection = _priority_protection_settings(payload.get("priority_protection"))
    type_weights = _normalize_team_type_weights(payload)
    metadata = {}
    priorities = {}
    for hero_type in _TEAM_HERO_TYPES:
        core_ids = ordered_by_type[hero_type]
        if not core_ids:
            continue
        priorities[hero_type] = list(core_ids)
        for rank_index, core_id in enumerate(core_ids):
            metadata[core_id] = {
                "hero_type": hero_type,
                "hero_name": hero_names[core_id],
                "type_priority": rank_index + 1,
                "type_hero_count": len(core_ids),
                "type_weight": float(type_weights[hero_type]),
                "tolerance": min(1.0, protection["tolerance"] + protection["rank_step"] * rank_index),
                "penalty_weight": max(0.0, protection["penalty"] - protection["penalty_step"] * rank_index),
            }
    return {
        "by_hero": metadata,
        "priorities": priorities,
        "protection": protection,
        "type_weights": type_weights,
    }


def _score_priority_candidates(rows, metadata):
    if not rows:
        return []
    scores = [float(row.get("role_score", 0.0)) for row in rows]
    best = max(scores)
    worst = min(scores)
    use_ratio = best > 0.0
    scored_rows = []
    for row, score in zip(rows, scores):
        if use_ratio:
            quality = score / max(best, 1e-12)
        else:
            span = best - worst
            quality = 1.0 if span <= 1e-12 else (score - worst) / span
        loss = max(0.0, 1.0 - quality)
        excess = max(0.0, loss - float(metadata["tolerance"]))
        penalty = float(metadata["penalty_weight"]) * excess
        contribution = float(metadata["type_weight"]) * quality - penalty
        scored = dict(row)
        scored["_priority_metrics"] = {
            "raw_role_score": score,
            "best_role_score": best,
            "relative_quality": quality,
            "relative_loss": loss,
            "tolerance": float(metadata["tolerance"]),
            "penalty_weight": float(metadata["penalty_weight"]),
            "priority_penalty": penalty,
            "objective_contribution": contribution,
            "hero_type": metadata["hero_type"],
            "type_priority": int(metadata["type_priority"]),
            "type_hero_count": int(metadata["type_hero_count"]),
            "type_weight": float(metadata["type_weight"]),
        }
        scored_rows.append(scored)
    return scored_rows


def _add_priority_fallback_candidates(database_path, hero_rows, payload, candidate_rows):
    """Add inventory-excluding seed builds when independent hero candidates all conflict."""
    existing = {
        core_id: {
            tuple(sorted(str(item_id) for item_id in (row.get("item_ids") or [])))
            for row in rows
        }
        for core_id, rows in candidate_rows.items()
    }
    added = 0
    feasible_rollout = False
    orders = [list(hero_rows), list(reversed(hero_rows))]
    for order in orders:
        used = set()
        complete = True
        for core_id, _ in order:
            fallback_payload = _team_payload_for_hero(payload, core_id, exclude_item_ids=used)
            fallback_payload.update({
                "candidate_per_slot": min(int(fallback_payload.get("candidate_per_slot", 5)), 2),
                "left_group_candidates": min(int(fallback_payload.get("left_group_candidates", 8)), 4),
                "right_group_candidates": min(int(fallback_payload.get("right_group_candidates", 16)), 8),
                "trials": 1,
                "screening_trials": 1,
                "screening_warmup": 0,
                "screening_measurement": 60,
                "warmup": 0,
            })
            result = _recommend_single(database_path, fallback_payload, None, top_k_override=1)
            rows = list(result.get("results") or [])
            if not rows:
                complete = False
                break
            row = dict(rows[0])
            key = tuple(sorted(str(item_id) for item_id in (row.get("item_ids") or [])))
            candidate_rows.setdefault(core_id, [])
            if key not in existing.setdefault(core_id, set()):
                candidate_rows[core_id].append(row)
                existing[core_id].add(key)
                added += 1
            used.update(row.get("item_ids") or [])
        if complete:
            feasible_rollout = True
            break
    return added, feasible_rollout


def _solve_priority_team(hero_order, candidate_rows, priority_metadata, *, node_limit=1_000_000):
    prepared = {}
    for core_id in hero_order:
        if core_id not in priority_metadata:
            raise HeroCoreError(f"缺少英雄优先级元数据: {core_id}")
        rows = _score_priority_candidates(candidate_rows.get(core_id) or [], priority_metadata[core_id])
        if not rows:
            raise HeroCoreError(f"{priority_metadata[core_id].get('hero_name') or core_id} 没有可用团队候选配装")
        rows.sort(key=lambda row: (
            row["_priority_metrics"]["objective_contribution"],
            row["_priority_metrics"]["relative_quality"],
            row["_priority_metrics"]["raw_role_score"],
            "|".join(str(value) for value in row.get("item_ids") or []),
        ), reverse=True)
        prepared[core_id] = rows

    original_index = {core_id: index for index, core_id in enumerate(hero_order)}
    solve_order = sorted(
        hero_order,
        key=lambda core_id: (len(prepared[core_id]), original_index[core_id]),
    )
    optimistic = [0.0] * (len(solve_order) + 1)
    for index in range(len(solve_order) - 1, -1, -1):
        optimistic[index] = (
            optimistic[index + 1]
            + prepared[solve_order[index]][0]["_priority_metrics"]["objective_contribution"]
        )

    def accepted_score(choice):
        return sum(
            float(row["_priority_metrics"]["objective_contribution"])
            for row in choice.values()
        )

    best_score = float("-inf")
    best_choice = None
    used_items = set()
    greedy_choice = {}
    for core_id in solve_order:
        selected_row = None
        for row in prepared[core_id]:
            item_ids = set(row.get("item_ids") or [])
            if item_ids & used_items:
                continue
            selected_row = row
            used_items.update(item_ids)
            break
        if selected_row is None:
            greedy_choice = {}
            break
        greedy_choice[core_id] = selected_row
    if greedy_choice:
        best_choice = dict(greedy_choice)
        best_score = accepted_score(best_choice)

    nodes = 0
    limit_hit = False
    choice = {}
    effective_limit = max(1, int(node_limit))

    def visit(index, used, score):
        nonlocal best_score, best_choice, nodes, limit_hit
        nodes += 1
        if nodes > effective_limit:
            limit_hit = True
            return
        if score + optimistic[index] <= best_score + 1e-12:
            return
        if index >= len(solve_order):
            if score > best_score + 1e-12:
                best_score = score
                best_choice = dict(choice)
            return
        core_id = solve_order[index]
        for row in prepared[core_id]:
            if limit_hit:
                return
            item_ids = set(row.get("item_ids") or [])
            if item_ids & used:
                continue
            choice[core_id] = row
            visit(
                index + 1,
                used | item_ids,
                score + float(row["_priority_metrics"]["objective_contribution"]),
            )
            choice.pop(core_id, None)

    visit(0, set(), 0.0)
    if best_choice is None:
        if limit_hit:
            raise HeroCoreError("团队优先级搜索达到节点上限且尚未找到可行方案，请提高团队候选池或候选数")
        raise HeroCoreError(
            "当前候选池中没有装备完全不重复的团队方案；可提高团队候选池或关闭仅完整套装"
        )

    metrics = [row["_priority_metrics"] for row in best_choice.values()]
    summary = {
        "objective_score": sum(float(item["objective_contribution"]) for item in metrics),
        "normalized_quality_total": sum(float(item["relative_quality"]) for item in metrics),
        "priority_penalty_total": sum(float(item["priority_penalty"]) for item in metrics),
        "search_nodes": nodes,
        "search_complete": not limit_hit,
    }
    return best_choice, summary


def _solve_total_team(hero_order, candidate_rows):
    solve_order = sorted(hero_order, key=lambda hero_id: (
        len(candidate_rows[hero_id]), hero_order.index(hero_id)))
    optimistic = [0.0] * (len(solve_order) + 1)
    for index in range(len(solve_order) - 1, -1, -1):
        rows = candidate_rows[solve_order[index]]
        optimistic[index] = optimistic[index + 1] + (float(rows[0]["role_score"]) if rows else 0.0)
    best_score = float("-inf")
    best_choice = None

    def visit(index, used_items, score, choice):
        nonlocal best_score, best_choice
        if score + optimistic[index] <= best_score:
            return
        if index >= len(solve_order):
            if score > best_score:
                best_score = score
                best_choice = dict(choice)
            return
        hero_id = solve_order[index]
        for row in candidate_rows[hero_id]:
            item_ids = set(row["item_ids"])
            if item_ids & used_items:
                continue
            choice[hero_id] = row
            visit(index + 1, used_items | item_ids,
                  score + float(row["role_score"]), choice)
            choice.pop(hero_id, None)

    visit(0, set(), 0.0, {})
    if best_choice is None:
        raise HeroCoreError(
            "当前候选池中没有装备完全不重复的团队方案；可提高团队候选池或关闭仅完整套装"
        )
    return best_choice


def _team_payload_for_hero(payload, core_id, *, exclude_item_ids=None):
    result = {key: value for key, value in payload.items() if key not in {
        "hero_core_ids", "team_mode", "team", "team_candidate_pool", "policies", "hero_name",
        "hero_priorities", "priority_protection", "hero_type_weights", "type_weights",
        "team_search_nodes"}}
    result["hero_core_id"] = core_id
    policies = payload.get("policies") or {}
    if isinstance(policies, dict):
        result["policy"] = str(policies.get(core_id) or "")
    else:
        result.pop("policy", None)
    if exclude_item_ids:
        result["exclude_item_ids"] = sorted(exclude_item_ids)
    else:
        result.pop("exclude_item_ids", None)
    return result


def _recommend_team(database_path, payload, progress_callback=None):
    hero_core_ids = [str(value) for value in (payload.get("hero_core_ids") or []) if value]
    team_mode = str(payload.get("team_mode") or "total").strip().lower()
    if team_mode not in {"ordered", "total", "priority"}:
        raise HeroCoreError("team_mode must be ordered, total, or priority")
    hero_rows = _validate_team_heroes(hero_core_ids, allow_non_output=team_mode == "priority")
    sets_only = bool(payload.get("sets_only", False))

    def report(phase, completed, total, **extra):
        if progress_callback is not None:
            progress_callback({"phase": phase, "completed": completed, "total": total,
                "overall_completed": completed, "overall_total": total, **extra})

    selected = {}
    candidate_counts = {}
    hero_score_meta = {}
    priority_context = None
    priority_search = None
    if team_mode == "ordered":
        used = set()
        report("screening", 0, len(hero_rows))
        for index, (core_id, _) in enumerate(hero_rows, 1):
            hero_payload = _team_payload_for_hero(payload, core_id, exclude_item_ids=used)
            hero_payload["top_k"] = 1
            result = _recommend_single(database_path, hero_payload, None, top_k_override=1)
            if not result["results"]:
                raise HeroCoreError(f"{result['hero_name']} 没有可用团队配装")
            row = result["results"][0]
            selected[core_id] = row
            hero_score_meta[core_id] = {
                "ranking_metric": result.get("ranking_metric"),
                "recommendation_category": result.get("recommendation_category"),
            }
            used.update(row["item_ids"])
            candidate_counts[core_id] = 1
            report("refining", index, len(hero_rows), hero_core_id=core_id,
                   hero_name=result["hero_name"])
        search_strategy = "ordered_priority_with_inventory_exclusion"
    else:
        pool_size = max(4, min(int(payload.get("team_candidate_pool", 24)), 64))
        candidate_rows = {}
        report("screening", 0, len(hero_rows))
        for index, (core_id, core) in enumerate(hero_rows, 1):
            hero_payload = _team_payload_for_hero(payload, core_id)
            if "trials" not in hero_payload:
                hero_payload["trials"] = 16
            result = _recommend_single(database_path, hero_payload, None, top_k_override=pool_size)
            rows = list(result["results"])
            if not rows:
                raise HeroCoreError(f"{core['hero']['name']} 没有可用团队候选配装")
            candidate_rows[core_id] = rows
            hero_score_meta[core_id] = {
                "ranking_metric": result.get("ranking_metric"),
                "recommendation_category": result.get("recommendation_category"),
            }
            candidate_counts[core_id] = len(rows)
            report("screening", index, len(hero_rows), hero_core_id=core_id,
                   hero_name=core["hero"]["name"])
        if team_mode == "priority":
            priority_context = _resolve_priority_metadata(hero_rows, payload)
            node_limit = max(1_000, min(int(payload.get("team_search_nodes", 1_000_000)), 10_000_000))
            report("refining", 0, 1)
            candidate_expansion = {"used": False, "added_candidates": 0, "fallback_feasible": True}
            try:
                selected, priority_search = _solve_priority_team(
                    hero_core_ids,
                    candidate_rows,
                    priority_context["by_hero"],
                    node_limit=node_limit,
                )
            except HeroCoreError as error:
                if "装备完全不重复" not in str(error):
                    raise
                added, fallback_feasible = _add_priority_fallback_candidates(
                    database_path, hero_rows, payload, candidate_rows
                )
                candidate_expansion = {
                    "used": True,
                    "added_candidates": added,
                    "fallback_feasible": fallback_feasible,
                }
                if added <= 0:
                    raise
                for core_id in hero_core_ids:
                    candidate_counts[core_id] = len(candidate_rows.get(core_id) or [])
                selected, priority_search = _solve_priority_team(
                    hero_core_ids,
                    candidate_rows,
                    priority_context["by_hero"],
                    node_limit=node_limit,
                )
            report("refining", 1, 1)
            search_strategy = (
                "priority_global_candidate_branch_and_bound_with_exclusion_fallback"
                if candidate_expansion["used"]
                else "priority_global_candidate_branch_and_bound"
            )
        else:
            report("refining", 0, 1)
            selected = _solve_total_team(hero_core_ids, candidate_rows)
            report("refining", 1, 1)
            search_strategy = "candidate_pool_branch_and_bound"

    assignments = []
    used_items = set()
    team_total = 0.0
    for team_order, (core_id, core) in enumerate(hero_rows, 1):
        row = dict(selected[core_id])
        priority_metrics = row.pop("_priority_metrics", None)
        item_ids = set(row["item_ids"])
        conflict = used_items & item_ids
        if conflict:
            raise HeroCoreError("团队求解器产生了重复装备: " + ", ".join(sorted(conflict)))
        used_items.update(item_ids)
        score = float(row["role_score"])
        team_total += score
        meta = priority_context["by_hero"][core_id] if priority_context else None
        assignment = {
            "priority": meta["type_priority"] if meta else team_order,
            "team_order": team_order,
            "hero_type": meta["hero_type"] if meta else "output",
            "type_priority": meta["type_priority"] if meta else team_order,
            "type_hero_count": meta["type_hero_count"] if meta else len(hero_rows),
            "hero_core_id": core_id,
            "hero_name": core["hero"]["name"],
            "hero_role": core["hero"].get("role"),
            "score_basis": hero_score_meta.get(core_id, {}).get("ranking_metric"),
            "recommendation_category": hero_score_meta.get(core_id, {}).get("recommendation_category"),
            "equivalent_60s": score,
            "build": row,
        }
        if priority_metrics is not None:
            assignment["priority_metrics"] = priority_metrics
        assignments.append(assignment)

    result = {
        "team": True,
        "team_mode": team_mode,
        "sets_only": sets_only,
        "sets_only_semantic": "left_2_piece_and_right_3_piece_complete_sets" if sets_only else "disabled",
        "hero_count": len(assignments),
        "ranking_metric": "priority_normalized_team_utility" if team_mode == "priority" else "team_equivalent_60s_damage",
        "team_total_equivalent_60s": team_total,
        "equipment_conflicts": 0,
        "unique_item_count": len(used_items),
        "search_strategy": search_strategy,
        "candidate_pool_per_hero": candidate_counts,
        "heroes": assignments,
        "results": [],
    }
    if priority_context is not None and priority_search is not None:
        result.update({
            "priority_protection": priority_context["protection"],
            "hero_priorities": priority_context["priorities"],
            "hero_type_weights": priority_context["type_weights"],
            "team_objective_score": priority_search["objective_score"],
            "team_normalized_quality": priority_search["normalized_quality_total"],
            "team_priority_penalty": priority_search["priority_penalty_total"],
            "team_search_nodes": priority_search["search_nodes"],
            "team_search_complete": priority_search["search_complete"],
            "candidate_expansion": candidate_expansion,
        })
    return result


def recommend_hero_core(database_path, payload, progress_callback=None):
    if payload.get("team") or payload.get("hero_core_ids"):
        result = _recommend_team(database_path, payload, progress_callback)
    elif (
        not payload.get("sets_only")
        and not payload.get("exclude_item_ids")
        and not payload.get("support_recommendation_mode")
    ):
        result = _legacy.recommend_hero_core(database_path, payload, progress_callback)
    else:
        result = _recommend_single(database_path, payload, progress_callback)
    try:
        return attach_enhancement_recommendations(database_path, result, payload)
    except Exception as error:  # Enhancement guidance must not discard a valid build result.
        result["enhancement_recommendation_error"] = str(error)
        return result
