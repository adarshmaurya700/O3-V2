"""Repeat the final synthetic detector and Arena failure analysis."""

import argparse
from collections import Counter
import json
from pathlib import Path
import tempfile

import numpy as np

from arena import (
    _episode_temporal_features,
    _evaluate_scenario,
    _metric,
    _multi_seed_stream,
    _scenario_from_json,
    fit_temporal_detector,
)
from detection import detector
from telemetry import PROFILES, UNSEEN_PROFILES, dataset, features


DETECTOR_SEEDS = (43103, 43129, 43159, 43177, 43199, 43207)
METHODS = ("hybrid", "random_forest", "temporal_random_forest")
ASSUMED_THREAT_PREVALENCE = 0.01


def detector_report():
    production = detector()
    temporal, temporal_threshold, _, _ = fit_temporal_detector()
    thresholds = {**production.thresholds, "temporal_random_forest": temporal_threshold}

    def score(rows, annotations, continuous, stream_ids=None):
        scores = production.scores(rows)
        if continuous:
            # Device/tick history is available at runtime. The generator's
            # episode IDs are used only for the historical evaluation.
            stream_ids = stream_ids if stream_ids is not None else [0] * len(rows)
            keys = [(stream, row["device"]) for stream, row in zip(stream_ids, rows, strict=True)]
            profile_ids = {key: i for i, key in enumerate(sorted(set(keys)))}
            grouping = [(None, None, profile_ids[key]) for key in keys]
        else:
            grouping = annotations
        scores["temporal_random_forest"] = temporal.predict_proba(
            _episode_temporal_features(rows, grouping)
        )[:, 1]
        y = np.asarray([item[0] for item in annotations], dtype=bool)
        families = np.asarray([item[1] for item in annotations])
        metrics = {}
        backup = families == "backup"
        fanout = families == "slow_fanout"
        for method in METHODS:
            cutoff = thresholds[method]
            model_scores = scores[method]
            overall = _metric(y, model_scores, cutoff)
            metrics[method] = {
                **overall,
                "threshold": cutoff,
                "backup": _metric(y[backup], model_scores[backup], cutoff),
                "slow_fanout": _metric(y[fanout], model_scores[fanout], cutoff),
                "expected_false_alerts_per_1000_at_assumed_prevalence": (
                    1000 * (1 - ASSUMED_THREAT_PREVALENCE) * overall["false_positive_rate"]
                ),
            }
        return metrics, scores

    old_rows, old_annotations = dataset("test")
    original, scores = score(old_rows, old_annotations, continuous=False)
    source_features = np.asarray([features(row) for row in old_rows])
    flagged = scores["hybrid"] >= thresholds["hybrid"]
    family = np.asarray([item[1] for item in old_annotations])
    diagnostic = {
        name: {
            "windows": int(mask.sum()),
            "median_volume_ratio": float(np.median(source_features[mask, 0])),
            "median_packet_size_ratio": float(np.median(source_features[mask, 1])),
            "median_receive_ratio": float(np.median(source_features[mask, 2])),
            "median_destinations": float(np.median(source_features[mask, 4])),
            "median_rf_score": float(np.median(scores["random_forest"][mask])),
            "median_device_if_score": float(np.median(scores["device_if"][mask])),
        }
        for name, mask in (
            ("backup_false_positives", (family == "backup") & flagged),
            ("backup_true_negatives", (family == "backup") & ~flagged),
            ("fanout_true_positives", (family == "slow_fanout") & flagged),
            ("fanout_false_negatives", (family == "slow_fanout") & ~flagged),
        )
    }
    holdout = {}
    for name, profiles, seed_offset in (
        ("known_profiles", PROFILES, 0),
        ("unseen_profiles", UNSEEN_PROFILES, 500_000),
    ):
        rows, annotations, streams = [], [], []
        per_seed = {}
        for seed in DETECTOR_SEEDS:
            chunk, labels = _multi_seed_stream(seed + seed_offset, profiles)
            per_seed[str(seed)], _ = score(chunk, labels, continuous=True)
            rows.extend(chunk)
            annotations.extend(labels)
            streams.extend([seed] * len(chunk))
        overall, _ = score(rows, annotations, continuous=True, stream_ids=streams)
        holdout[name] = {"pooled": overall, "per_seed": per_seed}
    return {
        "detector_changed": False,
        "threshold_source": "original validation episodes",
        "assumed_threat_prevalence_for_alert_burden": ASSUMED_THREAT_PREVALENCE,
        "original": original,
        "original_hybrid_failure_features": diagnostic,
        "new_holdout": {
            "seeds": list(DETECTOR_SEEDS),
            "unseen_seed_offset": 500_000,
            "episodes_per_family_per_seed": 12,
            "temporal_history": "causal per-device history by event tick across episodes within each seed",
            **holdout,
        },
    }


def rejection_cause(plan):
    candidates = plan["candidates"]
    risk_safe = [row for row in candidates if row["risk_budget_ok"]]
    if not risk_safe:
        return "every_tuple_exceeds_risk_budget"
    relative_safe = [row for row in risk_safe if row["relative_service_safe"]]
    if not relative_safe:
        return "risk_safe_tuples_introduce_or_worsen_floor_breach"
    if all(row["requires_human_review"] for row in relative_safe):
        return "ambient_floor_review"
    return "other_plan_rejection"


def arena_diagnosis(report):
    unsuccessful, reviews, no_plan, missed = Counter(), Counter(), Counter(), Counter()
    selected_count = 0
    for case in report["cases"]:
        row = case["strategies"]["o3_foresight_joint"]
        verification = row["verification"]
        plan = case["foresight"]
        positive = any(event["truth"] for event in case["detection"])
        if positive:
            missed["some_missed_windows"] += any(
                event["truth"] and not event["flagged"] for event in case["detection"]
            )
            missed["complete_misses"] += not any(
                event["truth"] and event["flagged"] for event in case["detection"]
            )
        if plan is None:
            cause = "no_detected_incident"
        elif plan["selected"] is None:
            cause = "no_feasible_plan"
            no_plan[rejection_cause(plan)] += 1
        else:
            selected_count += 1
            if verification["rollback_performed"]:
                reasons = [
                    name for name, failed in (
                        ("risk", not verification["risk_budget_safe"]),
                        ("floor", not verification["relative_service_safe"]),
                        ("ambient", verification["requires_human_review"]),
                    ) if failed
                ]
                cause = "rollback_" + "_and_".join(reasons)
            elif not verification["passed"]:
                cause = "verification_rejected_without_lease_change"
            else:
                cause = "verification_passed"
        shortfall = row["replicates"] - row["contained_replicates"]
        if positive and shortfall:
            unsuccessful[cause] += shortfall
        if row["human_review_required"]:
            review_cause = (
                "forecast_disagreement_only"
                if cause == "verification_passed" and row["prediction_disagreement"]
                else cause
            )
            reviews[review_cause] += 1
    return {
        "manifest_sha256": report["manifest_sha256"],
        "completed_scenarios": report["completed_scenarios"],
        "runner_failures": len(report["runner_failures"]),
        "forecast_selected_cases": selected_count,
        "unsuccessful_threat_replicates_by_cause": dict(unsuccessful),
        "review_cases_by_cause": dict(reviews),
        "no_feasible_plan_cases_by_hard_gate": dict(no_plan),
        "detection_misses": dict(missed),
        "response_comparison": report["response_comparison"],
    }


def replay(report_path, ids):
    report = json.loads(report_path.read_text(encoding="utf-8"))
    cases = {case["scenario_id"]: case for case in report["cases"]}
    results = []
    with tempfile.TemporaryDirectory(prefix="o3-final-replay-") as directory:
        for identifier in ids:
            old = cases[identifier]
            scenario = _scenario_from_json(old["scenario"])
            new = _evaluate_scenario(scenario, isolated_root=Path(directory))
            if new["scenario_sha256"] != old["scenario_sha256"]:
                raise RuntimeError(f"Replay digest changed for {identifier}")
            results.append({
                "scenario_id": identifier,
                "family": old["family"],
                "seed": old["seed"],
                "scenario_sha256": old["scenario_sha256"],
                "before": old["strategies"]["o3_foresight_joint"],
                "after": new["strategies"]["o3_foresight_joint"],
                "after_plan": {
                    "candidates": new["foresight"]["evaluated_combinations"],
                    "rejection_reasons": new["foresight"]["rejection_reasons"],
                } if new["foresight"] is not None else None,
            })
    return results


def rehearse_demo():
    from unittest.mock import patch
    from uuid import uuid4

    from fastapi.testclient import TestClient

    from api import app
    from operations import Store

    scenes = (
        ("sensor", (("sensor", "unexpected"),)),
        ("joint_execution", (("camera", "surge"), ("light", "failures"))),
        ("redundant_gateways", (("gateway", "unexpected"), ("standby", "unexpected"))),
        ("sensor_integrity", (("sensor", "integrity"),)),
    )
    result = {}
    with tempfile.TemporaryDirectory(prefix="o3-demo-rehearsal-") as directory:
        store = Store(Path(directory) / "demo.sqlite")
        with patch("console_api.store", return_value=store), TestClient(app) as client:
            def post(path, body=None):
                response = client.post("/api/" + path, json=body, headers={
                    "Idempotency-Key": str(uuid4()),
                })
                response.raise_for_status()
                return response.json()

            for scene, events in scenes:
                run = post("reset", {"seed": 2027})
                incidents = []
                for device, scenario in events:
                    incident = post("inject", {"device": device, "scenario": scenario})["incident"]
                    if not incident:
                        raise RuntimeError(f"Rehearsal {device}/{scenario} did not produce a case")
                    incidents.append(incident)
                result[scene] = record = {
                    "run_id": run["id"],
                    "seed": run["seed"],
                    "events": [
                        {"device": inc["device"], "scenario": scenario, "state": inc["state"],
                         "policy": inc["policy"], "detection": inc["detection"],
                         "service_probe": inc.get("verification"), "candidates": inc["candidates"]}
                        for inc, (_, scenario) in zip(incidents, events, strict=True)
                    ],
                }
                if scene not in ("joint_execution", "redundant_gateways"):
                    continue
                # The newest incident is the one opened by the UI after injection.
                ids = [incident["id"] for incident in reversed(incidents)]
                plan = post("foresight/plan", {"incident_ids": ids})
                device_for_owner = {inc["id"]: inc["device"] for inc in incidents}
                choice = plan["selected"]
                record["plan"] = {
                    "evaluated_combinations": plan["evaluated_combinations"],
                    "rejection_reasons": plan["rejection_reasons"],
                    "choice": {device_for_owner[owner]: action for owner, action in choice["actions"].items()} if choice else None,
                    "alternatives": [{
                        "actions": candidate["action_tuple"],
                        "feasible": candidate["feasible"],
                        "risk_budget_ok": candidate["risk_budget_ok"],
                        "relative_service_safe": candidate["relative_service_safe"],
                        "requires_review": candidate["requires_human_review"],
                    } for candidate in plan["candidates"]],
                }
                if scene == "joint_execution" and choice:
                    applied = post("foresight/apply", {"incident_ids": ids})
                    verification = applied["verification"]
                    record["application"] = {
                        "state": applied["state"],
                        "verified": verification["verified"],
                        "risk_budget_safe": verification["risk_budget_safe"],
                        "relative_service_safe": verification["relative_service_safe"],
                        "prediction_disagreement": verification["prediction_disagreement"],
                        "max_service_error": verification["prediction_observation_service_error_max"],
                    }
                    if verification["verified"]:
                        rolled_back = post("foresight/groups/" + applied["group_id"] + "/rollback")
                        record["rollback"] = {
                            "state": rolled_back["state"],
                            "lease_set_restored": rolled_back["rollback"]["lease_set_restored"],
                            "restored_leases": rolled_back["rollback"]["restored_leases"],
                        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("detection", "diagnosis", "replay", "demo"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "detection":
        result = detector_report()
    elif args.mode == "demo":
        result = rehearse_demo()
    elif args.report is None:
        parser.error("--report is required for diagnosis and replay")
    elif args.mode == "diagnosis":
        result = arena_diagnosis(json.loads(args.report.read_text(encoding="utf-8")))
    elif not args.case:
        parser.error("Specify each replay ID with --case")
    else:
        result = replay(args.report, args.case)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
