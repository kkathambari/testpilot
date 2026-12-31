"""Browser network policy engine separating discovery, inspection, execution & mutation (Phase 1.1).

Four explicit modes:
- ``readonly_discovery``: Site crawler. Permits ONLY safe read-only HTTP methods (GET/HEAD/OPTIONS)
  within approved origins/paths; blocks POST/PUT/PATCH/DELETE, GraphQL mutations (including POST
  and GET query mutations), WebSockets, sendBeacon (resource_type=ping), form-submit navigations,
  unsafe schemes, and unapproved redirects. Fails closed on any policy evaluation error.
- ``readonly_inspection``: Website Inspector read-only snapshots/scans. Same strict read-only guard.
- ``approved_execution``: Workflow replay without mutation approval. Allows in-scope GET/HEAD/OPTIONS
  and safe UI reads; blocks unapproved POST/PUT/PATCH/DELETE, GraphQL mutations, and WebSockets.
- ``authorized_mutation``: Explicitly approved functional mutation testing. Permits in-scope HTTP
  methods (GET/HEAD/OPTIONS/POST/PUT/PATCH/DELETE) while still blocking unsafe schemes, out-of-scope
  origins/paths, SSRF destinations, and unapproved redirects.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import parse_qs, urlparse

from app.runners.policy_adapter import is_url_in_scope


class NetworkPolicyMode(StrEnum):
    READONLY_DISCOVERY = "readonly_discovery"
    READONLY_INSPECTION = "readonly_inspection"
    APPROVED_EXECUTION = "approved_execution"
    AUTHORIZED_MUTATION = "authorized_mutation"


SAFE_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MUTATING_HTTP_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
ALL_PERMITTED_METHODS = SAFE_READ_METHODS | MUTATING_HTTP_METHODS

_GRAPHQL_MUTATION_RE = re.compile(r"(?is)\bmutation\b\s*(?:[A-Za-z_][A-Za-z0-9_]*)?\s*[({]")
_MUTATION_RESOURCE_TYPES = frozenset({"beacon", "ping"})
_BLOCKED_WS_SCHEMES = frozenset({"ws", "wss"})

# Client-side defensive init script injected in read-only modes to stop JS-initiated mutations
# BEFORE they even leave the page (defense in depth alongside Playwright context.route()).
READONLY_INIT_SCRIPT = r"""(() => {
  try {
    // 1. Block navigator.sendBeacon
    if (typeof navigator !== 'undefined' && navigator.sendBeacon) {
      Object.defineProperty(navigator, 'sendBeacon', {
        configurable: false,
        writable: false,
        value: function() { return false; }
      });
    }
    // 2. Block programmatic & event-driven HTML form submissions
    const blockSubmit = (ev) => {
      if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
      if (ev && typeof ev.stopImmediatePropagation === 'function') ev.stopImmediatePropagation();
      return false;
    };
    window.addEventListener('submit', blockSubmit, true);
    if (typeof HTMLFormElement !== 'undefined') {
      HTMLFormElement.prototype.submit = function() { return false; };
      if (HTMLFormElement.prototype.requestSubmit) {
        HTMLFormElement.prototype.requestSubmit = function() { return false; };
      }
    }
    // 3. Block WebSocket creation inside read-only discovery/inspection contexts
    if (typeof window !== 'undefined' && typeof window.WebSocket !== 'undefined') {
      const BlockedWS = function() {
        throw new DOMException('WebSocket blocked by TestPilot read-only policy.', 'SecurityError');
      };
      BlockedWS.CONNECTING = 0; BlockedWS.OPEN = 1; BlockedWS.CLOSING = 2; BlockedWS.CLOSED = 3;
      Object.defineProperty(window, 'WebSocket', {
        configurable: false,
        writable: false,
        value: BlockedWS
      });
    }
  } catch (_e) {
    // Fail-safe: network-level Playwright route handler still enforces hard blocks.
  }
})();"""


@dataclass(frozen=True)
class NetworkDecision:
    allowed: bool
    reason: str
    event_kind: str = "ok"  # "ok" | "scope_blocked" | "policy_blocked"


def is_readonly_mode(mode: NetworkPolicyMode) -> bool:
    return mode in {
        NetworkPolicyMode.READONLY_DISCOVERY,
        NetworkPolicyMode.READONLY_INSPECTION,
        NetworkPolicyMode.APPROVED_EXECUTION,
    }


def _looks_like_graphql_mutation(url: str, post_data: str | None) -> bool:
    """Detect GraphQL mutation operations in JSON/raw bodies OR GET ?query= parameters."""
    if post_data:
        raw = post_data.strip()
        if raw.startswith("{"):
            try:
                parsed = json.loads(raw)
                items = parsed if isinstance(parsed, list) else [parsed]
                for item in items:
                    if isinstance(item, dict):
                        q = str(item.get("query") or "")
                        op_type = str(item.get("operationType") or "").lower()
                        if op_type == "mutation" or _GRAPHQL_MUTATION_RE.search(q):
                            return True
            except json.JSONDecodeError:
                if _GRAPHQL_MUTATION_RE.search(raw):
                    return True
        elif _GRAPHQL_MUTATION_RE.search(raw):
            return True

    # Also inspect GET query parameters (e.g. /graphql?query=mutation{...})
    parsed_url = urlparse(url)
    if "graphql" in (parsed_url.path or "").lower() or "query=" in (parsed_url.query or "").lower():
        qs = parse_qs(parsed_url.query)
        for q_val in qs.get("query", []):
            if _GRAPHQL_MUTATION_RE.search(q_val):
                return True
    return False


def evaluate_browser_request(
    *,
    mode: NetworkPolicyMode,
    url: str,
    method: str,
    resource_type: str = "",
    post_data: str | None = None,
    allowed_origins: list[str],
    allowed_paths: list[str] | None = None,
    allow_form_submit: bool = False,
    headers: dict[str, str] | None = None,
) -> NetworkDecision:
    """Pure fail-closed evaluator for Playwright intercepted browser requests."""
    try:
        parsed = urlparse(url)
        scheme = parsed.scheme.lower()
        norm_method = (method or "").upper().strip()
        res_type = (resource_type or "").lower().strip()

        # 1. Block WebSocket protocols in read-only modes (or out-of-scope always)
        if scheme in _BLOCKED_WS_SCHEMES:
            return NetworkDecision(
                False,
                f"Blocked WebSocket connection under '{mode.value}' policy",
                "policy_blocked",
            )

        # 2. Enforce strict HTTP(S) + origin/path allowlist + SSRF guard
        if not is_url_in_scope(
            url, allowed_origins=allowed_origins, allowed_paths=allowed_paths
        ):
            return NetworkDecision(
                False,
                "Blocked out-of-scope or unsafe URL request",
                "scope_blocked",
            )

        # 3. Allowlisted HTTP methods only
        if norm_method not in ALL_PERMITTED_METHODS:
            return NetworkDecision(
                False,
                f"Blocked disallowed HTTP method '{norm_method or 'UNKNOWN'}'",
                "policy_blocked",
            )

        # 4. Authorized mutation mode allows in-scope mutations after scope/SSRF checks
        if mode == NetworkPolicyMode.AUTHORIZED_MUTATION:
            return NetworkDecision(True, "ok")

        # 5. Read-only / non-mutating modes: block beacons, mutations, GraphQL mutations
        if res_type in _MUTATION_RESOURCE_TYPES:
            return NetworkDecision(
                False,
                f"Blocked '{res_type}' beacon request under '{mode.value}' policy",
                "policy_blocked",
            )

        if norm_method in MUTATING_HTTP_METHODS:
            # Allow read-only GraphQL queries? Only if NOT a mutation? NO — prompt specifies:
            # "Block POST, PUT, PATCH, DELETE, and other mutating requests by default.
            #  Handle GraphQL safely because a GraphQL mutation may use POST."
            if _looks_like_graphql_mutation(url, post_data):
                return NetworkDecision(
                    False,
                    "Blocked GraphQL mutation (POST) under read-only policy",
                    "policy_blocked",
                )
            return NetworkDecision(
                False,
                f"Blocked mutating HTTP {norm_method} request under '{mode.value}' policy",
                "policy_blocked",
            )

        # Even GET requests must not carry GraphQL mutations
        if _looks_like_graphql_mutation(url, post_data):
            return NetworkDecision(
                False,
                "Blocked GraphQL mutation (GET) under read-only policy",
                "policy_blocked",
            )

        # Block form-encoded submissions that appear on read-only modes
        if not allow_form_submit and headers:
            ct = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
            if "application/x-www-form-urlencoded" in ct or "multipart/form-data" in ct:
                return NetworkDecision(
                    False,
                    f"Blocked form submission ({norm_method}) under '{mode.value}' policy",
                    "policy_blocked",
                )

        return NetworkDecision(True, "ok")
    except Exception:
        # Fail closed unconditionally if policy evaluation fails!
        return NetworkDecision(
            False,
            "Blocked request because network policy evaluation failed closed",
            "policy_blocked",
        )
