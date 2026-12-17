from typing import Any, Self

from pydantic import Field, model_validator

from bioinsight.agent.intent import ParsedIntent
from bioinsight.agent.prompts import build_planner_messages, build_query_repair_messages
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.models import DomainModel
from bioinsight.llm.gateway import LLMGateway
from bioinsight.tools.registry import ToolRegistry


class PlannedStep(DomainModel):
    """One planner output step with explicit execution semantics."""

    step_id: str = Field(min_length=1)
    tool_name: str = Field(min_length=1)
    args: dict[str, Any]
    depends_on: list[str] = Field(default_factory=list)
    purpose: str = Field(min_length=1)


class ExecutionPlan(DomainModel):
    """Validated plan returned by the planner."""

    steps: list[PlannedStep] = Field(default_factory=list)
    clarification_needed: str | None = None

    @model_validator(mode="after")
    def validate_dependencies(self) -> Self:
        seen: set[str] = set()
        for step in self.steps:
            if step.step_id in seen:
                raise ValueError(f"duplicate step_id: {step.step_id}")
            unknown_dependencies = [value for value in step.depends_on if value not in seen]
            if unknown_dependencies:
                names = ", ".join(unknown_dependencies)
                raise ValueError(
                    f"step {step.step_id} depends on unknown or later step(s): {names}"
                )
            seen.add(step.step_id)
        return self


class BroadenQuery(DomainModel):
    """Widened PubMed query produced when the first search returns nothing."""

    query: str = Field(min_length=1)


class Planner:
    """Builds a plan constrained to tools registered in the runtime."""

    def __init__(self, gateway: LLMGateway, registry: ToolRegistry) -> None:
        self.gateway = gateway
        self.registry = registry

    async def create_plan(self, *, task_id: str, intent: ParsedIntent) -> ExecutionPlan:
        if intent.clarification_needed is not None:
            return ExecutionPlan(clarification_needed=intent.clarification_needed)

        tool_catalog = self._tool_catalog()
        messages = build_planner_messages(
            intent=intent.model_dump(mode="json"),
            tool_catalog=tool_catalog,
        )
        result = await self.gateway.generate_json(
            task_id=task_id,
            messages=messages,
            response_model=ExecutionPlan,
        )
        self._validate_tool_names(result.content)
        return result.content

    async def broaden_query(self, *, task_id: str, query: str) -> str:
        """检索为空时把检索式放宽一次，仍然由模型决定具体写法。"""

        result = await self.gateway.generate_json(
            task_id=task_id,
            messages=build_query_repair_messages(query=query),
            response_model=BroadenQuery,
        )
        return result.content.query.strip()

    def _tool_catalog(self) -> list[dict[str, Any]]:
        return [
            {
                "name": registration.name,
                "description": registration.description,
                "input_schema": registration.input_model.model_json_schema(),
            }
            for registration in (self.registry.get(name) for name in self.registry.names())
        ]

    def _validate_tool_names(self, plan: ExecutionPlan) -> None:
        allowed = set(self.registry.names())
        unknown_tools = sorted(
            {step.tool_name for step in plan.steps if step.tool_name not in allowed}
        )
        if unknown_tools:
            raise BioInsightError(
                ErrorCode.INVALID_MODEL_OUTPUT,
                "planner selected one or more unregistered tools",
                details={"unknown_tools": unknown_tools},
            )