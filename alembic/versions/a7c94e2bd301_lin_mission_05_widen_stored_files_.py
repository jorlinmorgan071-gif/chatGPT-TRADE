"""Lin Mission 05: widen stored_files.mime_type for real OOXML types

Revision ID: a7c94e2bd301
Revises: ffc887dbbea6
Create Date: 2026-12-31

Found by the Mission 05 PostgreSQL verification suite: the OOXML mime
types ('application/vnd.openxmlformats-officedocument.wordprocessingml.
document', 71 chars) exceed String(64). SQLite does not enforce VARCHAR
lengths, so the bug was invisible on the dev default; PostgreSQL DOES
enforce them and rejected every DOCX/XLSX upload with
StringDataRightTruncation. Widen to 255.
"""

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a7c94e2bd301'
down_revision: str | None = 'ffc887dbbea6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('stored_files') as batch:
        batch.alter_column(
            'mime_type',
            existing_type=sa.String(64),
            type_=sa.String(255),
            existing_nullable=False,
        )


def downgrade() -> None:
    # Narrowing back would re-introduce the overflow for stored OOXML
    # rows; only safe when no long mime types exist, which we cannot
    # verify inside the migration. Fail honestly instead of truncating.
    from sqlalchemy import text

    bind = op.get_bind()
    too_long = bind.execute(text(
        "SELECT COUNT(*) FROM stored_files WHERE LENGTH(mime_type) > 64"
    )).scalar()
    if too_long:
        raise RuntimeError(
            f"cannot downgrade: {too_long} stored_files rows have "
            "mime_type longer than 64 characters"
        )
    with op.batch_alter_table('stored_files') as batch:
        batch.alter_column(
            'mime_type',
            existing_type=sa.String(255),
            type_=sa.String(64),
            existing_nullable=False,
        )
