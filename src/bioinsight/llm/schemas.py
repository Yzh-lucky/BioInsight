from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class LLMMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1)


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)


class LLMResult[ContentT](BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: ContentT
    model: str = Field(min_length=1)
    request_id: str | None = None
    usage: TokenUsage
    latency_ms: float = Field(ge=0)
