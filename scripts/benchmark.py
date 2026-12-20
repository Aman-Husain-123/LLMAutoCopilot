import argparse
import asyncio
import hashlib
import json
import math
import platform
import random
import statistics
import tempfile
import time
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from autopilot.contracts import Completion
from autopilot.db import DB
from autopilot.provider import create_provider
from autopilot.quality import messages_for, normalized, schema
from autopilot.service import Service
from autopilot.settings import Settings
from scripts.corpus import benchmark_rows


def score(req, content, expected):
    actual = normalized(req, content)
    if req.task_type == "extraction":
        return actual == {key: value.casefold() for key, value in expected.items()}
    if req.task_type == "classification":
        return actual == expected
    return bool(actual) and actual.casefold().strip().rstrip(".") == expected


def intervals(results, baseline, pairs):
    if len(pairs) < 2:
        return None
    groups = {}
    for index in pairs:
        groups.setdefault(index % 10, []).append(index)
    if len(groups) < 2:
        return None
    rng = random.Random(19)
    values = []
    for _ in range(500):
        sample = [
            i
            for group in rng.choices(list(groups), k=len(groups))
            for i in groups[group]
        ]
        base_ms = sum(baseline[i]["ms"] for i in sample)
        routed_ms = sum(results[i]["ms"] for i in sample)
        gap = statistics.mean(
            int(results[i]["passed"]) - int(baseline[i]["passed"]) for i in sample
        )
        values.append((100 * (base_ms - routed_ms) / base_ms, 100 * gap))
    return {
        name: [sorted(value[i] for value in values)[position] for position in (12, 487)]
        for i, name in enumerate(("inference_reduction_pct", "quality_gap_pp"))
    }


async def run(args, folder):
    settings = Settings.from_env()
    policy = settings.seed()
    if settings.provider == "openai" and args.temperature == "cold":
        raise SystemExit(
            "Cold model unloading is only supported by Ollama. Use --temperature warm with OpenAI."
        )
    provider = create_provider(settings)
    corp = list(benchmark_rows(args.count))
    policies = {
        "Always reference": policy.model_copy(
            update={
                "routes": {tier: [policy.reference_model] for tier in policy.routes}
            }
        ),
        "Static routing": policy,
        "ML routing": policy,
    }
    if not args.classifier.is_file():
        raise SystemExit(
            f"Train a candidate classifier before benchmarking: {args.classifier}"
        )
    services = {}
    for index, (name, config) in enumerate(policies.items()):
        selected = replace(
            settings,
            db=folder / f"bench-{index}.db",
            store=True,
            classifier=args.classifier if name == "ML routing" else folder / "no-model",
        )
        database = DB(selected.db)
        database.initialize(config)
        services[name] = Service(selected, database, provider)
    results = {name: [] for name in policies}
    rng = random.Random(71)
    try:
        registry = await provider.installed()
        runtime = (
            (await provider.client.get("/api/version")).json().get("version")
            if provider.name == "ollama"
            else "OpenAI Responses API"
        )
        if args.temperature == "warm":
            for model in policy.models:
                warm_tokens = 64 if model.reasoning_effort not in (None, "none") else 16
                warm = Completion(
                    prompt="Say OK.",
                    task_type="qa",
                    max_output_tokens=warm_tokens,
                    verification_mode="off",
                )
                await provider.send_request(
                    model, messages_for(warm), warm_tokens, 120, schema(warm)
                )
        for index, item in enumerate(corp):
            order = list(policies)
            rng.shuffle(order)
            for name in order:
                if args.temperature == "cold":
                    for tag in policies[name].routes.values():
                        for model in dict.fromkeys(tag):
                            response = await provider.client.post(
                                "/api/generate", json={"model": model, "keep_alive": 0}
                            )
                            response.raise_for_status()
                req = Completion(
                    **item["request"],
                    max_output_tokens=64,
                    verification_mode="background",
                )
                start = time.monotonic()
                service = services[name]
                response, status = await service.complete(req, None)
                request_id = (
                    response.get("request_id") or response["error"]["request_id"]
                )
                foreground_ms = (time.monotonic() - start) * 1000
                while await service.work_once("benchmark"):
                    pass
                with service.db.conn() as conn:
                    queued = conn.execute(
                        "SELECT state,available FROM jobs WHERE request_id=?",
                        (request_id,),
                    ).fetchone()
                while queued and queued["state"] == "queued":
                    await asyncio.sleep(
                        max(0, queued["available"] - time.time()) + 0.01
                    )
                    await service.work_once("benchmark")
                    with service.db.conn() as conn:
                        queued = conn.execute(
                            "SELECT state,available FROM jobs WHERE request_id=?",
                            (request_id,),
                        ).fetchone()
                detail = service.db.detail(request_id)
                results[name].append(
                    {
                        "prompt_id": item["id"],
                        "task": req.task_type,
                        "status": status,
                        "passed": status == 200
                        and score(req, response["content"], item["expected"]),
                        "returned_model": response.get("model", {}).get("id"),
                        "verification": (detail["verification"] or {}).get("status"),
                        "ms": detail["accounting"]["inference_ms"],
                        "latency_ms": foreground_ms,
                        "unknown_timing": detail["accounting"]["unknown_timing"],
                        "attempts": detail["attempts"],
                        "output": response.get("content"),
                        "expected": item["expected"],
                    }
                )
            if (index + 1) % 10 == 0:
                print(f"Measured {index + 1}/{args.count} prompt pairs", flush=True)
    finally:
        await provider.close()
    summaries = []
    for name, rows in results.items():
        verification = Counter(row["verification"] or "none" for row in rows)
        summaries.append(
            {
                "name": name,
                "seconds": sum(row["ms"] for row in rows) / 1000,
                "pass_rate": statistics.mean(row["passed"] for row in rows),
                "errors": sum(row["status"] != 200 for row in rows),
                "p95_ms": sorted(row["latency_ms"] for row in rows)[
                    math.ceil(len(rows) * 0.95) - 1
                ],
                "verification": dict(verification),
                "unknown_timing": sum(row["unknown_timing"] for row in rows),
                "by_task": {
                    task: {
                        "count": len(selected),
                        "pass_rate": statistics.mean(row["passed"] for row in selected),
                    }
                    for task in sorted(set(row["task"] for row in rows))
                    if (selected := [row for row in rows if row["task"] == task])
                },
            }
        )
    baseline, ml = results["Always reference"], results["ML routing"]
    pairs = [
        i for i in range(len(corp)) if baseline[i]["status"] == ml[i]["status"] == 200
    ]
    base_total = summaries[0]["seconds"]
    timed = not (summaries[0]["unknown_timing"] or summaries[2]["unknown_timing"])
    return {
        "count": args.count,
        "paired_count": len(pairs),
        "reference_model": policy.reference_model,
        "reduction_pct": (
            100 * (base_total - summaries[2]["seconds"]) / base_total
            if base_total and timed
            else None
        ),
        "quality_gap_pp": (
            100
            * statistics.mean(
                int(ml[i]["passed"]) - int(baseline[i]["passed"]) for i in pairs
            )
            if pairs
            else None
        ),
        "paired_intervals": intervals(ml, baseline, pairs),
        "policies": summaries,
        "manifest": {
            "runtime": runtime,
            "hardware": platform.platform(),
            "model_digests": {
                model.id: registry.get(model.id, {}).get("digest")
                for model in policy.models
            },
            "classifier_artifact_sha256": hashlib.sha256(
                args.classifier.read_bytes()
            ).hexdigest(),
            "dataset_sha256": hashlib.sha256(
                json.dumps(corp, sort_keys=True).encode()
            ).hexdigest(),
            "policy": policy.model_dump(),
            "started_with": args.temperature,
            "output_tokens": 64,
            "generated_at": datetime.now(UTC).isoformat(),
            "scope": "Synthetic grouped pilot with deterministic exact scoring. Excludes summarization and creative quality.",
        },
    }, results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--count", type=int, default=50, choices=range(1, 1001), metavar="1..1000"
    )
    parser.add_argument(
        "--temperature",
        choices=("warm", "cold"),
        default="warm",
        help="Model residency at start",
    )
    parser.add_argument(
        "--classifier", type=Path, default=Path("data/candidate.joblib")
    )
    parser.add_argument("--output", type=Path, default=Path("reports/benchmark.json"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        report, raw = asyncio.run(run(args, Path(temp)))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix(".raw.json").write_text(json.dumps(raw, indent=2) + "\n")
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {key: report[key] for key in ("count", "reduction_pct", "quality_gap_pp")}
        )
    )
