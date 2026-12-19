import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path

from autopilot.settings import Settings


def promote(candidate, benchmark, output):
    training = json.loads(candidate.with_suffix(".report.json").read_text())["metrics"][
        "test"
    ]
    report = json.loads(benchmark.read_text())
    digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
    if report["manifest"]["classifier_artifact_sha256"] != digest:
        raise SystemExit("The benchmark and candidate fingerprints differ.")
    if training["accuracy"] < 0.8 or training["macro_f1"] < 0.75:
        raise SystemExit("The candidate missed its held-out classifier targets.")
    if (
        report["paired_count"] < 30
        or report["quality_gap_pp"] is None
        or report["quality_gap_pp"] < -5
    ):
        raise SystemExit(
            "The candidate missed the paired quality gate (30 pairs and a gap of -5 pp or better)."
        )
    if report["reduction_pct"] is None or report["reduction_pct"] <= 0:
        raise SystemExit(
            "The candidate did not demonstrate a measured inference time reduction."
        )
    policies = {policy["name"]: policy for policy in report["policies"]}
    baseline, routed = policies["Always reference"], policies["ML routing"]
    if (
        baseline["pass_rate"] - routed["pass_rate"] > 0.050000001
        or (routed["errors"] - baseline["errors"]) / report["count"] > 0.05
    ):
        raise SystemExit(
            "The candidate missed the all-request quality or error-rate gate."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".next")
    if output.exists():
        backup = output.with_suffix(".previous")
        shutil.copy2(output, backup)
    shutil.copyfile(candidate, temporary)
    os.replace(temporary, output)
    print(f"Active classifier updated at {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, default=Path("data/candidate.joblib"))
    parser.add_argument(
        "--benchmark", type=Path, default=Path("reports/benchmark.json")
    )
    parser.add_argument("--output", type=Path, default=Settings.from_env().classifier)
    args = parser.parse_args()
    promote(args.candidate, args.benchmark, args.output)
