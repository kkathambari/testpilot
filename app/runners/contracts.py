"""Typed deterministic runner contracts (SRS v2.0 Section 2.3 & 4.2).

No arbitrary JavaScript, eval, shell commands, or external URLs are permitted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

LocatorBy = Literal["role", "label", "test_id", "css"]
WebActionName = Literal[
    "navigate",
    "reload",
    "click",
    "fill",
    "clear",
    "select",
    "check",
    "press",
    "wait_for",
    "extract_text",
    "assert_visible",
    "assert_not_visible",
    "assert_text",
    "assert_not_text",
    "assert_url",
    "assert_count",
    "assert_value",
    "assert_network_status",
]

HttpMethodName = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]

ALLOWED_PRESS_KEYS = frozenset({"Enter", "Escape", "Tab", "ArrowDown", "ArrowUp", "Space"})
_VAR_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{0,63}$")
_SENSITIVE_VAR_TOKENS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "cookie",
    "session",
    "bearer",
    "auth",
    "credential",
)

MUTATING_ACTIONS = frozenset({"fill", "select", "check", "clear", "press"})
ASSERTION_ACTIONS = frozenset(
    {
        "assert_visible",
        "assert_not_visible",
        "assert_text",
        "assert_not_text",
        "assert_url",
        "assert_count",
        "assert_value",
        "assert_network_status",
    }
)


def is_sensitive_var_name(name: str) -> bool:
    """Return True if a workflow variable name looks like a credential/secret/token."""
    low = (name or "").strip().lower()
    return any(tok in low for tok in _SENSITIVE_VAR_TOKENS)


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
    http_method: HttpMethodName | None = None
    path_pattern: str | None = Field(default=None, max_length=255)
    expected_status: int | None = Field(default=None, ge=100, le=599)
    var_name: str | None = Field(default=None, max_length=64)
    regex: str | None = Field(default=None, max_length=200)
    timeout_ms: int | None = Field(default=None, ge=500, le=60_000)
    is_mutation: bool = False

    @field_validator("path", "path_pattern")
    @classmethod
    def validate_relative_path(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned.startswith("/") or cleaned.startswith("//") or "://" in cleaned:
            raise ValueError("path must be a relative path starting with a single '/'.")
        return cleaned

    @field_validator("var_name")
    @classmethod
    def validate_var_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not _VAR_NAME_RE.match(cleaned):
            raise ValueError(
                "var_name must start with a letter and contain only letters, digits, or '_'."
            )
        if is_sensitive_var_name(cleaned):
            raise ValueError(
                f"var_name '{cleaned}' is disallowed because sensitive/secret values cannot be extracted into variables."
            )
        return cleaned

    @field_validator("regex")
    @classmethod
    def validate_regex(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        try:
            re.compile(cleaned)
        except re.error as exc:
            raise ValueError(f"Invalid regex pattern: {exc}") from exc
        return cleaned

    @model_validator(mode="after")
    def validate_step_fields(self) -> WebActionStep:
        if self.action == "navigate":
            if not self.path:
                raise ValueError("navigate action requires a relative 'path'.")
        elif self.action == "assert_url":
            if not self.expected and not self.path:
                raise ValueError("assert_url requires 'expected' substring or 'path'.")
        elif self.action == "assert_network_status":
            if not self.path_pattern and not self.path:
                raise ValueError(
                    "assert_network_status requires 'path_pattern' (or 'path') to identify the target request."
                )
            if self.expected_status is None:
                raise ValueError("assert_network_status requires 'expected_status' (100-599).")
            if self.http_method is None:
                raise ValueError("assert_network_status requires 'http_method'.")
        elif self.action == "press":
            key = (self.value or "").strip()
            if key not in ALLOWED_PRESS_KEYS:
                allowed = ", ".join(sorted(ALLOWED_PRESS_KEYS))
                raise ValueError(f"press action 'value' must be one of: {allowed}.")
        elif self.action in {
            "click",
            "fill",
            "clear",
            "select",
            "check",
            "wait_for",
            "extract_text",
            "assert_visible",
            "assert_not_visible",
            "assert_text",
            "assert_not_text",
            "assert_count",
            "assert_value",
        }:
            if self.locator is None:
                raise ValueError(f"'{self.action}' action requires a typed locator.")
        if self.action == "fill" and self.value is None and not self.secret_ref:
            raise ValueError("fill action requires 'value' or 'secret_ref'.")
        if self.action == "extract_text" and not self.var_name:
            raise ValueError("extract_text action requires 'var_name'.")
        if (
            self.action in {"assert_text", "assert_not_text", "assert_value"}
            and self.expected is None
        ):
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
    current_url: str = ""
    timestamp_utc: str = ""
    network_meta: dict[str, Any] | None = None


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
        *(
            ["        vars_store: dict[str, str] = {}"]
            if any(s.action == "extract_text" for s in plan.steps)
            else []
        ),
    ]
    for step in plan.steps:
        if step.action == "navigate":
            lines.append(f"        page.goto(BASE_URL + {step.path!r})")
        elif step.action == "reload":
            lines.append('        page.reload(wait_until="load")')
        elif step.action == "click" and step.locator:
            lines.append(f"        {_render_locator_py(step.locator)}.click()")
        elif step.action == "fill" and step.locator:
            val_expr = (
                f"os.environ[{step.secret_ref!r}]" if step.secret_ref else repr(step.value or "")
            )
            lines.append(f"        {_render_locator_py(step.locator)}.fill({val_expr})")
        elif step.action == "clear" and step.locator:
            lines.append(f"        {_render_locator_py(step.locator)}.clear()")
        elif step.action == "select" and step.locator:
            lines.append(
                f"        {_render_locator_py(step.locator)}.select_option({step.value!r})"
            )
        elif step.action == "check" and step.locator:
            lines.append(f"        {_render_locator_py(step.locator)}.check()")
        elif step.action == "press":
            if step.locator:
                lines.append(f"        {_render_locator_py(step.locator)}.press({step.value!r})")
            else:
                lines.append(f"        page.keyboard.press({step.value!r})")
        elif step.action == "wait_for" and step.locator:
            lines.append(f'        {_render_locator_py(step.locator)}.wait_for(state="visible")')
        elif step.action == "extract_text" and step.locator:
            lines.append(
                f"        vars_store[{step.var_name!r}] = {_render_locator_py(step.locator)}.inner_text().strip()"
            )
        elif step.action == "assert_visible" and step.locator:
            lines.append(f"        expect({_render_locator_py(step.locator)}).to_be_visible()")
        elif step.action == "assert_not_visible" and step.locator:
            lines.append(f"        expect({_render_locator_py(step.locator)}).to_be_hidden()")
        elif step.action == "assert_text" and step.locator:
            lines.append(
                f"        expect({_render_locator_py(step.locator)}).to_contain_text({step.expected!r})"
            )
        elif step.action == "assert_not_text" and step.locator:
            lines.append(
                f"        expect({_render_locator_py(step.locator)}).not_to_contain_text({step.expected!r})"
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
        elif step.action == "assert_network_status":
            pat = step.path_pattern or step.path or ""
            lines.append(
                f"        # Verify {step.http_method} matching {pat!r} returned HTTP {step.expected_status}"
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
