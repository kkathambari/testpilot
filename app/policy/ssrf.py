"""SSRF & unsafe URL validation for all outbound network features (Phase 1.2).

Defends against:
- Unsafe protocols (file, gopher, ftp, javascript, data, blob, etc.)
- Embedded URL credentials (user:pass@host)
- Backslashes, CRLF control chars, and encoded path traversal (%2e%2e, ..)
- Cloud metadata endpoints (169.254.169.254, metadata.google.internal, fd00:ec2::254, etc.)
- Alternate IP encodings (decimal integer, hex, octal, shortened IPv4, IPv4-mapped IPv6)
- Unspecified (0.0.0.0, ::), link-local, multicast, and reserved IP ranges
- Unapproved loopback and private network targets (while allowing explicitly configured local envs)
- Optional DNS resolution check to catch hostnames resolving to prohibited IPs (DNS rebinding guard)
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "metadata",
        "instance-data",
        "169.254.169.254",
        "169.254.170.2",
        "100.100.100.200",
        "fd00:ec2::254",
    }
)

_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.169.254/32"),
    ipaddress.ip_network("169.254.170.2/32"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)

_CONTROL_OR_UNSAFE_RE = re.compile(r"[\x00-\x1f\x7f\\]")
_IPV4_INT_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)$", re.IGNORECASE)
_IPV4_DOTTED_RE = re.compile(r"^(?:0x[0-9a-f]+|\d+)(?:\.(?:0x[0-9a-f]+|\d+)){1,3}$", re.IGNORECASE)


@dataclass(frozen=True)
class UrlSafetyResult:
    safe: bool
    reason: str
    code: str = ""
    normalized_origin: str = ""


def _parse_single_ipv4_part(part: str) -> int | None:
    low = part.lower()
    try:
        if low.startswith("0x"):
            return int(low, 16)
        if len(low) > 1 and low.startswith("0") and low.isdigit():
            return int(low, 8)
        return int(low, 10)
    except ValueError:
        return None


def parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Parse standard AND alternate IPv4/IPv6 representations (decimal, hex, octal, short dotted)."""
    clean = host.strip().lower().strip("[]")
    if not clean:
        return None

    # Standard IPv4 / IPv6 (also unwraps IPv6 zone IDs if present)
    no_zone = clean.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(no_zone)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        return ip
    except ValueError:
        pass

    # Single integer / hex / octal IPv4 (e.g. 2130706433, 0x7f000001, 017700000001)
    if _IPV4_INT_RE.match(clean):
        val = _parse_single_ipv4_part(clean)
        if val is not None and 0 <= val <= 0xFFFFFFFF:
            return ipaddress.IPv4Address(val)

    # Shortened or mixed-radix dotted IPv4 (e.g. 127.1, 0177.0.0.1, 0x7f.0.0.1)
    if _IPV4_DOTTED_RE.match(clean):
        parts = clean.split(".")
        nums: list[int] = []
        for p in parts:
            v = _parse_single_ipv4_part(p)
            if v is None or v < 0:
                return None
            nums.append(v)
        if len(nums) == 2:
            if nums[0] <= 255 and nums[1] <= 0xFFFFFF:
                return ipaddress.IPv4Address((nums[0] << 24) | nums[1])
        elif len(nums) == 3:
            if nums[0] <= 255 and nums[1] <= 255 and nums[2] <= 0xFFFF:
                return ipaddress.IPv4Address((nums[0] << 24) | (nums[1] << 16) | nums[2])
        elif len(nums) == 4 and all(n <= 255 for n in nums):
            return ipaddress.IPv4Address(
                (nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3]
            )
    return None


def has_path_traversal(raw_path: str) -> bool:
    """Detect raw or double-URL-encoded traversal segments and backslashes."""
    cur = raw_path
    for _ in range(3):
        if "\\" in cur or "\x00" in cur:
            return True
        segments = cur.split("/")
        if any(seg == ".." for seg in segments):
            return True
        decoded = unquote(cur)
        if decoded == cur:
            break
        cur = decoded
    return False


def _is_ip_metadata(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in _METADATA_NETWORKS)


def _check_ip_allowed(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_loopback: bool,
    allow_private: bool,
) -> UrlSafetyResult | None:
    """Return a failing UrlSafetyResult if ip is disallowed, else None."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if _is_ip_metadata(ip):
        return UrlSafetyResult(
            False, "Cloud metadata endpoints are unconditionally blocked.", "ssrf_metadata"
        )
    if ip.is_link_local:
        return UrlSafetyResult(
            False, "Link-local IP addresses are blocked.", "ssrf_link_local"
        )
    if ip.is_unspecified:
        return UrlSafetyResult(
            False, "Unspecified IP address (0.0.0.0 / ::) is blocked.", "ssrf_unspecified"
        )
    if ip.is_multicast:
        return UrlSafetyResult(
            False, "Multicast IP addresses are blocked.", "ssrf_multicast"
        )
    if ip.is_loopback and not allow_loopback:
        return UrlSafetyResult(
            False,
            "Loopback IP address is blocked unless explicitly approved for local development.",
            "ssrf_loopback",
        )
    if ip.is_private and not ip.is_loopback and not allow_private:
        return UrlSafetyResult(
            False,
            "Private network IP address is blocked unless explicitly approved.",
            "ssrf_private_network",
        )
    if ip.is_reserved and not ip.is_loopback and not ip.is_private:
        return UrlSafetyResult(
            False, "Reserved IP range is blocked.", "ssrf_reserved"
        )
    return None


def validate_url_safety(
    url: str,
    *,
    allow_loopback: bool = False,
    allow_private: bool = False,
    allowed_schemes: frozenset[str] = ALLOWED_HTTP_SCHEMES,
    resolve_dns: bool = False,
    check_traversal: bool = True,
) -> UrlSafetyResult:
    """Validate URL against SSRF, unsafe schemes, embedded credentials, and traversal."""
    raw = (url or "").strip()
    if not raw:
        return UrlSafetyResult(False, "URL is empty.", "invalid_url")
    if _CONTROL_OR_UNSAFE_RE.search(raw):
        return UrlSafetyResult(
            False, "URL contains control characters or backslashes.", "invalid_url"
        )

    parsed = urlparse(raw)
    scheme = parsed.scheme.lower()
    if scheme not in allowed_schemes:
        return UrlSafetyResult(
            False, f"Disallowed URL scheme '{scheme or '(none)'}'.", "unsafe_scheme"
        )
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return UrlSafetyResult(
            False, "Embedded credentials in URLs are prohibited.", "embedded_credentials"
        )
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if not host:
        return UrlSafetyResult(False, "URL is missing a valid hostname.", "invalid_url")

    # Reject URL-encoded host tricks (e.g. %31%32%37.0.0.1)
    if "%" in host:
        return UrlSafetyResult(
            False, "Percent-encoded characters in hostname are prohibited.", "ssrf_encoded_host"
        )

    if check_traversal and has_path_traversal(parsed.path or ""):
        return UrlSafetyResult(
            False, "URL path contains traversal sequence.", "path_traversal"
        )

    # Check port validity
    try:
        port = parsed.port
    except ValueError:
        return UrlSafetyResult(False, "URL contains an invalid port.", "invalid_url")

    # Block well-known cloud metadata hostnames unconditionally
    if host in _BLOCKED_METADATA_HOSTS or host.endswith(".metadata.google.internal"):
        return UrlSafetyResult(
            False, "Cloud metadata endpoints are unconditionally blocked.", "ssrf_metadata"
        )

    # Check localhost alias
    if host == "localhost" or host.endswith(".localhost"):
        if not allow_loopback:
            return UrlSafetyResult(
                False,
                "Localhost target is blocked unless explicitly approved for local development.",
                "ssrf_loopback",
            )
    else:
        lit_ip = parse_ip_literal(host)
        if lit_ip is not None:
            # Disallow obfuscated non-canonical IPv4 literals (hex/octal/int/short) unconditionally
            canon_str = str(lit_ip)
            if isinstance(lit_ip, ipaddress.IPv4Address) and host != canon_str:
                return UrlSafetyResult(
                    False,
                    "Non-canonical IP address encoding (octal/hex/integer/short) is blocked.",
                    "ssrf_alt_ip",
                )
            ip_err = _check_ip_allowed(
                lit_ip, allow_loopback=allow_loopback, allow_private=allow_private
            )
            if ip_err is not None:
                return ip_err
        elif resolve_dns:
            try:
                addr_infos = socket.getaddrinfo(
                    host, port or (443 if scheme == "https" else 80), proto=socket.IPPROTO_TCP
                )
            except OSError:
                return UrlSafetyResult(
                    False, f"DNS resolution failed for host '{host}'.", "dns_failed"
                )
            for info in addr_infos:
                sock_ip = info[4][0]
                parsed_res = parse_ip_literal(str(sock_ip))
                if parsed_res is not None:
                    ip_err = _check_ip_allowed(
                        parsed_res, allow_loopback=allow_loopback, allow_private=allow_private
                    )
                    if ip_err is not None:
                        return UrlSafetyResult(
                            False,
                            f"DNS resolved '{host}' to disallowed IP ({ip_err.code}).",
                            f"dns_{ip_err.code}",
                        )

    netloc = f"[{host}]" if ":" in host else host
    if port is not None:
        netloc = f"{netloc}:{port}"
    return UrlSafetyResult(True, "ok", normalized_origin=f"{scheme}://{netloc}")
