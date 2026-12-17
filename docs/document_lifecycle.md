# Task 7.5.6 · Document uploads, retries and revision boundaries

The upload workflow composes local NTFS publication, global PDF registration and an explicit link to a caller-selected internal company. It uses the existing storage adapter, registration service, association service and session helpers. Each service still owns its database transaction. A company link can fail after the document row commits. An identical retry can converge on the same rows and bytes even when the caller misses a response. [Document registration](document_registration.md) · [Company-document associations](company_document_associations.md)

## Public interfaces

| Interface in `src.database.document_lifecycle` | Contract |
|---|---|
| `upload_document(source, company_id=…, relationship=…, display_name=…, storage=…, session_factory=…, submitted_locator=…)` | Reads from the supplied binary stream, registers or reuses a verified PDF, then links it to the explicitly selected existing company. Returns `UploadResult` with the original `DocumentRegistration` and `AssociationResult`. The caller owns the stream and supplies fresh sessions. |
| `reconcile_upload(managed, company_id=…, relationship=…, display_name=…, storage=…, session_factory=…, document_id=…)` | Uses a fresh read session to find the document by raw digest, compare length, backend and key, and optionally require a known document ID. Looks up the exact company-document pair and compares the requested role, display label and null predecessor. Closes the session before verifying the file again. Returns `UploadState` with an optional document and link. Writes nothing and returns no created/reused disposition. |
| `inspect_predecessors(company_id, document_id, session_factory=…)` | Reads structural links for one company. Returns a tuple starting with the selected link and following stored predecessors, or an empty tuple if the starting link is absent. A cycle or missing same-company predecessor raises `StructuralLineageError`. The result carries no claim about evidence, authority or which report to use. |

Registration and association each report `created` or `reused` independently. A new registered document can acquire a new link, an existing document can acquire a link to another company, and an exact replay can reuse both. Concurrent actors can affect each outcome between the service calls. The role and display label are explicit caller intent. The submitted locator is separate from that label and never becomes the storage key. The caller selects the internal company ID. Upload and retry never create or merge companies.

Identical bytes under different filenames converge on one digest, verified managed file and global document row. Different bytes under one filename receive separate identities. Renaming a submission leaves the saved association label intact. An explicitly changed label or role conflicts with an existing link on that pair. All new links have a null predecessor. The workflow provides neither a shared commit across the two operations nor exactly-once request execution.

## Recovery and reconciliation

| Situation | Handling |
|---|---|
| Publication succeeds and metadata registration fails | Keep the managed file. `DocumentRegistrationDatabaseError.managed` carries the verified reference for a database-stage failure. Reconcile by digest in a fresh session. If registration is absent and the PDF is verified, resubmit the same original bytes so the registration service can reapply PDF policy and use the existing file. Known metadata conflicts require investigation. |
| Registration succeeds and association fails | `UploadAssociationError` carries the saved `registration`, `company_id`, and typed `association_error`. Keep the document row and PDF. After resolving the cause, retry with `associate_document(company_id, document_id, …)` using the saved IDs and exact intent. |
| Registration finalization is uncertain | `DocumentCommitUncertainError` carries the verified managed reference. Linking did not start in that call. Reconcile before retrying registration or proceeding to linking. |
| Association finalization is uncertain | The partial-completion error retains `AssociationCommitUncertain` and its candidate typed link. Reconcile by digest and the saved company and document IDs. A matching link satisfies the intent. An absent link can be retried directly. |
| The caller misses the response after both operations | Reconcile using the held managed reference or derive the canonical local reference from the exact original bytes. A matching link and verified file satisfy the request. An exact replay with the original bytes may reuse both results. The state cannot establish which invocation created a row. |
| A retry finds mismatched metadata | Stop on `DocumentMetadataConflict` or `AssociationConflict`, including a stored predecessor on a plain link request. A write-time association conflict is available through `UploadAssociationError.association_error`. Preserve existing rows and investigate the requested intent. |
| Managed bytes are missing or corrupt | Reconciliation and association require verified bytes. An explicit resubmission of the exact original can publish at an absent canonical key and reuse matching rows. Existing corrupt bytes are never overwritten. Preserve them for separately authorized repair. |

Reconciliation looks at current persisted state rather than replaying a historical response. Metadata absence and file verification are separate outcomes. A successful reconciliation with no document row still requires a verified file. A supplied known ID that disappears or mismatches fails reconciliation. Verification is point-in-time access. A subsequent writer reopens its own guard and verifies again. Unrelated database or integrity failures need diagnosis before any retry. Keep submitted locators, labels, credentials and raw driver diagnostics out of logs.

For an incident spanning multiple documents or the whole local storage root, use the read-only integrity audit to identify evidence for reconciliation. [Storage integrity and operator recovery](storage_integrity.md)

The end-to-end verification companion reuses the lifecycle harness's rollback flow for the live integrity inventory and missing-file recovery. [Managed storage verification](managed_storage_verification.md)

## Revision authority audit

| Requirement | Current schema and boundary |
|---|---|
| Structural intent and scope | `company_documents.supersedes_document_id` can store one predecessor per successor link. Its composite FK requires a predecessor link in the same company. The PK identifies the successor pair, and the CHECK rejects self-reference. |
| Identifying distinct originals | A predecessor must have a different document ID. The global digest uniqueness rule gives distinct stored documents distinct digests. The storage and registration services verify exact bytes. |
| Reviewed evidence, reviewer, reason and review timestamp | The association has no fields for these facts. `linked_at` records link creation time. Catalog `issuer` and comparative validation evidence do not provide an authorized supersession decision. |
| Immutable decision history | The association stores a single structural edge and has no revision-decision history. A previously recorded null predecessor cannot be converted into an evidenced historical decision by updating the old link. Financial interpretation and validation records serve different contracts. |
| Cycles and successors | The row CHECK rejects self-reference. Longer cycles require graph validation. The predecessor index is nonunique, so multiple successors are structurally possible. |

Revision writes are deferred for architectural review of durable evidence, authorized reviewer identity and immutable decision history. The reader walks one company's stored links from one query, detects self-references and longer cycles, and rejects a missing same-company predecessor. It reads existing structure without assigning a canonical head or inspecting underlying PDF bytes.

Future revision writes must establish an explicit reviewed decision with durable evidence, reason, reviewer and time. Require same-company distinct document IDs, preserve both original documents and their history, and reject cycles or conflicting predecessor requests. Exact repeats of the reviewed intent must be idempotent. A future writer must serialize graph validation and edge creation within a company or provide an equivalent concurrency guarantee so two concurrent requests cannot create a cycle. Historical associations and decisions must stay immutable. The proposed branching policy permits multiple independently reviewed successors of one predecessor and leaves source preference to a separate reviewed decision. Confirm that policy and the persistence design before enabling writes. [Database design](database_design.md#3-company_documents)

### Financial evidence

Mold-Tek's FY 2024–25 comparatives include reciprocal values for two cash-flow lines and an offsetting change in current and non-current liability presentation. The reviewed evidence supports discrepancies and possible reclassification. No confirmed restatement or document supersession was established. A future reviewed report revision must preserve observations and ingestion runs, and leave financial approval, comparative resolution, company binding, issuer verification and reporting scope to their own evidence and authorization workflows. [Financial findings](financial_findings.md) · [Comparative validation](financial_validation.md#duplicate-and-comparative-observation-analysis)

## Verification and remaining work

**Task 7.5.6 is complete at the implemented MVP scope.** The authorized rollback-only run passed on PostgreSQL 18.7 in the existing isolated sandbox on port `55433`.

> Verified upload, reuse, conflicts, partial completion, reconciliation and structural lineage with two companies, three documents and four links. Fixtures rolled back. Revision 003 is unchanged, all 18 application tables are empty and three verified synthetic PDFs were retained.

The harness verified the full SHA-256 digest and byte length of all three canonical PDFs. They remain in `C:\Users\saniya\AppData\Local\DueDilly\lifecycle-rollback-1b04b7f0d9d146efb76d8db7af827f5f`. The fixture directory ACLs restricted access to the operator, SYSTEM and Administrators.

The lifecycle tests exercise real local NTFS publication and verification with synthetic PDFs and mocked PostgreSQL sessions. They cover same-file reuse across names and companies, changed bytes, conflicting links, missing/corrupt managed content, partial completion, exact reconciliation and read-only lineage traversal. Commit uncertainty is simulated. Completed component live checks separately verified actual committed **document-registration** contention and rollback-only association constraints. [Registration verification](document_registration.md#verification-results) · [Association verification](company_document_associations.md#verification-results)

The full offline suite finished with **711 passed and two skipped**, with SQLAlchemy warnings treated as errors. The 21 new harness cases cover authorization, admission and rollback, fixture checks, recovery context, and safe diagnostics. PostgreSQL connectivity remained opt-in and Windows symbolic-link creation was unavailable. `pip check` found no broken requirements.

### Authorized rollback-only verification

Run after explicit authorization on the existing PostgreSQL 18.7 sandbox on port `55433` at revision `003`. Close other sandbox clients. Create a new empty private fixture directory on local NTFS with restricted Windows ACLs. From the repository root, replace the storage path with that directory and supply the existing dedicated sandbox login password at the private prompt.

```powershell
$lifecycleSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\lifecycle-rollback'
    $lifecycleSandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $lifecycleSandboxSecret).Password

    .\.venv\Scripts\python.exe -m src.database.verify_document_lifecycle --allow-rollback-fixture-writes
    if ($LASTEXITCODE -ne 0) { throw 'Lifecycle verification failed. Retain the sandbox and fixture root for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $lifecycleSandboxSecret) { $lifecycleSandboxSecret.Dispose() }
    Remove-Variable lifecycleSandboxSecret -ErrorAction SilentlyContinue
}
```

The command verifies the sandbox identity, role, marker, isolation, revision, catalog parity and initial emptiness under the existing cooperating-runner lock. It uses an outer rollback transaction and fresh sessions joined by savepoints. Service transaction completion in this run releases a savepoint. Actual independent PostgreSQL commits are outside this exercise.

The expected fixtures are **two companies, three document rows, four links with null predecessors, and three canonical PDFs**. The command exercises exact replay under a renamed source, reuse across companies, changed bytes under the original name, role and display-label conflicts, and reconciliation after an absent-company failure. The direct retry links the already registered document and verifies the same physical file. Another replay discards its successful response and reconciles through a fresh session. This exercises recovery from an unavailable application result. A network-level lost commit acknowledgement remains unverified.

The read-only lineage check exercises an absent starting association, a single link with no predecessor, a three-link same-company chain and a longer cycle. The harness sets structural edges only in a nested fixture savepoint and rolls them back before checking the four original links. These synthetic edges represent no reviewed supersession decisions.

After rolling back every fixture row, the command confirms revision `003`, catalog parity and all 18 empty application tables in a fresh transaction. It checks each retained PDF's full digest and byte length, the exact canonical file set and empty staging. PostgreSQL identity sequence advances can survive rollback. On a nonzero exit, preserve the fixture directory, keep the credential-safe diagnostic and independently confirm sandbox revision and emptiness before retrying with a fresh private directory. Cleanup requires separate authorization.

The live results cover one outer rollback transaction with savepoint-based service sessions. Independent committed lifecycle behavior, committed association concurrency and actual network-level commit acknowledgement loss remain unverified. The registration concurrency sandbox on port `55434` and its retained fixtures remain reserved.

Structural lineage inspection alone confers no authority to supersede a report, approve financial records or verify a company binding. Authorized revision writes remain deferred pending durable reviewed evidence, reviewer identity, reason, timestamp and immutable decision history.
