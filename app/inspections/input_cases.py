"""Deterministic benign field-validation matrix generator (SRS v2.0 P3-06, P3-07, P3-08).

No exploit/attack payloads, no brute force, no invented limits when bounds are omitted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FieldTestCase:
    case_id: str
    field_name: str
    label: str
    value: str
    category: str  # "valid" | "blank" | "whitespace" | "boundary" | "unicode" | "symbol" | "format"
    expected_valid: bool | None  # None when constraint is NOT confirmed (review candidate!)
    expected_source: str  # "html_attribute" | "approved_business_rule" | "unspecified"


def generate_field_matrix(
    *,
    field_name: str,
    input_type: str = "text",
    required: bool | None = None,
    min_length: int | None = None,
    max_length: int | None = None,
    min_num: int | None = None,
    max_num: int | None = None,
    constraint_source: str = "html_attribute",
) -> list[FieldTestCase]:
    """Build finite benign test inputs strictly from observed/approved constraints."""
    cases: list[FieldTestCase] = []
    idx = 1

    def _add(label: str, value: str, cat: str, exp: bool | None, src: str) -> None:
        nonlocal idx
        cases.append(
            FieldTestCase(
                case_id=f"{field_name}_{idx:02d}",
                field_name=field_name,
                label=label,
                value=value,
                category=cat,
                expected_valid=exp,
                expected_source=src,
            )
        )
        idx += 1

    norm_type = input_type.lower().strip()

    if norm_type == "number":
        valid_val = str(min_num if min_num is not None else 1)
        _add("Valid numeric value", valid_val, "valid", True, constraint_source)
        _add(
            "Blank numeric input",
            "",
            "blank",
            False if required else None,
            constraint_source if required else "unspecified",
        )
        if min_num is not None:
            _add(
                f"Below min ({min_num - 1})", str(min_num - 1), "boundary", False, constraint_source
            )
            _add(f"At min ({min_num})", str(min_num), "boundary", True, constraint_source)
        if max_num is not None:
            _add(f"At max ({max_num})", str(max_num), "boundary", True, constraint_source)
            _add(
                f"Above max ({max_num + 1})", str(max_num + 1), "boundary", False, constraint_source
            )
        return cases

    if norm_type == "email":
        _add("Valid synthetic email", "qa.user@example.test", "valid", True, constraint_source)
        _add(
            "Blank email",
            "",
            "blank",
            False if required else None,
            constraint_source if required else "unspecified",
        )
        _add("Missing @ symbol", "qa.user.example.test", "format", False, constraint_source)
        _add(
            "Whitespace-only email",
            "   ",
            "whitespace",
            False if required else None,
            constraint_source if required else "unspecified",
        )
        return cases

    # Standard text / textarea
    base_len = min(max(min_length or 6, 4), max_length or 20)
    _add(
        "Valid plain text",
        "Sample" if base_len <= 6 else ("A" * base_len),
        "valid",
        True,
        constraint_source,
    )
    _add(
        "Blank value",
        "",
        "blank",
        False if required else None,
        constraint_source if required else "unspecified",
    )
    # HTML5 native `required` does NOT trim whitespace; treat whitespace-only as candidate unless business rule!
    ws_expected: bool | None = (
        False if (required and constraint_source == "approved_business_rule") else None
    )
    ws_source = constraint_source if ws_expected is not None else "unspecified"
    _add("Whitespace-only", "   ", "whitespace", ws_expected, ws_source)

    if min_length is not None and min_length > 0:
        _add(
            f"Below min length ({min_length - 1})",
            "a" * (min_length - 1),
            "boundary",
            False,
            constraint_source,
        )
        _add(f"At min length ({min_length})", "a" * min_length, "boundary", True, constraint_source)
    if max_length is not None and max_length > 0:
        _add(f"At max length ({max_length})", "a" * max_length, "boundary", True, constraint_source)
        _add(
            f"Above max length ({max_length + 1})",
            "a" * (max_length + 1),
            "boundary",
            False,
            constraint_source,
        )

    # Benign Unicode (Tamil) and ordinary punctuation
    _add("Valid Tamil Unicode text", "வாடிக்கையாளர் பெயர்", "unicode", None, "unspecified")
    _add("Ordinary punctuation & symbol", "Acme & Co. (Test) - ₹100", "symbol", None, "unspecified")
    return cases


def serialize_field_matrix(cases: list[FieldTestCase]) -> list[dict[str, Any]]:
    return [
        {
            "case_id": c.case_id,
            "field_name": c.field_name,
            "label": c.label,
            "value": c.value,
            "category": c.category,
            "expected_valid": c.expected_valid,
            "expected_source": c.expected_source,
        }
        for c in cases
    ]
