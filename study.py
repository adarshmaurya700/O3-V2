"""Run the same seeded events through four workflows and export measured outcomes."""

import argparse
import csv
import json
import platform
from pathlib import Path
from time import perf_counter
import numpy as np

from campus import compare, probe, signature
from detection import detector, evaluate_models
from arena import evaluate_detection_study
from foresight import fit_and_evaluate
from telemetry import KNOWN, PROFILES, observe

OUT = Path(__file__).parent / "results"


def response_study():
    rows = []
    seed = 8254
    for i in range(360):
        key = list(PROFILES)[i % len(PROFILES)]
        family = (*KNOWN, "slow_fanout")[(i // len(PROFILES)) % 6]
        row = observe(key, family, 300000 + i, seed)
        conditions = {}
        if i % 5 == 0:
            conditions["standby"] = 0
        if i % 7 == 0:
            conditions["air"] = 0.62
        # Background per-device lease is owned by an unrelated incident.
        leases = [("camera", "rate_limit")] if i % 4 == 0 else []
        rows.append((key, row, conditions, leases))
    model = detector()
    start = perf_counter()
    scores = model.scores([row for _, row, _, _ in rows])["hybrid"]
    detection_ms = (perf_counter() - start) * 1000 / len(rows)
    results = {}
    for method in (
        "manual_simulated",
        "fixed_rule",
        "criticality_aware",
        "dependency_aware",
    ):
        observations = []
        for (key, row, conditions, leases), score in zip(rows, scores):
            flagged = bool(score >= model.thresholds["hybrid"])
            kind = signature(row)
            start = perf_counter()
            action = "monitor"
            predicted = None
            if flagged:
                if method == "dependency_aware":
                    choice, _ = compare(key, row, leases, conditions)
                    action = choice["action"] if choice else "human_review"
                    predicted = choice
                elif method == "fixed_rule":
                    action = "rate_limit" if kind == "volume" else "isolate"
                elif PROFILES[key].device.critical:
                    action = {
                        "volume": "rate_limit",
                        "peers": "restrict",
                        "retries": "restrict",
                    }.get(kind, "human_review")
                else:
                    action = "isolate"
            decision_ms = (perf_counter() - start) * 1000
            active = list(leases)
            applied = action not in ("monitor", "human_review")
            if applied:
                active.append((key, action))
            observed = probe(key, row, active, conditions)
            failed_prediction = bool(
                predicted and not (observed["contained"] and observed["safe"])
            )
            if failed_prediction and applied:
                active.pop()
                observed = probe(key, row, active, conditions)
            alternatives = (
                [
                    probe(key, row, leases + [(key, a)], conditions)
                    for a in ("restrict", "rate_limit", "partial")
                ]
                if action == "isolate"
                else []
            )
            unnecessary = any(m["safe"] and m["contained"] for m in alternatives)
            before = probe(key, row, leases, conditions)
            if applied and not failed_prediction:
                active.pop()
            restored = (
                probe(key, row, active, conditions) == before and active == leases
            )
            # Five-second observation window and assumed manual queue/review delays.
            triage_s = (
                5 + detection_ms / 1000 + (45 if method == "manual_simulated" else 0)
            )
            response_s = (
                triage_s
                + decision_ms / 1000
                + (25 if method == "manual_simulated" else 0)
            )
            observations.append(
                dict(
                    contained=observed["contained"],
                    availability=observed["availability"],
                    violation=bool(observed["violations"]),
                    unnecessary=unnecessary,
                    applied=applied,
                    rollback=applied and restored,
                    escalated=action == "human_review" or failed_prediction,
                    detected=flagged,
                    verified_intervention=applied
                    and not failed_prediction
                    and observed["contained"]
                    and observed["safe"],
                    triage_s=triage_s,
                    response_s=response_s,
                    decision_ms=decision_ms,
                    predicted_safe_failed=failed_prediction,
                )
            )

        def total(field):
            return sum(x[field] for x in observations)

        n = len(rows)
        results[method] = dict(
            cases=n,
            flagged=total("detected"),
            containment_rate=total("contained") / n,
            mean_availability=total("availability") / n,
            critical_violations=total("violation"),
            unnecessary_isolations=total("unnecessary"),
            human_reviews=total("escalated"),
            applied=total("applied"),
            verified_interventions=total("verified_intervention"),
            rollback_success=total("rollback") / max(1, total("applied")),
            mean_triage_s=float(
                np.mean([x["triage_s"] for x in observations if x["detected"]])
            ),
            mean_response_s=float(
                np.mean([x["response_s"] for x in observations if x["applied"]])
            ),
            mean_decision_ms=total("decision_ms") / n,
            failed_predictions=total("predicted_safe_failed"),
        )
    return results


def write_reports(data, output_dir=OUT, report_path=None):
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "benchmark.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    for name, rows in [
        ("detection", data["ml"]["models"]),
        ("response", data["response"]),
    ]:
        with (output_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(
                handle, fieldnames=["method", *next(iter(rows.values()))]
            )
            writer.writeheader()
            for key, values in rows.items():
                writer.writerow(dict(method=key, **values))
    lines = [
        "# Measured synthetic benchmarks",
        "",
        "The study uses seeded campus telemetry and four response strategies. JSON and CSV exports accompany this report in `results/`. Run `python study.py` to regenerate them.",
        "",
        "## Detection",
        "",
        "| Detector | Precision | Recall | F1 | FPR | Average precision | Slow-fanout recall | Backup FPR |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, m in data["ml"]["models"].items():
        metrics = [
            m[k]
            for k in (
                "precision",
                "recall",
                "f1",
                "fpr",
                "pr_auc_ap",
                "unseen_recall",
                "unseen_backup_fpr",
            )
        ]
        lines.append(
            "| " + name + " | " + " | ".join(f"{v:.2%}" for v in metrics) + " |"
        )
    lines.extend(
        [
            "",
            "Classification uses 2,700 held-out windows. See ML_EVALUATION.md for the train/validation/test split, threshold selection, latency denominators and label definition. The supervised classifier accounts for most of the improvement over rules. Slow-fanout recall shows the cost of choosing an operating point with relatively few false positives.",
            "",
            "## Response safety",
            "",
            "| Workflow | At/below risk budget | Weighted service availability | Critical-floor violations | Avoidable isolations | Human reviews | Verified interventions | Rollback success |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for name, m in data["response"].items():
        lines.append(
            f"| {name} | {m['containment_rate']:.2%} | {m['mean_availability']:.2%} | {m['critical_violations']} | {m['unnecessary_isolations']} | {m['human_reviews']} | {m['verified_interventions']} | {m['rollback_success']:.2%} |"
        )
    o3 = data["response"]["dependency_aware"]
    lines.extend(
        [
            "",
            "All strategies receive the same 360 events, hybrid detector outputs, initial device capacities and background leases. Fixed rules throttle volume and isolate other flagged signals. The criticality-aware rule set preserves critical devices for recognizable incident types. The simulated manual workflow uses that same rule set and assumes 45 seconds of review and 25 seconds to apply a change.",
            "",
            "The at/below-budget percentage includes quiet residuals on low-amplitude signals even when no policy was applied. Verified interventions count applied controls whose probes meet both the risk budget and all service floors. An avoidable isolation had a less disruptive option that passed both probes. Rollback success compares the restored leases and probe counters with their exact pre-action values for applied actions.",
            "",
            f"The O3 planner made {o3['failed_predictions']} selections whose independent discrete probe failed. Failed selections go to analyst review and release the lease. Graph-aware selection preserved critical service floors in this study. The fixed policy achieved higher measured containment with more service disruption.",
            "",
            "Timing exports combine a five-second observation window with measured batch inference and decision overhead. Mean triage time is conditional on flagging. Mean response time is conditional on applying a control. Manual delays are assumptions. The study does not measure human triage savings.",
            "",
            "## Original v0.2 reproduction",
            "",
            "The original 960-window benchmark gave hybrid F1 0.9917. The 360-case v0.2 graph benchmark gave 240 incidents with critical service violations for fixed isolation and zero for graph-aware selection. Its simpler simulator uses the same function for selection and evaluation. Compare strategies within each study.",
            "",
        ]
    )
    temporal = data.get("temporal_detector")
    if temporal:
        lines.extend(
            [
                "## Temporal detector study",
                "",
                "The temporal Random Forest is evaluated as a research comparison only; it does not replace the production O₃ hybrid detector. It adds five-window rolling means, standard deviations, trends, and rule-severity history to the existing telemetry features. Thresholds are selected on the original validation split and frozen for test families, independent seeds, and evaluation-only unseen device profiles.",
                "",
                "| Detector | Test F1 | Precision | Recall | FPR |",
                "| --- | ---: | ---: | ---: | ---: |",
            ]
        )
        for name, metrics in temporal["held_out_family_metrics"].items():
            values = metrics["all_test_families"]
            lines.append(
                f"| {name} | {values['f1']:.2%} | {values['precision']:.2%} | {values['recall']:.2%} | {values['false_positive_rate']:.2%} |"
            )
        lines.extend(
            [
                "",
                f"Primary held-out temporal test: {temporal['split']['primary_test']['windows']} windows. Independent seed tests: {', '.join(map(str, temporal['split']['independent_seed_tests']))}. Unseen-profile rows are synthetic evaluation-only profiles; they are not enrolled in the live topology or production device models.",
                "",
                "| Detector | Known-profile mean F1 (seed SD) | Unseen-profile mean F1 (seed SD) |",
                "| --- | ---: | ---: |",
            ]
        )
        for name, known in temporal["known_profile_seed_summary"].items():
            unseen = temporal["unseen_profile_seed_summary"][name]
            lines.append(
                f"| {name} | {known['mean_f1_across_seeds']:.2%} ({known['sd_f1_across_seeds']:.3f}) | {unseen['mean_f1_across_seeds']:.2%} ({unseen['sd_f1_across_seeds']:.3f}) |"
            )
    foresight = data.get("foresight")
    if foresight:
        test_metrics = foresight["test"]["metrics_by_method"]
        lines.extend(
            [
                "",
                "## Foresight temporal forecast study",
                "",
                "Foresight predicts eight service-health values and residual risk at 15, 30, and 60 seconds. The candidate selected on validation families is evaluated against deterministic dependency, persistence, and temporal heuristic baselines on disjoint test families and seeds. The interval is calibrated on validation residuals; its observed test coverage is reported rather than assumed to be nominal.",
                "",
                "| Method | Service MAE | Service RMSE | Risk MAE | Breach precision | Breach recall | Time-to-degradation MAE |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for name, metrics in test_metrics.items():
            time_error = metrics["time_to_degradation_mae_seconds"]
            lines.append(
                f"| {name} | {metrics['service_mae']:.4f} | {metrics['service_rmse']:.4f} | {metrics['residual_risk_mae']:.4f} | {metrics['breach_precision']:.2%} | {metrics['breach_recall']:.2%} | {('—' if time_error is None else f'{time_error:.2f} s')} |"
            )
        lines.extend(
            [
                "",
                f"Validation selected `{foresight['selected_method']}` using service RMSE only. Held-out 90% service interval coverage was {foresight['test']['learned_90_interval_service_coverage']:.2%} across {foresight['test']['feature_rows']} test horizon rows. Nominal 90% coverage is not achieved if empirical coverage differs.",
                "",
                "## Arena response comparison",
                "",
                "Arena compares fixed-rule, criticality-aware, existing deterministic O₃, and joint Foresight response strategies over identical seeded synthetic challenge scenarios. The Arena reports job-specific values in JSON/CSV and keeps the production SQLite run isolated. Results are not inferred from the legacy 360-case benchmark above.",
                "",
            ]
        )
    report_path = report_path or OUT.parent / "BENCHMARKS.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, help="Write a separate run without overwriting the historical reports")
    options = parser.parse_args()

    import sklearn
    from o3 import benchmark
    from graph_lab import graph_benchmark

    data = dict(
        scope="Team IRIS seeded synthetic lab",
        environment=dict(
            python=platform.python_version(),
            sklearn=sklearn.__version__,
            numpy=np.__version__,
        ),
        ml=evaluate_models(),
        response=response_study(),
        temporal_detector=evaluate_detection_study(),
        foresight=fit_and_evaluate(),
        legacy_detection=benchmark(),
        legacy_graph=graph_benchmark(),
    )
    if options.output_dir:
        write_reports(data, options.output_dir, options.output_dir / "BENCHMARKS.md")
    else:
        write_reports(data)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
