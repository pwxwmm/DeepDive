"""Typed tool registry used by DeepDive's native agent runtime."""
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: str = ""
    verified: bool | None = None
    summary: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    read_only: bool = False
    destructive: bool = False
    timeout_s: float = 30.0
    handler: Callable[[dict[str, Any]], ToolResult] | None = None


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not spec.name or not spec.description:
            raise ValueError("tool needs a name and description")
        if spec.handler is None or not callable(spec.handler):
            raise ValueError(f"tool {spec.name!r} needs a callable handler")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    @property
    def tools(self) -> MappingProxyType[str, ToolSpec]:
        return MappingProxyType(self._tools)

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
                "read_only": spec.read_only,
                "destructive": spec.destructive,
            }
            for spec in self._tools.values()
        ]

    def execute(self, name: str, arguments: dict[str, Any] | None = None) -> ToolResult:
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult(ok=False, error=f"unknown tool: {name}")
        if not isinstance(arguments or {}, dict):
            return ToolResult(ok=False, error="tool arguments must be an object")
        try:
            result = spec.handler(dict(arguments or {}))  # type: ignore[misc]
        except Exception as exc:
            return ToolResult(ok=False, error=f"{type(exc).__name__}: {str(exc)[:160]}")
        if not isinstance(result, ToolResult):
            return ToolResult(ok=False, error="tool handler returned invalid result")
        return result
