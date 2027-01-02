"""Programmatic numeric boundary-value generator from approved constraints (SRS v2.0 P1-05).

Never infers or fabricates unstated limits: if min_val or max_val is None,
no boundary value is invented for that side.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class BoundaryCandidate:
    value: int
    role: str  # "below_min" | "at_min" | "above_min" | "below_max" | "at_max" | "above_max"
    expected_side: str  # "invalid" | "valid"
    label: str


def compute_numeric_boundaries(
    *,
    field_name: str,
    min_value: int | None = None,
    max_value: int | None = None,
    unit: str = "",
) -> list[BoundaryCandidate]:
    """Compute exact boundary-value candidates ONLY for explicitly approved bounds.

    Examples:
        max_value=100, min_value=None -> [99 (below_max/valid), 100 (at_max/valid), 101 (above_max/invalid)]
        min_value=8, max_value=64 -> [7, 8, 9, 63, 64, 65]
        min_value=None, max_value=None -> [] (never invents limits!)
    """
    candidates: list[BoundaryCandidate] = []
    seen: set[int] = set()
    suffix = f" {unit.strip()}" if unit.strip() else ""

    def _add(val: int, role: str, expected_side: str) -> None:
        if val in seen:
            return
        seen.add(val)
        candidates.append(
            BoundaryCandidate(
                value=val,
                role=role,
                expected_side=expected_side,
                label=f"{field_name}={val}{suffix} ({role})",
            )
        )

    if min_value is not None:
        if min_value > 0:
            _add(min_value - 1, "below_min", "invalid")
        else:
            _add(min_value - 1, "below_min", "invalid")
        _add(min_value, "at_min", "valid")
        if max_value is None or min_value + 1 <= max_value:
            _add(min_value + 1, "above_min", "valid")

    if max_value is not None:
        if min_value is None or max_value - 1 >= min_value:
            _add(max_value - 1, "below_max", "valid")
        _add(max_value, "at_max", "valid")
        _add(max_value + 1, "above_max", "invalid")

    candidates.sort(key=lambda c: c.value)
    return candidates


def format_boundaries_for_prompt(
    *,
    field_name: str,
    min_value: int | None = None,
    max_value: int | None = None,
    unit: str = "",
) -> str:
    """Render deterministic boundary facts for prompt grounding (empty string if no bounds)."""
    items = compute_numeric_boundaries(
        field_name=field_name, min_value=min_value, max_value=max_value, unit=unit
    )
    if not items:
        return ""
    lines = [f"- {item.label} -> {item.expected_side}" for item in items]
    return "EXPLICIT_BOUNDARIES (computed deterministically; do NOT invent others):\n" + "\n".join(
        lines
    )
