"""Labels and tags: one label per transaction (two levels), any number of tags.

Every existing label stays a label. Each transaction keeps one of its labels in the new
column transactions.label_id: a sublabel before a main label, then the oldest link.
Labels deeper than two levels move up under their top label.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LABEL_FOREIGN_KEY = "fk_transactions_label_id_labels"
LABEL_INDEX = "ix_transactions_label_id"
# The parent of a label that is itself a sublabel becomes the parent of that parent.
MOVE_UP_ONE_LEVEL = (
    "UPDATE labels SET parent_id = (SELECT above.parent_id FROM labels AS above"
    " WHERE above.id = labels.parent_id)"
    " WHERE parent_id IN (SELECT id FROM labels WHERE parent_id IS NOT NULL)"
)
# The link to keep per transaction: a sublabel first, then the oldest link.
CHOSEN_LINK = (
    "SELECT {column} FROM transaction_labels AS link JOIN labels ON labels.id = link.label_id"
    " WHERE link.transaction_id = transactions.id"
    " ORDER BY labels.parent_id IS NULL, link.created_at, link.label_id LIMIT 1"
)
KEEP_ONE_LABEL = (
    "UPDATE transactions SET"
    f" label_id = ({CHOSEN_LINK.format(column='link.label_id')}),"
    f" label_source = ({CHOSEN_LINK.format(column='link.source')})"
)
LABEL_LINKS_BACK = (
    "INSERT INTO transaction_labels (transaction_id, label_id, source, created_at)"
    " SELECT id, label_id, coalesce(label_source, 'manual'), created_at FROM transactions"
    " WHERE label_id IS NOT NULL"
)


def upgrade() -> None:
    """Add the columns, then move the label links into transactions.label_id.

    A foreign key column needs a rebuild of transactions (batch mode); a column added
    natively with REFERENCES works, but SQLAlchemy cannot read its name and ON DELETE back.
    """
    op.add_column("labels", sa.Column("kind", sa.Text(), server_default="label", nullable=False))
    with op.batch_alter_table("transactions", recreate="always") as batch:
        batch.add_column(sa.Column("label_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("label_source", sa.Text(), nullable=True))
        batch.create_foreign_key(
            LABEL_FOREIGN_KEY, "labels", ["label_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index(LABEL_INDEX, ["label_id"])
    flatten_to_two_levels()
    op.execute(KEEP_ONE_LABEL)
    op.execute("DELETE FROM transaction_labels")  # every existing label is a label, no tag


def flatten_to_two_levels() -> None:
    """Move labels on a third (or deeper) level up, until there are at most two levels."""
    connection = op.get_bind()
    label_count = connection.execute(sa.text("SELECT count(*) FROM labels")).scalar() or 0
    for _ in range(label_count):
        if connection.execute(sa.text(MOVE_UP_ONE_LEVEL)).rowcount == 0:
            return


def downgrade() -> None:
    """Labels become links again; tags stay as labels with their links."""
    op.execute(LABEL_LINKS_BACK)
    with op.batch_alter_table("transactions", recreate="always") as batch:
        batch.drop_index(LABEL_INDEX)
        batch.drop_constraint(LABEL_FOREIGN_KEY, type_="foreignkey")
        batch.drop_column("label_source")
        batch.drop_column("label_id")
    with op.batch_alter_table("labels") as batch:
        batch.drop_column("kind")
