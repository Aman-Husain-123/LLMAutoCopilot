import asyncio
from dataclasses import dataclass

import httpx

from autopilot.contracts import ApiError


@dataclass(frozen=True)
class Output:
    text: str
    input_tokens: int | None
    output_tokens: int | None
    load_ms: float | None
    provider_ms: float | None


class Ollama:
    name = "ollama"

    def __init__(self, url):
        self.client = httpx.AsyncClient(base_url=url.rstrip("/"), trust_env=False)

    async def installed(self):
        try:
            response = await self.client.get("/api/tags", timeout=4)
            response.raise_for_status()
            return {model["name"]: model for model in response.json()["models"]}
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
            raise ApiError(
                503,
                "ollama_unavailable",
                "Could not read the local Ollama registry.",
                True,
            ) from exc

    async def send_request(self, model, messages, max_tokens, seconds, schema=None):
        if seconds <= 0:
            raise ApiError(504, "deadline", "Inference deadline reached.", True)
        body = {
            "model": model.id,
            "messages": messages,
            "stream": False,
            "think": False,
            "options": {
                "temperature": 0,
                "num_ctx": model.context,
                "num_predict": max_tokens,
            },
        }
        if schema is not None:
            body["format"] = schema
        try:
            async with asyncio.timeout(seconds):
                response = await self.client.post(
                    "/api/chat", json=body, timeout=seconds
                )
                response.raise_for_status()
                data = response.json()
                answer = data["message"]["content"]
                if (
                    data.get("done") is not True
                    or not isinstance(answer, str)
                    or not answer.strip()
                ):
                    raise ValueError("Invalid completion")
                return Output(
                    answer,
                    data.get("prompt_eval_count"),
                    data.get("eval_count"),
                    nanos_to_ms(data.get("load_duration")),
                    nanos_to_ms(data.get("total_duration")),
                )
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ApiError(
                504, "deadline", "Local inference exceeded its deadline.", True
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise ApiError(
                503 if status == 404 else 502,
                "model_error",
                f"Local Ollama returned HTTP {status}.",
                status >= 500,
            ) from exc
        except httpx.HTTPError as exc:
            raise ApiError(
                503, "ollama_unavailable", "Local inference is unavailable.", True
            ) from exc
        except (KeyError, ValueError, TypeError) as exc:
            raise ApiError(
                502, "invalid_provider_response", "Invalid response from local Ollama."
            ) from exc

    async def close(self):
        await self.client.aclose()


class OpenAI:
    name = "openai"

    def __init__(self, api_key, url="https://api.openai.com/v1"):
        if not api_key.strip():
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        self.client = httpx.AsyncClient(
            base_url=url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            trust_env=False,
        )

    async def _request(self, method, path, seconds, **kwargs):
        if seconds <= 0:
            raise ApiError(504, "deadline", "Inference deadline reached.", True)
        try:
            async with asyncio.timeout(seconds):
                response = await self.client.request(
                    method, path, timeout=seconds, **kwargs
                )
                response.raise_for_status()
                return response.json()
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ApiError(
                504, "deadline", "OpenAI request exceeded its deadline.", True
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            # Never expose upstream bodies: they may echo request contents or credentials.
            if status in {401, 403}:
                error = ApiError(
                    503,
                    "openai_authentication",
                    "Check the server's OpenAI API key and project permissions.",
                )
            elif status == 429:
                error = ApiError(
                    429,
                    "openai_rate_limit",
                    "OpenAI rate limit or quota exceeded.",
                    True,
                )
            else:
                error = ApiError(
                    502, "model_error", f"OpenAI returned HTTP {status}.", status >= 500
                )
            raise error from exc
        except httpx.HTTPError as exc:
            raise ApiError(
                503, "openai_unavailable", "OpenAI is unavailable.", True
            ) from exc
        except ValueError as exc:
            raise ApiError(
                502, "invalid_provider_response", "Invalid JSON from OpenAI."
            ) from exc

    async def installed(self):
        data = await self._request("GET", "models", 4)
        try:
            return {model["id"]: {"details": model} for model in data["data"]}
        except (KeyError, TypeError) as exc:
            raise ApiError(
                502, "invalid_provider_response", "Invalid model registry from OpenAI."
            ) from exc

    async def send_request(self, model, messages, max_tokens, seconds, schema=None):
        formatted_input = []
        for msg in messages:
            images = msg.get("images")
            if images:
                formatted_input.append(
                    {
                        "role": msg["role"],
                        "content": [
                            {"type": "input_text", "text": msg["content"]},
                            *[
                                {
                                    "type": "input_image",
                                    "image_url": url,
                                    "detail": "low",
                                }
                                for url in images
                            ],
                        ],
                    }
                )
            else:
                formatted_input.append({"role": msg["role"], "content": msg["content"]})
        body = {
            "model": model.id,
            "input": formatted_input,
            "max_output_tokens": max_tokens,
            "stream": False,
            "store": False,
        }
        if model.reasoning_effort is not None:
            body["reasoning"] = {"effort": model.reasoning_effort}
        if schema is not None:
            body["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": "task_output",
                    "strict": True,
                    "schema": schema,
                }
            }
        data = await self._request("POST", "responses", seconds, json=body)
        try:
            if data["status"] != "completed":
                reason = (data.get("incomplete_details") or {}).get("reason")
                if data["status"] == "incomplete" and reason == "max_output_tokens":
                    raise ApiError(
                        502,
                        "invalid_provider_response",
                        "OpenAI stopped at max_output_tokens (reasoning models share this budget). Increase max_output_tokens (up to 8192).",
                    )
                raise ValueError("Incomplete completion")
            answer = "".join(
                part["text"]
                for item in data["output"]
                if item.get("type") == "message"
                for part in item["content"]
                if part.get("type") == "output_text"
            )
            if not answer.strip():
                raise ValueError("Empty completion or refusal")
            usage = data.get("usage") or {}
            return Output(
                answer,
                usage.get("input_tokens"),
                usage.get("output_tokens"),
                None,
                None,
            )
        except ApiError:
            raise
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ApiError(
                502,
                "invalid_provider_response",
                "OpenAI returned an incomplete or invalid text response.",
            ) from exc

    async def close(self):
        await self.client.aclose()


class MultiProvider:
    def __init__(self, default_name, providers):
        if default_name not in providers:
            raise ValueError("default_name must be present in providers")
        self.name = default_name
        self.providers = dict(providers)

    async def installed(self):
        merged = {}
        last_error = None
        for name, adapter in self.providers.items():
            try:
                found = await adapter.installed()
                for model_id, info in found.items():
                    merged[model_id] = dict(info) | {"provider": name}
            except ApiError as exc:
                last_error = exc
        if not merged and last_error is not None:
            raise last_error
        return merged

    async def send_request(self, model, messages, max_tokens, seconds, schema=None):
        target_name = getattr(model, "provider", None) or self.name
        adapter = self.providers.get(target_name)
        if adapter is None:
            raise ApiError(
                503,
                "provider_unavailable",
                f"Provider '{target_name}' is not configured.",
            )
        return await adapter.send_request(model, messages, max_tokens, seconds, schema)

    async def close(self):
        for adapter in self.providers.values():
            await adapter.close()


def create_provider(settings):
    if settings.provider == "openai":
        return OpenAI(settings.openai_api_key, settings.openai_base_url)
    return Ollama(settings.ollama)


def nanos_to_ms(value):
    return value / 1_000_000 if isinstance(value, (float, int)) and value >= 0 else None
