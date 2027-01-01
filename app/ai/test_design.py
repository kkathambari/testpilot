"""Classical deterministic test-design engine for hybrid QA generation (Phase 3.3–3.5).

Generates reviewable, requirement-grounded test-case drafts WITHOUT an LLM using established
ISTQB/software-testing techniques:
- Equivalence Partitioning (EP)
- Boundary Value Analysis (BVA) — strictly from EXPLICIT constraints, never invented!
- Decision Tables (capped to avoid combinatorial explosion)
- State Transition Testing (valid & invalid transitions)
- Pairwise All-Pairs Combinatorial Coverage (deterministic greedy covering array)
- Positive, negative, missing-input, and workflow-transition scenarios

Every draft separates confirmed facts, assumptions, unanswered questions, confidence, and
provenance. AI may enrich ambiguity notes or extra scenarios, never silently override facts.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Any

_LEN_RANGE_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9 _-]{1,30}?)\s+(?:length\s+)?(?:must\s+be\s+)?(\d+)\s*(?:-|to|–)\s*(\d+)\s*(?:char(?:acter)?s?)\b"
)
_MIN_LEN_RE = re.compile(
    r"(?i)\b(?:at\s+least|min(?:imum)?(?:\s+length)?)\s+(\d+)\s*(?:char(?:acter)?s?)\b"
)
_MAX_LEN_RE = re.compile(
    r"(?i)\b(?:at\s+most|max(?:imum)?(?:\s+length)?|up\s+to)\s+(\d+)\s*(?:char(?:acter)?s?)\b"
)
_NUM_RANGE_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9 _-]{1,25}?)\s+(?:between|from|must\s+be)\s+(\d+)\s*(?:and|to|-)\s*(\d+)\b(?!\s*char)"
)
_TRANSITION_CHAIN_RE = re.compile(r"\b([A-Z][A-Za-z0-9_]+(?:\s*(?:->|→)\s*[A-Z][A-Za-z0-9_]+)+)\b")
_AMBIGUITY_RE = re.compile(
    r"(?i)\b(tbd|to\s+be\s+determined|unspecified|not\s+specified|if\s+applicable|appropriate|user-friendly|fast|reasonable|gracefully|etc\.?)\b"
)
_ROLE_RE = re.compile(
    r"(?i)\bas\s+(?:an?\s+)?([a-z][a-z0-9 _-]{1,30}?)(?:,|\s+i\s+|\s+can\s+|\s+must\s+|\s+should\s+)"
)


@dataclass(frozen=True)
class ParsedConstraint:
    field_name: str
    kind: str  # "length" | "numeric"
    min_val: int | None
    max_val: int | None
    source_excerpt: str


@dataclass(frozen=True)
class ParsedRequirement:
    req_id: str
    title: str
    text: str
    actors: list[str]
    constraints: list[ParsedConstraint]
    transitions: list[tuple[str, str]]
    ambiguities: list[str]
    required_mentions: bool
    error_handling_mentioned: bool


@dataclass(frozen=True)
class DesignedTestCase:
    case_id: str
    title: str
    description: str
    requirement_refs: list[str]
    test_objective: str
    test_technique: str
    type: str  # matches CaseType values
    priority: str  # P0..P3
    polarity: str  # "positive" | "negative"
    is_boundary: bool
    preconditions: list[str]
    input_data: list[str]
    steps: list[dict[str, str]]
    expected_summary: str
    confirmed_facts: list[str]
    assumptions: list[str]
    unanswered_questions: list[str]
    confidence: str  # "deterministic_high" | "needs_clarification"
    provenance: str = "deterministic"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "title": self.title,
            "description": self.description,
            "requirement_refs": list(self.requirement_refs),
            "test_objective": self.test_objective,
            "test_technique": self.test_technique,
            "type": self.type,
            "priority": self.priority,
            "polarity": self.polarity,
            "is_boundary": self.is_boundary,
            "preconditions": list(self.preconditions),
            "input_data": list(self.input_data),
            "steps": list(self.steps),
            "expected_summary": self.expected_summary,
            "confirmed_facts": list(self.confirmed_facts),
            "assumptions": list(self.assumptions),
            "unanswered_questions": list(self.unanswered_questions),
            "confidence": self.confidence,
            "provenance": self.provenance,
            "metadata": dict(self.metadata),
        }


def parse_requirement_spec(req_id: str, title: str, text: str) -> ParsedRequirement:
    """Deterministically extract actors, explicit bounds, transitions & ambiguities."""
    clean_text = (text or "").strip()
    actors = sorted({m.group(1).strip().title() for m in _ROLE_RE.finditer(clean_text)})
    constraints: list[ParsedConstraint] = []
    seen_bounds: set[tuple[str, str, int | None, int | None]] = set()

    for m in _LEN_RANGE_RE.finditer(clean_text):
        fname = m.group(1).strip().split()[-1].lower()
        lo, hi = int(m.group(2)), int(m.group(3))
        if lo <= hi:
            key = (fname, "length", lo, hi)
            if key not in seen_bounds:
                seen_bounds.add(key)
                constraints.append(ParsedConstraint(fname, "length", lo, hi, m.group(0).strip()))

    if not constraints:
        for m in _MIN_LEN_RE.finditer(clean_text):
            lo = int(m.group(1))
            mkey: tuple[str, str, int | None, int | None] = ("input", "length", lo, None)
            if mkey not in seen_bounds:
                seen_bounds.add(mkey)
                constraints.append(
                    ParsedConstraint("input", "length", lo, None, m.group(0).strip())
                )
        for m in _MAX_LEN_RE.finditer(clean_text):
            hi = int(m.group(1))
            xkey: tuple[str, str, int | None, int | None] = ("input", "length", None, hi)
            if xkey not in seen_bounds:
                seen_bounds.add(xkey)
                constraints.append(
                    ParsedConstraint("input", "length", None, hi, m.group(0).strip())
                )

    for m in _NUM_RANGE_RE.finditer(clean_text):
        fname = m.group(1).strip().split()[-1].lower()
        lo, hi = int(m.group(2)), int(m.group(3))
        if lo <= hi:
            nkey: tuple[str, str, int | None, int | None] = (fname, "numeric", lo, hi)
            if nkey not in seen_bounds:
                seen_bounds.add(nkey)
                constraints.append(ParsedConstraint(fname, "numeric", lo, hi, m.group(0).strip()))

    transitions: list[tuple[str, str]] = []
    seen_tr: set[tuple[str, str]] = set()
    for chain_m in _TRANSITION_CHAIN_RE.finditer(clean_text):
        parts = [p.strip() for p in re.split(r"\s*(?:->|→)\s*", chain_m.group(1)) if p.strip()]
        for src, dst in zip(parts, parts[1:], strict=False):
            if (src, dst) not in seen_tr:
                seen_tr.add((src, dst))
                transitions.append((src, dst))
    ambiguities = sorted({m.group(1).strip() for m in _AMBIGUITY_RE.finditer(clean_text)})
    required_mentions = bool(
        re.search(r"(?i)\b(required|mandatory|must\s+provide|cannot\s+be\s+empty)\b", clean_text)
    )
    error_handling = bool(
        re.search(r"(?i)\b(error|reject|invalid|deny|4\d\d|5\d\d|fail)\b", clean_text)
    )

    return ParsedRequirement(
        req_id=req_id.strip(),
        title=title.strip() or req_id.strip(),
        text=clean_text,
        actors=actors or ["Authorized Tester"],
        constraints=constraints,
        transitions=transitions,
        ambiguities=ambiguities,
        required_mentions=required_mentions,
        error_handling_mentioned=error_handling,
    )


def generate_boundary_cases(
    parsed: ParsedRequirement, *, start_idx: int = 1
) -> list[DesignedTestCase]:
    """Generate BVA test cases ONLY from explicitly stated numeric/length constraints."""
    cases: list[DesignedTestCase] = []
    idx = start_idx

    for c in parsed.constraints:
        points: list[tuple[str, str, bool, str]] = []
        if c.min_val is not None:
            if c.kind == "length":
                if c.min_val > 0:
                    points.append(
                        (
                            f"{c.field_name} length {c.min_val - 1} (below min)",
                            f"{c.min_val - 1} chars",
                            False,
                            "negative",
                        )
                    )
                points.append(
                    (
                        f"{c.field_name} length {c.min_val} (at min)",
                        f"{c.min_val} chars",
                        True,
                        "positive",
                    )
                )
            else:
                points.append(
                    (
                        f"{c.field_name} = {c.min_val - 1} (below min)",
                        str(c.min_val - 1),
                        False,
                        "negative",
                    )
                )
                points.append(
                    (f"{c.field_name} = {c.min_val} (at min)", str(c.min_val), True, "positive")
                )
        if c.max_val is not None:
            if c.kind == "length":
                points.append(
                    (
                        f"{c.field_name} length {c.max_val} (at max)",
                        f"{c.max_val} chars",
                        True,
                        "positive",
                    )
                )
                points.append(
                    (
                        f"{c.field_name} length {c.max_val + 1} (above max)",
                        f"{c.max_val + 1} chars",
                        False,
                        "negative",
                    )
                )
            else:
                points.append(
                    (f"{c.field_name} = {c.max_val} (at max)", str(c.max_val), True, "positive")
                )
                points.append(
                    (
                        f"{c.field_name} = {c.max_val + 1} (above max)",
                        str(c.max_val + 1),
                        False,
                        "negative",
                    )
                )

        for label, data_desc, should_accept, polarity in points:
            expected = (
                f"Input matching explicit constraint '{c.source_excerpt}' is accepted."
                if should_accept
                else f"Input violating explicit constraint '{c.source_excerpt}' is rejected (exact error text unspecified)."
            )
            questions = (
                []
                if should_accept
                else [f"Confirm exact user-facing validation message for rejected {label}."]
            )
            cases.append(
                DesignedTestCase(
                    case_id=f"{parsed.req_id}-BVA-{idx:02d}",
                    title=f"Boundary: {label}",
                    description=f"Boundary value test derived from '{c.source_excerpt}'.",
                    requirement_refs=[parsed.req_id],
                    test_objective=f"Verify {c.field_name} boundary behavior for {label}.",
                    test_technique="boundary_value_analysis",
                    type="boundary",
                    priority="P1",
                    polarity=polarity,
                    is_boundary=True,
                    preconditions=[f"Actor ({parsed.actors[0]}) has access to '{parsed.title}'."],
                    input_data=[f"{c.field_name}: {data_desc}"],
                    steps=[
                        {
                            "action": f"Open '{parsed.title}' screen or endpoint.",
                            "expected": "Ready for input.",
                        },
                        {
                            "action": f"Submit {c.field_name} with {data_desc}.",
                            "expected": expected,
                        },
                    ],
                    expected_summary=expected,
                    confirmed_facts=[f"Explicit constraint: {c.source_excerpt}"],
                    assumptions=[],
                    unanswered_questions=questions,
                    confidence="deterministic_high" if should_accept else "needs_clarification",
                )
            )
            idx += 1
    return cases


def generate_equivalence_partitions(
    parsed: ParsedRequirement, *, start_idx: int = 1
) -> list[DesignedTestCase]:
    """Generate valid, invalid, and missing-input equivalence partition cases."""
    cases: list[DesignedTestCase] = []
    idx = start_idx

    ambiguity_qs = (
        [f"Clarify ambiguous term(s) in requirement: {', '.join(parsed.ambiguities)}."]
        if parsed.ambiguities
        else []
    )

    # Valid equivalence class — infer accurate test type from requirement title/objective
    title_low = parsed.title.lower()
    if re.search(
        r"\b(aria|wcag|alt\s+text|alternative\s+text|screen\s+reader|keyboard\s+focus|missing\s+label|form\s+control\s+labels|tab\s+order|document\s+language)\b",
        title_low,
    ):
        primary_type, primary_prefix, primary_polarity = (
            "accessibility",
            "Accessibility check",
            "positive",
        )
    elif re.search(
        r"\b(invalid|corrupt|error|unauthorized|forbidden|missing\s+required)\b", title_low
    ):
        primary_type, primary_prefix, primary_polarity = "negative", "Error handling", "negative"
    else:
        primary_type, primary_prefix, primary_polarity = "positive", "Valid flow", "positive"

    cases.append(
        DesignedTestCase(
            case_id=f"{parsed.req_id}-EP-{idx:02d}",
            title=f"{primary_prefix}: {parsed.title}",
            description=f"Primary {primary_type} equivalence class for {parsed.req_id}.",
            requirement_refs=[parsed.req_id],
            test_objective=f"Verify behavior satisfies '{parsed.title}'.",
            test_technique="equivalence_partitioning",
            type=primary_type,
            priority="P1",
            polarity=primary_polarity,
            is_boundary=False,
            preconditions=[f"Actor ({parsed.actors[0]}) is authenticated/authorized as required."],
            input_data=["Valid synthetic values matching documented rules"],
            steps=[
                {
                    "action": f"Navigate to '{parsed.title}' workflow.",
                    "expected": "Workflow loads.",
                },
                {
                    "action": "Provide valid inputs and execute primary action.",
                    "expected": f"Requirement {parsed.req_id} behavior succeeds.",
                },
            ],
            expected_summary=f"Action succeeds according to {parsed.req_id} stated expectations.",
            confirmed_facts=[parsed.text[:240]],
            assumptions=["Exact fixture values will be chosen for the target environment."],
            unanswered_questions=ambiguity_qs,
            confidence="needs_clarification" if ambiguity_qs else "deterministic_high",
        )
    )
    idx += 1

    # Missing required input partition
    if parsed.required_mentions:
        cases.append(
            DesignedTestCase(
                case_id=f"{parsed.req_id}-EP-{idx:02d}",
                title=f"Missing required input: {parsed.title}",
                description="Negative test omitting mandatory field(s) stated in requirement.",
                requirement_refs=[parsed.req_id],
                test_objective="Verify omission of required input is rejected cleanly.",
                test_technique="missing_input",
                type="validation",
                priority="P1",
                polarity="negative",
                is_boundary=False,
                preconditions=[f"Actor ({parsed.actors[0]}) has opened '{parsed.title}'."],
                input_data=["Required input field left blank/omitted"],
                steps=[
                    {
                        "action": "Leave required field(s) blank and submit.",
                        "expected": "Submission is rejected; record is not created/changed.",
                    },
                ],
                expected_summary="System rejects missing mandatory input without partial side effects.",
                confirmed_facts=["Requirement specifies mandatory/required input."],
                assumptions=[],
                unanswered_questions=[
                    "Confirm exact validation error message and HTTP status/UI placement."
                ],
                confidence="needs_clarification",
            )
        )
        idx += 1

    # Negative / invalid input partition
    cases.append(
        DesignedTestCase(
            case_id=f"{parsed.req_id}-EP-{idx:02d}",
            title=f"Invalid input/condition: {parsed.title}",
            description="Negative equivalence class testing invalid format/data or disallowed action.",
            requirement_refs=[parsed.req_id],
            test_objective="Verify invalid input/condition does not produce unexpected success.",
            test_technique="equivalence_partitioning",
            type="negative",
            priority="P2",
            polarity="negative",
            is_boundary=False,
            preconditions=[f"Actor ({parsed.actors[0]}) has opened '{parsed.title}'."],
            input_data=["Invalid synthetic value outside documented valid class"],
            steps=[
                {
                    "action": "Enter invalid data or trigger disallowed condition.",
                    "expected": "Expected rejection/error handling occurs without crash.",
                },
            ],
            expected_summary=(
                "Invalid condition is rejected as documented."
                if parsed.error_handling_mentioned
                else "Rejection expected; confirm exact error handling specification."
            ),
            confirmed_facts=["Derived as standard negative equivalence partition."],
            assumptions=[],
            unanswered_questions=(
                []
                if parsed.error_handling_mentioned
                else ["Exact error behavior is not specified in requirement."]
            ),
            confidence="needs_clarification"
            if not parsed.error_handling_mentioned
            else "deterministic_high",
        )
    )
    return cases


def generate_state_transitions(
    parsed: ParsedRequirement, *, start_idx: int = 1
) -> list[DesignedTestCase]:
    """Generate valid and invalid state-transition tests from explicit A -> B pairs."""
    if not parsed.transitions:
        return []
    cases: list[DesignedTestCase] = []
    idx = start_idx
    valid_pairs = set(parsed.transitions)
    states = sorted({s for pair in parsed.transitions for s in pair})

    for src, dst in parsed.transitions:
        cases.append(
            DesignedTestCase(
                case_id=f"{parsed.req_id}-ST-{idx:02d}",
                title=f"State transition (valid): {src} -> {dst}",
                description=f"Verify explicitly documented transition from '{src}' to '{dst}'.",
                requirement_refs=[parsed.req_id],
                test_objective=f"Confirm entity moves from {src} to {dst} when triggered.",
                test_technique="state_transition",
                type="positive",
                priority="P1",
                polarity="positive",
                is_boundary=False,
                preconditions=[f"Entity is currently in state '{src}'."],
                input_data=[f"Transition trigger: {src} -> {dst}"],
                steps=[
                    {
                        "action": f"Start in state '{src}'.",
                        "expected": f"Current state displays '{src}'.",
                    },
                    {
                        "action": f"Execute action to transition to '{dst}'.",
                        "expected": f"State updates to '{dst}'.",
                    },
                ],
                expected_summary=f"Entity transitions cleanly from '{src}' to '{dst}'.",
                confirmed_facts=[f"Documented transition: {src} -> {dst}"],
                assumptions=[],
                unanswered_questions=[],
                confidence="deterministic_high",
            )
        )
        idx += 1

    # Add up to 3 invalid reverse/skip transitions for negative coverage
    inv_added = 0
    for s1 in states:
        for s2 in states:
            if s1 == s2 or (s1, s2) in valid_pairs:
                continue
            cases.append(
                DesignedTestCase(
                    case_id=f"{parsed.req_id}-ST-{idx:02d}",
                    title=f"State transition (invalid?): {s1} -> {s2}",
                    description=f"Check undocumented transition '{s1}' -> '{s2}' is guarded.",
                    requirement_refs=[parsed.req_id],
                    test_objective=f"Verify undocumented transition from {s1} to {s2} is rejected or clarified.",
                    test_technique="state_transition",
                    type="negative",
                    priority="P2",
                    polarity="negative",
                    is_boundary=False,
                    preconditions=[f"Entity is currently in state '{s1}'."],
                    input_data=[f"Attempted transition: {s1} -> {s2}"],
                    steps=[
                        {
                            "action": f"From state '{s1}', attempt transition to '{s2}'.",
                            "expected": "Undocumented transition is prevented or confirmed intentionally allowed.",
                        },
                    ],
                    expected_summary=f"Transition '{s1} -> {s2}' is not documented; confirm whether it must be blocked.",
                    confirmed_facts=[f"Only {len(valid_pairs)} explicit transition(s) documented."],
                    assumptions=[],
                    unanswered_questions=[
                        f"Confirm whether '{s1} -> {s2}' should be explicitly prohibited."
                    ],
                    confidence="needs_clarification",
                )
            )
            idx += 1
            inv_added += 1
            if inv_added >= 3:
                return cases
    return cases


def generate_decision_table(
    req_id: str,
    title: str,
    conditions: list[str],
    *,
    max_rows: int = 16,
) -> list[dict[str, Any]]:
    """Generate a deterministic boolean decision table (capped to max_rows)."""
    clean_conds = [c.strip() for c in conditions if c.strip()][:4]
    if not clean_conds:
        return []
    rows: list[dict[str, Any]] = []
    for idx, combo in enumerate(itertools.product([True, False], repeat=len(clean_conds)), start=1):
        if idx > max_rows:
            break
        cond_map = dict(zip(clean_conds, combo, strict=True))
        all_true = all(combo)
        rows.append(
            {
                "rule_id": f"{req_id}-DT-{idx:02d}",
                "title": f"{title} — Decision Rule {idx}",
                "conditions": cond_map,
                "expected_outcome": "allow_candidate" if all_true else "reject_or_clarify",
                "needs_human_confirmation": not all_true,
            }
        )
    return rows


def generate_pairwise_matrix(dimensions: dict[str, list[str]]) -> list[dict[str, str]]:
    """Deterministic greedy all-pairs covering array for multi-parameter testing."""
    keys = [k for k, vals in dimensions.items() if vals]
    if not keys:
        return []
    if len(keys) == 1:
        return [{keys[0]: v} for v in dimensions[keys[0]]]

    uncovered: set[tuple[tuple[str, str], tuple[str, str]]] = set()
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            k1, k2 = keys[i], keys[j]
            for v1 in dimensions[k1]:
                for v2 in dimensions[k2]:
                    uncovered.add(((k1, v1), (k2, v2)))

    rows: list[dict[str, str]] = []
    while uncovered and len(rows) < 64:
        best_row: dict[str, str] | None = None
        best_covered = 0
        # Seed row deterministically from first remaining uncovered pair
        seed_pair = sorted(uncovered)[0]
        candidate: dict[str, str] = {
            seed_pair[0][0]: seed_pair[0][1],
            seed_pair[1][0]: seed_pair[1][1],
        }
        for k in keys:
            if k in candidate:
                continue
            best_v = dimensions[k][0]
            best_gain = -1
            for v in dimensions[k]:
                gain = sum(
                    1
                    for ek, ev in candidate.items()
                    if (((ek, ev), (k, v)) in uncovered or ((k, v), (ek, ev)) in uncovered)
                )
                if gain > best_gain:
                    best_gain = gain
                    best_v = v
            candidate[k] = best_v
        best_row = candidate
        to_remove: set[tuple[tuple[str, str], tuple[str, str]]] = set()
        for i in range(len(keys)):
            for j in range(i + 1, len(keys)):
                pair = ((keys[i], best_row[keys[i]]), (keys[j], best_row[keys[j]]))
                if pair in uncovered:
                    to_remove.add(pair)
        best_covered = len(to_remove)
        if best_covered == 0:
            break
        uncovered -= to_remove
        rows.append(best_row)
    return rows


def generate_deterministic_cases(
    *,
    req_id: str,
    title: str,
    text: str,
    max_cases: int = 12,
) -> list[DesignedTestCase]:
    """Full deterministic requirement-grounded case generator (zero LLM required)."""
    parsed = parse_requirement_spec(req_id, title, text)
    cases: list[DesignedTestCase] = []
    cases.extend(generate_equivalence_partitions(parsed, start_idx=1))
    cases.extend(generate_boundary_cases(parsed, start_idx=len(cases) + 1))
    cases.extend(generate_state_transitions(parsed, start_idx=len(cases) + 1))
    return cases[: max(1, max_cases)]
