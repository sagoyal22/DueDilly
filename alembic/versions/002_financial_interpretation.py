"""Financial interpretation. Frozen schema for revision 002."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '002'
down_revision = '001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'financial_extraction_runs',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('ingestion_run_id', sa.BigInteger(), nullable=True),
        sa.Column('source_locator', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('build_id', sa.Text(), nullable=True),
        sa.Column('financial_stage', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('metrics', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('pipeline_errors', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('financial_snapshot', postgresql.JSONB(none_as_null=True), nullable=True),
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
            name=op.f('ck_financial_extraction_runs_build_id'),
        ),
        sa.CheckConstraint(
            '(started_at IS NULL AND finished_at IS NULL) OR (started_at IS NOT NULL AND finished_at IS '
            'NOT NULL AND isfinite(started_at) AND isfinite(finished_at) AND finished_at >= started_at)',
            name=op.f('ck_financial_extraction_runs_execution_window'),
        ),
        sa.CheckConstraint(
            "financial_snapshot IS NULL OR jsonb_typeof(financial_snapshot) = 'object'",
            name=op.f('ck_financial_extraction_runs_financial_snapshot_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(financial_stage) = 'object'",
            name=op.f('ck_financial_extraction_runs_financial_stage_shape'),
        ),
        sa.CheckConstraint(
            'octet_length(request_fingerprint) = 32',
            name=op.f('ck_financial_extraction_runs_fingerprint_length'),
        ),
        sa.CheckConstraint(
            'fingerprint_version = 1',
            name=op.f('ck_financial_extraction_runs_fingerprint_version'),
        ),
        sa.CheckConstraint(
            "ingestion_run_id IS NOT NULL OR status = 'ingestion_failed'",
            name=op.f('ck_financial_extraction_runs_ingestion_required'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(metrics) = 'object'",
            name=op.f('ck_financial_extraction_runs_metrics_shape'),
        ),
        sa.CheckConstraint(
            'payload_schema_version > 0',
            name=op.f('ck_financial_extraction_runs_payload_schema_version'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(pipeline_errors) = 'array'",
            name=op.f('ck_financial_extraction_runs_pipeline_errors_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(request_manifest) = 'object'",
            name=op.f('ck_financial_extraction_runs_request_manifest_shape'),
        ),
        sa.CheckConstraint(
            "status NOT IN ('no_statements', 'ingestion_failed') OR financial_snapshot IS NULL",
            name=op.f('ck_financial_extraction_runs_snapshot_absent'),
        ),
        sa.CheckConstraint(
            "status NOT IN ('completed', 'completed_with_warnings', 'no_eligible_cells') OR "
            'financial_snapshot IS NOT NULL',
            name=op.f('ck_financial_extraction_runs_snapshot_required'),
        ),
        sa.CheckConstraint(
            "btrim(source_locator) <> ''",
            name=op.f('ck_financial_extraction_runs_source_locator'),
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_warnings', 'no_statements', 'no_eligible_cells', "
            "'partial', 'ingestion_failed', 'financial_extraction_failed')",
            name=op.f('ck_financial_extraction_runs_status'),
        ),
        sa.ForeignKeyConstraint(
            ['ingestion_run_id'],
            ['ingestion_runs.id'],
            name=op.f('fk_financial_extraction_runs_ingestion'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_financial_extraction_runs')),
        sa.UniqueConstraint('persistence_key', name=op.f('uq_financial_extraction_runs_persistence_key')),
    )
    op.create_index(
        op.f('ix_financial_extraction_runs_ingestion_history'), 'financial_extraction_runs',
        ['ingestion_run_id', sa.text('recorded_at DESC'), sa.text('id DESC')],
        unique=False,
    )

    op.create_table(
        'financial_records',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('cell_id', sa.BigInteger(), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('supersedes_id', sa.BigInteger(), nullable=True),
        sa.Column('extraction_run_id', sa.BigInteger(), nullable=False),
        sa.Column('validation_run_id', sa.BigInteger(), nullable=False),
        sa.Column('validation_input_ordinal', sa.Integer(), nullable=False),
        sa.Column('producing_result_no', sa.Integer(), nullable=False),
        sa.Column('reporting_company_id', sa.BigInteger(), nullable=True),
        sa.Column('original_account_label', sa.Text(), nullable=True),
        sa.Column('account_code', sa.Text(), nullable=True),
        sa.Column('mapping_status', sa.Text(), nullable=False),
        sa.Column('scope', sa.Text(), nullable=False),
        sa.Column('period_kind', sa.Text(), nullable=True),
        sa.Column('period_start', sa.Date(), nullable=True),
        sa.Column('period_end', sa.Date(), nullable=True),
        sa.Column('fiscal_status', sa.Text(), nullable=False),
        sa.Column('column_context', sa.Text(), nullable=True),
        sa.Column('instant_role', sa.Text(), nullable=True),
        sa.Column('metric_kind', sa.Text(), nullable=True),
        sa.Column('currency_code', sa.Text(), nullable=True),
        sa.Column('currency_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('reported_unit', sa.Text(), nullable=True),
        sa.Column('unit_multiplier', sa.Numeric(), nullable=True),
        sa.Column('reported_amount', sa.Numeric(), nullable=True),
        sa.Column('reported_scale', sa.Integer(), nullable=True),
        sa.Column('normalized_amount', sa.Numeric(), nullable=True),
        sa.Column('normalized_unit', sa.Text(), nullable=True),
        sa.Column('units_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('normalization_convention_version', sa.Text(), nullable=True),
        sa.Column('review_status', sa.Text(), server_default=sa.text("'needs_review'"), nullable=False),
        sa.Column('review_reasons', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column('interpretation', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('method_version', sa.Text(), nullable=False),
        sa.Column('actor_ref', sa.Text(), nullable=False),
        sa.Column('change_reason', sa.Text(), nullable=False),
        sa.Column(
            'created_at',
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(method_version) <> '' AND btrim(actor_ref) <> '' AND btrim(change_reason) <> ''",
            name=op.f('ck_financial_records_change_provenance'),
        ),
        sa.CheckConstraint(
            "column_context IS NULL OR column_context IN ('current', 'comparative')",
            name=op.f('ck_financial_records_column_context'),
        ),
        sa.CheckConstraint(
            "review_status = 'needs_review'",
            name=op.f('ck_financial_records_core_review_status'),
        ),
        sa.CheckConstraint(
            "(currency_code IS NULL OR currency_code ~ '^[A-Z]{3}$') AND (NOT currency_verified OR "
            'currency_code IS NOT NULL)',
            name=op.f('ck_financial_records_currency'),
        ),
        sa.CheckConstraint(
            "normalized_amount IS NULL OR normalized_amount NOT IN ('NaN', 'Infinity', '-Infinity')",
            name=op.f('ck_financial_records_finite_normalized_amount'),
        ),
        sa.CheckConstraint(
            "reported_amount IS NULL OR reported_amount NOT IN ('NaN', 'Infinity', '-Infinity')",
            name=op.f('ck_financial_records_finite_reported_amount'),
        ),
        sa.CheckConstraint(
            "unit_multiplier IS NULL OR unit_multiplier NOT IN ('NaN', 'Infinity', '-Infinity')",
            name=op.f('ck_financial_records_finite_unit_multiplier'),
        ),
        sa.CheckConstraint(
            "fiscal_status IN ('verified', 'unverified', 'partial', 'unresolved', 'conflicting')",
            name=op.f('ck_financial_records_fiscal_status'),
        ),
        sa.CheckConstraint(
            "instant_role IS NULL OR (instant_role IN ('as_of', 'opening_instant', 'closing_instant') AND "
            "period_kind IS NOT DISTINCT FROM 'instant')",
            name=op.f('ck_financial_records_instant_role'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(interpretation) = 'object'",
            name=op.f('ck_financial_records_interpretation_shape'),
        ),
        sa.CheckConstraint(
            "mapping_status IN ('unmapped', 'mapped', 'ambiguous', 'unsupported') AND (mapping_status <> "
            "'mapped' OR (account_code IS NOT NULL AND btrim(account_code) <> ''))",
            name=op.f('ck_financial_records_mapping_status'),
        ),
        sa.CheckConstraint(
            "metric_kind IS NULL OR metric_kind IN ('monetary', 'per_share', 'share_count', 'percentage', "
            "'ratio')",
            name=op.f('ck_financial_records_metric_kind'),
        ),
        sa.CheckConstraint(
            '(period_start IS NULL OR isfinite(period_start)) AND (period_end IS NULL OR '
            'isfinite(period_end)) AND (period_start IS NULL OR period_end IS NULL OR period_start <= '
            'period_end)',
            name=op.f('ck_financial_records_period_dates'),
        ),
        sa.CheckConstraint(
            "(period_kind IS NULL OR period_kind IN ('instant', 'interval')) AND (period_kind IS DISTINCT "
            "FROM 'instant' OR period_start IS NULL)",
            name=op.f('ck_financial_records_period_kind'),
        ),
        sa.CheckConstraint(
            'unit_multiplier IS NULL OR unit_multiplier > 0',
            name=op.f('ck_financial_records_positive_multiplier'),
        ),
        sa.CheckConstraint(
            'version_no > 0 AND validation_input_ordinal > 0 AND producing_result_no > 0',
            name=op.f('ck_financial_records_positive_ordinals'),
        ),
        sa.CheckConstraint(
            '(version_no = 1 AND supersedes_id IS NULL) OR (version_no > 1 AND supersedes_id IS NOT NULL '
            'AND supersedes_id <> id)',
            name=op.f('ck_financial_records_predecessor'),
        ),
        sa.CheckConstraint(
            'reported_scale IS NULL OR reported_scale >= 0',
            name=op.f('ck_financial_records_reported_scale'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(review_reasons) = 0 THEN true WHEN array_ndims(review_reasons) = 1 '
            'THEN array_position(review_reasons, NULL) IS NULL ELSE false END',
            name=op.f('ck_financial_records_review_reasons_elements'),
        ),
        sa.CheckConstraint(
            "scope IN ('standalone', 'consolidated', 'unknown')",
            name=op.f('ck_financial_records_scope'),
        ),
        sa.ForeignKeyConstraint(
            ['cell_id'],
            ['table_cells.id'],
            name=op.f('fk_financial_records_cell'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['reporting_company_id'],
            ['companies.id'],
            name=op.f('fk_financial_records_company'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['extraction_run_id'],
            ['financial_extraction_runs.id'],
            name=op.f('fk_financial_records_extraction'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['cell_id', 'supersedes_id'],
            ['financial_records.cell_id', 'financial_records.id'],
            name=op.f('fk_financial_records_predecessor'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_financial_records')),
        sa.UniqueConstraint('cell_id', 'id', name=op.f('uq_financial_records_cell_id_id')),
        sa.UniqueConstraint('cell_id', 'version_no', name=op.f('uq_financial_records_cell_id_version_no')),
        sa.UniqueConstraint('supersedes_id', name=op.f('uq_financial_records_supersedes_id')),
    )
    op.create_index(
        op.f('ix_financial_records_company_account_period'), 'financial_records',
        ['reporting_company_id', 'account_code', sa.text('period_end DESC')],
        unique=False,
    )
    op.create_index(
        op.f('ix_financial_records_extraction_run_id'), 'financial_records', ['extraction_run_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_financial_records_validation_run_id_producing_result_no'), 'financial_records', ['validation_run_id', 'producing_result_no'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table('financial_records')
    op.drop_table('financial_extraction_runs')
