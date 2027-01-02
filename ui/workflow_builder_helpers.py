"""Pure helper logic for the No-JSON Visual Workflow Builder (ui/pages/9_Workflows.py).

Keeps step manipulation, element-to-locator mapping, and ActionPlan schema validation
independently unit-testable without running a Streamlit server.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.runners.contracts import ALLOWED_PRESS_KEYS, MUTATING_ACTIONS, ActionPlan
from pydantic import ValidationError as PydanticValidationError

ACTION_LABELS: dict[str, str] = {
    "navigate": "Navigate to path",
    "reload": "Reload current page",
    "click": "Click element",
    "fill": "Fill text input",
    "clear": "Clear text input",
    "select": "Select dropdown option",
    "check": "Check checkbox",
    "press": "Press key (allowlisted)",
    "wait_for": "Wait for element visible",
    "extract_text": "Extract text into variable",
    "assert_visible": "Assert element visible",
    "assert_not_visible": "Assert element NOT visible",
    "assert_text": "Assert element contains text",
    "assert_not_text": "Assert element does NOT contain text",
    "assert_url": "Assert URL contains",
    "assert_count": "Assert element count",
    "assert_value": "Assert input value",
    "assert_network_status": "Assert HTTP response status",
}

SUPPORTED_WEB_ACTIONS: list[str] = list(ACTION_LABELS.keys())
SUPPORTED_HTTP_METHODS: list[str] = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
SUPPORTED_LOCATOR_STRATEGIES: list[str] = ["label", "role", "test_id", "css"]
SUPPORTED_PRESS_KEYS: list[str] = sorted(ALLOWED_PRESS_KEYS)

LOCATOR_ACTIONS = frozenset(
    {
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
    }
)


def default_step(action: str = "navigate") -> dict[str, Any]:
    """Return a clean minimal step dict for the chosen action."""
    if action == "navigate":
        return {"action": "navigate", "path": "/"}
    if action == "reload":
        return {"action": "reload"}
    if action == "assert_url":
        return {"action": "assert_url", "expected": "/"}
    if action == "assert_network_status":
        return {
            "action": "assert_network_status",
            "http_method": "POST",
            "path_pattern": "/",
            "expected_status": 200,
        }
    if action == "press":
        return {"action": "press", "value": "Enter", "is_mutation": True}
    step: dict[str, Any] = {
        "action": action,
        "locator": {"by": "label", "value": "", "exact": False},
    }
    if action == "fill":
        step["value"] = ""
        step["is_mutation"] = True
    elif action == "select":
        step["value"] = ""
        step["is_mutation"] = True
    elif action in {"clear", "check"}:
        step["is_mutation"] = True
    elif action == "extract_text":
        step["var_name"] = "captured_value"
    elif action in {"assert_text", "assert_not_text", "assert_value"}:
        step["expected"] = ""
    elif action == "assert_count":
        step["expected_count"] = 1
    return step


def step_add(steps: list[dict[str, Any]], action: str = "navigate") -> list[dict[str, Any]]:
    out = deepcopy(steps)
    out.append(default_step(action))
    return out


def step_remove(steps: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    out = deepcopy(steps)
    if 0 <= index < len(out):
        out.pop(index)
    return out


def step_duplicate(steps: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    out = deepcopy(steps)
    if 0 <= index < len(out):
        out.insert(index + 1, deepcopy(out[index]))
    return out


def step_move_up(steps: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    out = deepcopy(steps)
    if 1 <= index < len(out):
        out[index - 1], out[index] = out[index], out[index - 1]
    return out


def step_move_down(steps: list[dict[str, Any]], index: int) -> list[dict[str, Any]]:
    out = deepcopy(steps)
    if 0 <= index < len(out) - 1:
        out[index], out[index + 1] = out[index + 1], out[index]
    return out


def sanitize_step_for_plan(step: dict[str, Any]) -> dict[str, Any]:
    """Drop blank optional keys so ActionPlan Pydantic validation reports real issues cleanly."""
    action = str(step.get("action") or "navigate")
    cleaned: dict[str, Any] = {"action": action}
    if action == "navigate":
        cleaned["path"] = str(step.get("path") or "").strip()
    elif action == "reload":
        pass
    elif action == "assert_url":
        if step.get("expected"):
            cleaned["expected"] = str(step["expected"]).strip()
        if step.get("path"):
            cleaned["path"] = str(step["path"]).strip()
    elif action == "assert_network_status":
        cleaned["http_method"] = str(step.get("http_method") or "GET").upper()
        cleaned["path_pattern"] = str(step.get("path_pattern") or "").strip()
        cleaned["expected_status"] = int(step.get("expected_status") or 200)
    elif action == "press":
        cleaned["value"] = str(step.get("value") or "Enter").strip()
        loc = step.get("locator")
        if isinstance(loc, dict) and str(loc.get("value") or "").strip():
            cleaned["locator"] = loc
        cleaned["is_mutation"] = True
    else:
        loc = step.get("locator")
        if isinstance(loc, dict):
            loc_clean: dict[str, Any] = {
                "by": str(loc.get("by") or "label"),
                "value": str(loc.get("value") or "").strip(),
                "exact": bool(loc.get("exact", False)),
            }
            if loc_clean["by"] == "role":
                loc_clean["role"] = str(loc.get("role") or "button").strip()
            cleaned["locator"] = loc_clean
        if action == "fill":
            if str(step.get("secret_ref") or "").strip():
                cleaned["secret_ref"] = str(step["secret_ref"]).strip()
            else:
                cleaned["value"] = str(step.get("value") or "")
        elif action == "select":
            cleaned["value"] = str(step.get("value") or "")
        elif action == "extract_text":
            cleaned["var_name"] = str(step.get("var_name") or "").strip()
            if str(step.get("regex") or "").strip():
                cleaned["regex"] = str(step["regex"]).strip()
        elif action in {"assert_text", "assert_not_text", "assert_value"}:
            cleaned["expected"] = str(step.get("expected") or "")
        elif action == "assert_count":
            cleaned["expected_count"] = int(step.get("expected_count") or 0)
        if step.get("is_mutation") or action in MUTATING_ACTIONS:
            cleaned["is_mutation"] = True
    if step.get("timeout_ms"):
        cleaned["timeout_ms"] = int(step["timeout_ms"])
    return cleaned


def build_plan_from_steps(
    *,
    name: str,
    steps: list[dict[str, Any]],
    allow_mutations: bool | None = None,
) -> dict[str, Any]:
    cleaned_steps = [sanitize_step_for_plan(s) for s in steps]
    has_mut = any(
        bool(s.get("is_mutation")) or str(s.get("action")) in MUTATING_ACTIONS
        for s in cleaned_steps
    )
    return {
        "schema_version": 1,
        "adapter": "web",
        "name": (name or "").strip() or "Untitled workflow",
        "allow_mutations": has_mut if allow_mutations is None else bool(allow_mutations),
        "steps": cleaned_steps,
    }


def validate_plan_dict(plan_dict: dict[str, Any]) -> tuple[bool, list[str], ActionPlan | None]:
    """Validate a plan dict against the exact backend ActionPlan schema."""
    try:
        plan = ActionPlan.model_validate(plan_dict)
        return True, [], plan
    except PydanticValidationError as exc:
        errs = [
            f"{'.'.join(str(p) for p in e.get('loc', [])) or 'plan'}: {e.get('msg', 'Invalid')}"
            for e in exc.errors()
        ]
        return False, errs, None


def flatten_discovered_elements(discovery: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten forms/buttons/links from form discovery into selectable picker options."""
    options: list[dict[str, Any]] = []
    for f_idx, form in enumerate(discovery.get("forms") or []):
        f_tag = form.get("name") or form.get("id") or f"form#{f_idx + 1}"
        for fld in form.get("fields") or []:
            lbl = str(fld.get("accessible_name") or "").strip()
            name = str(fld.get("name") or "").strip()
            sel = str(fld.get("selector") or "").strip()
            if lbl:
                loc = {"by": "label", "value": lbl, "exact": False}
            else:
                loc = {"by": "css", "value": sel or f'[name="{name}"]', "exact": False}
            options.append(
                {
                    "display": f"[{f_tag}] Field: {lbl or name or sel} ({fld.get('type', 'text')})",
                    "locator": loc,
                    "kind": "field",
                    "type": str(fld.get("type") or "text"),
                }
            )
        for btn in form.get("buttons") or []:
            txt = str(btn.get("text") or "").strip()
            sel = str(btn.get("selector") or "").strip()
            if txt:
                loc = {"by": "role", "role": "button", "value": txt, "exact": False}
            else:
                loc = {"by": "css", "value": sel or 'button[type="submit"]', "exact": False}
            options.append(
                {
                    "display": f"[{f_tag}] Button: {txt or sel}",
                    "locator": loc,
                    "kind": "button",
                    "type": "button",
                }
            )
    for lnk in (discovery.get("links") or [])[:25]:
        txt = str(lnk.get("text") or "").strip()
        if txt:
            options.append(
                {
                    "display": f"[link] {txt[:60]} ({lnk.get('href', '')[:40]})",
                    "locator": {"by": "role", "role": "link", "value": txt[:120], "exact": False},
                    "kind": "link",
                    "type": "link",
                }
            )
    return options


def step_summary_label(step: dict[str, Any], index: int) -> str:
    action = str(step.get("action") or "?")
    if action == "navigate":
        return f"#{index} Navigate → {step.get('path') or '/'}"
    if action == "reload":
        return f"#{index} Reload page"
    if action == "assert_network_status":
        return (
            f"#{index} Assert HTTP {step.get('http_method', 'GET')} "
            f"{step.get('path_pattern', '/')} == {step.get('expected_status', 200)}"
        )
    if action == "assert_url":
        return f"#{index} Assert URL contains '{step.get('expected') or step.get('path') or ''}'"
    loc = step.get("locator") or {}
    loc_str = f"{loc.get('by', '?')}:{loc.get('value', '')}" if isinstance(loc, dict) else ""
    if action == "fill":
        val = "[SECRET]" if step.get("secret_ref") else f"'{step.get('value', '')}'"
        return f"#{index} Fill {loc_str} = {val}"
    if action in {"assert_text", "assert_not_text", "assert_value"}:
        return (
            f"#{index} {ACTION_LABELS.get(action, action)} ({loc_str}) '{step.get('expected', '')}'"
        )
    if action == "extract_text":
        return f"#{index} Extract {loc_str} → {{{{vars.{step.get('var_name', '')}}}}}"
    if action == "press":
        return f"#{index} Press '{step.get('value', 'Enter')}'"
    return f"#{index} {ACTION_LABELS.get(action, action)} {loc_str}".strip()
