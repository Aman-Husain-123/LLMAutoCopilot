import asyncio
import hashlib
import json
import logging
import time
from uuid import uuid4

from autopilot.contracts import ApiError, Completion
from autopilot.db import summarize_attempts
from autopilot.quality import (
    JUDGE_SCHEMA,
    RUBRIC,
    answer_text,
    judge_messages,
    messages_for,
    normalized,
    schema,
)
from autopilot.routing import classify, eligible, fits

logger = logging.getLogger(__name__)


def error_body(error):
    return {
        "error": {
            "code": error.code,
            "message": str(error),
            "request_id": error.request_id,
            "retryable": error.retryable,
        }
    }


class Service:
    def __init__(self, settings, db, provider):
        self.settings = settings
        self.db = db
        self.provider = provider
        self._installed_cache = None
        self._installed_expires = 0.0
        self._installed_lock = asyncio.Lock()

    async def installed(self, force=False):
        ttl = self.settings.models_cache_ttl
        now = time.monotonic()
        if not force and ttl > 0 and self._installed_cache is not None and now < self._installed_expires:
            return self._installed_cache
        async with self._installed_lock:
            now = time.monotonic()
            if not force and ttl > 0 and self._installed_cache is not None and now < self._installed_expires:
                return self._installed_cache
            try:
                models = await self.provider.installed()
            except Exception:
                self._installed_cache = None
                self._installed_expires = 0.0
                raise
            if ttl > 0:
                self._installed_cache = models
                self._installed_expires = time.monotonic() + ttl
            return models

    async def invoke(
        self,
        request_id,
        model,
        digest,
        purpose,
        messages,
        tokens,
        deadline,
        output_schema=None,
    ):
        owner = uuid4().hex
        max_slots = self.settings.max_concurrency
        while time.monotonic() < deadline:
            now = time.time()
            expires = now + max(0, deadline - time.monotonic()) + 5
            acquired = 0
            with self.db.conn(True) as conn:
                conn.execute("DELETE FROM slots WHERE expires<=?", (now,))
                for slot_id in range(1, max_slots + 1):
                    acquired = conn.execute(
                        "INSERT OR IGNORE INTO slots VALUES (?,?,?)",
                        (slot_id, owner, expires),
                    ).rowcount
                    if acquired:
                        break
            if acquired:
                break
            await asyncio.sleep(min(0.1, max(0, deadline - time.monotonic())))
        else:
            raise ApiError(
                504,
                "deadline",
                "Deadline reached waiting for inference capacity.",
                True,
            )
        attempt_id = uuid4().hex
        start = time.monotonic()
        output = None
        try:
            with self.db.conn(True) as conn:
                conn.execute(
                    """INSERT INTO attempts(id,request_id,model,digest,purpose,status,created,provider)
                    VALUES (?,?,?,?,?,'running',?,?)""",
                    (
                        attempt_id,
                        request_id,
                        model.id,
                        digest,
                        purpose,
                        time.time(),
                        self.provider.name,
                    ),
                )
            output = await self.provider.send_request(
                model, messages, tokens, deadline - time.monotonic(), output_schema
            )
            return output, attempt_id
        finally:
            with self.db.conn(True) as conn:
                conn.execute(
                    """UPDATE attempts SET status=?,input_tokens=?,output_tokens=?,inference_ms=?,
                    load_ms=?,provider_ms=? WHERE id=?""",
                    (
                        "ok" if output else "error",
                        output.input_tokens if output else None,
                        output.output_tokens if output else None,
                        (time.monotonic() - start) * 1000,
                        output.load_ms if output else None,
                        output.provider_ms if output else None,
                        attempt_id,
                    ),
                )
                conn.execute("DELETE FROM slots WHERE owner=?", (owner,))

    def _cache_key(self, version, req):
        canonical = json.dumps(
            {
                "version": version,
                "task_type": req.task_type,
                "prompt": req.prompt,
                "history": [turn.model_dump() for turn in getattr(req, "history", [])],
                "required_fields": req.required_fields,
                "labels": req.labels,
                "max_output_tokens": req.max_output_tokens,
            },
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode()).hexdigest()

    async def complete(self, req, key):
        start = time.monotonic()
        deadline = start + req.timeout_seconds
        if req.verification_mode == "background" and not self.settings.store:
            raise ApiError(
                422,
                "retention_required",
                "Background verification needs short-lived content storage.",
            )
        version, policy = self.db.policy()
        if self.settings.daily_budget_usd is not None:
            since = time.time() - 86400
            with self.db.conn() as conn:
                day_attempts = conn.execute(
                    """SELECT a.*, r.version FROM attempts a
                    JOIN requests r ON a.request_id=r.id
                    WHERE r.created>=?""",
                    (since,),
                ).fetchall()
            versions_used = {row["version"] for row in day_attempts}
            models_by_version = {
                v: {m.id: m for m in self.db.policy(v)[1].models} for v in versions_used
            }
            spent = summarize_attempts(
                day_attempts, None, models_by_version=models_by_version
            )["estimated_token_cost_usd"]
            if spent is not None and spent >= self.settings.daily_budget_usd:
                raise ApiError(
                    429,
                    "budget_exceeded",
                    f"Daily estimated token budget (${self.settings.daily_budget_usd:.4f}) reached.",
                    True,
                )
        ttl = self.settings.response_cache_ttl
        cache_key = (
            self._cache_key(version, req)
            if ttl > 0 and req.verification_mode != "background"
            else None
        )
        if cache_key and not key:
            with self.db.conn() as conn:
                hit = conn.execute(
                    "SELECT response FROM response_cache WHERE key=? AND expires>?",
                    (cache_key, time.time()),
                ).fetchone()
            if hit:
                cached = json.loads(hit["response"])
                cached["cache_hit"] = True
                cached["latency_ms"] = round((time.monotonic() - start) * 1000, 1)
                return cached, 200
        fingerprint = hashlib.sha256(req.model_dump_json().encode()).hexdigest()
        request_id, duplicate = self.db.begin(
            key, fingerprint, req, version, self.settings.max_queue
        )
        if duplicate:
            response = json.loads(duplicate["response"])
            if duplicate["content"] is not None:
                response["content"] = duplicate["content"]
            return response, duplicate["http_status"]
        try:
            response, content, job = await self.route(
                request_id, req, version, policy, start, deadline
            )
            expires = time.time() + self.settings.ttl if self.settings.store else None
            response["cache_hit"] = False
            self.db.finish(
                request_id,
                response,
                200,
                content if expires else None,
                expires,
                job,
                max_queue=self.settings.max_queue,
                retained_input=req.model_dump_json() if expires else None,
            )
            logger.info(
                json.dumps(
                    {
                        "event": "completion",
                        "request_id": request_id,
                        "model": response["model"]["id"],
                        "routing": response["routing"],
                        "verification": response["verification"],
                    }
                )
            )
            result = response | {"content": content}
            if cache_key and response.get("verification", {}).get("status") != "pending":
                with self.db.conn(True) as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO response_cache VALUES (?,?,?)",
                        (cache_key, json.dumps(result), time.time() + ttl),
                    )
            return result, 200
        except ApiError as exc:
            exc.request_id = request_id
            response = error_body(exc)
            self.db.finish(request_id, response, exc.status)
            logger.info(
                json.dumps(
                    {
                        "event": "completion_error",
                        "request_id": request_id,
                        "code": exc.code,
                    }
                )
            )
            return response, exc.status

    async def route(self, request_id, req, version, policy, start, deadline):
        try:
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                installed = await self.installed()
        except TimeoutError as exc:
            raise ApiError(
                504, "deadline", "Deadline reached checking the model registry.", True
            ) from exc
        messages = messages_for(req)
        tier, confidence, classifier_version = classify(req, self.settings.classifier)
        candidates, route = eligible(policy, installed, req, messages, tier, confidence)
        if not candidates:
            overlong = "context_budget" in route["exclusions"].values()
            raise ApiError(
                422 if overlong else 503,
                "no_eligible_model",
                "No available model fits the task and context budget. Check the active routing policy and provider model access.",
            )
        chosen = candidates[0]
        stronger = sorted(
            (m for m in candidates if m.rank > chosen.rank), key=lambda m: m.rank
        )
        failure = None
        fallback_reason = None
        for index, model in enumerate([chosen, *stronger[:1]]):
            digest = installed[model.id].get("digest")
            try:
                output, answer_id = await self.invoke(
                    request_id,
                    model,
                    digest,
                    "answer" if index == 0 else "fallback",
                    messages,
                    req.max_output_tokens,
                    deadline,
                    schema(req),
                )
                if normalized(req, output.text) is None:
                    raise ApiError(
                        422, "quality_failed", "Answer failed its task format checks."
                    )
                break
            except ApiError as exc:
                failure = exc
                fallback_reason = exc.code
                if exc.status == 504:
                    raise
        else:
            raise failure
        content = answer_text(req, output.text)
        ref_digest = installed.get(policy.reference_model, {}).get("digest")
        verification = {
            "status": "skipped",
            "mode": req.verification_mode,
            "sampled": False,
            "reason": "verification_off",
        }
        job = None
        if req.verification_mode == "strict":
            result, correction = await self.verify(
                request_id,
                req,
                policy,
                installed,
                model.id,
                content,
                deadline,
                ref_digest,
            )
            verification.update(result | {"sampled": True})
            if result["status"] == "inconclusive":
                raise ApiError(
                    422,
                    "quality_unverified",
                    f"Verification inconclusive: {result['reason']}.",
                )
            if result["status"] == "failed":
                if not correction:
                    raise ApiError(
                        422,
                        "quality_failed",
                        "Neither candidate met the verification rubric.",
                    )
                content, answer_id = correction
                model = next(
                    item for item in policy.models if item.id == policy.reference_model
                )
                verification.update(
                    {
                        "original_status": "failed",
                        "original_score": result.get("score"),
                        "corrected": True,
                        "status": "passed"
                        if req.task_type in RUBRIC
                        else "not_applicable",
                        "score": result.get("reference_score"),
                        "reason": "corrected_to_reference",
                    }
                )
        elif req.verification_mode == "background":
            rate, adaptive_reason = self.effective_sample_rate(
                policy, version, req.task_type
            )
            sample = int(request_id[:12], 16) / 16**12 < rate
            verification.update(
                {
                    "status": "pending" if sample else "skipped",
                    "sampled": sample,
                    "reason": "queued" if sample else "not_sampled",
                    "sample_rate_used": round(rate, 4),
                    "adaptive_reason": adaptive_reason,
                }
            )
            if sample:
                job = {
                    "request": req.model_dump(),
                    "model": model.id,
                    "answer": content,
                    "reference_digest": ref_digest,
                }
        with self.db.conn() as conn:
            attempts = conn.execute(
                "SELECT * FROM attempts WHERE request_id=?", (request_id,)
            ).fetchall()
        accounting = summarize_attempts(attempts, policy.device_hour_usd)
        return (
            {
                "request_id": request_id,
                "answer_id": answer_id,
                "model": {
                    "provider": model.provider or self.provider.name,
                    "id": model.id,
                    "digest": installed[model.id].get("digest"),
                },
                "routing": route
                | {
                    "policy_version": version,
                    "classifier_version": classifier_version,
                    "fallback_used": index > 0,
                    "fallback_reason": fallback_reason if index > 0 else None,
                    "initial_model": chosen.id,
                },
                "usage": {
                    "input_tokens": accounting["input_tokens"],
                    "output_tokens": accounting["output_tokens"],
                    "status": "partial" if accounting["unknown_usage"] else "reported",
                },
                "accounting": accounting,
                "verification": verification,
                "latency_ms": round((time.monotonic() - start) * 1000, 1),
            },
            content,
            job,
        )

    def effective_sample_rate(self, policy, version, task_type):
        if not policy.adaptive_sampling:
            return policy.sample_rate, "static"
        min_rate = (
            policy.adaptive_min_rate
            if policy.adaptive_min_rate is not None
            else max(0.0, policy.sample_rate * 0.5)
        )
        max_rate = (
            policy.adaptive_max_rate
            if policy.adaptive_max_rate is not None
            else min(1.0, max(policy.sample_rate * 2.0, 0.25))
        )
        with self.db.conn() as conn:
            recent = conn.execute(
                """SELECT r.response, j.result FROM requests r
                LEFT JOIN jobs j ON r.id=j.request_id
                WHERE r.version=? AND r.task=? AND r.status='ok'
                ORDER BY r.created DESC LIMIT 20""",
                (version, task_type),
            ).fetchall()
        if len(recent) < 10:
            return max_rate, "new_policy_warmup"
        evaluated = 0
        failed = 0
        for row in recent:
            ver = json.loads(row["response"] or "{}").get("verification", {})
            if row["result"]:
                ver = ver | json.loads(row["result"])
            status = ver.get("status")
            if status in {"passed", "failed"}:
                evaluated += 1
                if status == "failed":
                    failed += 1
        if evaluated and (failed / evaluated) >= 0.10:
            return max_rate, "failure_spike"
        return min_rate, "stable_route"

    async def verify(
        self,
        request_id,
        req,
        policy,
        installed,
        model_id,
        answer,
        deadline,
        expected_digest,
    ):
        ref = next(
            model for model in policy.models if model.id == policy.reference_model
        )
        registry = installed.get(ref.id)
        messages = messages_for(req)
        if (
            not registry
            or (expected_digest and registry.get("digest") != expected_digest)
            or req.task_type not in ref.tasks
            or not fits(ref, messages, req.max_output_tokens)
        ):
            return {"status": "inconclusive", "reason": "reference_unavailable"}, None
        ref_id = None
        reference = answer
        if model_id == ref.id and req.task_type not in RUBRIC:
            return {
                "status": "not_applicable",
                "reason": "reference_served_format_checked",
            }, None
        if model_id != ref.id:
            output, ref_id = await self.invoke(
                request_id,
                ref,
                registry.get("digest"),
                "reference",
                messages,
                req.max_output_tokens,
                deadline,
                schema(req),
            )
            reference = answer_text(req, output.text)
        if req.task_type not in RUBRIC:
            expected = normalized(req, reference)
            if expected is None:
                return {
                    "status": "inconclusive",
                    "reason": "reference_format_failed",
                }, None
            match = normalized(req, answer) == expected
            return {
                "status": "passed" if match else "failed",
                "score": int(match),
                "reason": "reference_agreement" if match else "reference_disagreement",
                "quality_gap": int(not match),
                "reference_answer_id": ref_id,
            }, ((reference, ref_id) if not match else None)
        evaluation = judge_messages(req, answer, reference)
        judge = next(
            model
            for model in policy.models
            if model.id == (policy.judge_model or policy.reference_model)
        )
        judge_registry = installed.get(judge.id)
        if not judge_registry:
            return {"status": "inconclusive", "reason": "judge_unavailable"}, None
        judge_tokens = 1024 if judge.reasoning_effort not in (None, "none") else 128
        if not fits(judge, evaluation, judge_tokens):
            return {"status": "inconclusive", "reason": "rubric_context_budget"}, None
        judged, _ = await self.invoke(
            request_id,
            judge,
            judge_registry.get("digest"),
            "judge",
            evaluation,
            judge_tokens,
            deadline,
            JUDGE_SCHEMA,
        )
        try:
            scores = json.loads(judged.text)
            a, b = scores["answer_score"], scores["reference_score"]
            if any(type(score) is not int or not 1 <= score <= 5 for score in (a, b)):
                raise ValueError("Invalid judge score")
        except (TypeError, KeyError, ValueError):
            return {"status": "inconclusive", "reason": "invalid_judge_score"}, None
        passed = a >= policy.judge_threshold
        return {
            "status": "passed" if passed else "failed",
            "score": a,
            "reference_score": b,
            "quality_gap": b - a,
            "judge_model": judge.id,
            "reason": "rubric_score",
            "reference_answer_id": ref_id,
        }, (
            (reference, ref_id)
            if not passed and b >= policy.judge_threshold and ref_id
            else None
        )

    async def work_once(self, owner):
        job = self.db.claim(owner)
        if not job:
            return False
        request_id = job["request_id"]
        payload = json.loads(job["payload"])
        req = Completion.model_validate(payload["request"])
        _, policy = self.db.policy(job["version"])
        deadline = time.monotonic() + min(
            req.timeout_seconds, max(0, job["expires"] - time.time())
        )
        try:
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                installed = await self.installed()
                result, correction = await self.verify(
                    request_id,
                    req,
                    policy,
                    installed,
                    payload["model"],
                    payload["answer"],
                    deadline,
                    payload["reference_digest"],
                )
            if correction:
                result["corrected_answer_id"] = correction[1]
            self.db.resolve(
                request_id, owner, result, correction[0] if correction else None
            )
        except (ApiError, TimeoutError) as exc:
            retryable = isinstance(exc, TimeoutError) or exc.retryable
            reason = "deadline" if isinstance(exc, TimeoutError) else exc.code
            self.db.resolve(
                request_id,
                owner,
                {"status": "inconclusive", "reason": reason},
                retry=retryable and job["tries"] < 2,
            )
        return True
