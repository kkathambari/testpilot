"""Runner adapter interfaces reserved for Phase 3 (Web/API) and Phase 4 (Android).

No arbitrary AI-generated code is ever executed inside TestPilot AI.
Phase 1 ships interfaces only; execution endpoints remain gated behind capability flags.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class RunnerOutcome:
    status: str
    error_code: str = ""
    summary: str = ""
    step_results: list[dict[str, Any]] = field(default_factory=list)
    evidence_refs: list[str] = field(default_factory=list)


class RunnerAdapter(Protocol):
    adapter_name: str

    def is_available(self) -> tuple[bool, str]: ...

    def validate_plan(self, plan_json: dict[str, Any]) -> list[str]: ...

    def execute_plan(self, plan_json: dict[str, Any], context: dict[str, Any]) -> RunnerOutcome: ...
