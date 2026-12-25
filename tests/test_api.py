import asyncio
import json
import sqlite3
import time
from collections import deque
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from autopilot.api import create_app
from autopilot.contracts import ApiError
from autopilot.db import summarize_attempts
from autopilot.provider import Ollama, Output
from autopilot.settings import Settings

PROMPT = {
    "prompt": "Find the city: I live in Paris.",
    "task_type": "extraction",
    "required_fields": ["city"],
    "verification_mode": "off",
    "max_output_tokens": 32,
}
MODELS = ["qwen3:0.6b", "qwen3:1.7b", "qwen3:4b"]


class FakeProvider:
    name = "ollama"

    def __init__(self):
        self.responses = deque()
        self.calls = []
        self.registry = {model: {"digest": model} for model in MODELS}
        self.online = True
        self.active = 0
        self.peak = 0

    async def installed(self):
        if not self.online:
            raise ApiError(503, "ollama_unavailable", "Fixture unavailable.", True)
        return self.registry

    async def send_request(self, model, messages, tokens, seconds, schema=None):
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(0.012)
            self.calls.append(model.id)
            response = (
                self.responses.popleft() if self.responses else '{"city":"Paris"}'
            )
            if isinstance(response, Exception):
                raise response
            return Output(response, 30, 8, 0, 1)
        finally:
            self.active -= 1

    async def close(self):
        pass


@pytest.fixture
def state(tmp_path):
    settings = Settings(
        db=tmp_path / "test.db", classifier=tmp_path / "no-model", store=True
    )
    provider = FakeProvider()
    app = create_app(settings, provider)
    with TestClient(app) as client:
        yield client, provider, app.state.service


def send(client, **changes):
    return client.post("/v1/completions", json=PROMPT | changes)


def sample_all(client):
    config = client.get("/v1/routing-config").json()
    updated = client.put(
        "/v1/routing-config",
        json={
            "expected_version": config["version"],
            "config": config["config"] | {"sample_rate": 1},
        },
    )
    assert updated.status_code == 200


def test_routing_audit_and_idempotency(state):
    client, fake, _ = state
    header = {"idempotency-key": "one"}
    first = client.post("/v1/completions", json=PROMPT, headers=header)
    replay = client.post("/v1/completions", json=PROMPT, headers=header)
    conflict = client.post(
        "/v1/completions", json=PROMPT | {"prompt": "Different"}, headers=header
    )
    assert first.status_code == replay.status_code == 200
    assert conflict.status_code == 409
    assert first.json() == replay.json()
    assert fake.calls == [MODELS[0]]
    detail = client.get("/v1/requests/" + first.json()["request_id"]).json()
    assert detail["attempts"][0]["purpose"] == "answer"
    assert detail["accounting"]["input_tokens"] == 30
    assert client.get("/v1/stats").json()["total"] == 1


def test_validation_and_unavailable(state):
    client, fake, service = state
    assert send(client, required_fields=[]).status_code == 422
    assert send(client, max_output_tokens=True).status_code == 422
    assert send(client, prompt="a" * 66000).status_code == 413
    assert send(client, prompt="a" * 5100).status_code == 422
    assert (
        client.post(
            "/v1/completions", content="{", headers={"content-type": "application/json"}
        ).status_code
        == 400
    )
    fake.online = False
    service._installed_cache = None
    assert send(client).status_code == 503
    assert client.get("/health/ready").status_code == 503
    assert not client.get("/v1/models").json()["online"]


def test_immediate_validation_fallback(state):
    client, fake, _ = state
    fake.responses.extend(["invalid JSON", '{"city":"Paris"}'])
    response = send(client).json()
    assert response["model"]["id"] == MODELS[1]
    assert response["routing"]["fallback_used"]
    assert response["accounting"]["attempts"] == 2


def test_strict_correction_and_usage(state):
    client, fake, _ = state
    fake.responses.extend(['{"city":"Rome"}', '{"city":"Paris"}'])
    response = send(client, verification_mode="strict").json()
    assert json.loads(response["content"])["city"] == "Paris"
    assert response["model"]["id"] == MODELS[2]
    assert response["verification"]["original_status"] == "failed"
    assert response["verification"]["corrected"] is True
    assert response["usage"]["output_tokens"] == 16


def test_semantic_judge_and_inconclusive(state):
    client, fake, _ = state
    fake.responses.extend(
        ["answer", "reference", '{"answer_score":5,"reference_score":4}']
    )
    response = send(
        client, task_type="qa", required_fields=[], verification_mode="strict"
    ).json()
    assert response["verification"]["score"] == 5
    assert response["verification"]["status"] == "passed"
    assert response["accounting"]["attempts"] == 3
    fake.responses.extend(["answer", "reference", "broken"])
    bad = send(client, task_type="qa", required_fields=[], verification_mode="strict")
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "quality_unverified"


def test_background_restart_and_unchanged_original(state):
    client, fake, service = state
    sample_all(client)
    fake.responses.extend(['{"city":"Rome"}', '{"city":"Paris"}'])
    response = send(client, verification_mode="background").json()
    request_id = response["request_id"]
    assert response["verification"]["status"] == "pending"
    assert (
        service.db.claim("killed-worker", lease_seconds=-1)["request_id"] == request_id
    )
    assert asyncio.run(service.work_once("replacement-worker"))
    assert not asyncio.run(service.work_once("replacement-worker"))
    detail = client.get("/v1/requests/" + request_id).json()
    assert detail["response"]["content"] == '{"city":"Rome"}'
    assert detail["correction"] == '{"city":"Paris"}'
    assert detail["verification"]["status"] == "failed"
    assert [row["purpose"] for row in detail["attempts"]] == ["answer", "reference"]
    assert detail["accounting"]["attempts"] == 2
    assert client.get("/v1/stats").json()["background_failures"] == 1


def test_worker_retry_and_model_digest_change(state):
    client, fake, service = state
    sample_all(client)
    response = send(client, verification_mode="background").json()
    fake.responses.append(ApiError(503, "temporary", "Temporary", True))
    assert asyncio.run(service.work_once("worker"))
    with service.db.conn(True) as conn:
        conn.execute("UPDATE jobs SET available=0")
    fake.registry[MODELS[2]]["digest"] = "changed"
    assert asyncio.run(service.work_once("worker"))
    detail = client.get("/v1/requests/" + response["request_id"]).json()
    assert detail["verification"]["reason"] == "reference_unavailable"
    assert detail["accounting"]["unknown_usage"] == 1


def test_atomic_policy_update_and_feedback(state):
    client, _, _ = state
    initial = client.get("/v1/routing-config").json()
    bad = initial["config"] | {"routes": {"simple": ["missing"]}}
    assert (
        client.put(
            "/v1/routing-config", json={"expected_version": 1, "config": bad}
        ).status_code
        == 422
    )
    sample_all(client)
    assert (
        client.put(
            "/v1/routing-config",
            json={"expected_version": 1, "config": initial["config"]},
        ).status_code
        == 409
    )
    assert len(client.get("/v1/routing-config/versions").json()) == 2
    req_id = send(client).json()["request_id"]
    created = client.post(
        "/v1/feedback",
        json={
            "request_id": req_id,
            "suggested_tier": "moderate",
            "reviewer": "tester",
            "reason": "Multiple constraints",
            "approved": True,
        },
    )
    assert created.status_code == 201
    assert (
        client.get("/v1/feedback?approved=true").json()["feedback"][0]["request_id"]
        == req_id
    )


def test_content_retention_disabled(tmp_path):
    settings = Settings(db=tmp_path / "no-content.db", classifier=tmp_path / "none")
    fake = FakeProvider()
    with TestClient(create_app(settings, fake)) as client:
        assert send(client, verification_mode="background").status_code == 422
        header = {"idempotency-key": "one"}
        response = client.post("/v1/completions", json=PROMPT, headers=header).json()
        assert (
            client.get("/v1/requests/" + response["request_id"]).json()["response"][
                "content"
            ]
            is None
        )
        assert (
            client.post("/v1/completions", json=PROMPT, headers=header).status_code
            == 409
        )
        with sqlite3.connect(settings.db) as conn:
            assert (
                conn.execute("SELECT count(*) FROM retained_inputs").fetchone()[0] == 0
            )
        assert len(fake.calls) == 1


def test_content_expiry(state):
    client, _, service = state
    sample_all(client)
    response = send(client, verification_mode="background").json()
    with service.db.conn(True) as conn:
        for table in ("jobs", "requests", "retained_inputs"):
            conn.execute(f"UPDATE {table} SET expires=?", (time.time() - 10,))
    detail = client.get("/v1/requests/" + response["request_id"]).json()
    assert detail["verification"]["reason"] == "content_expired"
    assert detail["response"]["content"] is None
    assert not asyncio.run(service.work_once("worker"))


def test_accounting_unknowns():
    result = summarize_attempts(
        [
            {"inference_ms": 1000, "input_tokens": 50, "output_tokens": 25},
            {"inference_ms": 2000, "input_tokens": None, "output_tokens": None},
        ],
        3.6,
    )
    assert result["modeled_cost_usd"] == 0.003
    assert result["provider_charge_usd"] == 0
    assert result["unknown_usage"] == 1
    assert not result["complete"]


def test_adapter_wire_contract():
    async def run():
        from autopilot.settings import Model

        def handle(request):
            payload = json.loads(request.content)
            assert str(request.url) == "http://ollama.test/api/chat"
            assert payload["stream"] is False and payload["think"] is False
            return httpx.Response(
                200,
                json={
                    "done": True,
                    "message": {"content": "pass"},
                    "eval_count": 1,
                    "total_duration": 1_500_000,
                },
            )

        provider = Ollama("http://ollama.test")
        await provider.close()
        provider.client = httpx.AsyncClient(
            base_url="http://ollama.test", transport=httpx.MockTransport(handle)
        )
        try:
            output = await provider.send_request(
                Model(id="local", context=1024, rank=1), [], 32, 1
            )
            assert (
                output.text == "pass"
                and output.input_tokens is None
                and output.provider_ms == 1.5
            )
        finally:
            await provider.close()

    asyncio.run(run())


def test_single_inference_slot_under_concurrency(tmp_path):
    settings = Settings(db=tmp_path / "queue.db", classifier=Path("missing"))
    provider = FakeProvider()
    app = create_app(settings, provider)

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                responses = await asyncio.gather(
                    *(client.post("/v1/completions", json=PROMPT) for _ in range(12))
                )
        assert all(response.status_code == 200 for response in responses)
        assert provider.peak == 1

    asyncio.run(run())


def test_classification_adapter_schema_is_returned_as_a_plain_label(state):
    client, fake, _ = state
    fake.responses.extend(['{"label":"billing"}', '{"label":"billing"}'])
    response = send(
        client,
        task_type="classification",
        required_fields=[],
        labels=["billing", "access"],
        verification_mode="strict",
    )
    assert response.status_code == 200
    assert response.json()["content"] == "billing"
    assert response.json()["verification"]["status"] == "passed"


def test_uncertain_classifier_and_timing_ranking(state, monkeypatch):
    client, fake, _ = state
    monkeypatch.setattr(
        "autopilot.service.classify", lambda *_: ("simple", 0.33, "test")
    )
    snapshot = client.get("/v1/routing-config").json()
    snapshot["config"]["models"][1]["estimated_seconds"] = 2
    snapshot["config"]["models"][2]["estimated_seconds"] = 1
    assert client.put(
        "/v1/routing-config", json={"expected_version": 1, "config": snapshot["config"]}
    ).is_success
    result = send(client).json()
    assert fake.calls == [MODELS[2]]
    assert result["routing"]["effective_tier"] == "moderate"
    assert result["routing"]["ranking_basis"] == "calibrated"


def test_overload_has_backpressure(tmp_path):
    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "bounded.db", classifier=tmp_path / "missing", max_queue=1
    )
    app = create_app(settings, fake)

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://fixture"
            ) as client:
                first, concurrent = await asyncio.gather(
                    client.post("/v1/completions", json=PROMPT),
                    client.post("/v1/completions", json=PROMPT),
                )
            assert {first.status_code, concurrent.status_code} == {200, 429}
            rejected = first if first.status_code == 429 else concurrent
            assert rejected.headers["Retry-After"] == "3"
            assert len(fake.calls) == 1

    asyncio.run(run())


def test_database_backup_preserves_queued_jobs(state, tmp_path):
    from autopilot.db import DB

    client, _, service = state
    sample_all(client)
    response = send(client, verification_mode="background").json()
    restored = DB(tmp_path / "restored.db")
    with service.db.conn() as source, sqlite3.connect(restored.path) as target:
        source.backup(target)
    assert restored.policy()[0] == 2
    assert (
        restored.detail(response["request_id"])["verification"]["status"] == "pending"
    )
    assert restored.claim("restore-worker")["request_id"] == response["request_id"]


def test_estimated_token_cost_accounting(state):
    client, _, _ = state
    snapshot = client.get("/v1/routing-config").json()
    for model in snapshot["config"]["models"]:
        model["input_usd_per_million"] = 1.0
        model["output_usd_per_million"] = 4.0
    assert client.put(
        "/v1/routing-config",
        json={"expected_version": 1, "config": snapshot["config"]},
    ).is_success
    result = send(client, verification_mode="off").json()
    detail = client.get(f"/v1/requests/{result['request_id']}").json()
    expected = round(
        (detail["accounting"]["input_tokens"] / 1_000_000) * 1.0
        + (detail["accounting"]["output_tokens"] / 1_000_000) * 4.0,
        8,
    )
    assert detail["accounting"]["estimated_token_cost_usd"] == expected
    stats = client.get("/v1/stats").json()
    assert stats["accounting"]["estimated_token_cost_usd"] == expected


def test_rules_route_short_reasoning_to_simple(tmp_path):
    from autopilot.contracts import Completion
    from autopilot.routing import classify

    missing = tmp_path / "no-classifier.joblib"
    short = Completion(prompt="why is the sky blue?", task_type="reasoning")
    assert classify(short, missing)[0] == "simple"
    complex_req = Completion(
        prompt="Compare tradeoffs and derive an optimal multi-step plan reconciling conflicting latency and cost constraints.",
        task_type="reasoning",
    )
    assert classify(complex_req, missing)[0] == "complex"


def test_stats_cost_accounting_across_policy_versions(state):
    client, _, _ = state
    v1 = client.get("/v1/routing-config").json()
    for m in v1["config"]["models"]:
        m["input_usd_per_million"] = 1.0
        m["output_usd_per_million"] = 2.0
    assert client.put(
        "/v1/routing-config", json={"expected_version": 1, "config": v1["config"]}
    ).is_success
    send(client, verification_mode="off")
    v2 = client.get("/v1/routing-config").json()
    for m in v2["config"]["models"]:
        m["input_usd_per_million"] = 3.0
        m["output_usd_per_million"] = 6.0
    assert client.put(
        "/v1/routing-config", json={"expected_version": 2, "config": v2["config"]}
    ).is_success
    send(client, verification_mode="off")
    stats = client.get("/v1/stats").json()
    assert stats["accounting"]["estimated_token_cost_usd"] is not None
    assert stats["accounting"]["estimated_token_cost_usd"] > 0


def test_installed_cache_reuses_registry(state):
    client, fake, _ = state
    calls = 0
    original = fake.installed

    async def counted():
        nonlocal calls
        calls += 1
        return await original()

    fake.installed = counted
    assert client.get("/v1/models").status_code == 200
    assert client.get("/v1/models").status_code == 200
    assert calls == 1


def test_optional_api_key_auth(tmp_path):
    from fastapi.testclient import TestClient

    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "auth.db",
        classifier=tmp_path / "missing",
        api_key="test-secret-key",
    )
    with TestClient(create_app(settings, fake)) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/v1/models").status_code == 401
        assert (
            client.get("/v1/models", headers={"X-API-Key": "wrong"}).status_code == 401
        )
        assert (
            client.get(
                "/v1/models", headers={"X-API-Key": "test-secret-key"}
            ).status_code
            == 200
        )
        assert (
            client.get(
                "/v1/models", headers={"Authorization": "Bearer test-secret-key"}
            ).status_code
            == 200
        )


def test_parallel_slots_with_max_concurrency(tmp_path):
    entered = 0
    both_entered = asyncio.Event()

    class ConcurrentProvider(FakeProvider):
        async def send_request(self, model, messages, max_tokens, seconds, schema=None):
            nonlocal entered
            entered += 1
            if entered >= 2:
                both_entered.set()
            await asyncio.wait_for(both_entered.wait(), timeout=2)
            return await super().send_request(
                model, messages, max_tokens, seconds, schema
            )

    settings = Settings(
        db=tmp_path / "parallel.db",
        classifier=tmp_path / "missing",
        max_concurrency=2,
        max_queue=4,
    )
    app = create_app(settings, ConcurrentProvider())

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://fixture"
            ) as client:
                req = PROMPT | {"verification_mode": "off"}
                first, second = await asyncio.gather(
                    client.post("/v1/completions", json=req),
                    client.post("/v1/completions", json=req),
                )
                assert first.status_code == 200
                assert second.status_code == 200
                assert entered == 2

    asyncio.run(run())


def test_failed_installed_refresh_clears_stale_cache(state):
    client, fake, _ = state
    assert client.get("/health/ready").status_code == 200
    assert client.get("/v1/models").json()["online"] is True
    fake.online = False
    assert client.get("/health/ready").status_code == 503
    assert client.get("/v1/models").json()["online"] is False


def test_reasoning_reference_gets_larger_judge_budget(state):
    client, fake, _ = state
    seen = []
    original = fake.send_request

    async def recording(model, messages, max_tokens, seconds, schema=None):
        seen.append((model.reasoning_effort, max_tokens, schema is not None))
        return await original(model, messages, max_tokens, seconds, schema)

    fake.send_request = recording
    fake.responses.extend(
        [
            "Caching avoids recomputing or refetching data.",
            "Caching avoids recomputing or refetching data.",
            json.dumps({"answer_score": 5, "reference_score": 5}),
        ]
    )
    cfg = client.get("/v1/routing-config").json()
    for m in cfg["config"]["models"]:
        if m["id"] == cfg["config"]["reference_model"]:
            m["reasoning_effort"] = "low"
    assert client.put(
        "/v1/routing-config", json={"expected_version": 1, "config": cfg["config"]}
    ).is_success
    response = client.post(
        "/v1/completions",
        json={
            "prompt": "Why does caching reduce latency?",
            "task_type": "qa",
            "verification_mode": "strict",
        },
    )
    assert response.status_code == 200
    judge_calls = [item for item in seen if item[0] == "low" and item[2]]
    assert judge_calls and judge_calls[0][1] == 1024


def test_decoupled_judge_model_and_adaptive_sampling(state):
    client, fake, service = state
    cfg = client.get("/v1/routing-config").json()
    cfg["config"]["judge_model"] = MODELS[1]
    cfg["config"]["adaptive_sampling"] = True
    cfg["config"]["adaptive_min_rate"] = 0.05
    cfg["config"]["adaptive_max_rate"] = 1.0
    assert client.put(
        "/v1/routing-config", json={"expected_version": 1, "config": cfg["config"]}
    ).is_success
    fake.responses.extend(
        [
            "Caching avoids recomputing results.",
            "Caching avoids recomputing results.",
            json.dumps({"answer_score": 5, "reference_score": 5}),
        ]
    )
    res = client.post(
        "/v1/completions",
        json={
            "prompt": "Why does caching help?",
            "task_type": "qa",
            "verification_mode": "strict",
        },
    )
    assert res.status_code == 200
    assert res.json()["verification"]["judge_model"] == MODELS[1]
    detail = client.get(f"/v1/requests/{res.json()['request_id']}").json()
    judge_attempts = [a for a in detail["attempts"] if a["purpose"] == "judge"]
    assert judge_attempts and judge_attempts[0]["model"] == MODELS[1]
    version, policy = service.db.policy()
    rate, reason = service.effective_sample_rate(policy, version, "qa")
    assert rate == 1.0
    assert reason == "new_policy_warmup"


def test_multiprovider_dispatch_and_failover(tmp_path):
    from autopilot.provider import MultiProvider

    class RateLimitedProvider(FakeProvider):
        name = "openai"

        async def installed(self):
            return {MODELS[0]: {"digest": "oai-1"}}

        async def send_request(self, model, messages, max_tokens, seconds, schema=None):
            raise ApiError(429, "openai_rate_limit", "Rate limit exceeded.", True)

    class LocalBackupProvider(FakeProvider):
        name = "ollama"

        async def installed(self):
            return {MODELS[1]: {"digest": "loc-1"}, MODELS[2]: {"digest": "loc-2"}}

    multi = MultiProvider(
        "openai",
        {"openai": RateLimitedProvider(), "ollama": LocalBackupProvider()},
    )
    settings = Settings(db=tmp_path / "multi.db", classifier=tmp_path / "missing")
    app = create_app(settings, multi)

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://fixture"
            ) as client:
                cfg = (await client.get("/v1/routing-config")).json()
                cfg["config"]["models"][0]["provider"] = "openai"
                cfg["config"]["models"][1]["provider"] = "ollama"
                cfg["config"]["models"][2]["provider"] = "ollama"
                assert (
                    await client.put(
                        "/v1/routing-config",
                        json={"expected_version": 1, "config": cfg["config"]},
                    )
                ).is_success
                res = await client.post(
                    "/v1/completions", json=PROMPT | {"verification_mode": "off"}
                )
                assert res.status_code == 200
                body = res.json()
                assert body["model"]["id"] == MODELS[1]
                assert body["routing"]["fallback_used"] is True
                assert body["routing"]["fallback_reason"] == "openai_rate_limit"

    asyncio.run(run())


def test_shadow_replay_compares_candidate_policy(state):
    client, _, _ = state
    send(client, verification_mode="off")
    cfg = client.get("/v1/routing-config").json()["config"]
    cfg["routes"]["simple"] = [MODELS[2]]
    res = client.post(
        "/v1/shadow/replay",
        json={"candidate_config": cfg, "limit": 10},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["evaluated_count"] == 1
    assert body["changed_count"] == 1
    assert body["items"][0]["actual_model"] == MODELS[0]
    assert body["items"][0]["candidate_model"] == MODELS[2]
    assert body["items"][0]["changed"] is True


def test_response_cache_hit_skips_provider(tmp_path):
    from fastapi.testclient import TestClient

    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "cache.db",
        classifier=tmp_path / "missing",
        response_cache_ttl=300,
    )
    with TestClient(create_app(settings, fake)) as client:
        req = PROMPT | {"verification_mode": "off"}
        first = client.post("/v1/completions", json=req)
        assert first.status_code == 200
        assert first.json()["cache_hit"] is False
        calls_after_first = len(fake.calls)
        second = client.post("/v1/completions", json=req)
        assert second.status_code == 200
        assert second.json()["cache_hit"] is True
        assert second.json()["content"] == first.json()["content"]
        assert len(fake.calls) == calls_after_first


def test_prometheus_metrics_endpoint(state):
    client, _, _ = state
    send(client, verification_mode="off")
    res = client.get("/metrics")
    assert res.status_code == 200
    assert "text/plain" in res.headers["content-type"]
    body = res.text
    assert 'autopilot_requests_total{status="ok"} 1' in body
    assert "autopilot_attempts_total 1" in body
    assert f'autopilot_model_requests_total{{model="{MODELS[0]}"}} 1' in body


def test_daily_budget_cap_blocks_requests(tmp_path):
    from fastapi.testclient import TestClient

    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "budget.db",
        classifier=tmp_path / "missing",
        daily_budget_usd=0.00001,
    )
    with TestClient(create_app(settings, fake)) as client:
        cfg = client.get("/v1/routing-config").json()["config"]
        for m in cfg["models"]:
            m["input_usd_per_million"] = 10.0
            m["output_usd_per_million"] = 10.0
        assert client.put(
            "/v1/routing-config", json={"expected_version": 1, "config": cfg}
        ).is_success
        first = client.post(
            "/v1/completions", json=PROMPT | {"verification_mode": "off"}
        )
        assert first.status_code == 200
        blocked = client.post(
            "/v1/completions", json=PROMPT | {"verification_mode": "off"}
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "budget_exceeded"


def test_rbac_admin_key_protects_policy_updates(tmp_path):
    from fastapi.testclient import TestClient

    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "rbac.db",
        classifier=tmp_path / "missing",
        api_key="caller-key",
        admin_api_key="admin-key",
    )
    with TestClient(create_app(settings, fake)) as client:
        cfg = client.get("/v1/routing-config", headers={"X-API-Key": "caller-key"}).json()["config"]
        assert (
            client.put(
                "/v1/routing-config",
                headers={"X-API-Key": "caller-key"},
                json={"expected_version": 1, "config": cfg},
            ).status_code
            == 403
        )
        assert (
            client.put(
                "/v1/routing-config",
                headers={"X-API-Key": "admin-key"},
                json={"expected_version": 1, "config": cfg},
            ).status_code
            == 200
        )


def test_sse_streaming_endpoint(state):
    client, _, _ = state
    res = client.post(
        "/v1/completions/stream", json=PROMPT | {"verification_mode": "off"}
    )
    assert res.status_code == 200
    assert "text/event-stream" in res.headers["content-type"]
    assert "event: routing" in res.text
    assert "event: delta" in res.text
    assert "event: done" in res.text


def test_multiturn_history_forwarded_to_provider(state):
    client, fake, _ = state
    captured = []
    original = fake.send_request

    async def spy(model, messages, max_tokens, seconds, schema=None):
        captured.append(messages)
        return await original(model, messages, max_tokens, seconds, schema)

    fake.send_request = spy
    res = client.post(
        "/v1/completions",
        json={
            "prompt": "What is my name?",
            "task_type": "qa",
            "verification_mode": "off",
            "history": [
                {"role": "user", "content": "Hey my name is Aman."},
                {"role": "assistant", "content": "Hi Aman! Nice to meet you."},
            ],
        },
    )
    assert res.status_code == 200
    assert captured
    roles = [m["role"] for m in captured[0]]
    assert roles == ["system", "user", "assistant", "user"]
    assert captured[0][1]["content"] == "Hey my name is Aman."
    assert captured[0][3]["content"] == "What is my name?"


def test_per_key_rate_limit_returns_429(tmp_path):
    from fastapi.testclient import TestClient

    fake = FakeProvider()
    settings = Settings(
        db=tmp_path / "ratelimit.db",
        classifier=tmp_path / "missing",
        rate_limit_per_minute=2,
    )
    with TestClient(create_app(settings, fake)) as client:
        req = PROMPT | {"verification_mode": "off"}
        assert (
            client.post(
                "/v1/completions", json=req, headers={"X-API-Key": "tenant-a"}
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/v1/completions", json=req, headers={"X-API-Key": "tenant-a"}
            ).status_code
            == 200
        )
        blocked = client.post(
            "/v1/completions", json=req, headers={"X-API-Key": "tenant-a"}
        )
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limited"
        # Different tenant key has its own independent window.
        assert (
            client.post(
                "/v1/completions", json=req, headers={"X-API-Key": "tenant-b"}
            ).status_code
            == 200
        )


def test_multimodal_image_input_validation_and_forwarding(state):
    client, fake, _ = state
    captured = []
    original = fake.send_request

    async def spy(model, messages, max_tokens, seconds, schema=None):
        captured.append(messages)
        return await original(model, messages, max_tokens, seconds, schema)

    fake.send_request = spy
    valid_img = "data:image/png;base64,iVBORw0KGgo="
    bad = client.post(
        "/v1/completions",
        json={
            "prompt": "Describe this image.",
            "task_type": "qa",
            "verification_mode": "off",
            "images": ["https://evil.example/ssrf.png"],
        },
    )
    assert bad.status_code == 422
    ok = client.post(
        "/v1/completions",
        json={
            "prompt": "Describe this image.",
            "task_type": "qa",
            "verification_mode": "off",
            "images": [valid_img],
        },
    )
    assert ok.status_code == 200
    assert captured[-1][-1]["images"] == [valid_img]


def test_multiword_constraint_at_least_matches():
    from autopilot.routing import features

    # Both single-word ("must") and multi-word ("at least") constraints must count.
    row = features("You must include at least 3 examples.", "qa")
    assert row["numbers"][3] == 3
