"""AI provider protocol, local Ollama HTTP adapter, mock fixture provider, and disabled mode."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings
from app.domain.enums import CapabilityUnavailableError, ValidationError


@dataclass
class ProviderHealth:
    reachable: bool
    provider: str
    model: str
    model_installed: bool = False
    model_digest: str = ""
    installed_models: list[str] = field(default_factory=list)
    message: str = ""


@dataclass
class ProviderResponse:
    raw_content: str
    model_tag: str
    model_digest: str
    duration_ms: int


class AIProvider(Protocol):
    name: str

    def health(self, *, model_override: str | None = None) -> ProviderHealth: ...

    def capabilities(self) -> dict[str, bool]: ...

    def generate_structured(
        self,
        *,
        task: str,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse: ...

    def chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse: ...


_UNSUPPORTED_OLLAMA_SCHEMA_KEYS = frozenset(
    {"minLength", "maxLength", "title", "default", "minItems", "maxItems", "pattern", "examples"}
)


def _simplify_schema_for_ollama(obj: Any, *, _is_property_map: bool = False) -> Any:
    """Remove JSON Schema metadata keywords that trigger Ollama 0.20.x HTTP 500 errors.

    Preserves all real field names inside `properties` (such as a field literally named `title`!).
    Full strict Pydantic v2 constraints remain enforced after generation in orchestrator.py.
    """
    if isinstance(obj, dict):
        if _is_property_map:
            # Keys here are model field names — NEVER strip them!
            return {
                field_name: _simplify_schema_for_ollama(field_schema, _is_property_map=False)
                for field_name, field_schema in obj.items()
            }
        cleaned: dict[str, Any] = {}
        for key, value in obj.items():
            if key in _UNSUPPORTED_OLLAMA_SCHEMA_KEYS:
                continue
            cleaned[key] = _simplify_schema_for_ollama(
                value, _is_property_map=(key == "properties")
            )
        return cleaned
    if isinstance(obj, list):
        return [_simplify_schema_for_ollama(item, _is_property_map=False) for item in obj]
    return obj


class OllamaProvider:
    """Local Ollama loopback adapter using /api/chat with structured JSON Schema output."""

    name = "ollama"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.base_url = settings.ollama_url.rstrip("/")
        self.default_model = settings.ollama_model

    def capabilities(self) -> dict[str, bool]:
        return {
            "structured_output": True,
            "chat": True,
            "vision": self.settings.enable_vision,
            "local_only": True,
        }

    def health(self, *, model_override: str | None = None) -> ProviderHealth:
        target_model = (model_override or self.default_model).strip()
        try:
            with httpx.Client(timeout=5.0, trust_env=False) as client:
                resp = client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                payload = resp.json()
        except Exception:
            return ProviderHealth(
                reachable=False,
                provider=self.name,
                model=target_model,
                model_installed=False,
                message=(
                    f"Ollama is not reachable at {self.base_url}. "
                    "Start Ollama locally or continue using manual workflows."
                ),
            )

        models = payload.get("models", []) if isinstance(payload, dict) else []
        installed: list[str] = []
        digest = ""
        for item in models:
            if not isinstance(item, dict):
                continue
            tag = str(item.get("name") or item.get("model") or "")
            if tag:
                installed.append(tag)
                if tag == target_model:
                    digest = str(item.get("digest", ""))[:24]

        model_installed = target_model in installed
        msg = (
            f"Connected to Ollama; model '{target_model}' is ready "
            "(EXPERIMENTAL — review all AI drafts; CPU-only laptops may see slow/timed-out batches)."
            if model_installed
            else (
                f"Connected to Ollama, but '{target_model}' is not installed. "
                f"Run: ollama pull {target_model}"
            )
        )
        return ProviderHealth(
            reachable=True,
            provider=self.name,
            model=target_model,
            model_installed=model_installed,
            model_digest=digest,
            installed_models=sorted(installed),
            message=msg,
        )

    def generate_structured(
        self,
        *,
        task: str,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse:
        del task
        model = (model_override or self.default_model).strip()
        start = time.monotonic()
        body = {
            "model": model,
            "stream": False,
            "keep_alive": self.settings.ai_keep_alive,
            "format": _simplify_schema_for_ollama(json_schema),
            "options": {
                "temperature": self.settings.ai_temperature,
                "num_ctx": self.settings.ai_context_tokens,
                "num_predict": self.settings.ai_max_output_tokens,
            },
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            with httpx.Client(
                timeout=float(self.settings.ai_timeout_seconds), trust_env=False
            ) as client:
                resp = client.post(f"{self.base_url}/api/chat", json=body)
                if resp.status_code == 404:
                    raise CapabilityUnavailableError(
                        f"Ollama model '{model}' is not installed locally. "
                        f"Run 'ollama pull {model}' or select an installed model."
                    )
                resp.raise_for_status()
                data = resp.json()
        except CapabilityUnavailableError:
            raise
        except httpx.TimeoutException as exc:
            raise CapabilityUnavailableError(
                f"Ollama request timed out after {self.settings.ai_timeout_seconds}s "
                f"(model='{model}'). On CPU-only 8 GB laptops, set AI_CASE_BATCH=1, "
                "AI_CONTEXT_TOKENS=1536, MEMORY_PROFILE=low_memory, or switch to "
                "AI_PROVIDER=disabled for instant offline deterministic QA."
            ) from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            raise CapabilityUnavailableError(
                f"Ollama returned HTTP {status} for model '{model}'. "
                "Check Ollama logs or try a smaller context/batch."
            ) from exc
        except httpx.HTTPError as exc:
            raise CapabilityUnavailableError(
                f"Unable to reach local Ollama at {self.base_url}. "
                "Manual editing and exports remain available."
            ) from exc
        except ValueError as exc:
            raise ValidationError(
                "Ollama returned a non-JSON HTTP payload.", code="ai_bad_response"
            ) from exc

        message = data.get("message") if isinstance(data, dict) else None
        content = message.get("content", "") if isinstance(message, dict) else ""
        if not isinstance(content, str) or not content.strip():
            raise ValidationError("Ollama returned an empty response.", code="ai_empty_response")
        elapsed_ms = int((time.monotonic() - start) * 1000)
        return ProviderResponse(
            raw_content=content,
            model_tag=str(data.get("model") or model),
            model_digest="",
            duration_ms=elapsed_ms,
        )

    def chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse:
        return self.generate_structured(
            task="mentor_answer",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            json_schema=json_schema,
            model_override=model_override,
        )


class MockProvider:
    """Deterministic offline provider for automated testing and smoke demos without Ollama."""

    name = "mock"

    def __init__(self, settings: Settings | None = None) -> None:
        self.default_model = settings.ollama_model if settings else "mock-deterministic-v1"

    def capabilities(self) -> dict[str, bool]:
        return {"structured_output": True, "chat": True, "vision": False, "local_only": True}

    def health(self, *, model_override: str | None = None) -> ProviderHealth:
        model = model_override or self.default_model
        return ProviderHealth(
            reachable=True,
            provider=self.name,
            model=model,
            model_installed=True,
            model_digest="mock-digest-0001",
            installed_models=[model],
            message="Mock offline provider active (synthetic responses for testing).",
        )

    def generate_structured(
        self,
        *,
        task: str,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse:
        del system_prompt, json_schema
        model = model_override or self.default_model
        req_ids = sorted(set(re.findall(r"\bREQ-\d{3,}\b", user_prompt)))
        src_ids = sorted(set(re.findall(r"source_id=([A-Za-z0-9-]+)", user_prompt)))
        case_ids = sorted(set(re.findall(r"\bTC-\d{3,}\b", user_prompt)))

        if task == "analyze":
            payload: dict[str, Any] = {
                "requirements": [
                    {
                        "title": "Extracted Functional Requirement (Review Needed)",
                        "content": "Review the uploaded source text and refine exact acceptance criteria.",
                        "source_locator": "Section 1",
                        "source_excerpt": user_prompt[:180].replace("\n", " "),
                        "assumptions": ["Exact error message copy is not yet confirmed."],
                        "questions": ["What are the exact boundary limits and error codes?"],
                    }
                ],
                "workflows": ["User opens target flow -> submits inputs -> observes outcome"],
                "roles": ["Standard user"],
                "preconditions": ["Authorized test environment is available"],
                "business_rules": ["Inputs must be validated before state changes"],
                "dependencies": ["Backend API availability"],
                "missing_questions": ["Are there rate limits or lockout thresholds?"],
                "risk_areas": ["Boundary validation and unauthorized access"],
                "assumptions": ["Mock analysis output; verify against source document."],
                "cited_source_ids": src_ids,
            }
        elif task == "generate_cases":
            max_match = re.search(r"MAX_CASES=(\d+)", user_prompt)
            count = min(max(int(max_match.group(1)) if max_match else 3, 1), 10)
            req_ref = req_ids[:1]
            types_found = re.findall(
                r"\b(positive|negative|equivalence|boundary|validation|ui|accessibility|smoke|regression)\b",
                user_prompt,
            )
            palette = types_found or ["positive", "negative", "boundary", "validation"]
            cases = []
            rev_match = re.search(r"REQ_REV=(\d+)", user_prompt)
            req_rev_no = int(rev_match.group(1)) if rev_match else 1
            for idx in range(count):
                ctype = palette[idx % len(palette)]
                cases.append(
                    {
                        "title": f"{ctype.title()} verification scenario #{idx + 1}",
                        "requirement_refs": req_ref,
                        "requirement_revision": req_rev_no if req_ref else None,
                        "is_exploratory": not bool(req_ref),
                        "test_objective": f"Verify {ctype} behavior for scenario #{idx + 1}.",
                        "test_technique": (
                            "boundary_value_analysis" if ctype == "boundary" else f"{ctype}_testing"
                        ),
                        "type": ctype,
                        "priority": "P1" if idx == 0 else "P2",
                        "preconditions": ["Authorized QA environment is accessible."],
                        "input_data": ["<test_input_placeholder>"],
                        "steps": [
                            {
                                "action": f"Prepare {ctype} test input #{idx + 1}.",
                                "data_ref": "<test_input_placeholder>",
                                "expected": "Input is ready without exposing real credentials.",
                            },
                            {
                                "action": "Submit the action under test and observe feedback.",
                                "data_ref": None,
                                "expected": f"System handles the {ctype} scenario per specification.",
                            },
                        ],
                        "expected_summary": f"Observed behavior matches requirement for {ctype} case #{idx + 1}.",
                        "confirmed_facts": ["Derived from provided requirement context."],
                        "assumptions": [
                            "Generated by offline mock provider; review before approval."
                        ],
                        "unanswered_questions": (
                            []
                            if req_ref
                            else ["No requirement reference supplied; link a requirement."]
                        ),
                    }
                )
            payload = {
                "cases": cases,
                "coverage_notes": [f"Generated {len(cases)} draft case(s) for review."],
            }
        elif task == "draft_bug":
            has_actual = "ACTUAL_BEHAVIOR: (missing)" not in user_prompt
            missing = []
            if not has_actual:
                missing.append("actual")
            if "BUILD: (missing)" in user_prompt:
                missing.append("build")
            if "ENVIRONMENT: (missing)" in user_prompt:
                missing.append("environment")
            payload = {
                "title": "Observed behavior differs from expected requirement",
                "description": "Draft defect created from tester notes. Review and verify before export.",
                "preconditions": "Authorized QA test setup as noted by tester.",
                "steps": [
                    "Open the affected workflow in the authorized test environment.",
                    "Perform the documented test steps.",
                    "Observe the actual behavior.",
                ],
                "expected": "Behavior matches the approved requirement specification.",
                "actual": (
                    "See tester-provided observation (review exact wording)."
                    if has_actual
                    else "Unknown (not provided by tester)"
                ),
                "severity": "Medium",
                "severity_rationale": "Moderate functional impact assumed pending tester confirmation.",
                "priority": "P2",
                "priority_rationale": "Standard scheduling priority pending release deadline review.",
                "reproducibility": "Unknown",
                "missing_fields": missing,
                "suspected_cause_hypothesis": "",
            }
        else:
            refs = req_ids + case_ids
            payload = {
                "answer": (
                    f"Based on project context, referenced items: {', '.join(refs)}."
                    if refs
                    else "No supporting requirements or test cases were found in this project for that question."
                ),
                "referenced_ids": refs,
                "assumptions": [
                    "Read-only mentor mode: cannot execute tests or modify records.",
                    "Offline mock response; switch to Ollama for local LLM inference.",
                ],
                "suggested_next_steps": [
                    "Review linked requirements for ambiguities.",
                    "Approve reviewed draft test cases before adding to a run.",
                ],
            }

        return ProviderResponse(
            raw_content=json.dumps(payload),
            model_tag=model,
            model_digest="mock-digest-0001",
            duration_ms=5,
        )

    def chat(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        model_override: str | None = None,
    ) -> ProviderResponse:
        return self.generate_structured(
            task="mentor_answer",
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            json_schema=json_schema,
            model_override=model_override,
        )


class DisabledProvider:
    """Explicit offline mode when AI is turned off (manual workflows keep working)."""

    name = "disabled"

    def capabilities(self) -> dict[str, bool]:
        return {"structured_output": False, "chat": False, "vision": False, "local_only": True}

    def health(self, *, model_override: str | None = None) -> ProviderHealth:
        del model_override
        return ProviderHealth(
            reachable=False,
            provider=self.name,
            model="",
            model_installed=False,
            message="AI provider is disabled. Manual QA workflows and exports remain fully available.",
        )

    def generate_structured(self, **_kwargs: Any) -> ProviderResponse:
        raise CapabilityUnavailableError(
            "AI provider is disabled. Use manual editing or enable Ollama in settings."
        )

    def chat(self, **_kwargs: Any) -> ProviderResponse:
        raise CapabilityUnavailableError("AI provider is disabled.")


def build_provider(settings: Settings) -> AIProvider:
    if settings.ai_provider == "mock":
        return MockProvider(settings)
    if settings.ai_provider == "disabled":
        return DisabledProvider()
    return OllamaProvider(settings)
