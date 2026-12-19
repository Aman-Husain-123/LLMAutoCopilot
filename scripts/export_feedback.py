import argparse
import json
import time
from pathlib import Path

from autopilot.db import DB
from autopilot.settings import Settings


def export(output):
    settings = Settings.from_env()
    db = DB(settings.db)
    db.initialize(settings.seed())
    with db.conn(True) as conn:
        db.purge(conn, time.time())
        rows = conn.execute("""
            SELECT f.id, f.details, i.payload FROM feedback f
            LEFT JOIN retained_inputs i ON i.request_id=f.request_id ORDER BY f.created
        """).fetchall()
    exported = []
    skipped = 0
    for row in rows:
        label = json.loads(row["details"])
        if not label["approved"]:
            continue
        if not row["payload"] or not label["suggested_tier"]:
            skipped += 1
            continue
        request = json.loads(row["payload"])
        exported.append(
            request
            | {
                "id": row["id"],
                "tier": label["suggested_tier"],
                "approved": True,
                "source": "reviewed_feedback",
            }
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in exported)
    )
    print(
        f"Exported {len(exported)} approved labels. Skipped {skipped} with no retained prompt or tier."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("data/reviewed.jsonl"))
    export(parser.parse_args().output)
