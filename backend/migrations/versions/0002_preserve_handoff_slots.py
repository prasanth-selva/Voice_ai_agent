"""Keep technician slots reserved while appointments await human review."""

from alembic import op

revision = "0002_preserve_handoff_slots"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def _replace_constraint(include_handoffs: bool) -> None:
    statuses = "'pending_confirmation','confirmed','rescheduling_required'"
    if include_handoffs:
        statuses += ",'human_assistance_required'"
    op.execute("ALTER TABLE appointments DROP CONSTRAINT ex_appointments_technician_overlap")
    op.execute(
        "ALTER TABLE appointments ADD CONSTRAINT ex_appointments_technician_overlap "
        "EXCLUDE USING gist (technician_id WITH =, time_range WITH &&) "
        f"WHERE (technician_id IS NOT NULL AND status IN ({statuses}))"
    )


def upgrade() -> None:
    _replace_constraint(include_handoffs=True)


def downgrade() -> None:
    _replace_constraint(include_handoffs=False)
