"""Deterministic DOM layout, clipping, alignment & responsive rules (SRS v2.0 P3-03..P3-04)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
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
    element_selector: str = ""
    rationale: str = ""
    expected_hint: str | None = None
    confidence: str = "candidate"
    repro_steps: list[str] = field(default_factory=list)


def _fp(rule_id: str, route: str, viewport: str, key: str) -> str:
    return hashlib.sha256(f"{rule_id}|{route}|{viewport}|{key}".encode()).hexdigest()[:20]


def run_layout_rules(
    layout_data: dict[str, Any],
    *,
    route: str = "",
) -> list[LayoutFindingCandidate]:
    """Evaluate curated DOM bounds/overflow/clip/overlap/alignment/image/label metrics."""
    vw = int(layout_data.get("viewport_width") or 0)
    vh = int(layout_data.get("viewport_height") or 0)
    viewport = f"{vw}x{vh}"
    scroll_w = int(layout_data.get("scroll_width") or 0)
    client_w = int(layout_data.get("client_width") or vw)

    findings: list[LayoutFindingCandidate] = []
    base_step = f"Open '{route or '(current page)'}' at viewport {viewport}."

    # 1) Horizontal overflow
    if client_w > 0 and scroll_w > client_w + 1:
        delta = scroll_w - client_w
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.horizontal_overflow",
                rule_version="1.1",
                category="layout_candidate",
                title=f"Horizontal overflow at {viewport} (+{delta}px)",
                actual=f"scrollWidth={scroll_w}px exceeds clientWidth={client_w}px at viewport {viewport}.",
                viewport=viewport,
                fingerprint=_fp("layout.horizontal_overflow", route, viewport, str(delta)),
                suspected_severity="Medium",
                element_selector="document.documentElement",
                rationale=f"Page content is {delta}px wider than viewport width, causing horizontal scrollbar.",
                expected_hint=f"Content fits within viewport width ({client_w}px)",
                confidence="observed",
                repro_steps=[base_step, "Check for horizontal scrollbar / overflowing container."],
            )
        )

    # 2) Off-viewport visible controls
    for ctrl in layout_data.get("off_viewport_controls") or []:
        label = str(ctrl.get("label") or ctrl.get("tag") or "control")
        sel = str(ctrl.get("selector") or ctrl.get("tag") or "")
        right = ctrl.get("right", 0)
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.control_off_viewport",
                rule_version="1.1",
                category="layout_candidate",
                title=f"Control extends beyond viewport at {viewport}: '{label[:60]}'",
                actual=f"right={right}px > viewport width {vw}px (tag={ctrl.get('tag')}).",
                viewport=viewport,
                fingerprint=_fp("layout.control_off_viewport", route, viewport, label),
                suspected_severity="Low",
                element_selector=sel,
                rationale=f"Interactive control right edge ({right}px) crosses viewport boundary ({vw}px).",
                expected_hint=f"Control fully visible inside {vw}px viewport",
                confidence="observed",
                repro_steps=[base_step, f"Inspect control '{sel or label}' near right edge."],
            )
        )

    # 3) Clipped / truncated text elements (horizontal OR vertical, including span/p/label/headings!)
    for clipped in layout_data.get("clipped_elements") or []:
        label = str(clipped.get("text") or clipped.get("tag") or "element")[:60]
        sel = str(clipped.get("selector") or clipped.get("tag") or "")
        axis = str(clipped.get("axis") or "horizontal")
        if axis == "vertical":
            actual_txt = f"scrollHeight={clipped.get('scrollHeight')}px > clientHeight={clipped.get('clientHeight')}px ({sel})."
            rat = "Element has overflow:hidden and content taller than rendered box height."
        else:
            actual_txt = f"scrollWidth={clipped.get('scrollWidth')}px > clientWidth={clipped.get('clientWidth')}px ({sel})."
            rat = "Element has overflow:hidden/ellipsis and text wider than rendered box width."
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.clipped_content",
                rule_version="1.1",
                category="layout_candidate",
                title=f"Clipped/truncated {axis} content at {viewport}: '{label}'",
                actual=actual_txt,
                viewport=viewport,
                fingerprint=_fp("layout.clipped_content", route, viewport, f"{axis}:{label}"),
                suspected_severity="Low",
                element_selector=sel,
                rationale=rat,
                expected_hint="Full visible label text without unintended truncation",
                confidence="candidate",
                repro_steps=[base_step, f"Inspect text box '{sel}' for clipped characters."],
            )
        )

    # 4) Overlapping visible sibling controls
    for ov in layout_data.get("overlapping_controls") or []:
        pair = f"{ov.get('a_label', 'el1')} / {ov.get('b_label', 'el2')}"
        sel = str(ov.get("a_selector") or "")
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.overlapping_elements",
                rule_version="1.1",
                category="layout_candidate",
                title=f"Overlapping controls at {viewport}: {pair[:70]}",
                actual=f"Bounding boxes intersect by {ov.get('overlap_px', 0)}px².",
                viewport=viewport,
                fingerprint=_fp("layout.overlapping_elements", route, viewport, pair),
                suspected_severity="Medium",
                element_selector=sel,
                rationale="Two visible interactive controls overlap in rendered coordinates.",
                expected_hint="Controls spaced with zero unintended overlap",
                confidence="candidate",
                repro_steps=[base_step, f"Inspect overlapping controls '{pair}'."],
            )
        )

    # 5) Misaligned same-row buttons/controls
    for mis in layout_data.get("misaligned_controls") or []:
        pair = f"{mis.get('a_label', 'el1')} / {mis.get('b_label', 'el2')}"
        sel = str(mis.get("a_selector") or "")
        delta_y = mis.get("delta_y", 0)
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.misaligned_controls",
                rule_version="1.1",
                category="layout_candidate",
                title=f"Misaligned row controls at {viewport}: {pair[:60]} ({delta_y}px offset)",
                actual=f"Same-row controls differ in vertical top position by {delta_y}px.",
                viewport=viewport,
                fingerprint=_fp("layout.misaligned_controls", route, viewport, pair),
                suspected_severity="Low",
                element_selector=sel,
                rationale=f"Adjacent controls on the same horizontal row are vertically misaligned by {delta_y}px.",
                expected_hint="Same-row controls vertically aligned within <= 6px",
                confidence="candidate",
                repro_steps=[base_step, f"Compare vertical alignment of '{pair}'."],
            )
        )

    # 6) Broken displayed images
    for img in layout_data.get("broken_images") or []:
        src = str(img.get("src") or "unknown")
        sel = str(img.get("selector") or f'img[src="{src[:60]}"]')
        findings.append(
            LayoutFindingCandidate(
                rule_id="layout.broken_image",
                rule_version="1.1",
                category="observed_anomaly",
                title=f"Broken image at {viewport}: {src[:80]}",
                actual=f"Image src='{src}' loaded with naturalWidth=0 (alt='{img.get('alt', '')}').",
                viewport=viewport,
                fingerprint=_fp("layout.broken_image", route, viewport, src),
                suspected_severity="Medium",
                element_selector=sel,
                rationale="Browser finished loading <img> but image decoded with zero natural width.",
                expected_hint="Image loads cleanly with naturalWidth > 0",
                confidence="observed",
                repro_steps=[base_step, f"Inspect image element '{sel}' (src='{src}')."],
            )
        )

    # 7) Missing accessible labels on visible form controls
    for inp in layout_data.get("unlabeled_inputs") or []:
        name = str(inp.get("name") or inp.get("type") or "input")
        sel = str(inp.get("selector") or f"{inp.get('tag')}[name='{name}']")
        findings.append(
            LayoutFindingCandidate(
                rule_id="a11y.missing_label",
                rule_version="1.1",
                category="accessibility_finding",
                title=f"Input missing accessible label: '{name}'",
                actual=f"Visible <{inp.get('tag')}> type='{inp.get('type')}' name='{name}' has no label/aria-label.",
                viewport=viewport,
                fingerprint=_fp("a11y.missing_label", route, viewport, name),
                suspected_severity="Low",
                element_selector=sel,
                rationale="No <label for=...>, wrapping <label>, aria-label, or placeholder found.",
                expected_hint="Form input has an explicit visible label or aria-label",
                confidence="observed",
                repro_steps=[base_step, f"Inspect input '{sel}' for accessible label."],
            )
        )

    return findings
