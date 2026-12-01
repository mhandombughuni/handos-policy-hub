"""Create programs, results indicators, and dated observations."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE programs (
            organization_id uuid NOT NULL REFERENCES organizations(id),
            id uuid NOT NULL,
            name varchar(160) NOT NULL,
            PRIMARY KEY (organization_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE indicators (
            organization_id uuid NOT NULL,
            program_id uuid NOT NULL,
            id uuid NOT NULL,
            name varchar(160) NOT NULL,
            result_level text NOT NULL
                CHECK (result_level IN (
                    'input', 'activity', 'output', 'outcome', 'impact'
                )),
            unit varchar(64) NOT NULL,
            baseline numeric(20, 6),
            target numeric(20, 6),
            PRIMARY KEY (organization_id, program_id, id),
            FOREIGN KEY (organization_id, program_id)
                REFERENCES programs (organization_id, id)
        )
    """)
    op.execute("""
        CREATE TABLE indicator_observations (
            organization_id uuid NOT NULL,
            program_id uuid NOT NULL,
            indicator_id uuid NOT NULL,
            observed_on date NOT NULL,
            value numeric(20, 6) NOT NULL,
            source varchar(500) NOT NULL,
            PRIMARY KEY (organization_id, program_id, indicator_id, observed_on),
            FOREIGN KEY (organization_id, program_id, indicator_id)
                REFERENCES indicators (organization_id, program_id, id)
        )
    """)
    for table in ("programs", "indicators", "indicator_observations"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        member = f"""
            organization_id =
                nullif(current_setting('handos.organization', true), '')::uuid
            AND EXISTS (
                SELECT 1 FROM memberships
                WHERE memberships.organization_id = {table}.organization_id
                  AND subject = current_setting('handos.subject', true)
        """
        op.execute(
            f"CREATE POLICY read_evidence ON {table} FOR SELECT USING ({member}))"
        )
        op.execute(f"""
            CREATE POLICY add_evidence ON {table} FOR INSERT
            WITH CHECK ({member} AND role IN ('owner', 'admin')))
        """)
        op.execute(f"GRANT SELECT, INSERT ON {table} TO handos_runtime")


def downgrade() -> None:
    op.drop_table("indicator_observations")
    op.drop_table("indicators")
    op.drop_table("programs")
