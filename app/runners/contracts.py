"""Typed deterministic runner contracts (SRS v2.0 Section 2.3 & 4.2).

No arbitrary JavaScript, eval, shell commands, or external URLs are permitted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

LocatorBy = Literal["role", "label", "test_id", "css"]
WebActionName = Literal[
    "navigate",
    "click",
    "fill",
    "select",
    "check",
    "wait_for",
    "assert_visible",
    "assert_text",
    "assert_url",
    "assert_count",
    "assert_value",
]

MUTATING_ACTIONS = frozenset({"fill", "select", "check"})
ASSERTION_ACTIONS = frozenset(
    {"assert_visible", "assert_text", "assert_url", "assert_count", "assert_value"}
)


class LocatorSpec(BaseModel):
    by: LocatorBy
    value: str = Field(min_length=1, max_length=255)
    role: str | None = Field(default=None, max_length=64)
    exact: bool = False

    @model_validator(mode="after")
    def validate_role(self) -> LocatorSpec:
        if self.by == "role" and not (self.role and self.role.strip()):
            raise ValueError("role is required when locator.by == 'role'.")
        return self


class WebActionStep(BaseModel):
    action: WebActionName
    path: str | None = Field(default=None, max_length=500)
    locator: LocatorSpec | None = None
    value: str | None = Field(default=None, max_length=1000)
    secret_ref: str | None = Field(default=None, max_length=120)
    expected: str | None = Field(default=None, max_length=1000)
    expected_count: int | None = Field(default=None, ge=0, le=1000)
    timeout_ms: int | None = Field(default=None, ge=500, le=60_000)
    is_mutation: bool = False

    @field_validator("path")
    @classmethod
    def validate_relative_path(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned.startswith("/") or cleaned.startswith("//") or "://" in cleaned:
            raise ValueError("path must be a relative path starting with a single '/'.")
        return cleaned

    @model_validator(mode="after")
    def validate_step_fields(self) -> WebActionStep:
        if self.action == "navigate":
            if not self.path:
                raise ValueError("navigate action requires a relative 'path'.")
        elif self.action == "assert_url":
            if not self.expected and not self.path:
                raise ValueError("assert_url requires 'expected' substring or 'path'.")
        elif self.action in {
            "click",
            "fill",
            "select",
            "check",
            "wait_for",
            "assert_visible",
            "assert_text",
            "assert_count",
            "assert_value",
        }:
            if self.locator is None:
                raise ValueError(f"'{self.action}' action requires a typed locator.")
        if self.action == "fill" and self.value is None and not self.secret_ref:
            raise ValueError("fill action requires 'value' or 'secret_ref'.")
        if self.action in {"assert_text", "assert_value"} and self.expected is None:
            raise ValueError(f"'{self.action}' requires an explicit 'expected' string.")
        if self.action == "assert_count" and self.expected_count is None:
            raise ValueError("assert_count requires 'expected_count'.")
        return self


class ActionPlan(BaseModel):
    schema_version: Literal[1] = 1
    adapter: Literal["web"] = "web"
    name: str = Field(min_length=2, max_length=200)
    steps: list[WebActionStep] = Field(min_length=1, max_length=50)
    allow_mutations: bool = False

    def has_mutating_steps(self) -> bool:
        return any(s.is_mutation or s.action in MUTATING_ACTIONS for s in self.steps)


@dataclass
class StepExecutionResult:
    step_index: int
    action: str
    status: str  # "pass" | "fail" | "blocked" | "skipped"
    actual: str = ""
    expected: str = ""
    error_category: str = ""  # "assertion" | "locator" | "scope" | "timeout" | "network" | "runner"
    duration_ms: int = 0
    screenshot_bytes: bytes | None = None


@dataclass
class ConsoleOrNetworkEvent:
    kind: str  # "console_error" | "page_error" | "network_error"
    message: str
    route: str = ""
    status_code: int | None = None


@dataclass
class WorkflowRunResult:
    outcome: str  # "pass" | "fail" | "blocked" | "canceled"
    summary: str
    step_results: list[StepExecutionResult] = field(default_factory=list)
    events: list[ConsoleOrNetworkEvent] = field(default_factory=list)
    final_url: str = ""
    final_title: str = ""


def _render_locator_py(loc: LocatorSpec) -> str:
    if loc.by == "role":
        return f'page.get_by_role("{loc.role}", name={loc.value!r}, exact={loc.exact!r})'
    if loc.by == "label":
        return f"page.get_by_label({loc.value!r}, exact={loc.exact!r})"
    if loc.by == "test_id":
        return f"page.get_by_test_id({loc.value!r})"
    return f"page.locator({loc.value!r})"


def export_playwright_python(plan: ActionPlan, *, base_url_placeholder: str = "<BASE_URL>") -> str:
    """Export a review-only, readable Playwright Python script (never auto-executed by TestPilot)."""
    lines = [
        '"""REVIEW-ONLY Playwright export generated by TestPilot AI (Phase 2).',
        "Status: UNVERIFIED outside TestPilot. Review locators, scope, and test data before running.",
        '"""',
        *(["import os"] if any(s.secret_ref for s in plan.steps) else []),
        "from playwright.sync_api import sync_playwright, expect",
        "",
        f"BASE_URL = {base_url_placeholder!r}",
        "",
        "def run_workflow() -> None:",
        "    with sync_playwright() as p:",
        "        browser = p.chromium.launch(headless=False)",
        "        context = browser.new_context()",
        "        page = context.new_page()",
    ]
    for step in plan.steps:
        if step.action == "navigate":
            lines.append(f"        page.goto(BASE_URL + {step.path!r})")
        elif step.action == "click" and step.locator:
            lines.append(f"        {_render_locator_py(step.locator)}.click()")
        elif step.action == "fill" and step.locator:
            val_expr = (
                f"os.environ[{step.secret_ref!r}]" if step.secret_ref else repr(step.value or "")
            )
            lines.append(f"        {_render_locator_py(step.locator)}.fill({val_expr})")
        elif step.action == "select" and step.locator:
            lines.append(
                f"        {_render_locator_py(step.locator)}.select_option({step.value!r})"
            )
        elif step.action == "check" and step.locator:
            lines.append(f"        {_render_locator_py(step.locator)}.check()")
        elif step.action == "wait_for" and step.locator:
            lines.append(f'        {_render_locator_py(step.locator)}.wait_for(state="visible")')
        elif step.action == "assert_visible" and step.locator:
            lines.append(f"        expect({_render_locator_py(step.locator)}).to_be_visible()")
        elif step.action == "assert_text" and step.locator:
            lines.append(
                f"        expect({_render_locator_py(step.locator)}).to_contain_text({step.expected!r})"
            )
        elif step.action == "assert_url":
            target = step.expected or step.path or ""
            lines.append(f"        assert {target!r} in page.url")
        elif step.action == "assert_count" and step.locator:
            lines.append(
                f"        expect({_render_locator_py(step.locator)}).to_have_count({step.expected_count})"
            )
        elif step.action == "assert_value" and step.locator:
            lines.append(
                f"        expect({_render_locator_py(step.locator)}).to_have_value({step.expected!r})"
            )
    lines.extend(
        [
            "        context.close()",
            "        browser.close()",
            "",
            'if __name__ == "__main__":',
            "    run_workflow()",
        ]
    )
    return "\n".join(lines) + "\n"


def to_canonical_plan_dict(plan: ActionPlan) -> dict[str, Any]:
    return plan.model_dump(mode="json")
