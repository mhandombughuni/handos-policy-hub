"""Add the private policy developments register."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE policy_developments (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            id uuid NOT NULL,
            title varchar(200) NOT NULL,
            jurisdiction varchar(120) NOT NULL,
            published_on date NOT NULL,
            source_url varchar(2048) NOT NULL,
            summary varchar(4000) NOT NULL,
            PRIMARY KEY (organization_id, id)
        )
    """)
    op.execute("""
        CREATE INDEX policy_developments_published_idx
        ON policy_developments (organization_id, published_on DESC, id)
    """)
    op.execute("ALTER TABLE policy_developments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE policy_developments FORCE ROW LEVEL SECURITY")
    membership = """
        organization_id = nullif(current_setting('handos.organization', true), '')::uuid
        AND EXISTS (
            SELECT 1 FROM memberships
            WHERE memberships.organization_id = policy_developments.organization_id
              AND subject = current_setting('handos.subject', true)
    """
    op.execute(f"""
        CREATE POLICY policy_read ON policy_developments FOR SELECT
        USING ({membership}))
    """)
    op.execute(f"""
        CREATE POLICY policy_create ON policy_developments FOR INSERT
        WITH CHECK ({membership} AND role IN ('owner', 'admin')))
    """)
    op.execute("GRANT SELECT, INSERT ON policy_developments TO handos_runtime")


def downgrade() -> None:
    op.drop_table("policy_developments")
