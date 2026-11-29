"""add bill discount amount

Revision ID: cfc25a7d501c
Revises: e7f2a9c4b631
Create Date: 2026-11-29 16:04:25.397851

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cfc25a7d501c'
down_revision: Union[str, Sequence[str], None] = 'e7f2a9c4b631'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "bills",
        sa.Column(
            "discount_amount",
            sa.Numeric(12, 2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
    )


def downgrade() -> None:
    op.drop_column("bills", "discount_amount")
