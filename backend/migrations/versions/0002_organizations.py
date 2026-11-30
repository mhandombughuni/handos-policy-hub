"""Add organization membership, invitations, and tenant policies."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT = "nullif(current_setting('handos.organization', true), '')::uuid"
SUBJECT = "current_setting('handos.subject', true)"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE organizations (
            id uuid PRIMARY KEY,
            name varchar(120) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    op.execute("""
        CREATE TABLE memberships (
            organization_id uuid NOT NULL
                REFERENCES organizations(id) ON DELETE CASCADE,
            subject varchar(255) NOT NULL,
            role text NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (organization_id, subject)
        )
    """)
    op.execute("CREATE INDEX memberships_subject_idx ON memberships (subject)")
    op.execute("""
        CREATE TABLE invitations (
            token_hash bytea PRIMARY KEY,
            organization_id uuid NOT NULL
                REFERENCES organizations(id) ON DELETE CASCADE,
            email text NOT NULL,
            role text NOT NULL CHECK (role IN ('admin', 'member')),
            expires_at timestamptz NOT NULL,
            redeemed_at timestamptz
        )
    """)
    op.execute(
        "CREATE INDEX invitations_organization_idx ON invitations (organization_id)"
    )
    for table in ("organizations", "memberships", "invitations"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")

    op.execute(f"""
        CREATE POLICY organization_read ON organizations FOR SELECT USING (
            EXISTS (
                SELECT 1 FROM memberships
                WHERE organization_id = organizations.id AND subject = {SUBJECT}
            )
        )
    """)
    op.execute(f"""
        CREATE POLICY organization_insert ON organizations FOR INSERT
        WITH CHECK (id = {TENANT})
    """)
    op.execute(f"""
        CREATE POLICY membership_read ON memberships FOR SELECT
        USING (subject = {SUBJECT})
    """)
    op.execute(f"""
        CREATE POLICY membership_insert ON memberships FOR INSERT
        WITH CHECK (organization_id = {TENANT} AND subject = {SUBJECT})
    """)
    op.execute("GRANT SELECT, INSERT ON organizations, memberships TO handos_runtime")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE (redeemed_at) ON invitations TO handos_runtime"
    )
    op.execute(f"""
        CREATE POLICY invitation_scope ON invitations
        USING (organization_id = {TENANT}) WITH CHECK (organization_id = {TENANT})
    """)


def downgrade() -> None:
    op.drop_table("invitations")
    op.drop_table("memberships")
    op.drop_table("organizations")
