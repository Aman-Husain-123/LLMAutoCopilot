import re
from functools import lru_cache

import joblib
import pandas as pd

from autopilot.settings import TIERS

COMPLEX = {
    "derive",
    "tradeoffs",
    "prove",
    "optimize",
    "conflicting",
    "multi-step",
    "reconcile",
}
CONSTRAINTS = {
    "must",
    "only",
    "exactly",
    "without",
    "include",
    "exclude",
    "each",
    "at least",
}


def features(prompt, task, option_count=0):
    lowered = prompt.lower()
    words = re.findall(r"[\w-]+", lowered)
    unique = set(words)
    constraint_count = sum(
        bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", lowered))
        if " " in term
        else term in unique
        for term in CONSTRAINTS
    )
    return {
        "text": f"{task} {prompt}",
        "numbers": [
            len(prompt),
            len(words),
            len(unique & COMPLEX),
            constraint_count,
            len(re.findall(r"\d+", prompt)),
            option_count,
            prompt.count("\n"),
        ],
    }


@lru_cache(maxsize=2)
def load_classifier(path, modified_ns):
    return joblib.load(path)


def frame(row):
    return {"text": row["text"]} | {
        f"n{i}": value for i, value in enumerate(row["numbers"])
    }


def classify(req, path):
    try:
        artifact = load_classifier(path, path.stat().st_mtime_ns)
    except FileNotFoundError:
        artifact = None
    row = features(req.prompt, req.task_type, len(req.required_fields or req.labels))
    if artifact is not None:
        pipeline = artifact["pipeline"]
        probabilities = pipeline.predict_proba(pd.DataFrame([frame(row)]))[0]
        index = probabilities.argmax()
        return (
            str(pipeline.classes_[index]),
            float(probabilities[index]),
            artifact["version"],
        )
    length, _, complex_words, constraints, _, options, _ = row["numbers"]
    if length < 150 and complex_words == 0 and constraints < 2 and options <= 4:
        tier = "simple"
    elif (
        req.task_type in {"reasoning", "creative"}
        or complex_words >= 2
        or constraints >= 5
    ):
        tier = "complex"
    elif (
        req.task_type == "summarization"
        or length > 550
        or constraints >= 2
        or options > 4
    ):
        tier = "moderate"
    else:
        tier = "simple"
    return tier, None, "rules-v1"


def fits(model, messages, output_budget):
    # Byte count plus per-message overhead is deliberately conservative for a mixed-input API.
    image_tokens = sum(len(m.get("images") or []) * 512 for m in messages)
    return (
        128
        + sum(
            32 + len((m["content"] if isinstance(m["content"], str) else "").encode())
            for m in messages
        )
        + image_tokens
        + output_budget
        <= model.context
    )


def eligible(policy, installed, req, messages, tier, confidence):
    effective = tier
    reason = []
    if confidence is not None and confidence < policy.minimum_confidence:
        effective = TIERS[min(2, TIERS.index(tier) + 1)]
        reason.append("low_confidence_conservative_route")
    candidates = []
    exclusions = {}
    models = {model.id: model for model in policy.models}
    for model_id in policy.routes[effective]:
        model = models[model_id]
        if not model.enabled or model.id not in installed:
            exclusions[model.id] = "unavailable"
        elif req.task_type not in model.tasks:
            exclusions[model.id] = "unsupported_task"
        elif not fits(model, messages, req.max_output_tokens):
            exclusions[model.id] = "context_budget"
        else:
            candidates.append(model)
    calibrated = bool(candidates) and all(
        m.estimated_seconds is not None for m in candidates
    )
    if calibrated:
        candidates.sort(key=lambda model: (model.estimated_seconds, model.rank))
    reason.append(
        "measured_registry_estimate" if calibrated else "configured_tier_preference"
    )
    return candidates, {
        "tier": tier,
        "effective_tier": effective,
        "confidence": confidence,
        "ranking_basis": "calibrated" if calibrated else "static_uncalibrated",
        "reasons": reason,
        "exclusions": exclusions,
    }
