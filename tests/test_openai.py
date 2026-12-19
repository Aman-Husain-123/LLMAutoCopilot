import asyncio
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from autopilot.api import create_app
from autopilot.contracts import ApiError
from autopilot.db import DB
from autopilot.provider import OpenAI, create_provider
from autopilot.settings import Model, Settings


MODEL = Model(id="gpt-6-luna", context=32768, rank=1)
ANSWER = {
    "status": "completed",
    "output": [
        {
            "type": "message",
            "content": [{"type": "output_text", "text": '{"city":"Paris"}'}],
        }
    ],
    "usage": {"input_tokens": 30, "output_tokens": 8},
}


async def mocked_provider(handler):
    provider = OpenAI("test-secret", "https://openai.test/v1/")
    await provider.close()
    provider.client = httpx.AsyncClient(
        base_url="https://openai.test/v1/",
        headers={"Authorization": "Bearer test-secret"},
        transport=httpx.MockTransport(handler),
    )
    return provider


def test_openai_wire_contract():
    async def run():
        def handle(request):
            assert request.headers["Authorization"] == "Bearer test-secret"
            if request.url.path == "/v1/models":
                return httpx.Response(200, json={"data": [{"id": MODEL.id}]})
            assert request.url.path == "/v1/responses"
            payload = json.loads(request.content)
            assert payload["model"] == MODEL.id
            assert payload["input"] == [{"role": "user", "content": "Find Paris"}]
            assert payload["max_output_tokens"] == 64
            assert payload["store"] is False and payload["stream"] is False
            assert payload["text"]["format"] == {
                "type": "json_schema",
                "name": "task_output",
                "strict": True,
                "schema": {"type": "object"},
            }
            return httpx.Response(200, json=ANSWER)

        provider = await mocked_provider(handle)
        try:
            assert MODEL.id in await provider.installed()
            output = await provider.send_request(
                MODEL,
                [{"role": "user", "content": "Find Paris"}],
                64,
                1,
                {"type": "object"},
            )
            assert output.text == '{"city":"Paris"}'
            assert (output.input_tokens, output.output_tokens) == (30, 8)
            assert output.load_ms is None
        finally:
            await provider.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (401, "openai_authentication", False),
        (403, "openai_authentication", False),
        (429, "openai_rate_limit", True),
        (500, "model_error", True),
        (400, "model_error", False),
    ],
)
def test_openai_errors_do_not_expose_upstream_body(status, code, retryable):
    async def run():
        provider = await mocked_provider(
            lambda _: httpx.Response(status, text="test-secret and private prompt")
        )
        try:
            with pytest.raises(ApiError) as caught:
                await provider.send_request(MODEL, [], 64, 1)
            assert caught.value.code == code
            assert caught.value.retryable == retryable
            assert "test-secret" not in str(caught.value)
            assert "private prompt" not in str(caught.value)
        finally:
            await provider.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    "body",
    [
        {"status": "incomplete", "output": []},
        {"status": "completed", "output": []},
        {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "refusal", "refusal": "Cannot answer"}],
                }
            ],
        },
        {"status": "completed", "output": None},
        {"status": "completed", "output": [None]},
    ],
)
def test_openai_rejects_invalid_completions(body):
    async def run():
        provider = await mocked_provider(lambda _: httpx.Response(200, json=body))
        try:
            with pytest.raises(ApiError, match="incomplete or invalid"):
                await provider.send_request(MODEL, [], 64, 1)
        finally:
            await provider.close()

    asyncio.run(run())


def test_openai_deadline_and_connection_errors():
    async def run():
        def handle(request):
            raise httpx.ConnectError("test-secret", request=request)

        provider = await mocked_provider(handle)
        try:
            with pytest.raises(ApiError) as caught:
                await provider.send_request(MODEL, [], 64, 0)
            assert caught.value.code == "deadline"
            with pytest.raises(ApiError) as caught:
                await provider.send_request(MODEL, [], 64, 1)
            assert caught.value.code == "openai_unavailable"
        finally:
            await provider.close()

    asyncio.run(run())


def test_openai_settings_from_env(monkeypatch):
    monkeypatch.setattr("autopilot.settings.load_dotenv", lambda: None)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("ROUTING_CONFIG_PATH", "")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        Settings.from_env()
    monkeypatch.setenv("OPENAI_API_KEY", "test-secret")
    settings = Settings.from_env()
    assert "test-secret" not in repr(settings)
    assert settings.seed().reference_model == "gpt-6.3-astra"

    async def run():
        provider = create_provider(settings)
        assert isinstance(provider, OpenAI)
        await provider.close()

    asyncio.run(run())
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        replace(settings, provider="unknown")


def test_openai_api_and_background_worker(tmp_path):
    settings = Settings(
        db=tmp_path / "openai.db",
        config=Path("config/routing.openai.yaml"),
        classifier=tmp_path / "missing",
        provider="openai",
        openai_api_key="test-secret",
        store=True,
    )
    calls = []

    def handle(request):
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"data": [{"id": model.id} for model in settings.seed().models]},
            )
        calls.append(json.loads(request.content))
        return httpx.Response(200, json=ANSWER)

    provider = asyncio.run(mocked_provider(handle))
    with TestClient(create_app(settings, provider)) as client:
        assert client.get("/health/ready").status_code == 200
        assert client.get("/v1/models").json()["provider"] == "openai"
        snapshot = client.get("/v1/routing-config").json()
        assert client.put(
            "/v1/routing-config",
            json={
                "expected_version": snapshot["version"],
                "config": snapshot["config"] | {"sample_rate": 1},
            },
        ).is_success
        payload = {
            "prompt": "Find the city: I live in Paris.",
            "task_type": "extraction",
            "required_fields": ["city"],
            "max_output_tokens": 64,
        }
        strict = client.post("/v1/completions", json=payload).json()
        assert strict["model"]["provider"] == "openai"
        assert strict["verification"]["status"] == "passed"
        assert strict["content"] == '{"city":"Paris"}'
        result = client.post(
            "/v1/completions",
            json=payload
            | {
                "verification_mode": "background",
            },
        ).json()
        assert result["verification"]["status"] == "pending"
        service = client.app.state.service
        assert asyncio.run(service.work_once("openai-test"))
        detail = client.get("/v1/requests/" + result["request_id"]).json()
        assert detail["verification"]["status"] == "passed"
        assert detail["accounting"]["input_tokens"] == 60
        assert detail["accounting"]["provider_charge_usd"] is None
        assert all(row["provider"] == "openai" for row in detail["attempts"])
        assert (
            client.get("/v1/stats").json()["accounting"]["provider_charge_usd"] is None
        )
        assert len(calls) == 4
        assert "test-secret" not in json.dumps(detail)


def test_existing_database_migration(tmp_path):
    database = DB(tmp_path / "old.db")
    with sqlite3.connect(database.path) as conn:
        conn.execute(
            "CREATE TABLE attempts (id TEXT PRIMARY KEY, request_id TEXT, model TEXT, digest TEXT, purpose TEXT, status TEXT, input_tokens INTEGER, output_tokens INTEGER, inference_ms REAL, load_ms REAL, provider_ms REAL, created REAL)"
        )
        conn.execute("INSERT INTO attempts (id,request_id) VALUES ('old','retained')")
        conn.execute("PRAGMA user_version=2")
    database.initialize(Settings().seed())
    database.initialize(Settings().seed())
    with database.conn() as conn:
        assert (
            conn.execute("SELECT provider FROM attempts WHERE id='old'").fetchone()[0]
            == "ollama"
        )
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
