"""Demo media in parts (uploads larger than one serverless request) and a shared rate-limit log.

* ``blob_parts`` holds the bytes of ``blob_objects`` in pieces of at most 4,000,000 bytes, addressed by offset, so
  a browser can upload a large video in several requests and a preview can read any range cheaply. Existing
  objects are split into parts; ``blob_objects`` keeps only the object's metadata.
* ``rate_limit_hits`` replaces the in-process counters, so every API instance enforces the same limits.
  Keys are stored as SHA-256 hashes (they can contain an email address).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

PART = 4_000_000  # must match media.storage.DB_PART_BYTES


def upgrade() -> None:
    op.create_table(
        "blob_parts",
        sa.Column("key", sa.String(400), sa.ForeignKey("blob_objects.key", ondelete="CASCADE"), primary_key=True),
        sa.Column("offset_bytes", sa.BigInteger(), primary_key=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint("offset_bytes >= 0 AND size_bytes >= 0", name="ck_blob_parts_bounds"),
    )
    op.execute("ALTER TABLE blob_parts ALTER COLUMN data SET STORAGE EXTERNAL")
    op.execute(f"""
        INSERT INTO blob_parts (key, offset_bytes, size_bytes, data)
        SELECT o.key, g * {PART}, LEAST({PART}, o.size_bytes - g * {PART})::int,
               substring(o.data FROM (g * {PART} + 1)::int FOR {PART})
        FROM blob_objects o, generate_series(0::bigint, (o.size_bytes - 1) / {PART}) AS g
        WHERE o.size_bytes > 0
    """)
    op.drop_column("blob_objects", "data")
    op.drop_column("blob_objects", "size_bytes")

    op.create_table(
        "rate_limit_hits",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_rate_limit_hits_key_at", "rate_limit_hits", ["key_hash", "at"])


def downgrade() -> None:
    op.drop_index("ix_rate_limit_hits_key_at", table_name="rate_limit_hits")
    op.drop_table("rate_limit_hits")
    op.add_column("blob_objects", sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("blob_objects", sa.Column("data", sa.LargeBinary(), nullable=False, server_default=sa.text("''::bytea")))
    op.execute("""
        UPDATE blob_objects o SET size_bytes = p.total, data = p.bytes
        FROM (SELECT key, sum(size_bytes) AS total, string_agg(data, ''::bytea ORDER BY offset_bytes) AS bytes
              FROM blob_parts GROUP BY key) p
        WHERE p.key = o.key
    """)
    op.alter_column("blob_objects", "size_bytes", server_default=None)
    op.alter_column("blob_objects", "data", server_default=None)
    op.execute("ALTER TABLE blob_objects ALTER COLUMN data SET STORAGE EXTERNAL")
    op.drop_table("blob_parts")
