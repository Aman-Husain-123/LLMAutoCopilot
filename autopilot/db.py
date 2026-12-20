import json
import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from autopilot.contracts import ApiError
from autopilot.settings import Policy

SCHEMA = """
CREATE TABLE IF NOT EXISTS policies (
  version INTEGER PRIMARY KEY, config TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
  id TEXT PRIMARY KEY, idem TEXT UNIQUE, fingerprint TEXT, task TEXT NOT NULL,
  mode TEXT NOT NULL, version INTEGER NOT NULL REFERENCES policies(version),
  created REAL NOT NULL, status TEXT NOT NULL, deadline REAL NOT NULL,
  tier TEXT, model TEXT, latency REAL, response TEXT, content TEXT,
  expires REAL, http_status INTEGER
);
CREATE TABLE IF NOT EXISTS attempts (
  id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
  model TEXT NOT NULL, digest TEXT, purpose TEXT NOT NULL, status TEXT NOT NULL,
  input_tokens INTEGER, output_tokens INTEGER, inference_ms REAL, load_ms REAL,
  provider_ms REAL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
  request_id TEXT PRIMARY KEY REFERENCES requests(id), payload TEXT,
  state TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, available REAL NOT NULL,
  owner TEXT, lease REAL, expires REAL NOT NULL, result TEXT, correction TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
  id TEXT PRIMARY KEY, request_id TEXT NOT NULL REFERENCES requests(id),
  details TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS slots (id INTEGER PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL);
CREATE INDEX IF NOT EXISTS attempts_request ON attempts(request_id);
CREATE INDEX IF NOT EXISTS requests_time ON requests(created);
CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, available);
CREATE TABLE IF NOT EXISTS retained_inputs (
  request_id TEXT PRIMARY KEY REFERENCES requests(id), payload TEXT NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS response_cache (
  key TEXT PRIMARY KEY, response TEXT NOT NULL, expires REAL NOT NULL
);
"""


class DB:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def conn(self, write=False):
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write:
                conn.commit()
        finally:
            conn.close()

    def initialize(self, seed):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            if conn.execute("PRAGMA user_version").fetchone()[0] > 3:
                raise RuntimeError("Database schema requires a newer application")
            conn.executescript(SCHEMA)
        # Serialize migrations when the API and worker start together.
        with self.conn(True) as conn:
            columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(attempts)")
            }
            if "provider" not in columns:
                conn.execute(
                    "ALTER TABLE attempts ADD COLUMN provider TEXT NOT NULL DEFAULT 'ollama'"
                )
            conn.execute(
                "INSERT OR IGNORE INTO policies VALUES (1, ?, ?)",
                (seed.model_dump_json(), time.time()),
            )
            conn.execute("PRAGMA user_version = 3")

    def policy(self, version=None):
        with self.conn() as conn:
            row = conn.execute(
                "SELECT * FROM policies WHERE version=?"
                if version is not None
                else "SELECT * FROM policies ORDER BY version DESC LIMIT 1",
                (version,) if version is not None else (),
            ).fetchone()
        return row["version"], Policy.model_validate_json(row["config"])

    def update(self, expected, policy):
        with self.conn(True) as conn:
            latest = conn.execute("SELECT max(version) FROM policies").fetchone()[0]
            if expected != latest:
                raise ApiError(
                    409, "policy_conflict", "Policy changed. Reload and retry."
                )
            conn.execute(
                "INSERT INTO policies VALUES (?, ?, ?)",
                (latest + 1, policy.model_dump_json(), time.time()),
            )
        return latest + 1

    def purge(self, conn, now):
        conn.execute("DELETE FROM retained_inputs WHERE expires<=?", (now,))
        conn.execute("DELETE FROM response_cache WHERE expires<=?", (now,))
        conn.execute(
            "UPDATE requests SET content=NULL WHERE content IS NOT NULL AND expires<=?",
            (now,),
        )
        conn.execute(
            "UPDATE requests SET idem=NULL WHERE idem IS NOT NULL AND created<=?",
            (now - 86400,),
        )
        conn.execute(
            """UPDATE jobs SET payload=NULL, correction=NULL,
            state=CASE WHEN result IS NULL THEN 'dead' ELSE state END,
            result=coalesce(result, ?) WHERE expires<=? AND (payload IS NOT NULL OR correction IS NOT NULL)""",
            (json.dumps({"status": "inconclusive", "reason": "content_expired"}), now),
        )

    def begin(self, key, fingerprint, req, version, max_queue):
        now = time.time()
        with self.conn(True) as conn:
            self.purge(conn, now)
            if key:
                old = conn.execute(
                    "SELECT * FROM requests WHERE idem=?", (key,)
                ).fetchone()
                if old:
                    if old["fingerprint"] != fingerprint:
                        raise ApiError(
                            409,
                            "idempotency_conflict",
                            "Key already used for a different request.",
                            request_id=old["id"],
                        )
                    if old["status"] == "running":
                        code = (
                            "request_in_progress"
                            if old["deadline"] > now
                            else "request_interrupted"
                        )
                        raise ApiError(
                            409,
                            code,
                            "Original request is in progress or was interrupted.",
                            request_id=old["id"],
                        )
                    if old["status"] == "ok" and old["content"] is None:
                        raise ApiError(
                            409,
                            "response_not_retained",
                            "Original answer content is unavailable.",
                            request_id=old["id"],
                        )
                    return old["id"], old
            active = conn.execute(
                "SELECT count(*) FROM requests WHERE status='running' AND deadline>?",
                (now,),
            ).fetchone()[0]
            if active >= max_queue:
                raise ApiError(429, "capacity", "Request capacity reached.", True)
            request_id = uuid4().hex
            conn.execute(
                """INSERT INTO requests(id,idem,fingerprint,task,mode,version,created,status,deadline)
                VALUES (?,?,?,?,?,?,?,'running',?)""",
                (
                    request_id,
                    key,
                    fingerprint,
                    req.task_type,
                    req.verification_mode,
                    version,
                    now,
                    now + req.timeout_seconds,
                ),
            )
        return request_id, None

    def finish(
        self,
        request_id,
        response,
        status,
        content=None,
        expires=None,
        job=None,
        max_queue=64,
        retained_input=None,
    ):
        with self.conn(True) as conn:
            if retained_input is not None and expires is not None:
                conn.execute(
                    "INSERT INTO retained_inputs VALUES (?,?,?)",
                    (request_id, retained_input, expires),
                )
            if job:
                queued = conn.execute(
                    "SELECT count(*) FROM jobs WHERE state IN ('queued','leased') AND expires>?",
                    (time.time(),),
                ).fetchone()[0]
                if queued < max_queue:
                    conn.execute(
                        """INSERT INTO jobs(request_id,payload,state,available,expires)
                        VALUES (?,?,'queued',?,?)""",
                        (request_id, json.dumps(job), time.time(), expires),
                    )
                else:
                    response["verification"] |= {
                        "status": "skipped",
                        "reason": "queue_capacity",
                    }
            routing = response.get("routing", {})
            conn.execute(
                """UPDATE requests SET status=?,response=?,content=?,expires=?,http_status=?,
                tier=?,model=?,latency=? WHERE id=?""",
                (
                    "ok" if status == 200 else "error",
                    json.dumps(response),
                    content,
                    expires,
                    status,
                    routing.get("tier"),
                    response.get("model", {}).get("id"),
                    response.get("latency_ms"),
                    request_id,
                ),
            )

    def claim(self, owner, lease_seconds=365):
        now = time.time()
        with self.conn(True) as conn:
            self.purge(conn, now)
            conn.execute(
                """UPDATE jobs SET state='dead',payload=NULL,result=? WHERE state='leased' AND lease<=?
                AND tries>=3""",
                (
                    json.dumps(
                        {"status": "inconclusive", "reason": "worker_interrupted"}
                    ),
                    now,
                ),
            )
            row = conn.execute(
                """SELECT j.*,r.version FROM jobs j JOIN requests r ON r.id=j.request_id
                WHERE j.expires>? AND ((j.state='queued' AND j.available<=?) OR
                (j.state='leased' AND j.lease<=?)) ORDER BY j.available LIMIT 1""",
                (now, now, now),
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE jobs SET state='leased', owner=?, lease=?, tries=tries+1 WHERE request_id=?",
                    (owner, now + lease_seconds, row["request_id"]),
                )
        return row

    def resolve(self, request_id, owner, result, correction=None, retry=False):
        with self.conn(True) as conn:
            if retry:
                conn.execute(
                    "UPDATE jobs SET state='queued',available=? WHERE request_id=? AND owner=? AND state='leased'",
                    (time.time() + 3, request_id, owner),
                )
            else:
                conn.execute(
                    """UPDATE jobs SET state='done',result=?,correction=?,payload=NULL
                    WHERE request_id=? AND owner=? AND state='leased' AND expires>?""",
                    (json.dumps(result), correction, request_id, owner, time.time()),
                )

    def detail(self, request_id):
        with self.conn(True) as conn:
            self.purge(conn, time.time())
            request = conn.execute(
                "SELECT * FROM requests WHERE id=?", (request_id,)
            ).fetchone()
            if not request:
                raise ApiError(404, "not_found", "Request not found.")
            attempts = conn.execute(
                "SELECT * FROM attempts WHERE request_id=? ORDER BY created",
                (request_id,),
            ).fetchall()
            job = conn.execute(
                "SELECT * FROM jobs WHERE request_id=?", (request_id,)
            ).fetchone()
        response = json.loads(request["response"] or "{}")
        verification = response.get("verification")
        if job:
            verification = (verification or {}) | (
                json.loads(job["result"])
                if job["result"]
                else {"status": "running" if job["state"] == "leased" else "pending"}
            )
        _, policy = self.policy(request["version"])
        model_map = {model.id: model for model in policy.models}
        accounting = summarize_attempts(attempts, policy.device_hour_usd, model_map)
        accounting["additional_inference_ms"] = round(
            sum(
                (row["inference_ms"] or 0)
                for row in attempts
                if row["purpose"] != "answer"
            ),
            3,
        )
        accounting["complete"] &= verification is None or verification[
            "status"
        ] not in {"pending", "running"}
        return {
            "request_id": request_id,
            "status": public_status(request),
            "task_type": request["task"],
            "created_at": request["created"],
            "response": response | {"content": request["content"]},
            "verification": verification,
            "correction": job["correction"] if job else None,
            "attempts": [dict(attempt) for attempt in attempts],
            "accounting": accounting,
        }


def public_status(row):
    if row["status"] == "running" and row["deadline"] <= time.time():
        return "interrupted"
    return row["status"]


def summarize_attempts(attempts, rate, models=None, models_by_version=None):
    ms = sum(row["inference_ms"] or 0 for row in attempts)
    unknown_timing = sum(row["inference_ms"] is None for row in attempts)
    unknown_usage = sum(
        row["input_tokens"] is None or row["output_tokens"] is None for row in attempts
    )
    estimated_token_cost_usd = None
    if attempts and (models or models_by_version) and not unknown_usage:
        total = 0.0
        priced = True
        for row in attempts:
            version = dict(row).get("version")
            lookup = (
                models_by_version.get(version)
                if models_by_version and version is not None
                else models
            )
            model = lookup.get(row["model"]) if lookup else None
            if (
                model is None
                or model.input_usd_per_million is None
                or model.output_usd_per_million is None
            ):
                priced = False
                break
            total += (row["input_tokens"] / 1_000_000) * model.input_usd_per_million
            total += (row["output_tokens"] / 1_000_000) * model.output_usd_per_million
        if priced:
            estimated_token_cost_usd = round(total, 8)
    return {
        "attempts": len(attempts),
        "inference_ms": round(ms, 3),
        "input_tokens": sum(row["input_tokens"] or 0 for row in attempts),
        "output_tokens": sum(row["output_tokens"] or 0 for row in attempts),
        "unknown_timing": unknown_timing,
        "unknown_usage": unknown_usage,
        "provider_charge_usd": None
        if any(dict(row).get("provider", "ollama") != "ollama" for row in attempts)
        else 0,
        "modeled_cost_usd": None
        if rate is None or unknown_timing
        else round(ms / 3_600_000 * rate, 8),
        "estimated_token_cost_usd": estimated_token_cost_usd,
        "complete": not unknown_timing and not unknown_usage,
    }
