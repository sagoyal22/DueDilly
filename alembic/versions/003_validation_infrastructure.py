"""Validation infrastructure. Frozen schema for revision 003."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '003'
down_revision = '002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'validation_runs',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('comparison_status', sa.Text(), nullable=False),
        sa.Column('build_id', sa.Text(), nullable=True),
        sa.Column('policy_manifest', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('effective_evidence', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('stages', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('warnings', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('errors', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('metrics', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('persistence_key', postgresql.UUID(), nullable=False),
        sa.Column('request_fingerprint', postgresql.BYTEA(), nullable=False),
        sa.Column('fingerprint_version', sa.SmallInteger(), server_default=sa.text('1'), nullable=False),
        sa.Column('request_manifest', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('payload_schema_version', sa.Integer(), nullable=False),
        sa.Column('started_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('finished_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            'recorded_at',
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "build_id IS NULL OR btrim(build_id) <> ''",
            name=op.f('ck_validation_runs_build_id'),
        ),
        sa.CheckConstraint(
            "comparison_status IN ('single_document', 'multi_document', 'not_evaluated')",
            name=op.f('ck_validation_runs_comparison_status'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(effective_evidence) = 'object'",
            name=op.f('ck_validation_runs_effective_evidence_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(errors) = 'array'",
            name=op.f('ck_validation_runs_errors_shape'),
        ),
        sa.CheckConstraint(
            '(started_at IS NULL AND finished_at IS NULL) OR (started_at IS NOT NULL AND finished_at IS '
            'NOT NULL AND isfinite(started_at) AND isfinite(finished_at) AND finished_at >= started_at)',
            name=op.f('ck_validation_runs_execution_window'),
        ),
        sa.CheckConstraint(
            'octet_length(request_fingerprint) = 32',
            name=op.f('ck_validation_runs_fingerprint_length'),
        ),
        sa.CheckConstraint(
            'fingerprint_version = 1',
            name=op.f('ck_validation_runs_fingerprint_version'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(metrics) = 'object'",
            name=op.f('ck_validation_runs_metrics_shape'),
        ),
        sa.CheckConstraint(
            'payload_schema_version > 0',
            name=op.f('ck_validation_runs_payload_schema_version'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(policy_manifest) = 'object'",
            name=op.f('ck_validation_runs_policy_manifest_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(request_manifest) = 'object'",
            name=op.f('ck_validation_runs_request_manifest_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(stages) = 'array'",
            name=op.f('ck_validation_runs_stages_shape'),
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_unresolved', 'no_observations', 'partial', "
            "'financial_extraction_failed', 'validation_failed')",
            name=op.f('ck_validation_runs_status'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(warnings) = 'array'",
            name=op.f('ck_validation_runs_warnings_shape'),
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_validation_runs')),
        sa.UniqueConstraint('persistence_key', name=op.f('uq_validation_runs_persistence_key')),
    )
    op.create_index(
        op.f('ix_validation_runs_history'), 'validation_runs',
        [sa.text('recorded_at DESC'), sa.text('id DESC')],
        unique=False,
    )

    op.create_table(
        'validation_run_inputs',
        sa.Column('validation_run_id', sa.BigInteger(), nullable=False),
        sa.Column('input_ordinal', sa.Integer(), nullable=False),
        sa.Column('extraction_run_id', sa.BigInteger(), nullable=True),
        sa.Column('source_locator', sa.Text(), nullable=False),
        sa.Column('disposition', sa.Text(), nullable=False),
        sa.Column('accepted_content_sha256', postgresql.BYTEA(), nullable=True),
        sa.Column('diagnostics', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.CheckConstraint(
            "(disposition = 'accepted' AND extraction_run_id IS NOT NULL AND accepted_content_sha256 IS "
            "NOT NULL AND octet_length(accepted_content_sha256) = 32) OR (disposition <> 'accepted' AND "
            'accepted_content_sha256 IS NULL)',
            name=op.f('ck_validation_run_inputs_accepted_identity'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(diagnostics) = 'array'",
            name=op.f('ck_validation_run_inputs_diagnostics_shape'),
        ),
        sa.CheckConstraint(
            "disposition IN ('accepted', 'unavailable', 'integrity_rejected')",
            name=op.f('ck_validation_run_inputs_disposition'),
        ),
        sa.CheckConstraint(
            'input_ordinal > 0',
            name=op.f('ck_validation_run_inputs_input_ordinal'),
        ),
        sa.CheckConstraint(
            "btrim(source_locator) <> ''",
            name=op.f('ck_validation_run_inputs_source_locator'),
        ),
        sa.ForeignKeyConstraint(
            ['extraction_run_id'],
            ['financial_extraction_runs.id'],
            name=op.f('fk_validation_run_inputs_extraction'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id'],
            ['validation_runs.id'],
            name=op.f('fk_validation_run_inputs_run'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('validation_run_id', 'input_ordinal', name=op.f('pk_validation_run_inputs')),
        sa.UniqueConstraint('validation_run_id', 'accepted_content_sha256', name=op.f('uq_validation_run_inputs_validation_run_id_accepted_content_sha256')),
        sa.UniqueConstraint('validation_run_id', 'input_ordinal', 'extraction_run_id', name=op.f('uq_validation_run_inputs_validation_run_id_input_ordinal_extraction_run_id')),
    )
    op.create_index(
        op.f('ix_validation_run_inputs_extraction_run_id_validation_run_id'), 'validation_run_inputs', ['extraction_run_id', 'validation_run_id'],
        unique=False,
    )

    op.create_table(
        'validation_results',
        sa.Column('validation_run_id', sa.BigInteger(), nullable=False),
        sa.Column('result_no', sa.Integer(), nullable=False),
        sa.Column('family', sa.Text(), nullable=False),
        sa.Column('result_key', sa.Text(), nullable=False),
        sa.Column('input_ordinal', sa.Integer(), nullable=True),
        sa.Column('cell_id', sa.BigInteger(), nullable=True),
        sa.Column('statement_set_id', sa.BigInteger(), nullable=True),
        sa.Column('reporting_company_id', sa.BigInteger(), nullable=True),
        sa.Column('parent_result_no', sa.Integer(), nullable=True),
        sa.Column('outcome', sa.Text(), nullable=True),
        sa.Column('rule_id', sa.Text(), nullable=True),
        sa.Column('payload_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
        sa.Column('payload', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.CheckConstraint(
            "family IN ('observation', 'entity', 'comparative_group', 'comparative_pair', "
            "'comparative_withheld', 'comparative_repeated_reference', 'reclassification', "
            "'reconciliation')",
            name=op.f('ck_validation_results_family'),
        ),
        sa.CheckConstraint(
            "CASE family WHEN 'observation' THEN outcome IS NULL OR outcome IN ('withheld', "
            "'approval_ready') WHEN 'entity' THEN outcome IS NOT NULL AND outcome IN ('verified', "
            "'unresolved', 'conflicting') WHEN 'comparative_pair' THEN outcome IS NOT NULL AND outcome IN "
            "('repeated_source_reference', 'incompatible_reporting_context', "
            "'ambiguous_economic_equivalence', 'cross_report_agreement', 'primary_supporting_agreement', "
            "'equivalent_distinct_source', 'source_confirmed_restatement', 'source_confirmed_revision', "
            "'cross_report_discrepancy', 'unresolved_discrepancy') WHEN 'reconciliation' THEN outcome IS "
            "NOT NULL AND outcome IN ('exact', 'within_tolerance', 'discrepancy', 'missing', 'ambiguous', "
            "'incompatible', 'unresolved_period', 'not_applicable', 'execution_error') ELSE outcome IS "
            'NULL END',
            name=op.f('ck_validation_results_family_outcome'),
        ),
        sa.CheckConstraint(
            "(parent_result_no IS NOT NULL) = (family = 'comparative_pair') AND (parent_result_no IS NULL "
            'OR (parent_result_no > 0 AND parent_result_no < result_no))',
            name=op.f('ck_validation_results_parent_result'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name=op.f('ck_validation_results_payload_shape'),
        ),
        sa.CheckConstraint(
            'result_no > 0 AND payload_version > 0 AND (input_ordinal IS NULL OR input_ordinal > 0)',
            name=op.f('ck_validation_results_positive_ordinals'),
        ),
        sa.CheckConstraint(
            "btrim(result_key) <> ''",
            name=op.f('ck_validation_results_result_key'),
        ),
        sa.CheckConstraint(
            "(rule_id IS NOT NULL) = (family = 'reconciliation') AND (rule_id IS NULL OR btrim(rule_id) "
            "<> '')",
            name=op.f('ck_validation_results_rule'),
        ),
        sa.CheckConstraint(
            "(cell_id IS NOT NULL) = (family = 'observation') AND (statement_set_id IS NOT NULL) = "
            "(family = 'entity') AND (input_ordinal IS NOT NULL) = (family IN ('observation', 'entity')) "
            "AND (reporting_company_id IS NULL OR family = 'observation')",
            name=op.f('ck_validation_results_source_anchor'),
        ),
        sa.ForeignKeyConstraint(
            ['cell_id'],
            ['table_cells.id'],
            name=op.f('fk_validation_results_cell'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['reporting_company_id'],
            ['companies.id'],
            name=op.f('fk_validation_results_company'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id', 'input_ordinal'],
            ['validation_run_inputs.validation_run_id', 'validation_run_inputs.input_ordinal'],
            name=op.f('fk_validation_results_input'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id', 'parent_result_no'],
            ['validation_results.validation_run_id', 'validation_results.result_no'],
            name=op.f('fk_validation_results_parent'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id'],
            ['validation_runs.id'],
            name=op.f('fk_validation_results_run'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['statement_set_id'],
            ['statement_sets.id'],
            name=op.f('fk_validation_results_statement_set'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('validation_run_id', 'result_no', name=op.f('pk_validation_results')),
        sa.UniqueConstraint('validation_run_id', 'family', 'result_key', name=op.f('uq_validation_results_validation_run_id_family_result_key')),
        sa.UniqueConstraint('validation_run_id', 'result_no', 'input_ordinal', 'cell_id', name=op.f('uq_validation_results_validation_run_id_result_no_input_ordinal_cell_id')),
    )
    op.create_index(
        op.f('ix_validation_results_cell_id_validation_run_id'), 'validation_results', ['cell_id', 'validation_run_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_validation_results_observation_anchor'), 'validation_results', ['validation_run_id', 'input_ordinal', 'cell_id'],
        unique=True,
        postgresql_where=sa.text("family = 'observation'"),
    )
    op.create_index(
        op.f('ix_validation_results_validation_run_id_family_outcome_result_no'), 'validation_results', ['validation_run_id', 'family', 'outcome', 'result_no'],
        unique=False,
    )
    op.create_index(
        op.f('ix_validation_results_validation_run_id_parent_result_no_result_no'), 'validation_results', ['validation_run_id', 'parent_result_no', 'result_no'],
        unique=False,
    )

    op.create_table(
        'validation_result_records',
        sa.Column('validation_run_id', sa.BigInteger(), nullable=False),
        sa.Column('result_no', sa.Integer(), nullable=False),
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('basis_result_no', sa.Integer(), nullable=False),
        sa.Column('input_ordinal', sa.Integer(), nullable=False),
        sa.Column('cell_id', sa.BigInteger(), nullable=False),
        sa.Column('financial_record_id', sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            'result_no > 0 AND basis_result_no > 0 AND input_ordinal > 0 AND ordinal > 0',
            name=op.f('ck_validation_result_records_positive_ordinals'),
        ),
        sa.CheckConstraint(
            "role IN ('evaluated', 'affected', 'member', 'left', 'right', 'referenced', 'participant', "
            "'operand', 'reported')",
            name=op.f('ck_validation_result_records_role'),
        ),
        sa.CheckConstraint(
            "role NOT IN ('evaluated', 'left', 'right', 'reported') OR ordinal = 1",
            name=op.f('ck_validation_result_records_singleton_role'),
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id', 'basis_result_no', 'input_ordinal', 'cell_id'],
            ['validation_results.validation_run_id', 'validation_results.result_no', 'validation_results.input_ordinal', 'validation_results.cell_id'],
            name=op.f('fk_validation_result_records_basis_result'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['cell_id'],
            ['table_cells.id'],
            name=op.f('fk_validation_result_records_cell'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['cell_id', 'financial_record_id'],
            ['financial_records.cell_id', 'financial_records.id'],
            name=op.f('fk_validation_result_records_financial_record'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id', 'input_ordinal'],
            ['validation_run_inputs.validation_run_id', 'validation_run_inputs.input_ordinal'],
            name=op.f('fk_validation_result_records_input'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['validation_run_id', 'result_no'],
            ['validation_results.validation_run_id', 'validation_results.result_no'],
            name=op.f('fk_validation_result_records_result'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('validation_run_id', 'result_no', 'role', 'ordinal', name=op.f('pk_validation_result_records')),
    )
    op.create_index(
        op.f('ix_validation_result_records_financial_record_id'), 'validation_result_records', ['financial_record_id'],
        unique=False,
        postgresql_where=sa.text('financial_record_id IS NOT NULL'),
    )
    op.create_index(
        op.f('ix_validation_result_records_validation_run_id_basis_result_no'), 'validation_result_records', ['validation_run_id', 'basis_result_no'],
        unique=False,
    )
    op.create_index(
        op.f('ix_validation_result_records_validation_run_id_input_ordinal'), 'validation_result_records', ['validation_run_id', 'input_ordinal'],
        unique=False,
    )

    # The validation tables and their scoped unique keys now exist.
    op.create_foreign_key(
        op.f('fk_financial_records_producer_input'), 'financial_records', 'validation_run_inputs',
        ['validation_run_id', 'validation_input_ordinal', 'extraction_run_id'],
        ['validation_run_id', 'input_ordinal', 'extraction_run_id'],
        match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
    )
    op.create_foreign_key(
        op.f('fk_financial_records_producer_result'), 'financial_records', 'validation_results',
        ['validation_run_id', 'producing_result_no', 'validation_input_ordinal', 'cell_id'],
        ['validation_run_id', 'result_no', 'input_ordinal', 'cell_id'],
        match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
    )


def downgrade() -> None:
    op.drop_constraint(op.f('fk_financial_records_producer_result'), 'financial_records', type_='foreignkey')
    op.drop_constraint(op.f('fk_financial_records_producer_input'), 'financial_records', type_='foreignkey')
    op.drop_table('validation_result_records')
    op.drop_table('validation_results')
    op.drop_table('validation_run_inputs')
    op.drop_table('validation_runs')
