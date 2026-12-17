"""Adapt typed validation evidence to revision 003 in a caller-owned transaction."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from src.database.financial_persistence import FinancialSnapshotError, _match_ingestion, _serialize_snapshot
from src.database.ingestion_persistence import IngestionMappingError, _locator, _options, _text
from src.database.ingestion_runs import _fingerprint, _stored_identity, _values, _verified_graph
from src.database.models import FinancialExtractionRun, IngestionRun, ValidationResult, ValidationRun, ValidationRunInput
from src.financial.pipeline import _json_ready
from src.financial.taxonomy import ACCOUNTS_BY_CODE
from src.financial.validation.approval import APPROVAL_POLICY_VERSION, _REQUIRED
from src.financial.validation.currency_units import observation_target
from src.financial.validation.pipeline import SCHEMA_VERSION, ValidationPipelineResult
from src.financial.validation.normalizer import NORMALIZATION_VERSION
from src.financial.validation.policies import POLICIES
from src.financial.validation.reconciliation import RULES, statement_context

_COMPONENTS = ("taxonomy", "source_integrity", "account_context", "entity_scope", "fiscal_periods",
               "currency_units", "normalization", "comparative_analysis", "reconciliation", "approval_readiness")
_GRAPH_SEAL = "financial_materialization_v1"


class ValidationPersistenceError(ValueError):
    """Validation evidence cannot be mapped to the selected upstream captures."""


class ValidationPersistenceConflict(ValidationPersistenceError):
    """An execution UUID already owns a different immutable capture."""


@dataclass(frozen=True, slots=True)
class ValidationSubmission:
    source_locator: str
    extraction_run_id: int | None
    disposition: str
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationRequest:
    persistence_key: UUID
    inputs: tuple[ValidationSubmission, ...]
    configuration: dict
    build_id: str | None = None
    policy_components: dict | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ObservationBasis:
    input_ordinal: int
    extraction_run_id: int
    cell_id: int
    result_no: int


@dataclass(frozen=True, slots=True)
class ValidationProducerRef(ObservationBasis):
    validation_run_id: int


@dataclass(frozen=True, slots=True)
class ValidationParticipant:
    validation_run_id: int
    result_no: int
    role: str
    ordinal: int
    basis: ObservationBasis

    def as_values(self) -> dict:
        """Return the revision 003 row for validation performed on an extraction draft."""
        return {
            "validation_run_id": self.validation_run_id, "result_no": self.result_no,
            "role": self.role, "ordinal": self.ordinal, "basis_result_no": self.basis.result_no,
            "input_ordinal": self.basis.input_ordinal, "cell_id": self.basis.cell_id, "financial_record_id": None,
        }


@dataclass(frozen=True, slots=True)
class PersistedValidation:
    id: int
    disposition: str
    request_fingerprint: bytes
    snapshot_fingerprint: str
    producers: tuple[ValidationProducerRef, ...]
    participants: tuple[ValidationParticipant, ...]


@dataclass(frozen=True)
class _Prepared:
    run: dict
    inputs: list[dict]
    results: list[dict]
    producers: list[ObservationBasis]
    participants: list[tuple[int, str, int, ObservationBasis]]
    fingerprint: str


def _require(condition, message):
    if not condition:
        raise ValidationPersistenceError(message)


def _payload(value):
    return _json_ready(asdict(value))


def _source_values(item):
    """Project pinned values for comparing reported evidence, without evaluating rules."""
    source = item.observation.source
    value, trace = item.normalization.value, item.normalization.trace
    _require(value is not None and trace is not None, "A selected amount lacks pinned normalization.")
    return _json_ready((
        value.normalized_amount, value.reported_amount, value.reported_scale, trace.factor, trace.displayed_increment,
        source.page_number, source.cell.bbox, source.cell.raw_text,
    ))


def _inputs(session, request, result):
    """Pair typed documents positionally with their submitted extraction IDs."""
    documents = iter(result.documents)
    rows, upstream, sources, sets, document_ordinals = [], [], {}, {}, []
    accepted = set()
    integrity = next((stage for stage in result.stages if stage.name == "source_integrity"), None)
    _require(integrity is not None, "Validation must include its source integrity outcome.")
    for ordinal, submission in enumerate(request.inputs, 1):
        _locator(submission.source_locator)
        disposition = submission.disposition
        _require(disposition in {"accepted", "unavailable", "integrity_rejected"},
                 "Unsupported validation input disposition.")
        document = digest = identity = None
        if submission.extraction_run_id is not None:
            extraction = session.get(FinancialExtractionRun, submission.extraction_run_id)
            _require(extraction is not None and extraction.id == submission.extraction_run_id
                     and extraction.ingestion_run_id is not None,
                     "The submitted extraction has no exact persisted ingestion parent.")
            parent = session.get(IngestionRun, extraction.ingestion_run_id)
            _require(parent is not None and parent.id == extraction.ingestion_run_id,
                     "The extraction ingestion parent is missing.")
            graph = _verified_graph(session, parent)
            parent_identity = _stored_identity(parent)
            manifest = extraction.request_manifest
            _require(extraction.fingerprint_version == 1 and extraction.payload_schema_version == 1
                     and manifest.get("layer") == "financial_extraction" and manifest.get("mode") == "execute"
                     and manifest.get("version") == 1
                     and manifest.get("inputs", {}).get("ingestion") == {
                         "persistence_key": str(parent_identity.persistence_key),
                         "request_sha256": parent_identity.request_fingerprint.hex(),
                         "capture_sha256": parent_identity.snapshot_fingerprint,
                     } and extraction.request_fingerprint == bytes.fromhex(_fingerprint(manifest)),
                     "The extraction request does not identify the exact sealed ingestion parent.")
            document = next(documents, None)
            _require(document is not None, "The submitted extraction has no typed validation input.")
            _match_ingestion(document, graph)
            snapshot, _ = _serialize_snapshot(document, graph)
            _require(document.status == extraction.status and snapshot == extraction.financial_snapshot,
                     "A validation input differs from the captured extraction snapshot.")
            _require(request.persistence_key not in {extraction.persistence_key, parent.persistence_key},
                     "Validation needs an independent execution UUID.")
            available = (document.status not in {"financial_extraction_failed", "ingestion_failed"}
                         and document.ingestion is not None and document.ingestion.document is not None
                         and document.financial is not None)
            expected = ("integrity_rejected" if integrity.status == "failed" and available else
                        "accepted" if integrity.status == "completed" and available else "unavailable")
            _require(disposition == expected, "Input disposition conflicts with typed source integrity evidence.")
            identity = {"persistence_key": str(extraction.persistence_key),
                        "request_sha256": extraction.request_fingerprint.hex(),
                        "ingestion_capture_sha256": parent_identity.snapshot_fingerprint}
            if disposition == "accepted":
                _require(graph.registered_document is not None, "An accepted input needs registered content.")
                content = graph.registered_document.managed.identity
                digest = bytes.fromhex(content.sha256_hex)
                _require(digest not in accepted, "Duplicate accepted document content.")
                accepted.add(digest)
                sets.update({(document.document_id, key): (ordinal, set_id)
                             for key, set_id in graph.source_ids.statement_sets.items()})
                for entry, stored in zip(document.financial.records, snapshot["records"], strict=True):
                    original = entry.observation
                    target = observation_target(original)
                    _require(target not in sources, "A validation draft target is ambiguous.")
                    sources[target] = (ordinal, extraction.id, stored["cell_id"], original)
        else:
            _require(disposition == "unavailable" and bool(submission.diagnostics),
                     "An input without an extraction must have an unavailable diagnostic.")
        _require(all(_text(item) for item in submission.diagnostics), "Supply nonblank safe input diagnostics.")
        row = dict(input_ordinal=ordinal, extraction_run_id=submission.extraction_run_id,
                   source_locator=submission.source_locator, disposition=disposition,
                   accepted_content_sha256=digest, diagnostics=list(submission.diagnostics))
        rows.append(row)
        document_ordinals.append((ordinal, document.document_id if document is not None else None))
        upstream.append({"input_ordinal": ordinal, "source_locator": submission.source_locator,
                         "extraction": identity})
    _require(next(documents, None) is None and result.metrics.documents_received == len(rows),
             "The ordered submissions do not account for every validation input.")
    return rows, upstream, sources, sets, document_ordinals


def _findings(result, sources, sets):
    results, producers, participants = [], [], []
    bases, comparative, entities = {}, {}, {}
    keys = set()

    def add(family, key, payload, **anchors):
        _require(_text(key) and (family, key) not in keys, "A validation finding key is missing or duplicated.")
        keys.add((family, key))
        row = dict(result_no=len(results) + 1, family=family, result_key=key, payload_version=1, payload=payload,
                   input_ordinal=None, cell_id=None, statement_set_id=None, reporting_company_id=None,
                   parent_result_no=None, outcome=None, rule_id=None)
        results.append(row | anchors)
        return row["result_no"]

    def link(number, role, targets):
        for ordinal, target in enumerate(targets, 1):
            _require(target in bases, "A finding participant has no exact observation basis.")
            participants.append((number, role, ordinal, bases[target]))

    def verify_member(member, key):
        item = comparative.get(member.target)
        _require(item is not None, "A comparative member has no pinned input.")
        _require(_source_values(item) == _json_ready((
            member.amount, member.reported, member.scale, member.factor, member.displayed_increment,
            member.page, member.bbox, member.raw,
        )), "A comparative member differs from the pinned financial evidence.")
        account = ACCOUNTS_BY_CODE.get(member.source_account)
        period = item.fiscal.period
        value = item.normalization.value
        _require(account is not None and (
            account.code, account.category, member.label, member.designation, member.source_reporting_end,
            member.published_on, member.unit,
        ) == (
            item.observation.canonical_account_code, member.presentation, item.observation.original_account_label,
            period.column_context, item.source_reporting_end, item.published_on, value.normalized_unit,
        ) and key is not None and (
            key.scope, key.statement, key.period_kind, key.start, key.end, key.metric, key.currency, key.unit,
            key.dimensions,
        ) == (
            item.identity.resolved_scope, item.observation.statement_type, period.kind, period.start, period.end,
            value.metric_kind, value.currency_code, value.normalized_unit, tuple(sorted(item.dimensions)),
        ), "Comparative member context differs from the pinned observation.")

    for item in result.comparative_inputs or ():
        target = observation_target(item.observation)
        _require(target in sources and _payload(item.observation) == _payload(sources[target][3])
                 and target not in comparative,
                 "A comparative input is duplicated or differs from its original draft.")
        comparative[target] = item
    _require(not (result.comparatives is not None or result.reconciliations is not None)
             or comparative.keys() == sources.keys(), "Evaluated findings require their exact comparative inputs.")

    for item in result.observations:
        target = item.target
        _require(target in sources and target not in bases, "An observation producer is unknown or ambiguous.")
        ordinal, extraction_id, cell_id, original = sources[target]
        payload = _payload(item)
        item_input = comparative.get(target)
        payload["comparative_input"] = _payload(item_input) if item_input is not None else None
        review = item.review
        if review is not None:
            _require(review.target == review.validation.target == target and _payload(review.original) == _payload(original)
                     and review.interpretation.source == original.source
                     and review.interpretation.review_status == "needs_review",
                     "The producing review must interpret the exact draft without granting authority.")
            passed = {check.policy.rule_id for check in review.validation.checks if check.outcome == "passed"}
            value = (item.normalization.value if item.normalization is not None and "normalization.trace" in passed
                     else original.value)
            period = (item.fiscal_period.period if item.fiscal_period is not None and "period.verification" in passed
                      else original.period)
            _require(value is not None and _payload(review.interpretation.value) == _payload(value)
                     and review.interpretation.period == period,
                     "The producing interpretation differs from its captured normalization or reporting period.")
            del payload["review"]["original"]
        if item_input is not None:
            _require(item_input.fiscal == item.fiscal_period and item_input.normalization == item.normalization,
                     "Comparative input dimensions differ from its observation.")
        number = add("observation", f"{ordinal}/{cell_id}", payload, input_ordinal=ordinal, cell_id=cell_id,
                     outcome=review.outcome if review is not None else None)
        basis = bases[target] = ObservationBasis(ordinal, extraction_id, cell_id, number)
        if review is not None:
            producers.append(basis)
        link(number, "evaluated", (target,))
    _require(bases.keys() == sources.keys(), "The validation snapshot is missing an observation result.")
    _require(result.metrics.observations_reviewed == len(producers) and result.metrics.approved == 0,
             "Observation producer counts or financial authority conflict with the captured metrics.")
    if any(stage.name == "approval_readiness" and stage.status == "completed" for stage in result.stages):
        _require(len(producers) == len(sources), "A completed review stage is missing a producing interpretation.")

    for item in result.entities:
        key = (item.target.document_id, item.target.statement_set_key)
        _require(key in sets and key not in entities, "An entity decision lacks a unique persisted statement set.")
        _require(all((target.document_id, target.statement_set_key) == key for target in item.affected_observations),
                 "An entity decision cites a different statement set.")
        entities[key] = item
        ordinal, set_id = sets[key]
        number = add("entity", f"{ordinal}/{set_id}", _payload(item), input_ordinal=ordinal,
                     statement_set_id=set_id, outcome=item.entity_status)
        link(number, "affected", item.affected_observations)
    _require(all(entities.get((target.document_id, target.statement_set_key)) == item.identity
                 for target, item in comparative.items()), "Comparative inputs cite different entity decisions.")

    analysis = result.comparatives
    if analysis is not None:
        groups, pairs = {}, {}
        for group in analysis.groups:
            for member in group.members:
                verify_member(member, group.key)
            payload = _payload(group)
            del payload["comparisons"]
            number = groups[group.finding_id] = add("comparative_group", group.finding_id, payload)
            link(number, "member", (item.target for item in group.members))
        for group in analysis.groups:
            for pair in group.comparisons:
                _require(pair.left in group.members and pair.right in group.members,
                         "A comparative pair does not belong to its parent group.")
                number = add("comparative_pair", pair.finding_id, _payload(pair),
                             parent_result_no=groups[group.finding_id], outcome=pair.relationship)
                pairs[pair.finding_id] = (group.finding_id, pair)
                link(number, "left", (pair.left.target,))
                link(number, "right", (pair.right.target,))
        for ordinal, item in enumerate(analysis.withheld, 1):
            if item.value is not None:
                _require(item.value.target == item.target, "A withheld value cites another observation.")
                verify_member(item.value, item.key)
            number = add("comparative_withheld", str(ordinal), _payload(item))
            link(number, "referenced", (item.target,))
        for ordinal, (target, count) in enumerate(analysis.repeated_references, 1):
            number = add("comparative_repeated_reference", str(ordinal), {"target": _payload(target), "count": count})
            link(number, "referenced", (target,))
        for item in analysis.reclassifications:
            selected = [pairs[pair] for pair in item.comparisons if pair in pairs]
            _require(len(selected) == len(item.comparisons)
                     and {group for group, _ in selected} == set(item.groups)
                     and {target for _, pair in selected for target in (pair.left.target, pair.right.target)}
                     == set(item.targets),
                     "A reclassification cites inconsistent comparative findings.")
            number = add("reclassification", item.finding_id, _payload(item))
            link(number, "referenced", item.targets)
    for item in result.reconciliations or ():
        number = add("reconciliation", item.finding_id, _payload(item), outcome=item.outcome, rule_id=item.rule_id)
        link(number, "participant", item.participants)
        _require(all(target in comparative and statement_context(comparative[target]) == item.context
                     for target in item.participants), "Reconciliation participants cite a different statement context.")
        for term in item.inputs:
            _require(term.target in item.participants and term.target in comparative,
                     "A reconciliation operand lacks a pinned observation.")
            pinned = comparative[term.target]
            _require(term.account == pinned.observation.canonical_account_code and _source_values(pinned) == _json_ready((
                term.amount, term.reported, term.scale, term.factor, term.increment, term.page, term.bbox, term.raw,
            )),
                     "A reconciliation operand differs from the pinned normalized amount.")
        link(number, "operand", (term.target for term in item.inputs))
        if item.inputs:
            _require(item.inputs[-1].coefficient == -1, "The reported reconciliation term is inconsistent.")
            link(number, "reported", (item.inputs[-1].target,))
    return results, producers, participants


def _prepare(session, request, result):
    _require(isinstance(request.persistence_key, UUID) and type(request.configuration) is dict,
             "An independent validation UUID and JSON configuration are required.")
    start, finish = request.started_at, request.finished_at
    _require((start, finish) == (None, None) or (
        all(isinstance(item, datetime) and item.utcoffset() is not None for item in (start, finish))
        and start.astimezone(timezone.utc) <= finish.astimezone(timezone.utc)),
        "Validation timestamps must both be absent or ordered timezone-aware values.")
    _require(request.build_id is None or _text(request.build_id), "A supplied validation build must be nonblank.")
    inputs, upstream, sources, sets, ordinals = _inputs(session, request, result)
    results, producers, participants = _findings(result, sources, sets)
    components = {} if request.policy_components is None else request.policy_components
    _require(type(components) is dict and components.keys() <= set(_COMPONENTS),
             "Validation policy components must use the finalized names.")
    fields = ("policy_version", "build_id", "definition_sha256", "definition")
    _require(all(type(value) is dict and value.keys() <= set(fields) for value in components.values()),
             "Unsupported policy component fields.")
    policy = {"version": 1, "components": {
        name: {key: components.get(name, {}).get(key) for key in fields} for name in _COMPONENTS
    }}
    native_definitions = {
        "approval_readiness": (APPROVAL_POLICY_VERSION, {
            "rules": [_payload(item) for item in POLICIES], "required": sorted(_REQUIRED),
        }),
        "normalization": (NORMALIZATION_VERSION, None),
        "reconciliation": (None, [_payload(item) for item in RULES]),
    }
    if result.submitted_evidence is not None:
        for name, (version, definition) in native_definitions.items():
            for field, value in (("policy_version", version), ("definition", definition),
                                 ("definition_sha256", _fingerprint(definition) if definition is not None else None)):
                if value is not None:
                    _require(policy["components"][name][field] in (None, value),
                             "Supplied policy conflicts with the native validation policy.")
                    policy["components"][name][field] = value
    submitted, evaluated = result.submitted_evidence, result.evaluated_evidence or {}
    supplied = submitted or {}
    collections = ("account_context", "company_bindings", "revisions", "use_restrictions")
    declarations = evaluated.get("documents", {})
    evidence = {
        "version": 1, "provenance": {"submitted": "captured" if submitted is not None else "unavailable",
                                    "layouts": ("unavailable" if evaluated.get("layouts") is None else
                                                "automatic" if supplied.get("layouts") is None else "explicit")},
        "documents": [
            {"input_ordinal": ordinal, **{name: declarations.get(key, {}).get(name)
                                         for name in ("currency_units", "entity_scope", "fiscal_periods")},
             "submitted": supplied.get("documents", {}).get(key)}
            for ordinal, key in ordinals
        ],
        **{key: supplied.get(key) for key in collections},
        "layouts": evaluated.get("layouts"),
        "comparison_labels": (None if submitted is None else
                              [{"finding_id": key, "label": value} for key, value in supplied["comparison_labels"].items()]),
    }
    manifest = {"layer": "validation", "mode": "execute", "version": 1, "inputs": {
        "upstream": upstream,
        "configuration": _options(request.configuration, fingerprint=False), "build_id": request.build_id,
        "policy": _options(policy, fingerprint=False), "submitted_evidence": submitted,
    }}
    request_digest = bytes.fromhex(_fingerprint(manifest))
    source_locators = {str(doc.source_path): row["source_locator"] for row, doc in zip(
        (row for row in inputs if row["extraction_run_id"] is not None), result.documents, strict=True)}
    errors = [{"stage": error.stage, "exception_type": error.exception_type,
               "source": source_locators.get(error.source),
               "message": f"The {error.stage.replace('_', ' ')} stage reported an error."} for error in result.errors]
    metrics = _payload(result.metrics) | {
        "distinct_validation_issue_types": len(result.metrics.validation_issues),
        "validation_blocking_occurrences": result.metrics.validation_blocking_occurrences,
        "readiness_blocking_occurrences": result.metrics.readiness_blocking_occurrences,
    }
    run = dict(persistence_key=request.persistence_key, request_fingerprint=request_digest, fingerprint_version=1,
               request_manifest=manifest, status=result.status, comparison_status=result.comparison_status,
               build_id=request.build_id, payload_schema_version=SCHEMA_VERSION, policy_manifest=policy,
               effective_evidence=evidence, started_at=start, finished_at=finish,
               stages=[_payload(stage) for stage in result.stages], warnings=list(result.warnings),
               errors=errors, metrics=metrics)
    capture = {"run": {key: value for key, value in run.items() if key != "persistence_key"},
               "inputs": inputs, "results": results, "participants": [
                   [number, role, ordinal, asdict(basis)] for number, role, ordinal, basis in participants]}
    return _Prepared(run, inputs, results, producers, participants, _fingerprint(capture))


class ValidationRepository:
    """Stage run, input and result rows. Commit only with Task 7.7.4's dependent writes."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def stage(self, request: ValidationRequest, result: ValidationPipelineResult) -> PersistedValidation:
        return self._stage(self._prepare_for_write(request, result))

    def _prepare_for_write(self, request, result):
        session = self._session
        _require(session.in_transaction(), "Validation writes require a caller-owned transaction.")
        connection = session.connection()
        _require(connection.dialect.name == "postgresql" and not connection.connection.driver_connection.autocommit
                 and connection.get_isolation_level() == "READ COMMITTED",
                 "Validation writes require PostgreSQL READ COMMITTED with autocommit disabled.")
        try:
            return _prepare(session, request, result)
        except (FinancialSnapshotError, IngestionMappingError):
            raise ValidationPersistenceError("Validation upstream verification or JSON encoding failed.") from None

    def _stage(self, prepared, *, integrated=False):
        session = self._session
        key = prepared.run["persistence_key"]
        claim = (insert(ValidationRun).values(**prepared.run)
                 .on_conflict_do_nothing(index_elements=[ValidationRun.persistence_key]).returning(ValidationRun.id))
        run_id = session.execute(claim).scalar_one_or_none()
        if run_id is None:
            winner = session.scalar(select(ValidationRun).where(ValidationRun.persistence_key == key))
            stored = _values(winner, "id", "recorded_at") if winner is not None else {}
            if integrated and "effective_evidence" in stored:
                stored["effective_evidence"] = {
                    name: value for name, value in stored["effective_evidence"].items() if name != _GRAPH_SEAL
                }
            if stored != prepared.run:
                raise ValidationPersistenceConflict("The validation UUID belongs to a different capture.")
            run_id = winner.id
            for model, order, expected in (
                (ValidationRunInput, ValidationRunInput.input_ordinal, prepared.inputs),
                (ValidationResult, ValidationResult.result_no, prepared.results),
            ):
                rows = session.scalars(select(model).where(model.validation_run_id == run_id).order_by(order))
                if [_values(row, "validation_run_id") for row in rows] != expected:
                    raise ValidationPersistenceConflict("The validation UUID belongs to a different capture.")
            disposition = "reused"
        else:
            session.add_all([ValidationRunInput(validation_run_id=run_id, **row) for row in prepared.inputs])
            session.flush()
            for row in prepared.results:
                session.add(ValidationResult(validation_run_id=run_id, **row))
            session.flush()
            disposition = "created"
        return PersistedValidation(
            run_id, disposition, prepared.run["request_fingerprint"], prepared.fingerprint,
            tuple(ValidationProducerRef(**asdict(item), validation_run_id=run_id) for item in prepared.producers),
            tuple(ValidationParticipant(run_id, *item) for item in prepared.participants),
        )
