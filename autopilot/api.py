import hmac
import json
import logging
import math
import sqlite3
import time
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from autopilot.contracts import ApiError, Completion, Feedback, ShadowReplay, UpdatePolicy
from autopilot.db import DB, public_status, summarize_attempts
from autopilot.provider import create_provider
from autopilot.quality import messages_for
from autopilot.routing import classify, eligible
from autopilot.service import Service, error_body
from autopilot.settings import Settings


def create_app(settings=None, provider=None):
    settings = settings or Settings.from_env()
    db = DB(settings.db)

    @asynccontextmanager
    async def lifespan(app):
        local = provider or create_provider(settings)
        db.initialize(settings.seed())
        app.state.service = Service(settings, db, local)
        try:
            yield
        finally:
            await local.close()

    app = FastAPI(title="LLM Cost Autopilot", version="1.0.0", lifespan=lifespan)
    rate_windows = defaultdict(deque)

    @app.exception_handler(ApiError)
    async def api_error(_request, error):
        return JSONResponse(
            error_body(error),
            error.status,
            headers={"Retry-After": "3"} if error.status == 429 else None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, error):
        issue = error.errors()[0]
        malformed = issue["type"] == "json_invalid"
        location = ".".join(map(str, issue["loc"]))
        return await api_error(
            _request,
            ApiError(
                400 if malformed else 422,
                "invalid_json" if malformed else "invalid_request",
                f"{location}: {issue['msg']}",
            ),
        )

    @app.exception_handler(sqlite3.Error)
    async def database_error(request, error):
        logging.getLogger(__name__).error(
            "SQLite operation failed: %s", type(error).__name__
        )
        return await api_error(
            request,
            ApiError(503, "database_unavailable", "Database operation failed.", True),
        )

    @app.middleware("http")
    async def limit_body(request, call_next):
        if (settings.api_key or settings.admin_api_key) and request.url.path.startswith(
            "/v1/"
        ):
            auth = request.headers.get("authorization", "")
            bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            supplied = request.headers.get("x-api-key", "").strip() or bearer
            is_admin = bool(
                settings.admin_api_key
                and supplied
                and hmac.compare_digest(supplied, settings.admin_api_key)
            )
            is_caller = bool(
                settings.api_key
                and supplied
                and hmac.compare_digest(supplied, settings.api_key)
            )
            needs_admin = (
                bool(settings.admin_api_key)
                and request.method == "PUT"
                and request.url.path == "/v1/routing-config"
            )
            if needs_admin and not is_admin:
                return await api_error(
                    request,
                    ApiError(
                        403 if is_caller else 401,
                        "forbidden" if is_caller else "unauthorized",
                        "Admin API key required for policy updates.",
                    ),
                )
            if settings.api_key and not (is_caller or is_admin):
                return await api_error(
                    request,
                    ApiError(401, "unauthorized", "Valid API key required."),
                )
        if settings.rate_limit_per_minute > 0 and request.url.path in {
            "/v1/completions",
            "/v1/completions/stream",
        }:
            client_id = (
                request.headers.get("x-api-key")
                or request.headers.get("authorization")
                or (request.client.host if request.client else "unknown")
            )
            now = time.monotonic()
            bucket = rate_windows[client_id]
            while bucket and now - bucket[0] >= 60.0:
                bucket.popleft()
            if len(bucket) >= settings.rate_limit_per_minute:
                return await api_error(
                    request,
                    ApiError(
                        429,
                        "rate_limited",
                        f"Rate limit of {settings.rate_limit_per_minute} requests/minute exceeded.",
                        True,
                    ),
                )
            bucket.append(now)
        if request.method in {"POST", "PUT", "PATCH"}:
            size = 0
            chunks = []
            max_bytes = 8 * 1024 * 1024 if request.url.path in {
                "/v1/completions",
                "/v1/completions/stream",
            } else 65536
            async for chunk in request.stream():
                size += len(chunk)
                if size > max_bytes:
                    return await api_error(
                        request,
                        ApiError(
                            413,
                            "body_too_large",
                            "Request exceeds size limit.",
                        ),
                    )
                chunks.append(chunk)
            request._body = b"".join(chunks)
            if (
                request.url.path in {"/v1/completions", "/v1/completions/stream"}
                and size > 65536
                and b'"images"' not in request._body
            ):
                return await api_error(
                    request,
                    ApiError(413, "body_too_large", "Request exceeds 64 KiB."),
                )
        return await call_next(request)

    @app.get("/health/live")
    def live():
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready(request: Request):
        _, policy = db.policy()
        installed = await request.app.state.service.installed(force=True)
        missing = [m.id for m in policy.models if m.enabled and m.id not in installed]
        return JSONResponse(
            {"status": "degraded" if missing else "ok", "missing": missing},
            503 if missing else 200,
        )

    @app.post("/v1/completions")
    async def complete(
        payload: Completion,
        request: Request,
        idempotency_key: str | None = Header(
            default=None, max_length=128, min_length=1
        ),
    ):
        response, status = await request.app.state.service.complete(
            payload, idempotency_key
        )
        return JSONResponse(
            response, status, headers={"Retry-After": "3"} if status == 429 else None
        )

    @app.post("/v1/completions/stream")
    async def complete_stream(
        payload: Completion,
        request: Request,
        idempotency_key: str | None = Header(
            default=None, max_length=128, min_length=1
        ),
    ):
        async def events():
            try:
                response, status = await request.app.state.service.complete(
                    payload, idempotency_key
                )
            except ApiError as exc:
                yield f"event: error\ndata: {json.dumps(error_body(exc))}\n\n"
                return
            if status >= 400:
                yield f"event: error\ndata: {json.dumps(response)}\n\n"
                return
            yield (
                "event: routing\ndata: "
                + json.dumps(
                    {
                        "request_id": response["request_id"],
                        "model": response["model"],
                        "routing": response["routing"],
                        "cache_hit": response.get("cache_hit", False),
                    }
                )
                + "\n\n"
            )
            text = response.get("content") or ""
            chunk_size = 64
            for i in range(0, len(text), chunk_size):
                yield f"event: delta\ndata: {json.dumps({'text': text[i : i + chunk_size]})}\n\n"
            summary = {k: v for k, v in response.items() if k != "content"}
            yield f"event: done\ndata: {json.dumps(summary)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/v1/models")
    async def models(request: Request):
        _, policy = db.policy()
        try:
            installed = await request.app.state.service.installed()
            online = True
        except ApiError:
            installed, online = {}, False
        return {
            "provider": request.app.state.service.provider.name,
            "online": online,
            "models": [
                m.model_dump()
                | {
                    "installed": m.id in installed,
                    "reference": m.id == policy.reference_model,
                    "digest": installed.get(m.id, {}).get("digest"),
                    "details": installed.get(m.id, {}).get("details"),
                }
                for m in policy.models
            ],
        }

    @app.get("/v1/routing-config")
    def get_policy():
        version, policy = db.policy()
        return {
            "version": version,
            "config": policy.model_dump(),
            "store_content": settings.store,
        }

    @app.put("/v1/routing-config")
    def set_policy(update: UpdatePolicy):
        version = db.update(update.expected_version, update.config)
        return {
            "version": version,
            "config": update.config.model_dump(),
            "store_content": settings.store,
        }

    @app.get("/v1/routing-config/versions")
    def versions():
        with db.conn() as conn:
            rows = conn.execute(
                "SELECT * FROM policies ORDER BY version DESC LIMIT 100"
            ).fetchall()
        return [
            {
                "version": row["version"],
                "created_at": row["created"],
                "config": json.loads(row["config"]),
            }
            for row in rows
        ]

    @app.get("/v1/requests/{request_id}")
    def detail(request_id: str):
        return db.detail(request_id)

    @app.get("/v1/requests")
    def requests(
        limit: int = Query(30, ge=1, le=200),
        task: str | None = None,
        version: int | None = None,
        model: str | None = None,
        mode: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ):
        where, args = filters(start, end, task, version, model, mode)
        with db.conn() as conn:
            rows = conn.execute(
                f"""SELECT r.*, j.state AS job_state, j.result AS job_result FROM requests r
                LEFT JOIN jobs j ON r.id=j.request_id {where} ORDER BY r.created DESC LIMIT ?""",
                (*args, limit),
            ).fetchall()
        return {"requests": [brief(row) for row in rows]}

    @app.get("/v1/stats")
    def stats(
        start: datetime | None = None,
        end: datetime | None = None,
        task: str | None = None,
        version: int | None = None,
        model: str | None = None,
        mode: str | None = None,
    ):
        where, args = filters(start, end, task, version, model, mode)
        with db.conn() as conn:
            rows = conn.execute(
                f"""SELECT r.*, j.state AS job_state, j.result AS job_result FROM requests r
                LEFT JOIN jobs j ON r.id=j.request_id {where}""",
                args,
            ).fetchall()
            attempts = conn.execute(
                f"SELECT a.*, r.version FROM attempts a JOIN requests r ON a.request_id=r.id {where}",
                args,
            ).fetchall()
        versions_used = {item["version"] for item in attempts}
        policies_by_version = {v: db.policy(v)[1] for v in versions_used}
        single_policy = (
            policies_by_version[next(iter(versions_used))]
            if len(versions_used) == 1
            else None
        )
        rate = single_policy.device_hour_usd if single_policy else None
        models_by_version = {
            v: {m.id: m for m in pol.models} for v, pol in policies_by_version.items()
        }
        accounting = summarize_attempts(
            attempts, rate, models_by_version=models_by_version
        )
        items = [brief(row) for row in rows]
        verification = Counter(
            item["verification"] for item in items if item["verification"]
        )
        evaluated = verification["passed"] + verification["failed"]
        success = sum(item["status"] == "ok" for item in items)
        latencies = sorted(
            item["latency_ms"] for item in items if item["latency_ms"] is not None
        )
        return {
            "as_of": time.time(),
            "total": len(items),
            "successful": success,
            "errors": sum(item["status"] in {"error", "interrupted"} for item in items),
            "accounting": accounting
            | {
                "complete": accounting["complete"]
                and not (
                    verification["pending"]
                    or verification["running"]
                    or any(item["status"] == "running" for item in items)
                )
            },
            "models": dict(Counter(item["model"] for item in items if item["model"])),
            "tiers": dict(Counter(item["tier"] for item in items if item["tier"])),
            "verification": dict(verification),
            "evaluated": evaluated,
            "quality_by_mode": {
                mode_name: dict(
                    Counter(
                        item["verification"]
                        for item in items
                        if item["mode"] == mode_name and item["verification"]
                    )
                )
                for mode_name in ("strict", "background", "off")
            },
            "quality_scores": dict(
                Counter(
                    str(item["score"]) for item in items if item["score"] is not None
                )
            ),
            "pass_rate": verification["passed"] / evaluated if evaluated else None,
            "coverage": evaluated / success if success else None,
            "fallbacks": sum(item["fallback"] for item in items),
            "corrections": sum(item["corrected"] for item in items),
            "background_failures": sum(
                item["verification"] == "failed" and item["mode"] == "background"
                for item in items
            ),
            "p50_ms": percentile(latencies, 0.5),
            "p95_ms": percentile(latencies, 0.95),
        }

    @app.post("/v1/feedback", status_code=201)
    def feedback(payload: Feedback):
        with db.conn(True) as conn:
            row = conn.execute(
                "SELECT version FROM requests WHERE id=?", (payload.request_id,)
            ).fetchone()
            if not row:
                raise ApiError(404, "not_found", "Request not found.")
            config = conn.execute(
                "SELECT config FROM policies WHERE version=?", (row["version"],)
            ).fetchone()
            if payload.minimum_model and payload.minimum_model not in {
                m["id"] for m in json.loads(config["config"])["models"]
            }:
                raise ApiError(
                    422, "unknown_model", "Feedback references an unknown model."
                )
            identifier = uuid4().hex
            conn.execute(
                "INSERT INTO feedback VALUES (?,?,?,?)",
                (
                    identifier,
                    payload.request_id,
                    payload.model_dump_json(),
                    time.time(),
                ),
            )
        return {"id": identifier, "approved": payload.approved}

    @app.get("/v1/feedback")
    def list_feedback(approved: bool = False):
        with db.conn() as conn:
            rows = conn.execute(
                """SELECT * FROM feedback ORDER BY created DESC LIMIT 500"""
            ).fetchall()
        return {
            "feedback": [
                json.loads(row["details"])
                | {"id": row["id"], "created_at": row["created"]}
                for row in rows
                if not approved or json.loads(row["details"])["approved"]
            ]
        }

    @app.post("/v1/shadow/replay")
    async def shadow_replay(payload: ShadowReplay, request: Request):
        installed = await request.app.state.service.installed()
        where = "WHERE r.status='ok'"
        args = []
        if payload.task_type is not None:
            where += " AND r.task=?"
            args.append(payload.task_type)
        with db.conn() as conn:
            rows = conn.execute(
                f"""SELECT r.id, r.task, r.tier, r.model, r.response, ri.payload AS retained_payload
                FROM requests r
                LEFT JOIN retained_inputs ri ON r.id=ri.request_id
                {where} ORDER BY r.created DESC LIMIT ?""",
                (*args, payload.limit),
            ).fetchall()
        items = []
        actual_counts = Counter()
        candidate_counts = Counter()
        changed_count = 0
        for row in rows:
            actual_model = row["model"]
            if actual_model:
                actual_counts[actual_model] += 1
            retained = json.loads(row["retained_payload"]) if row["retained_payload"] else None
            if retained is not None:
                req_obj = Completion.model_validate(retained)
                msgs = messages_for(req_obj)
                tier, conf, _ = classify(req_obj, settings.classifier)
                source = "retained_prompt"
            else:
                req_obj = Completion(
                    prompt="metadata-only replay placeholder",
                    task_type=row["task"],
                    required_fields=["value"] if row["task"] == "extraction" else [],
                    labels=["ok"] if row["task"] == "classification" else [],
                )
                msgs = messages_for(req_obj)
                tier = row["tier"] or "simple"
                conf = None
                source = "metadata_only"
            candidates, route = eligible(
                payload.candidate_config, installed, req_obj, msgs, tier, conf
            )
            candidate_model = candidates[0].id if candidates else None
            if candidate_model:
                candidate_counts[candidate_model] += 1
            changed = candidate_model != actual_model
            if changed:
                changed_count += 1
            items.append(
                {
                    "request_id": row["id"],
                    "task_type": row["task"],
                    "tier": tier,
                    "actual_model": actual_model,
                    "candidate_model": candidate_model,
                    "changed": changed,
                    "source": source,
                    "reasons": route["reasons"],
                    "exclusions": route["exclusions"],
                }
            )
        return {
            "evaluated_count": len(items),
            "changed_count": changed_count,
            "by_actual_model": dict(actual_counts),
            "by_candidate_model": dict(candidate_counts),
            "items": items,
        }

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics():
        data = stats()
        lines = [
            "# HELP autopilot_requests_total Total recorded requests.",
            "# TYPE autopilot_requests_total gauge",
            f'autopilot_requests_total{{status="ok"}} {data["successful"]}',
            f'autopilot_requests_total{{status="error"}} {data["errors"]}',
            "# HELP autopilot_attempts_total Total inference attempts recorded.",
            "# TYPE autopilot_attempts_total gauge",
            f'autopilot_attempts_total {data["accounting"]["attempts"]}',
            "# HELP autopilot_inference_ms_total Total inference time in milliseconds.",
            "# TYPE autopilot_inference_ms_total gauge",
            f'autopilot_inference_ms_total {data["accounting"]["inference_ms"]}',
            "# HELP autopilot_tokens_total Total reported tokens.",
            "# TYPE autopilot_tokens_total gauge",
            f'autopilot_tokens_total{{type="input"}} {data["accounting"]["input_tokens"]}',
            f'autopilot_tokens_total{{type="output"}} {data["accounting"]["output_tokens"]}',
            "# HELP autopilot_fallbacks_total Total fallback escalations.",
            "# TYPE autopilot_fallbacks_total gauge",
            f'autopilot_fallbacks_total {data["fallbacks"]}',
            "# HELP autopilot_corrections_total Total strict corrections.",
            "# TYPE autopilot_corrections_total gauge",
            f'autopilot_corrections_total {data["corrections"]}',
        ]
        if data["p50_ms"] is not None:
            lines.extend(
                [
                    "# HELP autopilot_latency_p50_ms Median request latency in ms.",
                    "# TYPE autopilot_latency_p50_ms gauge",
                    f'autopilot_latency_p50_ms {data["p50_ms"]}',
                ]
            )
        if data["p95_ms"] is not None:
            lines.extend(
                [
                    "# HELP autopilot_latency_p95_ms 95th percentile request latency in ms.",
                    "# TYPE autopilot_latency_p95_ms gauge",
                    f'autopilot_latency_p95_ms {data["p95_ms"]}',
                ]
            )
        for model_id, total in sorted(data["models"].items()):
            escaped = model_id.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'autopilot_model_requests_total{{model="{escaped}"}} {total}')
        for ver_status, total in sorted(data["verification"].items()):
            escaped = ver_status.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'autopilot_verification_total{{status="{escaped}"}} {total}')
        return PlainTextResponse(
            "\n".join(lines) + "\n",
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/v1/benchmark")
    def benchmark():
        path = Path("reports/benchmark.json")
        if not path.is_file():
            path = Path("evidence/benchmark.json")
        return {"report": json.loads(path.read_text()) if path.is_file() else None}

    return app


def filters(start, end, task, version, model, mode):
    conditions, args = [], []
    for column, operator, value in (
        ("created", ">=", timestamp(start)),
        ("created", "<", timestamp(end)),
        ("task", "=", task),
        ("version", "=", version),
        ("model", "=", model),
        ("mode", "=", mode),
    ):
        if value is not None:
            conditions.append(f"r.{column}{operator}?")
            args.append(value)
    return ("WHERE " + " AND ".join(conditions) if conditions else ""), args


def timestamp(value):
    if value is not None and value.utcoffset() is None:
        raise ApiError(422, "timezone_required", "Supply a UTC offset in date filters.")
    return value.timestamp() if value is not None else None


def percentile(values, fraction):
    return values[math.ceil(len(values) * fraction) - 1] if values else None


def brief(row):
    response = json.loads(row["response"] or "{}")
    verification = response.get("verification", {})
    if row["job_result"]:
        verification |= json.loads(row["job_result"])
    elif row["job_state"] == "leased":
        verification["status"] = "running"
    return {
        "request_id": row["id"],
        "created_at": row["created"],
        "status": public_status(row),
        "task_type": row["task"],
        "mode": row["mode"],
        "tier": row["tier"],
        "model": row["model"],
        "version": row["version"],
        "verification": verification.get("status"),
        "latency_ms": row["latency"],
        "fallback": response.get("routing", {}).get("fallback_used", False),
        "corrected": verification.get("corrected", False),
        "score": verification.get("score"),
    }


app = create_app()
