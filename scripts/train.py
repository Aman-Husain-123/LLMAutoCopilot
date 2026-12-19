import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from autopilot.routing import features, frame
from autopilot.settings import TIERS
from scripts.corpus import benchmark_rows, training_rows


def train(output, feedback_file=None):
    rows = list(training_rows())
    partitions = {}
    for tier in TIERS:
        groups = sorted(
            {row["group"] for row in rows if row["tier"] == tier},
            key=lambda group: hashlib.sha256(group.encode()).digest(),
        )
        partitions.update(
            {
                g: "train" if i < 6 else "validation" if i < 8 else "test"
                for i, g in enumerate(groups)
            }
        )
    for row in rows:
        row["split"] = partitions[row["group"]]
    if feedback_file:
        known = {row["prompt"] for row in rows}
        known.update(row["request"]["prompt"] for row in benchmark_rows(1000))
        for line in feedback_file.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            if (
                row.get("approved")
                and row.get("tier") in TIERS
                and row.get("prompt") not in known
            ):
                rows.append(row | {"split": "train"})
                known.add(row["prompt"])

    def data(split):
        selected = [row for row in rows if row["split"] == split]
        values = [
            frame(
                features(
                    row["prompt"],
                    row["task_type"],
                    len(row.get("labels") or row.get("required_fields") or []),
                )
            )
            for row in selected
        ]
        return pd.DataFrame(values), [row["tier"] for row in selected]

    pipeline = Pipeline(
        [
            (
                "features",
                ColumnTransformer(
                    [
                        ("text", TfidfVectorizer(ngram_range=(1, 2)), "text"),
                        ("numeric", StandardScaler(), [f"n{i}" for i in range(7)]),
                    ]
                ),
            ),
            ("model", LogisticRegression(max_iter=1000, random_state=17)),
        ]
    )
    train_x, train_y = data("train")
    pipeline.fit(train_x, train_y)
    metrics = {}
    for split in ("validation", "test"):
        x, y = data(split)
        predicted = pipeline.predict(x)
        metrics[split] = {
            "count": len(y),
            "accuracy": accuracy_score(y, predicted),
            "macro_f1": f1_score(y, predicted, labels=TIERS, average="macro"),
            "confusion_matrix": confusion_matrix(y, predicted, labels=TIERS).tolist(),
            "per_tier_recall": {
                tier: sum(a == b == tier for a, b in zip(y, predicted))
                / sum(a == tier for a in y)
                for tier in TIERS
            },
            "under_routing_rate": sum(
                TIERS.index(b) < TIERS.index(a) for a, b in zip(y, predicted)
            )
            / len(y),
        }
    version = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:12]
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp")
    joblib.dump({"version": version, "pipeline": pipeline}, temporary)
    os.replace(temporary, output)
    report = {
        "version": version,
        "tiers": TIERS,
        "samples": len(rows),
        "splits": dict(Counter(row["split"] for row in rows)),
        "group_splits": partitions,
        "metrics": metrics,
        "source": "authored synthetic grouped template corpus",
    }
    output.with_suffix(".report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/classifier.joblib"))
    parser.add_argument("--feedback", type=Path)
    args = parser.parse_args()
    print(json.dumps(train(args.output, args.feedback), indent=2))
