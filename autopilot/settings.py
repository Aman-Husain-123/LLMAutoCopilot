import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, model_validator

TASKS = ("extraction", "classification", "qa", "summarization", "reasoning", "creative")
TIERS = ("simple", "moderate", "complex")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/-]{0,99}$")
    provider: Literal["ollama", "openai"] | None = None
    context: int = Field(ge=1024, le=131072)
    rank: int = Field(ge=1)
    tasks: list[str] = Field(default_factory=lambda: list(TASKS))
    estimated_seconds: float | None = Field(default=None, gt=0)
    input_usd_per_million: float | None = Field(default=None, ge=0, le=10_000)
    output_usd_per_million: float | None = Field(default=None, ge=0, le=10_000)
    enabled: bool = True
    reasoning_effort: (
        Literal["none", "low", "medium", "high", "xhigh", "max"] | None
    ) = None


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference_model: str
    judge_model: str | None = None
    models: list[Model] = Field(min_length=1, max_length=30)
    routes: dict[str, list[str]]
    minimum_confidence: float = Field(ge=0, le=1)
    sample_rate: float = Field(ge=0, le=1)
    adaptive_sampling: bool = False
    adaptive_min_rate: float | None = Field(default=None, ge=0, le=1)
    adaptive_max_rate: float | None = Field(default=None, ge=0, le=1)
    judge_threshold: int = Field(default=4, ge=1, le=5)
    device_hour_usd: float | None = Field(default=None, ge=0, le=1_000_000)

    @model_validator(mode="after")
    def check_routes(self):
        models = {model.id: model for model in self.models}
        ref = models.get(self.reference_model)
        if len(models) != len(self.models) or not ref or not ref.enabled:
            raise ValueError(
                "Model IDs must be unique and the reference must be enabled"
            )
        if self.judge_model is not None:
            judge = models.get(self.judge_model)
            if not judge or not judge.enabled:
                raise ValueError("judge_model must reference an enabled model")
        if (
            self.adaptive_min_rate is not None
            and self.adaptive_max_rate is not None
            and self.adaptive_min_rate > self.adaptive_max_rate
        ):
            raise ValueError("adaptive_min_rate cannot exceed adaptive_max_rate")
        if set(self.routes) != set(TIERS):
            raise ValueError("Configure all three complexity tiers")
        for model in self.models:
            if not model.tasks or set(model.tasks) - set(TASKS):
                raise ValueError("Each model must declare supported task types")
        for route in self.routes.values():
            if (
                not route
                or len(set(route)) != len(route)
                or any(i not in models for i in route)
            ):
                raise ValueError("Routes must contain unique registry model IDs")
            if not any(models[i].enabled for i in route):
                raise ValueError("Each tier needs an enabled model")
        return self


@dataclass(frozen=True)
class Settings:
    db: Path = Path("data/autopilot.db")
    config: Path = Path("config/routing.yaml")
    classifier: Path = Path("data/classifier.joblib")
    ollama: str = "http://127.0.0.1:11434"
    store: bool = False
    ttl: int = 86400
    max_queue: int = 64
    provider: str = "ollama"
    openai_api_key: str = field(default="", repr=False)
    openai_base_url: str = "https://api.openai.com/v1"
    max_concurrency: int = 1
    models_cache_ttl: float = 60.0
    api_key: str = field(default="", repr=False)
    response_cache_ttl: int = 0
    daily_budget_usd: float | None = None
    admin_api_key: str = field(default="", repr=False)
    rate_limit_per_minute: int = 0

    def __post_init__(self):
        if self.provider not in {"ollama", "openai"}:
            raise ValueError("LLM_PROVIDER must be ollama or openai")
        if self.provider == "openai" and not self.openai_api_key.strip():
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        if self.max_concurrency < 1:
            raise ValueError("MAX_CONCURRENCY must be at least 1")
        if self.models_cache_ttl < 0:
            raise ValueError("MODELS_CACHE_TTL_SECONDS must be non-negative")
        if self.response_cache_ttl < 0:
            raise ValueError("RESPONSE_CACHE_TTL_SECONDS must be non-negative")
        if self.daily_budget_usd is not None and self.daily_budget_usd < 0:
            raise ValueError("DAILY_BUDGET_USD must be non-negative")

    @classmethod
    def from_env(cls):
        load_dotenv()
        provider = os.getenv("LLM_PROVIDER", "ollama").strip().lower()
        default_concurrency = "8" if provider == "openai" else "1"
        raw_budget = (os.getenv("DAILY_BUDGET_USD") or "").strip()
        return cls(
            Path(os.getenv("DATABASE_PATH", "data/autopilot.db")),
            Path(
                os.getenv("ROUTING_CONFIG_PATH")
                or (
                    "config/routing.openai.yaml"
                    if provider == "openai"
                    else "config/routing.yaml"
                )
            ),
            Path(os.getenv("CLASSIFIER_PATH", "data/classifier.joblib")),
            os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
            os.getenv("STORE_CONTENT", "false").lower() == "true",
            max(1, int(os.getenv("CONTENT_TTL_SECONDS", "86400"))),
            max(1, int(os.getenv("MAX_QUEUE", "64"))),
            provider,
            os.getenv("OPENAI_API_KEY", "").strip(),
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            max(1, int(os.getenv("MAX_CONCURRENCY") or default_concurrency)),
            max(0.0, float(os.getenv("MODELS_CACHE_TTL_SECONDS") or "60")),
            os.getenv("AUTOPILOT_API_KEY", "").strip(),
            max(0, int(os.getenv("RESPONSE_CACHE_TTL_SECONDS") or "0")),
            float(raw_budget) if raw_budget else None,
            os.getenv("AUTOPILOT_ADMIN_KEY", "").strip(),
            max(0, int(os.getenv("RATE_LIMIT_PER_MINUTE") or "0")),
        )

    def seed(self):
        return Policy.model_validate(yaml.safe_load(self.config.read_text()))
