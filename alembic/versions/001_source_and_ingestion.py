"""Source and ingestion. Frozen schema for revision 001."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'companies',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('legal_name', sa.Text(), nullable=False),
        sa.Column(
            'created_at',
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(legal_name) <> ''",
            name=op.f('ck_companies_legal_name'),
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_companies')),
    )

    op.create_table(
        'documents',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('content_sha256', postgresql.BYTEA(), nullable=False),
        sa.Column('byte_length', sa.BigInteger(), nullable=False),
        sa.Column('storage_backend', sa.Text(), nullable=False),
        sa.Column('storage_key', sa.Text(), nullable=False),
        sa.Column(
            'created_at',
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            'byte_length > 0',
            name=op.f('ck_documents_byte_length'),
        ),
        sa.CheckConstraint(
            'octet_length(content_sha256) = 32',
            name=op.f('ck_documents_hash_length'),
        ),
        sa.CheckConstraint(
            "storage_backend IN ('local', 's3')",
            name=op.f('ck_documents_storage_backend'),
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_documents')),
        sa.UniqueConstraint('content_sha256', name=op.f('uq_documents_content_sha256')),
        sa.UniqueConstraint('storage_backend', 'storage_key', name=op.f('uq_documents_storage_backend_storage_key')),
    )

    op.create_table(
        'company_documents',
        sa.Column('company_id', sa.BigInteger(), nullable=False),
        sa.Column('document_id', sa.BigInteger(), nullable=False),
        sa.Column('relationship', sa.Text(), nullable=False),
        sa.Column('display_name', sa.Text(), nullable=False),
        sa.Column('supersedes_document_id', sa.BigInteger(), nullable=True),
        sa.Column(
            'linked_at',
            postgresql.TIMESTAMP(timezone=True),
            server_default=sa.text('now()'),
            nullable=False,
        ),
        sa.CheckConstraint(
            "btrim(display_name) <> ''",
            name=op.f('ck_company_documents_display_name'),
        ),
        sa.CheckConstraint(
            'supersedes_document_id IS NULL OR supersedes_document_id <> document_id',
            name=op.f('ck_company_documents_no_self_revision'),
        ),
        sa.CheckConstraint(
            "relationship IN ('issuer', 'related')",
            name=op.f('ck_company_documents_relationship'),
        ),
        sa.ForeignKeyConstraint(
            ['company_id'],
            ['companies.id'],
            name=op.f('fk_company_documents_company'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['document_id'],
            ['documents.id'],
            name=op.f('fk_company_documents_document'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['company_id', 'supersedes_document_id'],
            ['company_documents.company_id', 'company_documents.document_id'],
            name=op.f('fk_company_documents_predecessor'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('company_id', 'document_id', name=op.f('pk_company_documents')),
    )
    op.create_index(
        op.f('ix_company_documents_company_id_supersedes_document_id'), 'company_documents', ['company_id', 'supersedes_document_id'],
        unique=False,
        postgresql_where=sa.text('supersedes_document_id IS NOT NULL'),
    )
    op.create_index(
        op.f('ix_company_documents_document_id_company_id'), 'company_documents', ['document_id', 'company_id'],
        unique=False,
    )

    op.create_table(
        'ingestion_runs',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('document_id', sa.BigInteger(), nullable=True),
        sa.Column('source_locator', sa.Text(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('pipeline_version', sa.Text(), nullable=True),
        sa.Column('extractor_version', sa.Text(), nullable=True),
        sa.Column('configuration', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('pdf_metadata', postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column('page_count', sa.Integer(), nullable=True),
        sa.Column('stages', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('metrics', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('errors', postgresql.JSONB(none_as_null=True), nullable=False),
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
            "jsonb_typeof(configuration) = 'object'",
            name=op.f('ck_ingestion_runs_configuration_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(errors) = 'array'",
            name=op.f('ck_ingestion_runs_errors_shape'),
        ),
        sa.CheckConstraint(
            '(started_at IS NULL AND finished_at IS NULL) OR (started_at IS NOT NULL AND finished_at IS '
            'NOT NULL AND isfinite(started_at) AND isfinite(finished_at) AND finished_at >= started_at)',
            name=op.f('ck_ingestion_runs_execution_window'),
        ),
        sa.CheckConstraint(
            "extractor_version IS NULL OR btrim(extractor_version) <> ''",
            name=op.f('ck_ingestion_runs_extractor_version'),
        ),
        sa.CheckConstraint(
            'octet_length(request_fingerprint) = 32',
            name=op.f('ck_ingestion_runs_fingerprint_length'),
        ),
        sa.CheckConstraint(
            'fingerprint_version = 1',
            name=op.f('ck_ingestion_runs_fingerprint_version'),
        ),
        sa.CheckConstraint(
            "(status = 'failed' AND document_id IS NULL AND page_count IS NULL AND pdf_metadata IS NULL) "
            "OR (status <> 'failed' AND document_id IS NOT NULL AND page_count IS NOT NULL AND page_count "
            '> 0 AND pdf_metadata IS NOT NULL)',
            name=op.f('ck_ingestion_runs_loaded_document'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(metrics) = 'object'",
            name=op.f('ck_ingestion_runs_metrics_shape'),
        ),
        sa.CheckConstraint(
            'payload_schema_version > 0',
            name=op.f('ck_ingestion_runs_payload_schema_version'),
        ),
        sa.CheckConstraint(
            "pdf_metadata IS NULL OR jsonb_typeof(pdf_metadata) = 'object'",
            name=op.f('ck_ingestion_runs_pdf_metadata_shape'),
        ),
        sa.CheckConstraint(
            "pipeline_version IS NULL OR btrim(pipeline_version) <> ''",
            name=op.f('ck_ingestion_runs_pipeline_version'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(request_manifest) = 'object'",
            name=op.f('ck_ingestion_runs_request_manifest_shape'),
        ),
        sa.CheckConstraint(
            "btrim(source_locator) <> ''",
            name=op.f('ck_ingestion_runs_source_locator'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(stages) = 'array'",
            name=op.f('ck_ingestion_runs_stages_shape'),
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'completed_with_warnings', 'partial', 'failed', 'no_statements')",
            name=op.f('ck_ingestion_runs_status'),
        ),
        sa.ForeignKeyConstraint(
            ['document_id'],
            ['documents.id'],
            name=op.f('fk_ingestion_runs_document'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_ingestion_runs')),
        sa.UniqueConstraint('persistence_key', name=op.f('uq_ingestion_runs_persistence_key')),
    )
    op.create_index(
        op.f('ix_ingestion_runs_document_history'), 'ingestion_runs',
        ['document_id', sa.text('recorded_at DESC'), sa.text('id DESC')],
        unique=False,
    )

    op.create_table(
        'run_pages',
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('page_text', sa.Text(), nullable=False),
        sa.Column('needs_ocr', sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            'page_number > 0',
            name=op.f('ck_run_pages_page_number'),
        ),
        sa.ForeignKeyConstraint(
            ['run_id'],
            ['ingestion_runs.id'],
            name=op.f('fk_run_pages_run'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('run_id', 'page_number', name=op.f('pk_run_pages')),
    )

    op.create_table(
        'statement_sets',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('set_ordinal', sa.Integer(), nullable=False),
        sa.Column('source_set_key', sa.Text(), nullable=False),
        sa.Column('reporting_company_id', sa.BigInteger(), nullable=True),
        sa.Column('reported_entity', sa.Text(), nullable=True),
        sa.Column('period_end', sa.Date(), nullable=True),
        sa.Column('period_end_raw', sa.Text(), nullable=True),
        sa.Column('scope', sa.Text(), nullable=False),
        sa.Column('scope_evidence', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('ambiguity', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            'CASE WHEN cardinality(ambiguity) = 0 THEN true WHEN array_ndims(ambiguity) = 1 THEN '
            'array_position(ambiguity, NULL) IS NULL ELSE false END',
            name=op.f('ck_statement_sets_ambiguity_elements'),
        ),
        sa.CheckConstraint(
            'reporting_company_id IS NULL',
            name=op.f('ck_statement_sets_no_source_company_binding'),
        ),
        sa.CheckConstraint(
            'period_end IS NULL OR (isfinite(period_end) AND period_end_raw IS NOT NULL)',
            name=op.f('ck_statement_sets_projected_period_end'),
        ),
        sa.CheckConstraint(
            "scope IN ('standalone', 'consolidated', 'unknown')",
            name=op.f('ck_statement_sets_scope'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(scope_evidence) = 'array'",
            name=op.f('ck_statement_sets_scope_evidence_shape'),
        ),
        sa.CheckConstraint(
            'set_ordinal > 0',
            name=op.f('ck_statement_sets_set_ordinal'),
        ),
        sa.CheckConstraint(
            "btrim(source_set_key) <> ''",
            name=op.f('ck_statement_sets_source_set_key'),
        ),
        sa.ForeignKeyConstraint(
            ['reporting_company_id'],
            ['companies.id'],
            name=op.f('fk_statement_sets_company'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['run_id'],
            ['ingestion_runs.id'],
            name=op.f('fk_statement_sets_run'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_statement_sets')),
        sa.UniqueConstraint('run_id', 'id', name=op.f('uq_statement_sets_run_id_id')),
        sa.UniqueConstraint('run_id', 'set_ordinal', name=op.f('uq_statement_sets_run_id_set_ordinal')),
        sa.UniqueConstraint('run_id', 'source_set_key', name=op.f('uq_statement_sets_run_id_source_set_key')),
    )
    op.create_index(
        op.f('ix_statement_sets_reporting_company_id'), 'statement_sets', ['reporting_company_id'],
        unique=False,
        postgresql_where=sa.text('reporting_company_id IS NOT NULL'),
    )

    op.create_table(
        'statements',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('set_id', sa.BigInteger(), nullable=False),
        sa.Column('statement_ordinal', sa.Integer(), nullable=False),
        sa.Column('source_statement_key', sa.Text(), nullable=False),
        sa.Column('statement_type', sa.Text(), nullable=False),
        sa.Column('reporting_scope', sa.Text(), nullable=False),
        sa.Column('reported_entity', sa.Text(), nullable=True),
        sa.Column('period_end', sa.Date(), nullable=True),
        sa.Column('period_end_raw', sa.Text(), nullable=True),
        sa.Column('source_pages', postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column('continuations', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('warnings', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(continuations) = 'array'",
            name=op.f('ck_statements_continuations_shape'),
        ),
        sa.CheckConstraint(
            'cardinality(source_pages) > 0 AND 0 < ALL(source_pages)',
            name=op.f('ck_statements_positive_source_pages'),
        ),
        sa.CheckConstraint(
            'period_end IS NULL OR (isfinite(period_end) AND period_end_raw IS NOT NULL)',
            name=op.f('ck_statements_projected_period_end'),
        ),
        sa.CheckConstraint(
            "reporting_scope IN ('standalone', 'consolidated', 'unknown')",
            name=op.f('ck_statements_scope'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(source_pages) = 0 THEN true WHEN array_ndims(source_pages) = 1 THEN '
            'array_position(source_pages, NULL) IS NULL ELSE false END',
            name=op.f('ck_statements_source_pages_elements'),
        ),
        sa.CheckConstraint(
            "btrim(source_statement_key) <> ''",
            name=op.f('ck_statements_source_statement_key'),
        ),
        sa.CheckConstraint(
            'statement_ordinal > 0',
            name=op.f('ck_statements_statement_ordinal'),
        ),
        sa.CheckConstraint(
            "statement_type IN ('balance_sheet', 'profit_and_loss', 'cash_flow', 'changes_in_equity')",
            name=op.f('ck_statements_statement_type'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(warnings) = 0 THEN true WHEN array_ndims(warnings) = 1 THEN '
            'array_position(warnings, NULL) IS NULL ELSE false END',
            name=op.f('ck_statements_warnings_elements'),
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'set_id'],
            ['statement_sets.run_id', 'statement_sets.id'],
            name=op.f('fk_statements_set'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_statements')),
        sa.UniqueConstraint('run_id', 'id', name=op.f('uq_statements_run_id_id')),
        sa.UniqueConstraint('run_id', 'set_id', 'id', name=op.f('uq_statements_run_id_set_id_id')),
        sa.UniqueConstraint('run_id', 'statement_ordinal', name=op.f('uq_statements_run_id_statement_ordinal')),
        sa.UniqueConstraint('set_id', 'source_statement_key', name=op.f('uq_statements_set_id_source_statement_key')),
    )
    op.create_index(
        op.f('ix_statements_run_id_set_id_statement_type'), 'statements', ['run_id', 'set_id', 'statement_type'],
        unique=False,
    )

    op.create_table(
        'statement_detections',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('set_id', sa.BigInteger(), nullable=False),
        sa.Column('detection_ordinal', sa.Integer(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('statement_id', sa.BigInteger(), nullable=True),
        sa.Column('statement_type', sa.Text(), nullable=False),
        sa.Column('scope', sa.Text(), nullable=False),
        sa.Column('heading', sa.Text(), nullable=False),
        sa.Column('body_evidence', sa.Text(), nullable=False),
        sa.Column('scope_evidence', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column('ambiguity', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            'CASE WHEN cardinality(ambiguity) = 0 THEN true WHEN array_ndims(ambiguity) = 1 THEN '
            'array_position(ambiguity, NULL) IS NULL ELSE false END',
            name=op.f('ck_statement_detections_ambiguity_elements'),
        ),
        sa.CheckConstraint(
            'detection_ordinal > 0',
            name=op.f('ck_statement_detections_detection_ordinal'),
        ),
        sa.CheckConstraint(
            "statement_type <> 'notes' OR statement_id IS NULL",
            name=op.f('ck_statement_detections_notes_unlinked'),
        ),
        sa.CheckConstraint(
            "scope IN ('standalone', 'consolidated', 'unknown')",
            name=op.f('ck_statement_detections_scope'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(scope_evidence) = 0 THEN true WHEN array_ndims(scope_evidence) = 1 '
            'THEN array_position(scope_evidence, NULL) IS NULL ELSE false END',
            name=op.f('ck_statement_detections_scope_evidence_elements'),
        ),
        sa.CheckConstraint(
            "statement_type IN ('balance_sheet', 'profit_and_loss', 'cash_flow', 'changes_in_equity', "
            "'notes')",
            name=op.f('ck_statement_detections_statement_type'),
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'page_number'],
            ['run_pages.run_id', 'run_pages.page_number'],
            name=op.f('fk_statement_detections_page'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'set_id'],
            ['statement_sets.run_id', 'statement_sets.id'],
            name=op.f('fk_statement_detections_set'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'set_id', 'statement_id'],
            ['statements.run_id', 'statements.set_id', 'statements.id'],
            name=op.f('fk_statement_detections_statement'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_statement_detections')),
        sa.UniqueConstraint('set_id', 'detection_ordinal', name=op.f('uq_statement_detections_set_id_detection_ordinal')),
    )
    op.create_index(
        op.f('ix_statement_detections_run_id_page_number'), 'statement_detections', ['run_id', 'page_number'],
        unique=False,
    )
    op.create_index(
        op.f('ix_statement_detections_statement_id'), 'statement_detections', ['statement_id'],
        unique=False,
        postgresql_where=sa.text('statement_id IS NOT NULL'),
    )

    op.create_table(
        'table_blocks',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('run_id', sa.BigInteger(), nullable=False),
        sa.Column('statement_id', sa.BigInteger(), nullable=False),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('block_ordinal', sa.Integer(), nullable=False),
        sa.Column('source_block_key', sa.Text(), nullable=False),
        sa.Column('method', sa.Text(), nullable=False),
        sa.Column('rotation_applied', sa.SmallInteger(), nullable=False),
        sa.Column('bbox', postgresql.ARRAY(postgresql.DOUBLE_PRECISION()), nullable=True),
        sa.Column('header_fragments', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('currency_unit_evidence', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('raw_words', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('excluded_lines', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('warnings', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            'bbox IS NULL OR (array_ndims(bbox) = 1 AND array_lower(bbox, 1) = 1 AND cardinality(bbox) = '
            "4 AND bbox[1] IS NOT NULL AND bbox[1] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[2] IS "
            "NOT NULL AND bbox[2] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[3] IS NOT NULL AND "
            "bbox[3] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[4] IS NOT NULL AND bbox[4] NOT IN "
            "('NaN', 'Infinity', '-Infinity') AND bbox[1] <= bbox[3] AND bbox[2] <= bbox[4]) IS TRUE",
            name=op.f('ck_table_blocks_bbox_rectangle'),
        ),
        sa.CheckConstraint(
            'block_ordinal > 0',
            name=op.f('ck_table_blocks_block_ordinal'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(currency_unit_evidence) = 'array'",
            name=op.f('ck_table_blocks_currency_unit_evidence_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(excluded_lines) = 'array'",
            name=op.f('ck_table_blocks_excluded_lines_shape'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(header_fragments) = 'array'",
            name=op.f('ck_table_blocks_header_fragments_shape'),
        ),
        sa.CheckConstraint(
            "method IN ('coordinates', 'ruled', 'failed')",
            name=op.f('ck_table_blocks_method'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(raw_words) = 'array'",
            name=op.f('ck_table_blocks_raw_words_shape'),
        ),
        sa.CheckConstraint(
            'rotation_applied IN (0, 90, 180, 270)',
            name=op.f('ck_table_blocks_rotation'),
        ),
        sa.CheckConstraint(
            "btrim(source_block_key) <> ''",
            name=op.f('ck_table_blocks_source_block_key'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(warnings) = 0 THEN true WHEN array_ndims(warnings) = 1 THEN '
            'array_position(warnings, NULL) IS NULL ELSE false END',
            name=op.f('ck_table_blocks_warnings_elements'),
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'page_number'],
            ['run_pages.run_id', 'run_pages.page_number'],
            name=op.f('fk_table_blocks_page'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['run_id', 'statement_id'],
            ['statements.run_id', 'statements.id'],
            name=op.f('fk_table_blocks_statement'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_table_blocks')),
        sa.UniqueConstraint('statement_id', 'block_ordinal', name=op.f('uq_table_blocks_statement_id_block_ordinal')),
        sa.UniqueConstraint('statement_id', 'source_block_key', name=op.f('uq_table_blocks_statement_id_source_block_key')),
    )
    op.create_index(
        op.f('ix_table_blocks_run_id_page_number'), 'table_blocks', ['run_id', 'page_number'],
        unique=False,
    )

    op.create_table(
        'table_rows',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('block_id', sa.BigInteger(), nullable=False),
        sa.Column('row_ordinal', sa.Integer(), nullable=False),
        sa.Column('source_row_key', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('raw_text', sa.Text(), nullable=False),
        sa.Column('bbox', postgresql.ARRAY(postgresql.DOUBLE_PRECISION()), nullable=False),
        sa.Column('label_fragments', postgresql.JSONB(none_as_null=True), nullable=False),
        sa.Column('indentation', postgresql.DOUBLE_PRECISION(), nullable=True),
        sa.Column('note_reference', sa.Text(), nullable=True),
        sa.Column('warnings', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            '(array_ndims(bbox) = 1 AND array_lower(bbox, 1) = 1 AND cardinality(bbox) = 4 AND bbox[1] IS '
            "NOT NULL AND bbox[1] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[2] IS NOT NULL AND "
            "bbox[2] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[3] IS NOT NULL AND bbox[3] NOT IN "
            "('NaN', 'Infinity', '-Infinity') AND bbox[4] IS NOT NULL AND bbox[4] NOT IN ('NaN', "
            "'Infinity', '-Infinity') AND bbox[1] <= bbox[3] AND bbox[2] <= bbox[4]) IS TRUE",
            name=op.f('ck_table_rows_bbox_rectangle'),
        ),
        sa.CheckConstraint(
            "indentation IS NULL OR indentation NOT IN ('NaN', 'Infinity', '-Infinity')",
            name=op.f('ck_table_rows_finite_indentation'),
        ),
        sa.CheckConstraint(
            "kind IN ('account', 'category', 'fragment', 'unresolved')",
            name=op.f('ck_table_rows_kind'),
        ),
        sa.CheckConstraint(
            "jsonb_typeof(label_fragments) = 'array'",
            name=op.f('ck_table_rows_label_fragments_shape'),
        ),
        sa.CheckConstraint(
            'row_ordinal > 0',
            name=op.f('ck_table_rows_row_ordinal'),
        ),
        sa.CheckConstraint(
            "btrim(source_row_key) <> ''",
            name=op.f('ck_table_rows_source_row_key'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(warnings) = 0 THEN true WHEN array_ndims(warnings) = 1 THEN '
            'array_position(warnings, NULL) IS NULL ELSE false END',
            name=op.f('ck_table_rows_warnings_elements'),
        ),
        sa.ForeignKeyConstraint(
            ['block_id'],
            ['table_blocks.id'],
            name=op.f('fk_table_rows_block'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_table_rows')),
        sa.UniqueConstraint('block_id', 'id', name=op.f('uq_table_rows_block_id_id')),
        sa.UniqueConstraint('block_id', 'row_ordinal', name=op.f('uq_table_rows_block_id_row_ordinal')),
        sa.UniqueConstraint('block_id', 'source_row_key', name=op.f('uq_table_rows_block_id_source_row_key')),
    )

    op.create_table(
        'table_columns',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('block_id', sa.BigInteger(), nullable=False),
        sa.Column('column_ordinal', sa.Integer(), nullable=False),
        sa.Column('source_column_key', sa.Text(), nullable=False),
        sa.Column('role', sa.Text(), nullable=False),
        sa.Column('period_header_text', sa.Text(), nullable=True),
        sa.Column('period_header_bbox', postgresql.ARRAY(postgresql.DOUBLE_PRECISION()), nullable=True),
        sa.CheckConstraint(
            'column_ordinal > 0',
            name=op.f('ck_table_columns_column_ordinal'),
        ),
        sa.CheckConstraint(
            '(period_header_text IS NULL) = (period_header_bbox IS NULL)',
            name=op.f('ck_table_columns_paired_header'),
        ),
        sa.CheckConstraint(
            'period_header_bbox IS NULL OR (array_ndims(period_header_bbox) = 1 AND '
            'array_lower(period_header_bbox, 1) = 1 AND cardinality(period_header_bbox) = 4 AND '
            "period_header_bbox[1] IS NOT NULL AND period_header_bbox[1] NOT IN ('NaN', 'Infinity', "
            "'-Infinity') AND period_header_bbox[2] IS NOT NULL AND period_header_bbox[2] NOT IN ('NaN', "
            "'Infinity', '-Infinity') AND period_header_bbox[3] IS NOT NULL AND period_header_bbox[3] NOT "
            "IN ('NaN', 'Infinity', '-Infinity') AND period_header_bbox[4] IS NOT NULL AND "
            "period_header_bbox[4] NOT IN ('NaN', 'Infinity', '-Infinity') AND period_header_bbox[1] <= "
            'period_header_bbox[3] AND period_header_bbox[2] <= period_header_bbox[4]) IS TRUE',
            name=op.f('ck_table_columns_period_header_bbox_rectangle'),
        ),
        sa.CheckConstraint(
            "role IN ('label', 'note', 'value')",
            name=op.f('ck_table_columns_role'),
        ),
        sa.CheckConstraint(
            "btrim(source_column_key) <> ''",
            name=op.f('ck_table_columns_source_column_key'),
        ),
        sa.ForeignKeyConstraint(
            ['block_id'],
            ['table_blocks.id'],
            name=op.f('fk_table_columns_block'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_table_columns')),
        sa.UniqueConstraint('block_id', 'column_ordinal', name=op.f('uq_table_columns_block_id_column_ordinal')),
        sa.UniqueConstraint('block_id', 'id', name=op.f('uq_table_columns_block_id_id')),
        sa.UniqueConstraint('block_id', 'source_column_key', name=op.f('uq_table_columns_block_id_source_column_key')),
    )

    op.create_table(
        'table_cells',
        sa.Column('id', sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column('block_id', sa.BigInteger(), nullable=False),
        sa.Column('row_id', sa.BigInteger(), nullable=False),
        sa.Column('column_id', sa.BigInteger(), nullable=False),
        sa.Column('raw_text', sa.Text(), nullable=True),
        sa.Column('bbox', postgresql.ARRAY(postgresql.DOUBLE_PRECISION()), nullable=True),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('eligible', sa.Boolean(), nullable=True),
        sa.Column('exclusion_reasons', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column('review_indicators', postgresql.ARRAY(sa.Text()), nullable=False),
        sa.CheckConstraint(
            'eligible IS NOT NULL OR (cardinality(exclusion_reasons) = 0 AND '
            'cardinality(review_indicators) = 0)',
            name=op.f('ck_table_cells_absent_eligibility'),
        ),
        sa.CheckConstraint(
            'bbox IS NULL OR (array_ndims(bbox) = 1 AND array_lower(bbox, 1) = 1 AND cardinality(bbox) = '
            "4 AND bbox[1] IS NOT NULL AND bbox[1] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[2] IS "
            "NOT NULL AND bbox[2] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[3] IS NOT NULL AND "
            "bbox[3] NOT IN ('NaN', 'Infinity', '-Infinity') AND bbox[4] IS NOT NULL AND bbox[4] NOT IN "
            "('NaN', 'Infinity', '-Infinity') AND bbox[1] <= bbox[3] AND bbox[2] <= bbox[4]) IS TRUE",
            name=op.f('ck_table_cells_bbox_rectangle'),
        ),
        sa.CheckConstraint(
            "eligible IS NOT TRUE OR (status IN ('reported', 'zero') AND cardinality(exclusion_reasons) = "
            '0)',
            name=op.f('ck_table_cells_eligible_value'),
        ),
        sa.CheckConstraint(
            "status <> 'empty' OR raw_text IS NULL OR raw_text = ''",
            name=op.f('ck_table_cells_empty_token'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(exclusion_reasons) = 0 THEN true WHEN array_ndims(exclusion_reasons) = '
            '1 THEN array_position(exclusion_reasons, NULL) IS NULL ELSE false END',
            name=op.f('ck_table_cells_exclusion_reasons_elements'),
        ),
        sa.CheckConstraint(
            'CASE WHEN cardinality(review_indicators) = 0 THEN true WHEN array_ndims(review_indicators) = '
            '1 THEN array_position(review_indicators, NULL) IS NULL ELSE false END',
            name=op.f('ck_table_cells_review_indicators_elements'),
        ),
        sa.CheckConstraint(
            "status IN ('reported', 'zero', 'dash', 'empty', 'ambiguous', 'failed')",
            name=op.f('ck_table_cells_status'),
        ),
        sa.CheckConstraint(
            "status NOT IN ('reported', 'zero', 'dash') OR (raw_text IS NOT NULL AND bbox IS NOT NULL)",
            name=op.f('ck_table_cells_token_geometry'),
        ),
        sa.ForeignKeyConstraint(
            ['block_id', 'column_id'],
            ['table_columns.block_id', 'table_columns.id'],
            name=op.f('fk_table_cells_column'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.ForeignKeyConstraint(
            ['block_id', 'row_id'],
            ['table_rows.block_id', 'table_rows.id'],
            name=op.f('fk_table_cells_row'),
            match='SIMPLE', onupdate='RESTRICT', ondelete='RESTRICT', deferrable=False,
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_table_cells')),
        sa.UniqueConstraint('row_id', 'column_id', name=op.f('uq_table_cells_row_id_column_id')),
    )
    op.create_index(
        op.f('ix_table_cells_block_id_column_id'), 'table_cells', ['block_id', 'column_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_table_cells_source_review'), 'table_cells', ['block_id', 'id'],
        unique=False,
        postgresql_where=sa.text('eligible IS FALSE OR cardinality(review_indicators) > 0'),
    )


def downgrade() -> None:
    op.drop_table('table_cells')
    op.drop_table('table_columns')
    op.drop_table('table_rows')
    op.drop_table('table_blocks')
    op.drop_table('statement_detections')
    op.drop_table('statements')
    op.drop_table('statement_sets')
    op.drop_table('run_pages')
    op.drop_table('ingestion_runs')
    op.drop_table('company_documents')
    op.drop_table('documents')
    op.drop_table('companies')
