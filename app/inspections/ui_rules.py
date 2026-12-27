"""Deterministic DOM layout & responsive geometry rules (SRS v2.0 P3-03, P3-04)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class LayoutFindingCandidate:
    rule_id: str
    rule_version: str
    category: str
    title: str
    actual: str
    viewport: str
    fingerprint: str
    suspected_severity: str = "Medium"


def _fp(rule_id: str, route: str, viewport: str, key: str) -> str:
    return hashlib.sha256(f"{rule_id}|{route}|{viewport}|{key}".encode()).hexdigest()[:20]


def run_layout_rules(
    layout_data: dict[str, Any],
    *,
    route: str = "",
) -> list[LayoutFindingCandidate]:
    """Evaluate curated DOM bounds/overflow/image/label metrics deterministically."""
    vw = int(layout_data.get("viewport_width") or 0)
    vh = int(layout_data.get("viewport_height") or 0)
    viewport = f"{vw}x{vh}"
    scroll_w = int(layout_data.get("scroll_width") or 0)
    client_w = int(layout_data.get("client_width") or vw)

    findings: list[LayoutFindingCandidate] = []

    # 1) Horizontal overflow
    if client_w > 0 and scroll_w > client_w + 1:
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.horizontal_overflow",
                rule_version="1.0",
                category="layout_candidate",
                title=f"Horizontal overflow at {viewport} (+{scroll_w - client_w}px)",
                actual=f"scrollWidth={scroll_w}px exceeds clientWidth={client_w}px at viewport {viewport}.",
                viewport=viewport,
                fingerprint=_fp("layout.horizontal_overflow", route, viewport, str(scroll_w - client_w)),
                suspected_severity="Medium",
            )
        )

    # 2) Off-viewport visible controls
    for ctrl in layout_data.get("off_viewport_controls") or []:
        label = str(ctrl.get("label") or ctrl.get("tag") or "control")
        right = ctrl.get("right", 0)
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.control_off_viewport",
                rule_version="1.0",
                category="layout_candidate",
                title=f"Control extends beyond viewport at {viewport}: '{label[:60]}'",
                actual=f"right={right}px > viewport width {vw}px (tag={ctrl.get('tag')}).",
                viewport=viewport,
                fingerprint=_fp("layout.control_off_viewport", route, viewport, label),
                suspected_severity="Low",
            )
        )

    # 3) Clipped text elements (overflow:hidden with scrollWidth > clientWidth)
    for clipped in layout_data.get("clipped_elements") or []:
        label = str(clipped.get("text") or clipped.get("tag") or "element")[:60]
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.clipped_content",
                rule_version="1.0",
                category="layout_candidate",
                title=f"Clipped content at {viewport}: '{label}'",
                actual=f"scrollWidth={clipped.get('scrollWidth')}px > clientWidth={clipped.get('clientWidth')}px.",
                viewport=viewport,
                fingerprint=_fp("layout.clipped_content", route, viewport, label),
                suspected_severity="Low",
            )
        )

    # 4) Broken displayed images
    for img in layout_data.get("broken_images") or []:
        src = str(img.get("src") or "unknown")
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.broken_image",
                rule_version="1.0",
                category="observed_anomaly",
                title=f"Broken image at {viewport}: {src[:80]}",
                actual=f"Image src='{src}' loaded with naturalWidth=0 (alt='{img.get('alt', '')}').",
                viewport=viewport,
                fingerprint=_fp("layout.broken_image", route, viewport, src),
                suspected_severity="Medium",
            )
        )

    # 5) Missing accessible labels on visible form controls
    for inp in layout_data.get("unlabeled_inputs") or []:
        name = str(inp.get("name") or inp.get("type") or "input")
        findings.append(
            LayoutFindingCandidate(
                rule_id="a11y.missing_label",
                rule_version="1.0",
                category="layout_candidate",
                title=f"Input missing accessible label: '{name}'",
                actual=f"Visible <{inp.get('tag')}> type='{inp.get('type')}' name='{name}' has no label/aria-label.",
                viewport=viewport,
                fingerprint=_fp("a11y.missing_label", route, viewport, name),
                suspected_severity="Low",
            )
        )

    return findings
