"""Disposable database migration upgrade/rollback/data-preservation verification."""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from app.domain.time_utils import utc_now


@pytest.mark.integration
def test_disposable_migration_upgrade_rollback_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "disposable_migration_check.db"
    url = f"sqlite:///{db_path.as_posix()}"
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)

    # 1) Fresh upgrade to head (c7a1f3e9b210)
    command.upgrade(cfg, "head")
    eng = sa.create_engine(url, connect_args={"check_same_thread": False})
    try:
        with eng.connect() as conn:
            rev = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
            assert rev == "c7a1f3e9b210"
            insp = sa.inspect(conn)
            assert "pilot_comparison_entries" in insp.get_table_names()
            f_cols = {c["name"] for c in insp.get_columns("findings")}
            assert {"rationale", "element_selector", "repro_steps_json"} <= f_cols
            wf_cols = {c["name"] for c in insp.get_columns("workflows")}
            assert {"requirement_id", "case_id"} <= wf_cols

            # Seed project + finding row at head
            now = utc_now().isoformat()
            conn.execute(
                sa.text(
                    "INSERT INTO projects (id, name, key, description, timezone, data_policy_note, "
                    "scope_acknowledged, version, created_at, updated_at) "
                    "VALUES ('p1', 'MigTest', 'MIG', '', 'Asia/Kolkata', '', 1, 1, :t, :t)"
                ),
                {"t": now},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO findings (id, project_id, display_id, rule_id, category, title, "
                    "actual, status, suspected_severity, confidence_label, review_note, rationale, "
                    "element_selector, repro_steps_json, fingerprint, version, created_at, updated_at) "
                    "VALUES ('f1', 'p1', 'FND-001', 'text.stray_symbol', 'ui_text_candidate', "
                    "'Test Finding', 'Observed', 'NEW', 'Low', 'candidate', '', 'Rat', 'div.box', '[]', 'fp1', 1, :t, :t)"
                ),
                {"t": now},
            )
            conn.commit()
    finally:
        eng.dispose()

    # 2) Rollback two steps (c7a1f3e9b210 -> ae347fb4fadc -> 09d1f585463f)
    command.downgrade(cfg, "ae347fb4fadc")
    eng_mid = sa.create_engine(url, connect_args={"check_same_thread": False})
    try:
        with eng_mid.connect() as conn:
            assert (
                conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
                == "ae347fb4fadc"
            )
            wf_cols = {c["name"] for c in sa.inspect(conn).get_columns("workflows")}
            assert "requirement_id" not in wf_cols
            assert "case_id" in wf_cols
    finally:
        eng_mid.dispose()

    command.downgrade(cfg, "09d1f585463f")
    eng = sa.create_engine(url, connect_args={"check_same_thread": False})
    try:
        with eng.connect() as conn:
            rev = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
            assert rev == "09d1f585463f"
            insp = sa.inspect(conn)
            assert "pilot_comparison_entries" not in insp.get_table_names()
            f_cols = {c["name"] for c in insp.get_columns("findings")}
            assert not ({"rationale", "element_selector", "repro_steps_json"} & f_cols)
            # Existing project & finding data preserved across rollback!
            assert (
                conn.execute(sa.text("SELECT title FROM findings WHERE id = 'f1'")).scalar()
                == "Test Finding"
            )
    finally:
        eng.dispose()

    # 3) Re-upgrade to head (09d1f585463f -> c7a1f3e9b210) and verify defaults + integrity
    command.upgrade(cfg, "head")
    eng = sa.create_engine(url, connect_args={"check_same_thread": False})
    try:
        with eng.connect() as conn:
            rev = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar()
            assert rev == "c7a1f3e9b210"
            wf_cols = {c["name"] for c in sa.inspect(conn).get_columns("workflows")}
            assert "requirement_id" in wf_cols
            row = conn.execute(
                sa.text(
                    "SELECT title, rationale, element_selector, repro_steps_json FROM findings WHERE id = 'f1'"
                )
            ).fetchone()
            assert row is not None
            assert row[0] == "Test Finding"
            assert row[1] == ""
            assert row[2] == ""
            assert row[3] == "[]"
            assert conn.execute(sa.text("PRAGMA integrity_check")).scalar() == "ok"
            assert conn.execute(sa.text("PRAGMA foreign_key_check")).fetchall() == []
    finally:
        eng.dispose()
