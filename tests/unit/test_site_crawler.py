"""Unit tests for bounded read-only site crawler link classification & safety denylist."""

from __future__ import annotations

import pytest
from app.runners.site_crawler import canonical_crawl_key, classify_link


@pytest.mark.unit
def test_classify_link_allows_safe_in_scope_and_blocks_unsafe() -> None:
    origins = ["https://staging.example.com"]
    paths = ["/demo/app"]
    base = "https://staging.example.com/demo/app/dashboard"
    visited = {canonical_crawl_key(base)}

    # Allowed relative & absolute in-scope pages
    ok, url, reason = classify_link(
        "users", "Users", base, allowed_origins=origins, allowed_paths=paths, visited=visited
    )
    assert ok is True and url == "https://staging.example.com/demo/app/users" and reason == "ok"

    ok2, url2, _ = classify_link(
        "/demo/app/reports?page=2#top",
        "Reports",
        base,
        allowed_origins=origins,
        allowed_paths=paths,
        visited=visited,
    )
    assert ok2 is True and url2 == "https://staging.example.com/demo/app/reports"

    # Rejects already visited
    ok_v, _, r_v = classify_link(
        "/demo/app/dashboard/",
        "Home",
        base,
        allowed_origins=origins,
        allowed_paths=paths,
        visited=visited,
    )
    assert not ok_v and r_v == "already_visited"

    # Rejects out-of-scope origin and path prefix
    assert (
        classify_link(
            "https://evil.example.com/demo/app/x",
            "Ext",
            base,
            allowed_origins=origins,
            allowed_paths=paths,
            visited=visited,
        )[2]
        == "out_of_scope"
    )
    assert (
        classify_link(
            "/other/page",
            "Other",
            base,
            allowed_origins=origins,
            allowed_paths=paths,
            visited=visited,
        )[2]
        == "out_of_scope"
    )

    # Rejects destructive / logout / download keywords in URL OR link text
    for href, txt in [
        ("/demo/app/logout", "Exit"),
        ("/demo/app/account", "Sign Out"),
        ("/demo/app/users/delete/5", "User 5"),
        ("/demo/app/items/remove", "Clear"),
        ("/demo/app/billing/pay", "Billing"),
        ("/demo/app/export-data", "Data"),
    ]:
        allowed, _, why = classify_link(
            href, txt, base, allowed_origins=origins, allowed_paths=paths, visited=visited
        )
        assert not allowed and why == "denied_destructive_or_logout", (
            f"{href} ({txt}) should be blocked"
        )

    # Rejects non-HTML assets, fragments, and unsafe schemes
    assert (
        classify_link(
            "/demo/app/manual.pdf",
            "PDF",
            base,
            allowed_origins=origins,
            allowed_paths=paths,
            visited=visited,
        )[2]
        == "non_html_asset"
    )
    assert (
        classify_link(
            "#section", "Jump", base, allowed_origins=origins, allowed_paths=paths, visited=visited
        )[2]
        == "fragment_or_empty"
    )
    assert (
        classify_link(
            "javascript:void(0)",
            "JS",
            base,
            allowed_origins=origins,
            allowed_paths=paths,
            visited=visited,
        )[2]
        == "unsupported_scheme"
    )
    assert (
        classify_link(
            "mailto:qa@example.com",
            "Mail",
            base,
            allowed_origins=origins,
            allowed_paths=paths,
            visited=visited,
        )[2]
        == "unsupported_scheme"
    )
