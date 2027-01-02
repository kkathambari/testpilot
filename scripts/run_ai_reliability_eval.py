"""Reproducible AI reliability benchmark runner (deterministic + optional live Ollama)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ai.consistency import check_case_consistency  # noqa: E402
from app.ai.prompts import GENERATE_CASES_SYSTEM_PROMPT, PROMPT_VERSION  # noqa: E402
from app.ai.provider import OllamaProvider  # noqa: E402
from app.ai.schemas import TestCaseGenerationOutput  # noqa: E402
from app.ai.test_design import generate_deterministic_cases  # noqa: E402
from app.config import Settings  # noqa: E402
from app.policy.memory import get_memory_snapshot  # noqa: E402
from app.policy.redaction import wrap_untrusted_content  # noqa: E402


def _is_near_duplicate(cand: dict[str, Any], prior: list[dict[str, Any]]) -> bool:
    c_type = str(cand.get("type") or "").lower()
    c_toks = set(f"{cand.get('title', '')} {cand.get('expected_summary', '')}".lower().split())
    if not c_toks:
        return False
    for p in prior:
        if str(p.get("type") or "").lower() != c_type:
            continue
        p_toks = set(f"{p.get('title', '')} {p.get('expected_summary', '')}".lower().split())
        union = c_toks | p_toks
        if union and (len(c_toks & p_toks) / len(union)) >= 0.85:
            return True
    return False


def _eval_split_deterministic(dataset_path: Path) -> dict[str, Any]:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    reqs = data["requirements"]
    t0 = time.perf_counter()
    records: list[dict[str, Any]] = []
    total_cases = 0
    trace_ok = 0
    schema_ok = 0
    blocked = 0
    needs_clar = 0
    vague_count = 0
    misclassified = 0
    unsupported = 0
    dup_count = 0

    for req in reqs:
        cases = generate_deterministic_cases(
            req_id=req["req_id"],
            title=req["title"],
            text=req["text"],
            max_cases=6,
        )
        seen_for_req: list[dict[str, Any]] = []
        for c in cases:
            d = c.to_dict()
            total_cases += 1
            if req["req_id"] in d.get("requirement_refs", []):
                trace_ok += 1
            if d.get("title") and d.get("steps") and d.get("expected_summary"):
                schema_ok += 1
            rep = check_case_consistency(
                d, requirement_id=req["req_id"], requirement_text=req["text"]
            )
            codes = [i.code for i in rep.issues]
            if rep.status == "BLOCKED":
                blocked += 1
            elif rep.status == "NEEDS_REQUIREMENT_CLARIFICATION":
                needs_clar += 1
            if "vague_assertion" in codes or "underspecified_expected" in codes:
                vague_count += 1
            if any(k.startswith("misclassified_") for k in codes):
                misclassified += 1
            if "unsupported_http_code" in codes:
                unsupported += 1
            if seen_for_req and _is_near_duplicate(d, seen_for_req):
                dup_count += 1
            seen_for_req.append(d)
            records.append(
                {
                    "req_id": req["req_id"],
                    "category": req["category"],
                    "title": d["title"],
                    "type": d["type"],
                    "consistency_status": rep.status,
                    "issue_codes": codes,
                }
            )
    dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "split": data["split"],
        "dataset": dataset_path.name,
        "requirements": len(reqs),
        "cases_generated": total_cases,
        "schema_valid_pct": round(100.0 * schema_ok / max(1, total_cases), 1),
        "traceability_pct": round(100.0 * trace_ok / max(1, total_cases), 1),
        "severe_blocked_contradictions": blocked,
        "needs_clarification_cases": needs_clar,
        "vague_assertion_cases": vague_count,
        "misclassified_type_cases": misclassified,
        "unsupported_assumption_cases": unsupported,
        "duplicate_rate_pct": round(100.0 * dup_count / max(1, total_cases), 1),
        "duration_ms": dur_ms,
        "records": records,
    }


def _eval_holdout_ollama(dataset_path: Path, model: str, max_reqs: int) -> dict[str, Any]:
    data = json.loads(dataset_path.read_text(encoding="utf-8"))
    reqs = data["requirements"][:max_reqs]
    settings = Settings(
        _env_file=None,
        ai_provider="ollama",
        ollama_model=model,
        ollama_base_url="http://127.0.0.1:11434",
        ai_timeout_seconds=120.0,
        ai_context_tokens=1536,
        ai_max_output_tokens=1400,
        ai_case_batch=2,
        ai_keep_alive="2m",
    )
    provider = OllamaProvider(settings)
    schema = TestCaseGenerationOutput.model_json_schema()
    t0 = time.perf_counter()
    cases_out: list[dict[str, Any]] = []
    batches_ok = 0
    timeouts = 0
    blocked = 0
    vague = 0
    misclassified = 0
    trace_ok = 0
    peak_ram = 0

    for req in reqs:
        prompt = (
            f"AVAILABLE_REQUIREMENT_IDS: [{req['req_id']}]\n"
            f"REQ_REV: 1\n"
            f"CATEGORY: {req['category']}\n"
            f"GENERATE EXACTLY 2 DISTINCT TEST CASES.\n"
            f"CONSTRAINTS: {req['constraints']}\n"
            + wrap_untrusted_content("REQUIREMENT", f"{req['req_id']}: {req['text']}")
        )
        tb = time.perf_counter()
        status = "ok"
        err = ""
        try:
            resp = provider.generate_structured(
                task="generate_cases",
                system_prompt=GENERATE_CASES_SYSTEM_PROMPT,
                user_prompt=prompt,
                json_schema=schema,
                model_override=model,
            )
            raw = resp.raw_content.strip()
            if raw.startswith("```"):
                raw = "\n".join(raw.splitlines()[1:-1]).strip()
            parsed = TestCaseGenerationOutput.model_validate(json.loads(raw))
            batches_ok += 1
            for c in parsed.cases[:2]:
                d = c.model_dump(mode="json")
                rep = check_case_consistency(
                    d, requirement_id=req["req_id"], requirement_text=req["text"]
                )
                codes = [i.code for i in rep.issues]
                if req["req_id"] in d.get("requirement_refs", []):
                    trace_ok += 1
                if rep.status == "BLOCKED":
                    blocked += 1
                if "vague_assertion" in codes or "underspecified_expected" in codes:
                    vague += 1
                if any(k.startswith("misclassified_") for k in codes):
                    misclassified += 1
                cases_out.append(
                    {
                        "req_id": req["req_id"],
                        "category": req["category"],
                        "case": d,
                        "consistency_status": rep.status,
                        "issue_codes": codes,
                    }
                )
        except Exception as exc:
            msg = str(exc).lower()
            status = "timeout" if "timeout" in msg or "timed out" in msg else "error"
            if status == "timeout":
                timeouts += 1
            err = str(exc)[:240]
        ram_pct = get_memory_snapshot().used_pct
        peak_ram = max(peak_ram, ram_pct)
        print(
            f"[{req['req_id']}] status={status} dur={round(time.perf_counter() - tb, 1)}s ram={ram_pct}% {err[:80]}",
            flush=True,
        )

    n = len(cases_out)
    return {
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "requirements_tested": len(reqs),
        "target_cases": len(reqs) * 2,
        "cases_returned": n,
        "schema_valid_batch_pct": round(100.0 * batches_ok / max(1, len(reqs)), 1),
        "traceability_pct": round(100.0 * trace_ok / max(1, n), 1),
        "severe_blocked_contradictions": blocked,
        "vague_assertion_cases": vague,
        "misclassified_type_cases": misclassified,
        "timeouts": timeouts,
        "peak_host_ram_pct": peak_ram,
        "total_wall_s": round(time.perf_counter() - t0, 2),
        "nfr07_status": "FAIL_EXPERIMENTAL",
        "human_grading_status": "NOT_YET_GRADED_BY_EXTERNAL_HUMAN",
        "cases": cases_out,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live-ollama", action="store_true")
    ap.add_argument("--model", default="qwen2.5:1.5b")
    ap.add_argument("--max-reqs", type=int, default=5)
    ap.add_argument("--out", default="eval/ai_reliability_benchmark_results.json")
    args = ap.parse_args()

    out: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "deterministic_dev_30": _eval_split_deterministic(
            ROOT / "eval" / "ai_reliability_dev_30.json"
        ),
        "deterministic_holdout_10": _eval_split_deterministic(
            ROOT / "eval" / "ai_reliability_holdout_10.json"
        ),
        "ollama_holdout_live": None,
    }
    if args.live_ollama:
        import subprocess

        import httpx

        ollama_exe = r"C:\Users\kkath\AppData\Local\Programs\Ollama\ollama.exe"
        proc: subprocess.Popen[bytes] | None = None

        def _up() -> bool:
            try:
                return httpx.get("http://127.0.0.1:11434/api/tags", timeout=2.0).status_code == 200
            except Exception:
                return False

        if not _up() and Path(ollama_exe).exists():
            proc = subprocess.Popen(  # noqa: S603 - fixed local Ollama executable path
                [ollama_exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            for _ in range(40):
                if _up():
                    break
                time.sleep(0.5)
        try:
            if _up():
                out["ollama_holdout_live"] = _eval_holdout_ollama(
                    ROOT / "eval" / "ai_reliability_holdout_10.json", args.model, args.max_reqs
                )
            else:
                out["ollama_holdout_live"] = {"status": "BLOCKED", "reason": "Ollama unreachable"}
        finally:
            try:
                httpx.post(
                    "http://127.0.0.1:11434/api/chat",
                    json={"model": args.model, "messages": [], "keep_alive": 0},
                    timeout=5.0,
                )
            except Exception as unload_exc:
                print(f"WARN: failed to unload model cleanly: {unload_exc}", file=sys.stderr)
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    Path(args.out).write_text(json.dumps(out, indent=2), encoding="utf-8")
    summary = {
        k: (
            {sk: sv for sk, sv in v.items() if sk not in ("records", "cases")}
            if isinstance(v, dict)
            else v
        )
        for k, v in out.items()
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
