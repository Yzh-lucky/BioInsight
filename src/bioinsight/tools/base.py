from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from bioinsight.domain.models import ToolResult


class ToolContext(BaseModel):
    """Execution metadata passed to every tool invocation."""

    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(min_length=1)
    session_id: str | None = None
    task_id: str | None = None
    step: int = Field(default=0, ge=0)


@runtime_checkable
class BaseTool[InputT: BaseModel, OutputT](Protocol):
    """Protocol implemented by all executable tools."""

    name: str
    description: str
    input_model: type[InputT]

    async def run(
        self,
        arguments: InputT,
        context: ToolContext,
    ) -> ToolResult[OutputT]: ...


type AnyTool = BaseTool[Any, Any]

__all__ = ["AnyTool", "BaseTool", "ToolContext", "ToolResult"]
