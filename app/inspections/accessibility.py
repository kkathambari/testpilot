"""Deterministic zero-dependency accessibility rule checks (Phase 4.7).

NOTE: Automated checks catch common structural accessibility issues (missing labels, alt text,
empty interactive controls, heading skips, missing document lang, duplicate IDs, ARIA misuse).
Automated scanning NEVER proves full WCAG compliance — manual screen-reader and keyboard
testing remains mandatory.

`axe-core` evaluation note: axe-core requires an external JS bundle / npm license & CDN or local
vendoring (~500 KB). To preserve zero-extra-dependency offline installs in v1.x, TestPilot ships
these built-in DOM checks first; optional local axe-core injection is documented on the roadmap.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

AUTOMATED_A11Y_DISCLAIMER = (
    "Automated accessibility checks detect common structural defects only and do NOT guarantee "
    "full WCAG 2.1/2.2 compliance. Manual keyboard and screen-reader testing is still required."
)

_VALID_ARIA_ROLES = frozenset(
    {
        "alert",
        "alertdialog",
        "application",
        "article",
        "banner",
        "button",
        "cell",
        "checkbox",
        "columnheader",
        "combobox",
        "complementary",
        "contentinfo",
        "definition",
        "dialog",
        "directory",
        "document",
        "feed",
        "figure",
        "form",
        "grid",
        "gridcell",
        "group",
        "heading",
        "img",
        "link",
        "list",
        "listbox",
        "listitem",
        "log",
        "main",
        "marquee",
        "math",
        "menu",
        "menubar",
        "menuitem",
        "menuitemcheckbox",
        "menuitemradio",
        "navigation",
        "none",
        "note",
        "option",
        "presentation",
        "progressbar",
        "radio",
        "radiogroup",
        "region",
        "row",
        "rowgroup",
        "rowheader",
        "scrollbar",
        "search",
        "searchbox",
        "separator",
        "slider",
        "spinbutton",
        "status",
        "switch",
        "tab",
        "table",
        "tablist",
        "tabpanel",
        "term",
        "textbox",
        "timer",
        "toolbar",
        "tooltip",
        "tree",
        "treegrid",
        "treeitem",
    }
)


@dataclass(frozen=True)
class A11yFinding:
    rule_id: str
    title: str
    severity: str
    confidence: str
    selector: str
    actual: str
    expected_hint: str
    rationale: str
    fingerprint: str
    repro_steps: list[str] = field(default_factory=list)


def _fp(rule_id: str, route: str, selector: str) -> str:
    return hashlib.sha256(f"{rule_id}|{route}|{selector}".encode()).hexdigest()[:20]


def run_a11y_rules(snapshot: dict[str, Any], *, route: str = "") -> list[A11yFinding]:
    """Evaluate structured DOM accessibility metadata (offline, deterministic)."""
    out: list[A11yFinding] = []
    base_step = f"Open '{route or '(current page)'}'."

    # 1. Document language attribute
    html_lang = str(snapshot.get("html_lang") or "").strip()
    if "html_lang" in snapshot and not html_lang:
        out.append(
            A11yFinding(
                rule_id="a11y.missing_lang",
                title="Document <html> element missing lang attribute",
                severity="Low",
                confidence="observed",
                selector="html",
                actual="<html> has no non-empty lang attribute.",
                expected_hint="Specify document language (e.g. <html lang='en'> or <html lang='ta'>).",
                rationale="Screen readers rely on lang to choose correct pronunciation rules.",
                fingerprint=_fp("a11y.missing_lang", route, "html"),
                repro_steps=[base_step, "Inspect root <html> element for lang attribute."],
            )
        )

    # 2. Images missing alt attribute (explicit None vs decorative alt="")
    for img in snapshot.get("images") or []:
        if img.get("alt") is None:
            sel = str(img.get("selector") or f'img[src="{str(img.get("src") or "")[:60]}"]')
            out.append(
                A11yFinding(
                    rule_id="a11y.img_missing_alt",
                    title="Image missing alt attribute",
                    severity="Medium",
                    confidence="observed",
                    selector=sel,
                    actual=f"<img> src='{img.get('src', '')}' has no alt attribute (decorative images should use alt='').",
                    expected_hint="Meaningful alt text, or alt='' for purely decorative images.",
                    rationale="Missing alt causes screen readers to announce raw filenames.",
                    fingerprint=_fp("a11y.img_missing_alt", route, sel),
                    repro_steps=[base_step, f"Inspect image '{sel}'."],
                )
            )

    # 3. Interactive buttons/links with no accessible name
    for ctrl in snapshot.get("interactive_controls") or []:
        name = str(ctrl.get("accessible_name") or ctrl.get("text") or "").strip()
        if not name:
            sel = str(ctrl.get("selector") or ctrl.get("tag") or "control")
            out.append(
                A11yFinding(
                    rule_id="a11y.missing_accessible_name",
                    title=f"Interactive <{ctrl.get('tag', 'control')}> has no accessible name",
                    severity="Medium",
                    confidence="observed",
                    selector=sel,
                    actual=f"Visible <{ctrl.get('tag', 'control')}> lacks text, aria-label, or aria-labelledby.",
                    expected_hint="Provide descriptive visible text or aria-label.",
                    rationale="Keyboard and screen-reader users cannot identify unlabeled controls.",
                    fingerprint=_fp("a11y.missing_accessible_name", route, sel),
                    repro_steps=[base_step, f"Inspect '{sel}' for accessible name."],
                )
            )

    # 4. Heading hierarchy skips (e.g. h1 -> h3)
    prev_level = 0
    for h in snapshot.get("headings") or []:
        level = int(h.get("level") or 0)
        if 1 <= level <= 6:
            if prev_level > 0 and level > prev_level + 1:
                sel = str(h.get("selector") or f"h{level}")
                out.append(
                    A11yFinding(
                        rule_id="a11y.heading_level_skip",
                        title=f"Heading level skipped (h{prev_level} -> h{level})",
                        severity="Low",
                        confidence="candidate",
                        selector=sel,
                        actual=f"Heading '{str(h.get('text') or '')[:60]}' jumps from h{prev_level} to h{level}.",
                        expected_hint=f"Use h{prev_level + 1} for nested subsections.",
                        rationale="Skipped heading levels can disrupt screen-reader landmark navigation.",
                        fingerprint=_fp(
                            "a11y.heading_level_skip", route, f"{prev_level}->{level}:{sel}"
                        ),
                        repro_steps=[base_step, f"Inspect heading outline around '{sel}'."],
                    )
                )
            prev_level = level

    # 5. Duplicate DOM IDs
    for dup_id in snapshot.get("duplicate_ids") or []:
        sid = str(dup_id).strip()
        if sid:
            out.append(
                A11yFinding(
                    rule_id="a11y.duplicate_id",
                    title=f"Duplicate DOM id='{sid}'",
                    severity="Low",
                    confidence="observed",
                    selector=f"#{sid}",
                    actual=f"Multiple elements share id='{sid}'.",
                    expected_hint="Ensure every DOM id attribute is unique on the page.",
                    rationale="Duplicate IDs break label associations and aria-labelledby references.",
                    fingerprint=_fp("a11y.duplicate_id", route, sid),
                    repro_steps=[base_step, f"Search DOM for duplicate id='{sid}'."],
                )
            )

    # 6. Invalid ARIA roles
    for el in snapshot.get("aria_roles") or []:
        role = str(el.get("role") or "").strip().lower()
        if role and role not in _VALID_ARIA_ROLES:
            sel = str(el.get("selector") or f'[role="{role}"]')
            out.append(
                A11yFinding(
                    rule_id="a11y.invalid_aria_role",
                    title=f"Invalid ARIA role='{role}'",
                    severity="Medium",
                    confidence="observed",
                    selector=sel,
                    actual=f"Element '{sel}' specifies unknown ARIA role '{role}'.",
                    expected_hint="Use a valid WAI-ARIA role or native semantic HTML element.",
                    rationale="Unknown ARIA roles are ignored or misannounced by assistive tech.",
                    fingerprint=_fp("a11y.invalid_aria_role", route, sel),
                    repro_steps=[base_step, f"Inspect role attribute on '{sel}'."],
                )
            )

    return out
