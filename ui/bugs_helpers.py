"""Pure UI helper logic for Bug Reports page (D-08) and Settings/Health display (D-10)."""

from __future__ import annotations

from typing import Any, Literal

AiUiState = Literal["enabled", "disabled", "unavailable"]


def resolve_bugs_ui_state(ollama_info: dict[str, Any] | None) -> tuple[AiUiState, list[str], str]:
    """Return (ai_state, tab_order, status_message) for the Bug Reports page.

    When AI is disabled or unavailable, Manual Bug Entry is placed first so
    testers never land on a non-functional AI draft form.
    """
    info = ollama_info or {}
    provider = str(info.get("provider") or "disabled").strip().lower()
    reachable = bool(info.get("reachable"))
    model_installed = bool(info.get("model_installed"))
    model_name = format_model_label(info.get("model"))

    if provider == "disabled":
        return (
            "disabled",
            ["Manual Bug Entry", "Saved Bugs & Export", "AI-Assisted Draft"],
            "AI provider is disabled (`AI_PROVIDER=disabled`). Manual bug entry and exports work offline.",
        )
    if provider == "mock":
        return (
            "enabled",
            ["AI-Assisted Draft", "Manual Bug Entry", "Saved Bugs & Export"],
            "MOCK AI mode active (synthetic test responses only — not live Ollama inference).",
        )
    if reachable and model_installed:
        return (
            "enabled",
            ["AI-Assisted Draft", "Manual Bug Entry", "Saved Bugs & Export"],
            f"Live AI available ({provider} · model `{model_name}`) — drafts remain EXPERIMENTAL and require human review.",
        )
    msg = str(info.get("message") or "AI provider is unreachable or model is not installed.")
    return (
        "unavailable",
        ["Manual Bug Entry", "Saved Bugs & Export", "AI-Assisted Draft"],
        f"AI unavailable ({provider} · model `{model_name}`): {msg} Use Manual Bug Entry.",
    )


def format_model_label(model: Any) -> str:
    """Return a non-empty model label, rendering '(none)' when unset/blank."""
    text = str(model or "").strip()
    return text if text else "(none)"
