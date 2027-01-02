# AI Reliability & Test-Case Quality Report (`v3.2`)

**Date:** 2027-01-01
**Branch:** `feat/release-quality-hardening`
**Datasets:** [ai_reliability_dev_30.json](ai_reliability_dev_30.json) (`30` reqs, 10 categories) · [ai_reliability_holdout_10.json](ai_reliability_holdout_10.json) (`10` reqs, zero overlap) · [phase1b_dataset.json](phase1b_dataset.json) (historical)
**Machine-Readable Results:** [ai_reliability_benchmark_results.json](ai_reliability_benchmark_results.json)
**Prompt Version:** `v3.2` (domain-neutral, explicit anti-disclosure, anti-vagueness, and test-type accuracy rules)

> **Honesty rule:** Deterministic validation, automated rubric metrics, and human grading are strictly separated below. Automated scores do **not** prove usefulness without human review. **`NFR-07` remains `FAILED / EXPERIMENTAL` for live `qwen2.5:1.5b`.**

---

## 1. Key Engineering Improvements (Phase 3)

1. **Semantic privacy & authorization contradiction guards (`app/ai/consistency.py`):**
   - Strengthened `privacy_email_disclosure` to catch indirect branching phrasings from the real `REQ-001` (*"identifies an non-existent email address"*) and `REQ-003` (*"where an email either exists or does not exist"*) live failures — verified zero false positives on properly worded non-disclosure cases.
   - Added `authorization_violation` (`BLOCKED`) flagging unauthorized/unauthenticated actions expected to succeed.
2. **Assertion specificity, test-type alignment, unsupported assumptions & feasibility (`app/ai/consistency.py`):**
   - `check_assertion_specificity()`: flags vague expected phrases (`works correctly`, `validation happens`, `appropriate message`, `proper response`, `correctly handles`, `handled securely`, `behaves as expected`).
   - `check_test_type_alignment()`: flags polarity/category mismatches (e.g., negative/invalid labeled `positive`, boundary labeled `validation`, accessibility labeled `functional`).
   - `check_unsupported_assumptions()`: flags HTTP status codes asserted without requirement support.
   - `check_execution_feasibility()`: flags missing preconditions or empty steps.
3. **Test-type accuracy fix in deterministic generator (`app/ai/test_design.py`, `D-12`):**
   - Our new `check_test_type_alignment()` immediately caught `3` real misclassifications in `dev_30` (`DEV-ER-01`, `DEV-ER-03`, `DEV-A1-03` labeled `positive`). Fixed primary-case type inference to emit `accessibility` / `negative` accurately.
4. **Domain-neutral prompt `v3.2` (`app/ai/prompts.py`):**
   - Added explicit anti-disclosure, anti-unauthorized-success, anti-vagueness, and type-classification instructions with zero business-specific anchors.

---

## 2. Deterministic Validation Results (`app/ai/test_design.py`, zero LLM)

| Metric | Dev (`30` reqs, `76` cases) | Holdout (`10` reqs, `28` cases) | Target | Status |
|---|---:|---:|---:|---|
| Schema validity | **`100.0%`** | **`100.0%`** | `100%` | **PASS** |
| Requirement traceability | **`100.0%`** | **`100.0%`** | `100%` | **PASS** |
| Severe `BLOCKED` contradictions | **`0`** | **`0`** | `0` | **PASS** |
| Vague assertions | **`0`** | **`0`** | — | **PASS** |
| Misclassified test types | **`0`** (was `3` pre-`D-12`) | **`0`** | — | **PASS** |
| Unsupported HTTP assumptions | **`0`** | **`0`** | `<5%` | **PASS** |
| Duplicate rate (Jaccard ≥0.85) | **`1.3%`** | **`3.6%`** | `<5%` | **PASS** |
| Execution time | **`18.31 ms`** | **`3.23 ms`** | — | **PASS** |

---

## 3. Live Ollama `qwen2.5:1.5b` Before/After Comparison

| Metric | Phase 1B `v3.0` (`phase1b_dataset`, 30 target) | Post-Push `v3.1` (`phase1b_dataset`, 30 target) | **Phase 3 `v3.2` (`holdout_10`, first 6 reqs / 12 target)** |
|---|---:|---:|---:|
| Batches OK / schema valid | `90.0%` | `93.3%` (`14/15`) | **`100.0%` (`6/6`)** |
| Cases returned / target | `23 / 30` (`76.7%`) | `28 / 30` (`93.3%`) | `10 / 12` (`83.3%`, 2×1-case batches) |
| Traceability | `100.0%` | `100.0%` | **`100.0%`** |
| Cross-module bleed | `7` | **`0`** | **`0`** |
| Severe `BLOCKED` contradictions | `0` | `2` (`REQ-001`, `REQ-003`) | **`0`** (incl. `HLD-PR-01`, `HLD-AZ-01`) |
| Misclassified test types | N/A | N/A | **`0`** |
| **Vague assertion cases flagged** | N/A | N/A | **`5 / 10` (`50%`)** — flagged for review |
| Timeouts | `1` | `1` | **`0`** |
| Peak host RAM | — | `94%` | `93%` (`7.65 GB` host) |
| Total wall time | `1319.14 s` | `1091.16 s` | `359.85 s` (`~60 s/req`) |
| **Human grading status** | `66.6/100` (`7/30` usable) | Automated rubric only | **`NOT_YET_GRADED_BY_EXTERNAL_HUMAN`** |
| **`NFR-07` Verdict** | `FAIL` | `FAIL` | **`FAIL / EXPERIMENTAL`** |

*Note:* The three runs above span two different dataset sizes (`phase1b_dataset` 30-target vs `holdout_10` 6-req subset) and are reported side-by-side transparently without claiming strict statistical equivalence.

---

## 4. Known Limitations & Honest Conclusion

- Small local `qwen2.5:1.5b` (`986 MB`) achieves strong structure (`100%` schema valid, `0` timeouts, `0` severe contradictions on holdout-6) **but still produces vague assertions in `5/10` (`50%`) of returned cases** and occasionally returns `1` case instead of `2`.
- All vague/uncertain outputs are **flagged (`NEEDS_REQUIREMENT_CLARIFICATION`) and routed to human review**, never silently marked passing.
- **Keep `AI_PROVIDER=disabled` as the default** and **use the classical deterministic test-design engine** for reliable instant zero-LLM baseline test design.
- **`NFR-07` remains `FAILED / EXPERIMENTAL`** until independent human grading of a full 30-case live LLM run meets `>=80%` usable cases with `0` severe contradictions.
