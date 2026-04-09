"""Initial schema: api_keys, usage_logs, billing_events, rate_limit_configs

Revision ID: 0001
Revises:
Create Date: 2025-01-01 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\"")

    op.execute("CREATE TYPE tier_enum AS ENUM ('free', 'starter', 'growth', 'enterprise')")
    op.execute("CREATE TYPE key_status_enum AS ENUM ('active', 'rotating', 'revoked')")

    op.create_table(
        "api_keys",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("key_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("key_prefix", sa.String(16), nullable=False),
        sa.Column("owner_email", sa.String(320), nullable=False),
        sa.Column("owner_name", sa.String(255), nullable=False),
        sa.Column("stripe_customer_id", sa.String(64), nullable=True),
        sa.Column("stripe_subscription_id", sa.String(64), nullable=True),
        sa.Column("tier", sa.Enum("free", "starter", "growth", "enterprise", name="tier_enum"), nullable=False, server_default="free"),
        sa.Column("status", sa.Enum("active", "rotating", "revoked", name="key_status_enum"), nullable=False, server_default="active"),
        sa.Column("successor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("api_keys.id"), nullable=True),
        sa.Column("grace_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"])
    op.create_index("ix_api_keys_status", "api_keys", ["status"])
    op.create_index("ix_api_keys_owner_email", "api_keys", ["owner_email"])

    op.create_table(
        "usage_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("api_key_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("api_keys.id"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("method", sa.String(10), nullable=False),
        sa.Column("path", sa.String(2048), nullable=False),
        sa.Column("status_code", sa.Integer, nullable=False),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("request_size_bytes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("response_size_bytes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ip_address", sa.String(45), nullable=True),
        sa.Column("user_agent", sa.Text, nullable=True),
        sa.Column("extra", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_usage_logs_api_key_id_created_at", "usage_logs", ["api_key_id", "created_at"])
    op.create_index("ix_usage_logs_created_at", "usage_logs", ["created_at"])

    op.create_table(
        "billing_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("stripe_event_id", sa.String(128), nullable=False, unique=True),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("stripe_customer_id", sa.String(64), nullable=True),
        sa.Column("stripe_subscription_id", sa.String(64), nullable=True),
        sa.Column("amount_cents", sa.Integer, nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("payload", postgresql.JSONB, nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_billing_events_stripe_customer_id", "billing_events", ["stripe_customer_id"])
    op.create_index("ix_billing_events_event_type", "billing_events", ["event_type"])

    op.create_table(
        "rate_limit_configs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("uuid_generate_v4()")),
        sa.Column("tier", sa.String(32), nullable=False, unique=True),
        sa.Column("requests_per_minute", sa.Integer, nullable=False),
        sa.Column("burst_multiplier", sa.Integer, nullable=False, server_default="2"),
        sa.Column("burst_window_seconds", sa.Integer, nullable=False, server_default="10"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # Seed default rate limit configs
    op.execute("""
        INSERT INTO rate_limit_configs (tier, requests_per_minute, burst_multiplier, burst_window_seconds)
        VALUES
            ('free',       10,   2, 10),
            ('starter',    100,  2, 10),
            ('growth',     500,  2, 10),
            ('enterprise', 2000, 2, 10)
    """)


def downgrade() -> None:
    op.drop_table("rate_limit_configs")
    op.drop_table("billing_events")
    op.drop_table("usage_logs")
    op.drop_table("api_keys")
    op.execute("DROP TYPE key_status_enum")
    op.execute("DROP TYPE tier_enum")
