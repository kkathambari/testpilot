"""Reproducible Phase 3 evaluation: Historical AI-only vs Deterministic vs Consistency-Checked Hybrid.

Never fabricates LLM scores: reports the recorded Phase 1B qwen2.5:1.5b result verbatim alongside
freshly executed deterministic generator metrics on separate dev and holdout datasets.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from app.ai.consistency import check_case_consistency
from app.ai.test_design import generate_deterministic_cases


def _evaluate_dataset(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    reqs = data["requirements"]
    t0 = time.perf_counter()

    total_cases = 0
    schema_ok = 0
    traced_ok = 0
    boundary_cases = 0
    contradictions = 0
    clarification_flagged = 0
    titles_seen: set[str] = set()
    duplicates = 0
    required_keys = {
        "case_id",
        "title",
        "requirement_refs",
        "test_objective",
        "test_technique",
        "type",
        "priority",
        "preconditions",
        "input_data",
        "steps",
        "expected_summary",
        "confirmed_facts",
        "assumptions",
        "unanswered_questions",
        "confidence",
        "provenance",
    }

    for r in reqs:
        cases = generate_deterministic_cases(
            req_id=r["req_id"], title=r["title"], text=r["text"], max_cases=12
        )
        for c in cases:
            d = c.to_dict()
            total_cases += 1
            if required_keys.issubset(d.keys()) and d["steps"]:
                schema_ok += 1
            if d["requirement_refs"] == [r["req_id"]]:
                traced_ok += 1
            if d["is_boundary"]:
                boundary_cases += 1
            if d["unanswered_questions"]:
                clarification_flagged += 1
            key = f"{r['req_id']}::{d['title'].lower()}"
            if key in titles_seen:
                duplicates += 1
            titles_seen.add(key)

            # Reuse Phase 1B deterministic contradiction checker!
            report = check_case_consistency(
                d,
                requirement_id=r["req_id"],
                requirement_text=r["text"],
            )
            if report.status == "BLOCKED":
                contradictions += 1

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "dataset": str(path).replace("\\", "/"),
        "split": data["split"],
        "requirements_count": len(reqs),
        "cases_generated": total_cases,
        "schema_valid_pct": round((schema_ok / total_cases) * 100, 1) if total_cases else 0.0,
        "traceability_pct": round((traced_ok / total_cases) * 100, 1) if total_cases else 0.0,
        "boundary_cases_count": boundary_cases,
        "blocked_contradictions": contradictions,
        "duplicate_count": duplicates,
        "clarification_flagged_count": clarification_flagged,
        "latency_ms": elapsed_ms,
        "requires_llm": False,
        "note": "Deterministic generator outputs require human review before approval; not independent human acceptance score.",
    }


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    p1b_path = root / "eval" / "phase1b_evaluation_summary.json"
    p1b = json.loads(p1b_path.read_text(encoding="utf-8")) if p1b_path.exists() else {}

    out = {
        "ai_only_historical_qwen25_15b": p1b.get("baseline_vs_phase1b", {}).get("phase1b_run1", {}),
        "deterministic_dev": _evaluate_dataset(root / "eval" / "hybrid_ai_eval_dev.json"),
        "deterministic_holdout": _evaluate_dataset(root / "eval" / "hybrid_ai_eval_holdout.json"),
        "hybrid_live_llm_status": "NOT_RUN_OLLAMA_OFFLINE (AI_PROVIDER=disabled default)",
    }
    dest = root / "eval" / "hybrid_ai_eval_results.json"
    dest.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
