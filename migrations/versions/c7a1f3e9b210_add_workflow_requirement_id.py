"""add nullable requirement_id FK to workflows for end-to-end traceability

Revision ID: c7a1f3e9b210
Revises: ae347fb4fadc
Create Date: 2027-01-02 13:20:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7a1f3e9b210"
down_revision: str | None = "ae347fb4fadc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("workflows", schema=None) as batch_op:
        batch_op.add_column(sa.Column("requirement_id", sa.String(length=36), nullable=True))
        batch_op.create_foreign_key(
            "fk_workflows_requirement_id_requirements",
            "requirements",
            ["requirement_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("workflows", schema=None) as batch_op:
        batch_op.drop_constraint("fk_workflows_requirement_id_requirements", type_="foreignkey")
        batch_op.drop_column("requirement_id")
