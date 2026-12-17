from dataclasses import dataclass
from inspect import isawaitable
from typing import Any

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
        self._closables: list[Any] = []

    def add_closable(self, resource: Any) -> None:
        """登记与工具共享资源（如 NCBI fetcher），随 registry 一起关闭。"""

        self._closables.append(resource)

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

    async def aclose(self) -> None:
        """Close tools that hold HTTP clients; tools without aclose are skipped."""

        for registration in self._tools.values():
            aclose = getattr(registration.tool, "aclose", None)
            if aclose is None:
                continue
            result: Any = aclose()
            if isawaitable(result):
                await result

        for resource in self._closables:
            aclose = getattr(resource, "aclose", None)
            if aclose is None:
                continue
            result = aclose()
            if isawaitable(result):
                await result
