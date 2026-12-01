"""Create the private funding opportunity register."""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE funding_opportunities (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            id uuid NOT NULL,
            title varchar(200) NOT NULL,
            funder varchar(160) NOT NULL,
            source_url varchar(2048) NOT NULL,
            deadline date,
            status text NOT NULL
                CHECK (status IN ('watching', 'reviewing', 'archived')),
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (organization_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX funding_opportunities_deadline_idx
        ON funding_opportunities (organization_id, deadline, id)
    """)
    op.execute("ALTER TABLE funding_opportunities ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE funding_opportunities FORCE ROW LEVEL SECURITY")
    scope = """
        organization_id = nullif(current_setting('handos.organization', true), '')::uuid
        AND EXISTS (
            SELECT 1 FROM memberships
            WHERE memberships.organization_id = funding_opportunities.organization_id
              AND subject = current_setting('handos.subject', true)
    """
    editor = scope + " AND role IN ('owner', 'admin'))"
    op.execute(f"""
        CREATE POLICY funding_read ON funding_opportunities FOR SELECT USING ({scope}))
    """)
    op.execute(f"""
        CREATE POLICY funding_insert ON funding_opportunities FOR INSERT
        WITH CHECK ({editor})
    """)
    op.execute(f"""
        CREATE POLICY funding_update ON funding_opportunities FOR UPDATE
        USING ({editor}) WITH CHECK ({editor})
    """)
    op.execute("""
        GRANT SELECT, INSERT, UPDATE (title, funder, source_url, deadline, status)
        ON funding_opportunities TO handos_runtime
    """)


def downgrade() -> None:
    op.drop_table("funding_opportunities")
