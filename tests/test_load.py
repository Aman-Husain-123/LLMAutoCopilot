import asyncio
from collections import Counter

import httpx

from autopilot.api import create_app
from autopilot.provider import Output
from autopilot.settings import Settings
from scripts.corpus import benchmark_rows


class LoadFixture:
    name = "ollama"

    async def installed(self):
        return {
            name: {"digest": name} for name in ["qwen3:0.6b", "qwen3:1.7b", "qwen3:4b"]
        }

    async def send_request(self, model, messages, tokens, seconds, schema=None):
        task = messages[-1]["content"]
        if schema:
            import json

            if (
                "label" in schema["properties"]
                and "enum" in schema["properties"]["label"]
            ):
                text = json.dumps({"label": schema["properties"]["label"]["enum"][0]})
            else:
                text = json.dumps(dict.fromkeys(schema["required"], "fixture"))
        elif "classify the final state" in task.lower():
            text = "resolved"
        elif "monitor turns off" in task:
            text = "hardware"
        elif "Flag object" in task or "Object R" in task:
            text = "textile"
        else:
            text = "fixture"
        return Output(text, 20, 3, 0, 1)

    async def close(self):
        pass


def test_500_requests_preserve_audit_and_accounting(tmp_path):
    app = create_app(
        Settings(db=tmp_path / "load.db", classifier=tmp_path / "absent"), LoadFixture()
    )

    async def run():
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                corpus = list(benchmark_rows(500))
                assert len({item["request"]["prompt"] for item in corpus}) == 500
                semaphore = asyncio.Semaphore(8)

                async def request(item):
                    async with semaphore:
                        response = await client.post(
                            "/v1/completions",
                            json={
                                **item["request"],
                                "verification_mode": "off",
                                "max_output_tokens": 64,
                            },
                        )
                        return response.status_code

                codes = Counter(
                    await asyncio.gather(*(request(item) for item in corpus))
                )
                assert codes == {200: 500}
                totals = (await client.get("/v1/stats")).json()
                assert totals["successful"] == 500
                assert totals["accounting"]["attempts"] == 500
                assert totals["accounting"]["input_tokens"] == 10_000
                assert totals["accounting"]["complete"]

    asyncio.run(run())
