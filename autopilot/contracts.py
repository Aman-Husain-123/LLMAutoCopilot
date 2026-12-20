from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from autopilot.settings import Policy


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8192)


class Completion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=65536)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)
    images: list[str] = Field(default_factory=list, max_length=4)
    task_type: Literal[
        "extraction", "classification", "qa", "summarization", "reasoning", "creative"
    ]
    required_fields: list[str] = Field(default_factory=list, max_length=30)
    labels: list[str] = Field(default_factory=list, max_length=30)
    verification_mode: Literal["background", "strict", "off"] = "strict"
    max_output_tokens: int = Field(default=256, ge=1, le=8192, strict=True)
    timeout_seconds: int = Field(default=120, ge=1, le=300, strict=True)

    @field_validator("prompt")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Prompt cannot be blank")
        return value

    @field_validator("images")
    @classmethod
    def valid_images(cls, values):
        allowed = (
            "data:image/png;base64,",
            "data:image/jpeg;base64,",
            "data:image/jpg;base64,",
            "data:image/webp;base64,",
            "data:image/gif;base64,",
        )
        for item in values:
            if not isinstance(item, str) or not item.startswith(allowed):
                raise ValueError(
                    "Images must be base64 data URLs (png, jpeg, webp, or gif)"
                )
        return values

    @model_validator(mode="after")
    def required_options(self):
        for task, options in (
            ("extraction", self.required_fields),
            ("classification", self.labels),
        ):
            if bool(options) != (self.task_type == task):
                raise ValueError(
                    f"Supply options only for {task} and always for that task"
                )
            if len(set(options)) != len(options) or any(
                not item.strip() or item != item.strip() or len(item) > 80
                for item in options
            ):
                raise ValueError(
                    "Options must be unique nonblank strings of at most 80 characters"
                )
        return self


class UpdatePolicy(BaseModel):
    expected_version: int = Field(ge=1)
    config: Policy


class ShadowReplay(BaseModel):
    candidate_config: Policy
    limit: int = Field(default=25, ge=1, le=200)
    task_type: Literal[
        "extraction", "classification", "qa", "summarization", "reasoning", "creative"
    ] | None = None


class Feedback(BaseModel):
    request_id: str
    suggested_tier: Literal["simple", "moderate", "complex"] | None = None
    minimum_model: str | None = None
    reviewer: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=3, max_length=1000)
    approved: bool = False

    @model_validator(mode="after")
    def has_label(self):
        if not (self.suggested_tier or self.minimum_model):
            raise ValueError("Supply a proposed tier or a minimum model")
        return self


class ApiError(Exception):
    def __init__(self, status, code, message, retryable=False, request_id=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retryable = retryable
        self.request_id = request_id
