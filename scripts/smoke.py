import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from autopilot.contracts import ApiError, Completion
from autopilot.provider import create_provider
from autopilot.quality import messages_for, normalized, schema
from autopilot.settings import Settings

SMOKE = [
    {
        "task_type": "extraction",
        "required_fields": ["state"],
        "prompt": "Extract the state from 'Salem, Oregon'.",
    },
    {
        "task_type": "extraction",
        "required_fields": ["day", "time"],
        "prompt": "The clinic appointment is Thursday at noon. Extract the day and time.",
    },
    {
        "task_type": "classification",
        "labels": ["train", "bus", "walk"],
        "prompt": "I tapped my card and took the city bus. What's the mode of transit?",
    },
    {
        "task_type": "classification",
        "labels": ["open", "closed"],
        "prompt": "The office door is locked and the sign says CLOSED. What is its status?",
    },
    {
        "task_type": "qa",
        "prompt": "The blue bicycle has one flat tire. What color is the bicycle?",
    },
    {
        "task_type": "qa",
        "prompt": "Source: Only Malik has the workshop key. Who has the key?",
    },
    {
        "task_type": "summarization",
        "prompt": "Summarize: The campus cafe added vegan soup this week "
        "after customers requested a non-dairy option. It is sold weekdays at noon.",
    },
    {
        "task_type": "summarization",
        "prompt": "In one sentence summarize: A water leak closed the gym. "
        "Repairs are finished and the gym opens Saturday morning.",
    },
    {
        "task_type": "reasoning",
        "prompt": "There are six boxes of eight pens. Give away eleven pens. "
        "How many remain? Return only the number.",
    },
    {
        "task_type": "creative",
        "prompt": "Write one short sentence about a snowy lighthouse.",
    },
]


async def run(args):
    settings = Settings.from_env()
    policy = settings.seed()
    provider = create_provider(settings)
    rows = []
    try:
        installed = await provider.installed()
        for model in policy.models:
            if not model.enabled:
                continue
            for index, item in enumerate(SMOKE):
                req = Completion(**item, max_output_tokens=64, verification_mode="off")
                start = time.monotonic()
                try:
                    result = await provider.send_request(
                        model, messages_for(req), 64, 120, schema(req)
                    )
                    row = {
                        "status": "ok",
                        "usage_reported": result.input_tokens is not None
                        and result.output_tokens is not None,
                        "format_ok": normalized(req, result.text) is not None,
                        "load_ms": result.load_ms,
                    }
                except ApiError as exc:
                    row = {"status": exc.code}
                rows.append(
                    row
                    | {
                        "model": model.id,
                        "prompt_id": f"smoke-{index + 1}",
                        "task": req.task_type,
                        "digest": installed.get(model.id, {}).get("digest"),
                        "seconds": time.monotonic() - start,
                    }
                )
    finally:
        await provider.close()
    medians = {
        model.id: statistics.median(
            [
                row["seconds"]
                for row in rows
                if row["model"] == model.id
                and row["status"] == "ok"
                and (row["load_ms"] is None or row["load_ms"] < 500)
            ]
        )
        for model in policy.models
        if any(
            row["model"] == model.id
            and row["status"] == "ok"
            and (row["load_ms"] is None or row["load_ms"] < 500)
            for row in rows
        )
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps({"calls": rows, "warm_median_seconds": medians}, indent=2) + "\n"
    )
    counts = {
        model.id: sum(r["status"] == "ok" and r["model"] == model.id for r in rows)
        for model in policy.models
    }
    print(json.dumps({"successful": counts, "warm_median_seconds": medians}))
    return all(count == 10 for count in counts.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("reports/smoke.json"))
    raise SystemExit(0 if asyncio.run(run(parser.parse_args())) else 1)
