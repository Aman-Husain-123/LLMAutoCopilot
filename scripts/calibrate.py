import argparse
import json
from pathlib import Path

import httpx

from autopilot.settings import Policy


def run(args):
    report = json.loads(args.smoke.read_text())
    medians = report["warm_median_seconds"]
    with httpx.Client(base_url=args.url, timeout=10) as client:
        current = client.get("/v1/routing-config")
        current.raise_for_status()
        snapshot = current.json()
        models_response = client.get("/v1/models")
        models_response.raise_for_status()
        registry = {m["id"]: m.get("digest") for m in models_response.json()["models"]}
        policy = Policy.model_validate(snapshot["config"])
        for model in policy.models:
            samples = {
                row["digest"] for row in report["calls"] if row["model"] == model.id
            }
            if (
                model.id in medians
                and samples == {registry.get(model.id)}
                and registry.get(model.id)
            ):
                model.estimated_seconds = round(medians[model.id], 4)
        print(json.dumps(policy.model_dump(), indent=2))
        if args.apply:
            changed = client.put(
                "/v1/routing-config",
                json={
                    "expected_version": snapshot["version"],
                    "config": policy.model_dump(),
                },
            )
            changed.raise_for_status()
            print(f"Saved policy v{changed.json()['version']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--smoke", type=Path, default=Path("reports/smoke.json"))
    parser.add_argument("--apply", action="store_true")
    run(parser.parse_args())
