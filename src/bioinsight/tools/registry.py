from dataclasses import dataclass

from pydantic import BaseModel

from bioinsight.tools.base import AnyTool


@dataclass(frozen=True)
class ToolRegistration:
    name: str
    description: str
    input_model: type[BaseModel]
    tool: AnyTool


class ToolRegistry:
    """Maps stable tool names to validated execution definitions."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolRegistration] = {}

    def register(self, tool: AnyTool) -> ToolRegistration:
        if tool.name in self._tools:
            raise ValueError(f"tool is already registered: {tool.name}")
        registration = ToolRegistration(
            name=tool.name,
            description=tool.description,
            input_model=tool.input_model,
            tool=tool,
        )
        self._tools[tool.name] = registration
        return registration

    def get(self, name: str) -> ToolRegistration:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"unknown tool: {name}") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)
