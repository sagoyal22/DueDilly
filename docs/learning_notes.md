# DueDilly learning notes

Use the last column as a self-check. Status describes the current project, including concepts that are still design work.

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| ETL | Extract source data, transform its representation, and load it into a destination. PDF extraction and draft assembly are implemented. Normalization and database loading are planned. | Each step changes what downstream consumers can safely assume. | Where does a PDF cell become a draft, and what still needs to happen before loading? |
| Modular and layered architecture | Independent ingestion, financial interpretation, orchestration, and evaluation modules. | A layout defect can be studied without rewriting financial policies. | Which layer owns PDF coordinates and which owns canonical accounts? |
| Separation of concerns | Each component has a focused job, such as parsing digits or resolving dates. | Tests can isolate the cause of a failure. | Why can a value parse even when its account and dates are unresolved? |
| Pipeline orchestration | The wrapper decides stage order, handoffs, statuses and whether to continue. | Successful upstream work stays available after a later failure. | What should the pipeline return after partial assembly? |
| Deterministic versus probabilistic systems | Deterministic rules reproduce decisions for fixed evidence. Probabilistic methods estimate likely outputs. Current extraction is deterministic. | Repeatability supports regression checks and review. | How can a deterministic output still be wrong? |
| Hybrid AI architecture | Planned pattern combining deterministic controls with probabilistic assistance. No AI is implemented. | Financial safeguards need rules and evidence regardless of future assistance. | Which decisions should keep deterministic validation in a hybrid system? |
| Data contracts | Typed structures state what fields and statuses a consumer can expect. | They make missing evidence explicit and prevent unsafe handoffs. | What is the contract difference between an eligible cell and an approved observation? |
| Provenance and lineage | Trace an output through its decisions back to the original document, page, row and cell. | A reviewer can verify an account or value in context. | How would you find the exact glyphs for a draft observation? |
| Raw versus standardized data | A raw token such as `(728.17)` is source evidence. A parsed Decimal and canonical account are interpretations. Full normalization is planned. | Raw evidence survives improved rules and corrections. | Which details can a normalized number erase? |
| Schema-on-read versus schema-on-write | Interpret raw data at read time, or validate against a structure before writing. JSON artifacts retain raw evidence and typed outputs. Planned PostgreSQL adds write-time constraints. | The choice determines where invalid relationships get caught. | Where should an incorrect statement-set link be rejected? |
| Idempotency | Repeating the same save request should have the same effect. The persistence contract is designed but unimplemented. | Retries should preserve one terminal run without collapsing intentional reprocessing. | How do a request key and a document hash differ? |
| SHA-256 document identity | The hash identifies the exact original PDF bytes. | File renaming does not change identity, while revised bytes have a new identity. | Why can one hash still have multiple ingestion runs? |
| Fail-fast and fail-safe | Reject invalid inputs promptly. Retain usable evidence when a downstream step fails or becomes uncertain. | Failure can remain visible without losing provenance or inventing numbers. | Give one case where DueDilly stops and one where it emits a reviewable draft. |
| Decimal precision | Exact decimal parsing preserves amounts and display scale separately. | Binary floats can round or lose information important to financial work. | Why retain both `Decimal("10.00")` and reported scale? |
| Canonical financial taxonomy | Stable codes describe publisher-reported accounts, totals and subtotals. | Different labels can refer to the same concept, and some identical labels refer to different concepts. | Explain why current and non-current borrowings have different codes. |
| Contextual disambiguation | Resolve the same alias with statement, hierarchy, and table role evidence. | Correct numeric extraction alone cannot establish account identity. | How can two closing cash rows legitimately have different codes? |
| Reporting period semantics | Instants describe balances at a date. Intervals describe activity across a window. | A year-ended header may supply an end date without establishing the start. | Contrast closing cash with net change in cash. |
| Unit, integration, end-to-end and regression testing | Check one component, component handoffs, the complete workflow, and stability against a prior known output. | Each catches a different class of defect. | Why does exact regression parity not prove correct extraction? |
| Ground-truth benchmark | Independently annotate expected values and source positions. The current benchmark samples both annual reports. | A reference must be able to disagree with the program. | How does a PDF anchor let you score a wrong amount? |
| Evaluation versus software testing | Tests assert intended behavior. Evaluation measures agreement on annotated data and reports disagreement. | Both a passing suite and an imperfect benchmark can be true. | What did the EPS note mismatch teach that regression parity did not? |
| Precision, recall, accuracy and coverage | Precision is correct predictions over all predictions in a defined scope. Recall is recovered references over all true references there. Accuracy is agreement on judged cases. Coverage describes what was processed, recovered or annotated. | The denominator determines the claim. | Why can 404 assembled rows and 29 verified amounts both be correct counts? |
| Performance benchmarking | Repeat the same workload under recorded conditions and summarize observed time. | It locates bottlenecks while making environmental variation visible. | Why report min, median and max for ingestion and assembly separately? |

## Task 6 · Financial validation

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Validation versus cleaning | Validation checks evidence and records findings. Cleaning changes a data representation. Task 6.1 assesses drafts without changing them. | A flagged value must remain traceable. | What is lost if you replace an unresolved value with zero? |
| Data quality dimensions | Source, numeric, identity, time, units and consistency checks answer separate questions. | A pass in one dimension cannot establish another. | Which dimension catches an incorrect sign versus an unknown currency? |
| Business rules versus structural constraints | Types and keys enforce shape. Financial rules govern use and meaning. | A valid date field can still represent the wrong reporting interval. | Why does a valid Decimal fail to establish comparability? |
| Policy versus implementation | A policy says what must hold and which use it affects. A later implementation verifies or calculates it. | Deferred work stays visible and testable. | Give an example of a defined rule marked not evaluated. |
| Rule-based validation | Stable rule IDs associate repeatable checks with explicit evidence and outcomes. | Reports remain reviewable without arbitrary confidence scores. | What can a structural pass claim about the underlying source? |
| Severity and blocking | A finding can affect one use and leave another unaffected. | A missing note matters differently to calculation and disclosure analysis. | When does an unresolved check become a blocker? |
| Fail-closed financial approval | Approval requires the existing model gate and supporting evidence. A draft with missing proof stays unapproved. | Passing some checks cannot accidentally authorize calculations. | Why does an empty blocker list not itself approve a record? |
| Observation versus dataset validation | One cell can be checked independently. Reconciliation and repeated-value analysis require a group of cells. | Aggregate relationships can hide individual errors. | Name one check at each level. |
| Evidence hierarchy | Explicit source, contextual derivation, verified supplied evidence and unsupported assumptions are recorded separately. | Contradictions survive instead of disappearing into a score. | What makes a caption applicable to a particular column? |
| Normalization versus numerical parsing | Parsing reads a token as Decimal. Planned normalization applies verified financial conventions. | A figure printed in lakhs and EPS can parse identically while requiring different treatment. | When should a multiplier be applied? |
| Reported versus normalized precision | Reported precision comes from displayed digits. Normalized precision follows a chosen convention. | Extra storage digits do not add source certainty. | Why preserve `12.00` and the source scale after conversion? |
| Financial reconciliation | A future check ties compatible reported amounts together using an accounting relationship. | It tests a particular relationship without proving every operand correct. | What evidence do you need before checking the cash roll-forward? |
| Absolute versus relative tolerance | Absolute tolerance compares a residual in the same units. Relative tolerance scales it by a stated base. | Rounding and a near-zero base can distort interpretation. | Why might two different subtotals need different tolerances? |
| Financial comparability | Compare values only after checking entity, scope, dates, metric, units and applicable version. | Two approved values may still be unsuitable for comparison. | What could make two March year-end balances incomparable? |
| Duplicate detection versus deduplication | Detection proposes relationships among records. Deduplication merges or removes records. Task 6.1 defines future policy. | Repeated disclosures and later comparatives can be useful independent evidence. | Why should matching account, date and value not erase one PDF citation? |

## Task 6.2 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Presentation and functional currency | Presentation currency is the currency of the published statements. Functional currency describes the primary economic environment of the reporting entity. Task 6.2 resolves the denomination of the published number. | A policy may identify different currencies for these two roles. | Which governs a figure on the published balance sheet? |
| Monetary denomination and reporting scale | The denomination identifies a currency such as INR. The scale tells how many base units each printed unit represents. Both are recorded separately from the Decimal. | Identical printed numbers can represent amounts that differ by a factor of 100,000. | What does “25 INR lakhs” establish about the currency and factor? |
| Dimensional consistency | Match the quantities and units before comparing or operating on them. DueDilly labels amounts, per-share figures, counts, percentages and ratios separately. | INR per share and INR amounts answer different questions. | Why cannot revenue and EPS be added? |
| Normalization and currency conversion | Unit normalization expresses a quantity at a common scale or convention. Currency conversion changes its denomination using an exchange rate and a rate policy. Both are later operations. | They require different source evidence, and only conversion needs an FX rate. | Which could express INR lakhs in INR base units? |
| Evidence inheritance and specificity | A broad declaration can cover more records when ownership is proven. A specific exception can govern a narrower source region. | This gives a shared caption useful reach while keeping unrelated tables isolated. | What extra proof lets a page caption govern a continuation? |
| Context-sensitive units | DueDilly checks the metric and the label, header or value suffix before interpreting a unit. An EPS row can print its own denomination under a monetary caption. | Nearby figures can have incompatible units despite a shared page. | What distinguishes “INR lakhs” on the page from “INR per share” on a row? |
| Data enrichment | Resolution adds derived denomination evidence and review results to a draft identified by its source cell. | Downstream consumers gain context while earlier evidence remains available. | Which fields are newly learned, and which still come from ingestion? |
| Immutable transformations | A function returns a new decision while the supplied financial observation stays unchanged. | Old and new interpretations can be independently compared and reproduced. | How can a later check pass while the original review reason remains stored? |
| Conflict resolution | Compare applicable claims at the highest specificity and expose competing claims when they disagree. | Picking the first encountered caption would make conflicting evidence depend on extraction order. | What should happen if two applicable headers give different scales? |
| ISO 4217 currency codes | Standard three-letter identifiers distinguish currencies such as INR, USD and CAD. DueDilly emits a supported code only from unambiguous evidence. | A symbol can be shared by several currencies. | Why does a dollar sign alone fail to distinguish USD from CAD? |
| Glyph rendering and text extraction | PDF rendering draws a glyph and text extraction uses the PDF's character mapping. DueDilly preserves the extracted backtick while the policy establishes INR. | A readable PDF can have incorrect extracted text. | What independent evidence could recover meaning without replacing every backtick? |

## Task 6.3 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Entity resolution | Determine which legal entity a source describes. DueDilly compares issuer fields, a dated audit opinion and linked notes. | Similar names can refer to separate companies. | What evidence would distinguish a supplier from the reporting company? |
| Master data management | Maintain authoritative company records and track changes to names and identifiers. DueDilly preserves the reported CIN for future reviewed linking. | A company has many documents, and a source identifier needs a controlled link to the internal company record. | What does a CIN printed in a report establish, and what still requires a registry check? |
| Legal identity and display name | A legal name and registered identifier describe the entity. A display label or acronym can refer to it in context. DueDilly stores the source-defined MTPL variant separately. | An acronym can be shared or change over time. | Why can an alias help readers without being a safe join key? |
| Standalone and consolidated financial statements | Standalone statements describe the legal company. Consolidated statements cover the reporting group and include applicable consolidation adjustments. DueDilly verifies the published scope per set. | A parent can report both perimeters in one document. | Can a company with subsidiaries issue standalone statements? |
| Reporting perimeter | The perimeter describes which entities are included in a particular set of financial statements. DueDilly binds scope to a document and statement-set key. | Perimeter can differ across statement sets and reporting years. | What evidence would tell you whether a subsidiary is represented in group figures? |
| Company-level and group-level analysis | Company-level analysis measures the legal entity. Group-level analysis measures the consolidated economics. DueDilly keeps the scopes distinguishable. | Borrowings, profit and cash may be different at each level. | Which statements would you use to evaluate the legal parent’s ability to meet its own obligations? |
| Contextual evidence authority | Authority depends on the source, the claim and the relationship to the set. An explicit perimeter declaration and a subsidiary loan note answer different questions. | Context can expose a discrepancy while leaving an explicit scope decision valid. | Why does an unlabeled audit opinion support identity without verifying scope? |
| Financial comparability | Comparison requires compatible entity, scope, period and measurement. Task 6.3 resolves the first two for these sources. | Matching scope alone leaves other blockers in place. | Why might two standalone figures still be unsuitable for comparison? |
| Enrichment and evidence lineage | A derived result records the source identity, recovered decision and original PDF excerpts. DueDilly keeps the ingestion decision alongside the enrichment. | A reviewer can reproduce the decision without losing the earlier extraction. | How would you trace the FY 2023–24 standalone decision to its report page? |

## Task 6.4 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Temporal data modeling | Store the shape and boundaries of time with an observation. DueDilly carries the original and verified periods separately. | A number needs a temporal meaning. | Which fields distinguish annual revenue from a year-end asset balance? |
| Stock and flow variables | Stocks measure a balance at a time. Flows measure activity across time. DueDilly's taxonomy assigns these semantics. | Treating a flow as a snapshot loses the duration. | Why do closing cash and operating cash flow require different evidence? |
| Instant and interval observations | An instant has one date and can have an opening or closing role. An interval has start and end dates. | The same displayed end date can describe both. | What does “as at” establish, and what does “year ended” establish? |
| Fiscal year and calendar year | A fiscal year follows an issuer's reporting calendar. A calendar year runs January through December. The evaluated reports run April through March. | Assuming January can assign activity to the wrong window. | What would establish the fiscal start for a new issuer? |
| Period boundaries | Start and end define the dates covered. DueDilly checks that a derived annual end is followed by the disclosed start month and day. | One day can separate a closing snapshot from the next opening day. | How do consecutive annual periods avoid gaps around leap day? |
| Temporal granularity | An observation can cover a day, month, quarter, year or another window. DueDilly verifies the applicable convention before filling in dates. | A quarter can share an endpoint with a full year. | Can an end date distinguish a quarter from a year? |
| Temporal comparability | Compare compatible time windows and account semantics. DueDilly retains the source-specific current and comparative designation. | Two rows that end together may span different intervals. | What else do you check before comparing two figures ending on 31 March? |
| Opening and closing semantics | Opening and closing are distinct snapshot roles. DueDilly uses the row wording and verified column context to establish the day. | A previous close and next-day opening can represent a carried balance with distinct reference dates. | What supports dating an opening cash row to 1 April? |
| Explicit and derived evidence | A printed boundary is explicit. A boundary computed from a stated calendar and an applicable annual column is derived. DueDilly records both the method and source. | A reviewer can verify the input and recompute the date. | Which sources support the derived comparative start? |
| Fiscal calendar exceptions | Fiscal years can be shortened, extended, changed, or defined by weeks. DueDilly withholds ordinary calendar derivation when applicability is unclear. | Applying a fixed twelve-month rule can invent a date. | What evidence lets you verify a 53-week year? |
| Time-series integrity | Preserve original cell, statement-set and period identities. A comparative appearing in two reports remains two source records. | Repeated disclosures can carry independent evidence or revisions. | Why should repeated FY 2023–24 observations retain both citations? |

## Task 6.5 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Financial normalization and database normalization | Financial normalization standardizes values and units. Database normalization organizes data to reduce relational redundancy. | The numeric transform and schema design solve different problems. | Which operation turns INR lakhs into INR? |
| Data standardization | Agree on a stable representation for similar data, such as INR base units or percentage magnitudes in `percent`. | Downstream code can distinguish inconsistent inputs. | Why does a canonical percentage need an explicit unit? |
| Lossless transformations | Preserve the exact input representation and use exact arithmetic. DueDilly retains the source amount, scale and canonical amount. | Rescaling need not discard significant input digits. | What must you keep to reconstruct the printed observation? |
| Transformation lineage | Record the identity, input, method, factor, evidence and output of a transform. The normalization trace carries replayable references. | A reviewer can trace a base-unit number to the disclosure behind its scale. | Which fields separate a genuine 100,000 factor from an assumed one? |
| Decimal context | Decimal operations use a precision, rounding policy and exponent range. DueDilly uses a private precision for the full product and traps rounding. | Constructing an exact Decimal alone does not make later arithmetic exact. | How might the default context round a long product? |
| Precision and accuracy | Precision describes resolution or repeatability. Accuracy describes closeness to the true quantity. | The source display can establish a step size without establishing measurement accuracy. | What does a 1,000 INR display increment establish? |
| Significant digits and displayed precision | Displayed scale counts written fractional digits. Significant digits describe the meaningful numerical precision implied by a measurement or display. DueDilly records scale and the implied normalized increment. | Trailing decimals can carry source information even when two magnitudes are equal. | Why preserve the display scale of 12.50? |
| Dimensional consistency | Operate on compatible quantities. DueDilly keeps INR, INR/share, shares, percent and times separate. | Arithmetic with mismatched dimensions can yield misleading results. | Can revenue and EPS be added directly? |
| Canonical units | Choose a standard unit within a dimension. DueDilly uses base presentation currency for monetary amounts and individual shares for counts. | Within each dimension the display multiplier no longer changes the numerical interpretation. | What canonical unit should be used for a thousand-share count? |
| Metric-specific rules | Apply the factor and representational convention verified for the metric. DueDilly keeps percentage and times magnitudes and uses per-share evidence for EPS. | A page legend can describe amounts beside rows on a different scale. | Why does an INR lakhs legend fail to establish the EPS factor? |
| Numerical readiness and approval | Numerical readiness supports the unit transformation. Financial approval includes temporal, accounting and other evidence. | A value can have an exact normalized amount while its opening date is unknown. | Which blockers remain after a verified transformation? |
| Reversibility and auditability | A nonzero exact factor allows numeric recovery, and source text and scale preserve the published presentation. | Independent replay can detect unsupported factors or lost decimal digits. | How can you check the normalized value with rational arithmetic? |

## Task 6.6 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Surrogate and business keys | A surrogate key identifies a stored row. A business key describes the financial dimensions of a candidate match. DueDilly retains the cell identity and the grouping key separately. | Several source records can represent the same candidate quantity. | Which key would you use to cite one PDF cell? |
| Composite business keys | Multiple fields jointly define an identity. DueDilly groups by issuer, scope, account, time, measurement and disclosure dimensions. | A single account code cannot distinguish every financial context. | Which fields distinguish a standalone and consolidated balance? |
| Entity and economic observation identity | Entity identity says who reported. Economic identity adds what, when and in what units. | Two companies can publish identical amounts. | Why does issuer identity alone fail to establish equivalence? |
| Data granularity | Granularity is the level a record describes, such as a group total or a component. DueDilly keeps supporting components separate. | Comparing a component to a total can create a false discrepancy. | What makes the total closing-cash bridge valid? |
| Financial comparability | Relevant definitions, timing, entity, scope and units must agree for a meaningful comparison. | The same end date can describe different intervals. | Why are the 19 fiscal gaps withheld? |
| Record matching and grouping | Matching proposes peers within verified keys. DueDilly keeps all group members. | Large result sets remain reviewable, and conflicts remain visible. | What makes a singleton different from a non-comparable pair? |
| Hash-based grouping | A dictionary collects candidates by key. Comparisons run within groups rather than across every source observation. | It avoids most irrelevant pair checks. | Where can pair generation still grow quadratically? |
| Duplicate detection and deduplication | Detection identifies repeated references or equivalent candidates. Deduplication removes or collapses records. | Two publications can provide distinct evidence for the same period. | Why keep both agreeing comparative figures? |
| Record versioning | Preserve earlier source representations when later releases report the same period. | A judgment about one use may change without erasing earlier publication evidence. | How would you reconstruct the reported history? |
| Revisions and restatements | A revision changes a previously published representation. A restatement classification requires an explicit applicable source declaration in DueDilly. | A discrepancy can have several explanations. | What evidence distinguishes a suspected swap from a confirmed restatement? |
| Absolute and relative differences | Absolute difference measures the magnitude in canonical units. Relative difference scales it against the first amount and is unavailable at zero. | The two measurements answer different questions. | What happens when the denominator is zero? |
| False positives and false negatives | A false positive flags a difference that is not comparable. A false negative misses a genuine conflict. DueDilly withholds uncertain matches and records why. | Moving either boundary can change review coverage. | How could comparing different time windows inflate discrepancy counts? |
| Multi-source lineage | A comparison retains both source identities, excerpts, publication context and value metadata. | A reviewer can inspect each cell independently. | How would you reproduce the exchange gain finding? |
| Source authority and survivorship | A survivorship policy chooses a record for a stated use. DueDilly preserves historical alternatives and leaves the choice for explicit review. | Latest publication date alone does not settle conflicting evidence. | What should a future selection record contain? |

## Task 6.7 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Accounting reconciliation | Compare an expected amount from a supported accounting equation with the reported result. | It identifies inconsistencies at a defined level. | Why does exact closing cash agreement leave a subtotal residual visible? |
| Business rule engine | Named rules specify accounts, coefficients and prerequisites. DueDilly evaluates each applicable source column. | Rules can be reviewed and reproduced. | What would you change for a separate exchange-effect line? |
| Referential and accounting integrity | Referential checks establish valid source links. Accounting checks establish consistency among amounts. | Correct citations can still contain inconsistent figures. | Which check detects a wrong source citation? |
| Exact arithmetic | Use Decimal arithmetic with enough precision to retain every digit. | Runtime rounding should not create a false residual. | Why does merely constructing a Decimal fail to guarantee exact arithmetic? |
| Numerical residual | Expected minus reported amount. | Its sign identifies direction. | What does +INR 1,000 mean for the FY 2024–25 cash equation? |
| Absolute and relative error | Absolute residual gives size in canonical units. Relative residual divides by the absolute reported number. | A fixed amount has different impact at different scales. | What happens when the denominator is zero? |
| Error propagation | Each rounded term can contribute to the total difference, weighted by its coefficient. | A zero tolerance can overstate discrepancies in rounded displays. | Why does the reported result also contribute to the bound? |
| Rounding tolerance | A source-supported allowance for compatible display rounding. | A result within the allowance still has a measured residual. | What evidence is needed for half-increment bounds? |
| Display precision and financial materiality | Display precision describes the observable unit step. Materiality depends on user relevance and context. | Neither implies a materiality cutoff. | Is the published display step an audit threshold? |
| Completeness | Every applicable operand and an established presentation are required. | Missing records and dashes cannot be silently set to zero. | What stops the older cash-component equation? |
| Stock-flow reconciliation | Closing balances reconcile with opening balances and movements over a verified time window. | As-of and interval dates describe different roles. | Why does an undated opening borrowing prevent reconciliation? |
| Double-counting prevention | Use totals or their component decomposition in a documented identity. | Including both counts a quantity twice. | Why is exchange gain excluded as an extra line in the evaluated cash equation? |
| Observation and aggregate validation | An equation operates on a set of observations, and its result applies to participating cells. | Agreement in one aggregate cannot prove every line. | Which observations get a reconciliation pass? |
| Quality issue propagation | An incomplete or conflicting equation remains visible for the participating sources. | One passing equation does not hide another unresolved one. | When can a source have two findings with different outcomes? |
| Invariants | Constraints such as the balance-sheet identity hold for an applicable, coherent set of financial values. | Invariants offer reusable diagnostics. | How would you test the same invariant across two reporting scopes? |

## Task 6.8 concepts

| Concept | Meaning and use in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Data governance | Define who can decide how a financial record is used and what evidence is required. | Rules give reviewers a shared standard. | Who should control approval evidence? |
| Data quality gates | Check prerequisites before a transition. DueDilly checks each validation dimension. | One successful check cannot substitute for another. | Can successful normalization clear a fiscal gap? |
| Fail-closed approval | Missing or unevaluated evidence withholds readiness. | Incomplete coverage cannot silently grant permission. | How does the gate respond to a missing rule result? |
| Human-in-the-loop review | A human examines a proposed decision and its evidence. | Automated checks cannot stand in for accountable review. | What does an approval-ready decision allow? |
| Automated decision policy | A versioned rule evaluates evidence consistently. | The same inputs should reproduce the same outcome. | Which inputs can change readiness? |
| Policy definition and enforcement | A definition states requirements. Enforcement applies them at the transition to approved. | A written policy alone has no operational effect. | What must a future persistence writer recheck? |
| Record and use-specific approval | Record review concerns the represented source. Specific uses can still be restricted. | Comparable and disclosure-dependent analyses have additional risks. | Why can a faithful value be withheld from comparison? |
| Data certification | An authorized person attests that an interpretation satisfies a stated policy. | Certification requires a scope and evidence. | How does certification differ from successful parsing? |
| Audit trail | Preserve evidence, decision, version, actor and time when an event occurs. | A reviewer can reconstruct the authority for a decision. | Why should a policy run omit a human reviewer identity? |
| Immutable versioning | Append new interpretations while retaining prior versions and the same cell lineage. | A later correction cannot erase earlier evidence. | How would you trace a correction to its raw cell? |
| Separation of duties | Keep evidence production, review and authority distinct. | The mapper should not verify its own output. | What independent evidence checks an inferred hierarchy? |
| Evidence-based decisions | Use traceable observations and reviewed facts to reach a result. | An ungrounded confidence score cannot prove source fidelity. | How can a PDF heading resolve which financial asset line was used? |
| Validation applicability | Determine whether a rule legitimately applies or is merely unsupported. | Scope exceptions preserve the gate without hiding coverage gaps. | Why did 252 checks become unevaluated? |
| Readiness and approval | The program recommends readiness, and an actual review authorizes financial use. | The two states carry different responsibilities. | Can a ready decision alone enter a calculation? |
| Source selection and authority | An explicit policy selects a record for a stated purpose among historical alternatives. | Publication order does not resolve disagreements. | What would establish source authority for the cash-flow swap? |

## Task 6.9 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Pipeline orchestration | Run specialized components in a coordinated workflow. | Orchestration centralizes sequencing and diagnostics. | Which module owns the monetary scaling rule? |
| Dependency ordering | Run a stage after its prerequisites. Normalization follows currency/units. | Later checks need usable inputs. | Why does approval follow reconciliation? |
| Directed acyclic graph | A one-way graph of dependencies with no cycles. The MVP executes its stages in a fixed valid order. | A graph identifies affected stages after failure. | Which stages depend on normalized amounts? |
| Fail-closed dependencies | Withhold review readiness when required stages fail. | Partial output remains useful without a false pass. | What is preserved when reconciliation raises? |
| Data contracts | Typed results define what the next stage can consume. | Contracts expose evidence and prerequisites. | What distinguishes an extraction from a review decision? |
| Schema versioning | Identify a JSON payload format with an explicit version. | A future consumer can evolve without silently interpreting old fields incorrectly. | Which change should increment the schema version? |
| Runtime and evaluation | Runtime uses normal source evidence. Evaluation can explicitly add independently grounded inputs. | Production behavior remains reproducible without test fixtures. | Why do the two runs have different account-context results? |
| Benchmark leakage | Expected answers enter routine inference and inflate apparent performance. | Evaluation evidence must stay explicit. | Where are the source annotations loaded? |
| Data lineage | Link each decision to its source observation and evidence. | A reviewer can trace a derived amount back to the PDF. | Which key links a trace to a cell? |
| Observability | Capture stage duration, outcomes and execution errors. | Teams can distinguish performance and financial coverage. | Which metric helps find a slow stage? |
| Execution and business outcomes | Software completion and approval readiness are separate. | A successful job can return unresolved data. | Why does a withheld batch exit successfully? |
| Reproducibility | Repeat equivalent inputs and compare deterministic decisions. | Timing noise should not hide actual changes. | Which fields are excluded from parity? |
| Batch processing | Evaluate multiple extracted reports together. | Per-report data stays traceable within a joint run. | Which report identifiers survive a batch? |
| Cross-document processing | Compare compatible economic quantities across sources. | A batch contains unrelated reports and reporting scopes. | What prevents matching two different scopes? |
| Persistence boundary | Transfer typed and versioned data to a future durable store. | Storage and recovery need their own integrity rules. | Which identities should an idempotent writer preserve? |

## Task 7.1 concepts

| Concept | Meaning and application in DueDilly | Why it matters | Explain independently |
|---|---|---|---|
| Server and client | PostgreSQL serves the database. psql sends commands to it. | Installing a client alone leaves no local listener. | What does psql --version tell you about the server? |
| Driver and ORM | Psycopg transports Python queries. SQLAlchemy manages connections and can map objects. | The layers have different responsibilities. | Which layer authenticates with PostgreSQL? |
| Instance and database | An instance serves a cluster of named databases. DueDilly uses separate dev and test databases on one local endpoint. | A matching port does not establish the correct database. | What does current_database() verify? |
| Users and roles | PostgreSQL roles describe privileges. A login role can authenticate. | The application can connect as a restricted role. | Which role should perform administrative setup? |
| Authentication and authorization | Authentication verifies identity. Authorization checks permission for an action. | A successful connection does not grant schema privileges. | Why can login succeed while a write fails? |
| Ownership | An owner controls the database or object it owns. | Ownership gives broader control than ordinary application access. | Who owns both local databases? |
| Least privilege | Grant only the permissions needed for a role's work. | An application defect should have limited reach. | What does the application need during the smoke test? |
| Connection strings | A URL can encode the endpoint, user and database. DueDilly uses distinct fields at this stage. | URLs can expose secrets and require escaping. | Where would a password with special characters need care? |
| Environment and secrets | Local configuration supplies settings outside source code. | Ignoring a credential file reduces accidental commits. | What belongs in .env.example? |
| TCP ports | A listener accepts traffic at an address and port. | Reachability and successful authentication are separate checks. | What is the difference between pg_isready and a successful SQL query? |
| Dev and test isolation | Select distinct databases for working data and integration fixtures. | Test writes and cleanup must target the test database. | Which check protects the dev database from test cleanup? |
| Persistent storage | PostgreSQL keeps its data beyond the server process lifetime. | Data directories and backup boundaries need deliberate management. | What survives a Windows service restart? |
| Extensions | An extension adds server capabilities and is enabled in a database. | Installed files and activation are separate states. | When will DueDilly need pgvector? |
| CPU architecture | Windows on ARM64 can emulate x64 apps. The local server and application authentication were verified after restart. | A supported PostgreSQL version can face a platform constraint. | Which checks show the client and server work on this host? |


## Task 7.2 concepts

- **Driver and ORM.** Psycopg authenticates and exchanges PostgreSQL messages. SQLAlchemy supplies the engine and session APIs, and its ORM can map Python objects to tables when mappings are added.
- **Engine and pool.** An engine opens physical connections on demand. The pool reuses connections and checks their health before reuse. Disposing an engine releases idle connections after callers have returned checked-out connections.
- **Session and unit of work.** One session groups database operations for one logical task. Closing it returns its connection and rolls back unfinished work.
- **Transaction boundaries.** The transaction context commits on success to make the work durable and rolls back on failure to discard pending changes. The plain session context leaves commit ownership to the caller.
- **Configuration and secrets.** An explicit settings load reads the ignored dotenv file and process overrides. A structured URL preserves literal password characters and masks the password in its default representation.
- **Development and test isolation.** Each target selects a separate database. Live tests opt in and verify the server-reported database, role and port. The shared login can still access both databases.

## Task 7.3.1 concepts

- **Execution identity and idempotency.** An output filename can be reused by distinct executions. A request key identifies a retry, and a fingerprint verifies its input and policy identity.
- **Batch provenance.** A validation batch can span ingestion and assembly attempts. A finding links to the exact financial version or immutable draft evaluated for each participant.
- **Evidence and interpretation.** Immutable source cells, draft assembly, enriched interpretations, automated checks and human decisions each have their own provenance.
- **Relational and JSONB storage.** Keys and typed columns enforce relationships and support exact numeric queries. Versioned JSONB preserves heterogeneous evidence and decimal strings. Validate nested references in the writer.
- **Constraint boundaries.** Composite foreign keys enforce shared parentage. Row-local checks validate fields in one row. Coverage, authority and ordered version appends require service checks and transactions.
- **Approval and restrictions.** Readiness measures whether review can proceed. Certified reads select the latest version first, then verify approval and eligibility for the intended use.
- **Unresolved states.** Preserve failed, unresolved, inapplicable and unevaluated decisions individually. Successful normalization can coexist with an incomplete reporting period.

See [Task 7.3.1 schema review](database_schema_review.md).

## Task 7.3.2 concepts

- **Execution versus materialization.** Replaying a pipeline creates a new execution snapshot. Publishing a changed interpretation requires an explicit operation that checks and locks the current cell history.
- **Batch-specific operands.** A comparison or equation can reference the exact observation result within its batch even when the original draft has never been materialized as a financial record.
- **Request fingerprints.** Canonical inputs establish retry identity. Generated database IDs, outcomes and elapsed times belong to the stored result. Explicit empty overrides and automatic evidence collection are distinct inputs.
- **Migration dependencies.** Create both referenced tables before adding a circular set of foreign keys. Block version writes until the producer constraints are in place.
- **Certification boundary.** The core accepts only `needs_review` financial versions. A later authorized review workflow will write its decision and successor version atomically, and certified queries will evaluate only the latest version.

See [Final database architecture](database_design.md).

## Task 7.3.3 concepts

- **Declarative mapping and metadata.** A typed ORM class maps to a table. Shared metadata holds the schema objects that migration tooling can inspect and compile.
- **Relationships and foreign keys.** ORM relationships navigate Python objects. Foreign keys enforce matching database rows, even when writes bypass the ORM. Composite foreign keys keep identifiers in the same parent scope.
- **PostgreSQL types.** JSONB stores structured evidence, BYTEA stores binary digests, ARRAY stores ordered coordinates or codes, and unconstrained NUMERIC handles exact Decimal amounts.
- **Constraint names.** Deterministic names identify the same constraint in offline DDL, migration operations and server diagnostics.
- **Defaults and NULLs.** A server default runs during a database insert when the value is omitted. A Python default runs in the application. SQL NULL means absence of a SQL value. JSON null, an empty object and an empty array are distinct payloads. CHECK predicates need explicit guards when unknown would otherwise satisfy the check.
- **Circular database dependencies.** The schema can create both tables first and add selected foreign keys afterward. This DDL ordering keeps the foreign keys nondeferrable for data writes.

See [ORM implementation](database_design.md#orm-implementation).

## Task 7.3.4 concepts

- **Optional composite references.** Under `MATCH SIMPLE`, a null optional ID skips its composite FK. Required scope columns and independent scope FKs still apply. A supplied ID is checked with the full scope.
- **CHECK and unknown.** PostgreSQL CHECK permits an unknown result. Use explicit presence checks when a condition requires a nullable field, and require the whole rectangle predicate to be true.
- **DDL dependency order.** Every FK needs a matching referenced key. Verify that both the referenced table and its PK or unique key are available at the statement that installs the FK.
- **Verification levels.** Mapper configuration checks ORM relationships. Offline DDL compilation checks what SQLAlchemy emits. Only execution against PostgreSQL verifies server behavior on accepted and rejected rows.

See [Independent ORM verification](database_orm_verification.md).

## Task 7.4.1 concepts

- **Schema migrations and revisions.** A migration is a reproducible schema change. Each Alembic revision identifies its predecessor, forming a dependency graph that determines execution order.
- **Upgrade and downgrade.** Upgrade functions apply changes. Downgrade functions reverse supported changes and can remove data. Review both paths and authorize downgrades explicitly.
- **Version tracking.** Alembic records the current revision heads in `alembic_version`. The recorded version describes migration history. Schema drift checks compare the database itself with ORM metadata.
- **Offline and online operation.** Offline mode emits SQL from revision instructions and the configured dialect. Online mode verifies the connected database and runs the instructions on that connection.
- **Transactional DDL and drift detection.** PostgreSQL can roll back ordinary DDL with its surrounding transaction. Alembic can compare types against ORM metadata, while server defaults and more complex constraints still need explicit review.

## Task 7.4.2 concepts

- **Immutable migration history.** Store explicit definitions in each revision. Historical upgrades and downgrades must keep their original behavior as the current ORM evolves.
- **Autogeneration.** Autogenerate provides a candidate diff. Review default expressions, named constraints, partial indexes and creation order before accepting it.
- **Dependency-safe reversal.** Create referenced tables and unique keys before adding foreign keys. Remove late foreign keys before dropping their targets.
- **Transactional DDL.** Group ordinary PostgreSQL schema operations in a transaction so an error can roll back the group. Test the rollback behavior on an isolated database.
- **Schema drift.** Compare current metadata with the migrated database and inspect the PostgreSQL catalog for features that autogenerate does not fully compare. Offline SQL parity checks cover rendered definitions; the server determines actual enforcement.

## Task 7.4.3 concepts

- **Database introspection.** SQLAlchemy reflection exposes tables, while PostgreSQL's catalogs expose exact key order, identity settings, indexes and the server's normalized expressions.
- **Isolation and effective privileges.** A dedicated login may inherit access through PUBLIC or role membership. A separate disposable instance plus verified grants, identity and ownership limits the test's reach.
- **Migration reversibility.** Verify the expected schema after each downgrade and confirm that a fresh upgrade path works again. Schema reversal can still discard table data.
- **Reference catalogs.** Compare live expressions with temporary reference definitions deparsed by the same server. Rolling back the savepoint clears the temporary objects before the next migration.

## Task 7.4.4 concepts

- **SQLSTATE and constraint diagnostics.** Match the error code and constraint identity so an unrelated fixture defect cannot pass a rejection test.
- **PostgreSQL 18 RESTRICT errors.** A referenced-parent delete or update blocked by RESTRICT reports `23001`. Earlier releases reported `23503` for those actions. Invalid child references still report `23503` on PostgreSQL 18. The integrity harness keeps distinct, exact expectations. [PostgreSQL 18 error codes](https://www.postgresql.org/docs/18/errcodes-appendix.html) · [PostgreSQL documentation discussion](https://www.mail-archive.com/pgsql-docs%40lists.postgresql.org/msg07644.html)
- **Savepoints and rollback.** Roll back each rejected statement to its savepoint, then roll back all fixtures in the outer transaction. PostgreSQL sequence changes generally survive rollback, so explicit fixture IDs avoid consuming sequence values.
- **Integrity versus authorization.** Constraints and catalog checks establish database invariants. A database owner still has administrative write authority. Production append-only guarantees require role separation and a controlled persistence service.

## Task 7.5.1 concepts

- **Content addressing.** Hash the immutable original bytes while counting their length. The digest identifies content across filenames and retries. The database row and ingestion attempt answer different identity questions.
- **Verified handoff.** Hashing a file and reopening a mutable pathname can attach evidence to the wrong bytes. Every parser stage needs the same verified managed copy for the duration of extraction.
- **Canonical keys.** Store a backend identifier and a relative key such as `sha256/ab/cd/<digest>.pdf`. Resolve the key against an absolute private root and check that its directory pairs match the digest.
- **Atomic publication and durability.** On local Windows NTFS, flush and sync the staged file before a same-volume, no-overwrite rename. Read the published file back and verify its full digest and length. Atomic visibility and process-crash recovery have different guarantees from power-loss durability, which also depends on persistence of the Windows filesystem metadata.
- **Stable parser access.** A hash-derived filename establishes an expected identity. Protect the path and hold a read handle that denies writes and deletes until all parsers close. Compare the loader's hash with the registered identity and keep the submitted locator as separate provenance.
- **Two-system recovery.** Publish content before committing its reference. Keep unreferenced files as recovery candidates. Coordinate PostgreSQL and file backups, verify digest and length after restoring both, and repair corrupted objects through an explicit approved procedure.
- **Association and revision provenance.** Identical bytes share one document identity. A different hash establishes distinct bytes. A reviewed company relationship or predecessor link requires separate evidence, and earlier originals remain available.

## Task 7.5.2 concepts

- **Bounded binary reads.** Count and hash the same chunks, including short reads, until EOF. Stream functions advance the current position without taking ownership. File wrappers open at the beginning and close their own handles.
- **Identity versus admissibility.** The empty byte stream has a valid SHA-256 digest. The document identity requires a positive byte length. PDF integrity and format checks remain with the loader.
- **Representation and verification.** Lowercase hex and raw 32-byte digests encode the same hash. Compare exact length and digest independently when verifying bytes. Key parsing checks layout and digest prefixes, while containment and immutability need filesystem protections.

## Task 7.5.3 concepts

- **One-pass staging.** Hash and count the chunks actually written into the private file. Flush and sync before publication. A staging handle belongs to one adapter and expires when the staging context closes.
- **Windows no-overwrite publication.** Same-volume NTFS rename publishes the complete candidate. A caller that loses the rename race verifies and reuses the winner. A lost acknowledgement can also leave a valid published object.
- **Share modes and the parser lifetime.** A read handle that shares only reading can keep the verified file available to compatible readers while ordinary writers, renames and deletes are denied. Hold that handle until both parser stages finish. Protect the ancestor directories with operator-managed ACLs.
- **Application recovery versus power loss.** Retrying publication can reuse a verified destination. File sync and atomic rename leave a separate question about the durability of directory metadata after power loss.

## Task 7.5.4 concepts

- **Publication before metadata.** Expensive staging and PDF validation happen before the database transaction. Hold verified read protection through commit so the row refers to the bytes the service actually validated.
- **Digest uniqueness and concurrent inserts.** A digest-targeted conflict clause leaves existing metadata intact. With PostgreSQL READ COMMITTED, a separate lookup can see the row committed by a concurrent winner.
- **Commit uncertainty.** A lost acknowledgment can hide a successful commit. Recheck by digest in a fresh session and verify the managed object before reuse. Database rollback does not remove a published file.
- **Savepoints versus committed concurrency.** A rollback-only test can contain registration in a savepoint. Testing actual competing commits requires a separate disposable lifecycle because one outer rollback cannot undo both commits.
- **Observing insert contention.** Starting workers together does not show that their inserts overlapped. The live check held the first worker before commit and observed PostgreSQL report that it was blocking the second worker's INSERT. After commit, the second worker reused the winner's ID. The run left one committed row and one verified canonical PDF for inspection.
- **Verification boundary.** Task 7.5.4 is complete. On PostgreSQL 18.7 the rollback-only run verified digest uniqueness and left revision `003` with all 18 application tables empty while preserving the published synthetic PDF. The separate committed run passed after all seven migration stages. These results cover standalone registration on the tested NTFS roots. Cross-system reconciliation, operator-managed ACLs, power-loss durability, and production append-only permissions remain separate from that verification. [Live registration results](document_registration.md#verification-results)

## Task 7.5.5 concepts

- **Catalog ID and evidence.** Explicit company creation allocates an internal ID. The same legal name can belong to several records. A caller-designated issuer link still needs independent evidence for a reviewed reporting-company binding.
- **Composite idempotency.** A document has one global digest identity. Links have their own key, the company and document ID pair. An exact replay reuses a link. A different role, label or predecessor represents conflicting intent.
- **Guarded association.** Metadata reads return link facts. The standalone writer closes its preliminary read session before hashing the PDF and holds guarded access through write finalization. Registration and linking commit separately, so failed links can be retried against the existing document.
- **Uncertain finalization.** Recheck the pair in a fresh session and compare the stored intent. The offline tests exercise the retry and compile the PostgreSQL conflict target.
- **Live verification boundary.** Task 7.5.5 is complete at the implemented MVP scope. PostgreSQL 18.7 verified distinct internal company IDs, exact link reuse, rejection of a conflicting role, and composite PK and parent FK enforcement. The rollback-only run left all 18 application tables empty at revision `003` and retained one synthetic PDF. The run exercised sequential replay and constraint enforcement. Committed association contention requires its own verification on the company-document pair. [Company-document associations](company_document_associations.md#verification-results)

## Task 7.5.6 concepts

- **Partial completion.** Upload can finish registration before linking fails. Preserve the managed PDF and registered document ID so the caller can retry the link directly against the selected company.
- **Reconciliation versus replay.** A fresh lookup can establish that the verified digest, length, locator and exact link intent are present. It cannot establish which invocation created them or whether the caller received a response.
- **Structural lineage versus authority.** The same-company FK and self-link CHECK enforce local structure. Longer cycles need graph checks and a concurrency strategy for future writes. An authorized supersession decision also needs durable evidence, reviewer identity, reason, time and append-only history. [Document lifecycle](document_lifecycle.md)
- **Rollback-only lifecycle verification.** Task 7.5.6 passed its authorized live run on PostgreSQL 18.7 at the implemented MVP scope. Service savepoints made two companies, three documents and four links visible within one outer transaction. Rolling it back left revision `003` and all 18 empty application tables intact. Three verified canonical PDFs were retained. The discarded application result exercised reconciliation. Independent committed lifecycle behavior, committed association contention and network-level commit acknowledgement loss remain unverified. [Live lifecycle results](document_lifecycle.md#verification-and-remaining-work)

## Task 7.5.7 concepts

- **Integrity versus access.** Protected full-file hashing can establish digest or length mismatch. An access failure leaves integrity undetermined.
- **Inventory boundaries.** A bounded NTFS traversal and a database SELECT observe different points in time. Publication can precede metadata commit. A potential orphan needs fresh reconciliation, and incomplete inventory suppresses orphan conclusions.
- **Recovery through existing services.** Resubmitting the stable exact original can restore an absent managed file and reuse its metadata. Corruption, conflicting metadata and staging residue require inspection and preservation. [Storage integrity](storage_integrity.md)

## Task 7.5.8 concepts

- **End-to-end evidence.** The authorized companion run passed on PostgreSQL 18.7. It verified database inventory and exact recovery with protected NTFS reads. The rollback restored empty application tables and retained seven filesystem artifacts, including the held originals, intentionally mismatched bytes and a staging artifact. All eight Task 7.5 subtasks are complete at their implemented MVP scopes.
- **Parser handoff.** Use one verified managed-file guard across both text and geometry extraction. Keep the submitted locator as separate provenance and match the loader's digest to the registered identity. [Managed storage verification](managed_storage_verification.md)

## Task 7.6.1 concepts

- **Metadata before file access.** Read the registered document in a short session and compare any supplied detached reference with the row. Close the session before hashing and parsing.
- **Time of check and use.** Keep one protected read across the loader, statement detection and geometry extraction. Check the loader digest before consuming its output, and close parser resources before releasing storage access.
- **Verified source and partial evidence.** A failed identity check yields no managed ingestion result. A later extraction failure can return verified source identity and partial evidence with safe diagnostics. Use the canonical key for display and store the sanitized submitted locator separately. [Protected managed ingestion](managed_ingestion.md)

## Task 7.6.2 concepts

- **Source identities and generated IDs.** Map source set and statement keys in one run. Match primary detections by set, page, type and scope. A notes detection can retain its page and set with no statement ID.
- **Run semantics.** A failed source has no accepted document or child evidence. A verified partial run retains every loaded page, including blank pages, and available statement evidence. Keep a reported entity separate from a reviewed company binding.
- **Complete-graph transaction.** Source-row flushes expose generated IDs to the table writer. Commit belongs to the caller after all evidence is written. Request fingerprints describe invocation inputs and exclude run outcomes and elapsed times. [Ingestion persistence](ingestion_persistence.md)

## Task 7.6.3 concepts

- **Cell lineage.** Persist source cells under their own block, row and column keys. The financial `CellIdentity` plus the ingestion run ID lets later persistence find exact evidence even when labels or headers repeat.
- **Raw geometry and classification.** Copy rectangles in their original unrotated MediaBox frame and preserve the applied rotation. A dash, empty slot and explicit zero retain distinct statuses. Preserve ineligible cells and their reasons.
- **Flush ordering.** Insert blocks, flush their IDs, then flush rows and columns before inserting cells. One caller-owned transaction covers both source and table evidence. [Ingestion persistence](ingestion_persistence.md)

## Task 7.6.4 concepts

- **Request versus capture identity.** A request fingerprint describes inputs and build settings. A capture fingerprint also includes the resulting evidence and original measurements. Replay uses the original capture, and intentional reruns use new UUIDs.
- **UUID arbitration and completeness.** PostgreSQL decides who inserts first. The winning row carries a seal of all nine tables that allows replay and retrieval to detect incomplete or inconsistent evidence.
- **Uncertain finalization.** Reconcile by UUID and expected fingerprints in a fresh session. Finding a matching sealed graph establishes the stored outcome. [Ingestion persistence](ingestion_persistence.md)

## Task 7.6.5 concepts

- **Round-trip parity.** Compare the protected capture against saved extraction evidence and compare its mapped rows against the sealed PostgreSQL graph. Resolve every original cell through the exact run-scoped identity.
- **Rollback-only failure injection.** A malformed cell during a late flush exercises rollback of its attempted graph. A separate savepoint can mutate a fixture page to check that retrieval rejects an invalid graph seal. [Ingestion verification](ingestion_verification.md)
- **Milestone closure.** Both authorized live modes passed. Mold-Tek retrieval verified all 1,490 cells, including 404 eligible and 614 ineligible value slots. The terminal label correction left those database assertions valid. All five ingestion subtasks are complete at the implemented MVP scope. Exact source-cell identities can now anchor financial interpretation versions and validation lineage. [Ingestion verification and handoff](ingestion_verification.md)

## Task 7.7.1 concepts

- **Draft snapshots.** Retain the original v1 assembly result and resolve each entry against the exact sealed ingestion run. A later normalization or review decision belongs to a different layer.
- **Exact source and amount identity.** Compare tokens, bounds and eligibility with the stored cell. Encode Decimal values as strings to preserve significant trailing zeros. Keep exclusions and failures separate from materializable draft identities.
- **Extraction replay.** A separate extraction UUID arbitrates persistence. An exact retry must match the complete stored snapshot and its source links. [Financial persistence](financial_persistence.md)

## Task 7.7.2 concepts

- **Initial version producer.** Revision `003` requires an exact validation input and observation result even for version 1. An extraction snapshot supplies draft evidence for a projection.
- **Versioned source lineage.** Read the highest version for the selected cell before applying review filters. Future appends must check the expected head under the same-cell transaction lock and preserve every predecessor. [Financial persistence](financial_persistence.md)

### Task 7.7.3 validation persistence

Revision 003 requires an exact observation producer even for the first financial record version. A result that merely cites a cell is insufficient. The adapter verifies the accepted extraction input and sealed ingestion parent, then maps the actual typed readiness interpretation to the persisted source cell. Partial validation can preserve findings and participant bases without creating producers where readiness was unavailable. Draft-based participant rows leave the record ID null because the evaluation consumed an extraction draft. Filling that FK from the current record head would rewrite the meaning of historical evidence.

The validation pipeline captures exact comparison inputs, effective declarations and layout evidence at evaluation time. The adapter keeps explicit empty overrides distinct from automatic collection and preserves Decimal precision in JSON strings. The integrated caller must finish the validation graph and version writes before commit. [Validation persistence](financial_persistence.md#task-773-validation-evidence)

Offline Mold-Tek verification also caught the missing fiscal-column evidence join for observations with persisted run IDs. Local column evidence is indexed within the known ingestion document. Looking it up at that scope restores source-backed fiscal verification while preserving the run ID on the observation. Runtime and benchmark-assisted mapping each matched the saved result evidence and prepared 1,779 participant rows for 875 findings.

### Task 7.7.4 complete financial graph

An extraction capture can commit independently. The integrated validation transaction checks its exact drafts, stages the producer graph, locks source cells in ascending ID order, appends only explicitly requested changes, and verifies every participant before finalization. The evidence seal pins original record IDs, including versions reused from older validation runs. Exact replay reads those IDs even after later versions are appended. Native validation evaluated drafts, so an inserted normalized version never fills a draft participant's nullable record reference. [Integrated financial persistence](financial_persistence.md#task-774-integrated-financial-persistence)

### Task 7.7.5 live verification and milestone closure

Both authorized rollback-only runs passed. The synthetic append used a separate evaluation with explicit empty currency and unit declarations. It preserved the reported value and exact source cell, and replay still returned the original version. Mold-Tek runtime and benchmark used separate validation evidence and reused the same 404 version-1 record IDs. Both runs rolled back their fixtures, preserved revision 003 and left all 18 application tables empty with the managed PDFs verified. Task 7.7 is complete at the implemented MVP scope. The next audit can build on existing replay, commit reconciliation and version-head checks across Tasks 7.5–7.7. [Financial verification](financial_verification.md)

### Task 7.8 transaction and replay audit

A v1 configuration float and its literal hexadecimal string used to share a request fingerprint in ingestion and extraction. The manifest now records their types at the affected paths. Unrelated v1 digests are preserved, and the extraction writer can still verify older sealed ingestion parents. The consolidated audit records the transaction boundaries, exact version replay and limits of the existing live evidence. [Transaction and replay audit](transaction_idempotency_audit.md)

### Task 7.9.1 financial reads

Current financial reads check for newer interpretations across all extraction runs for the same cell. A filter on the producing extraction, account, period or review state therefore cannot expose an older match. Catalog membership is returned separately from reporting-company binding. Exact producer IDs, stored Decimal values and readiness restrictions travel with every detached result. [Financial queries](financial_queries.md)

### Task 7.9.2 financial evidence reads

The citation path joins exact persisted IDs and checks their source identity without loading the complete extraction snapshot. It keeps PDF page number separate from the unavailable printed page label and preserves stored geometry and rotation. The original validation producer stays pinned to the record version. A shared-cell finding is separate from an exact record participant, and draft participant IDs remain null. [Financial queries and evidence](financial_queries.md#source-lineage-and-validation-evidence)

### Task 7.9.3 query verification and milestone closure

The authorized consolidated run passed synthetic version history and both Mold-Tek validation modes. Exact source and producer lookups required few shared hits. The document query produced 2,050 intermediate rows before narrowing to 205, illustrating the cost of repeated joins even on a cached fixture. Current-head checks used the existing cell/version uniqueness index. All ten plans reported no shared-block disk reads or temporary I/O. Task 7.9 is complete at its MVP scope with the existing indexes. [Financial query verification](financial_query_verification.md)

### Task 7.10 PostgreSQL milestone closure

The existing public services already compose the verified workflow. Retain each typed capture and receipt to resume from a verified stage, select validation inputs explicitly and pin analysis to exact record and producer IDs. Task 7.10 documents this composition and closes Task 7 without adding another writer or repeating rollback-only verification. [Persistence integration](persistence_integration.md)

### Task 8.1 analysis architecture

A metric contract separates canonical account coverage from actual source availability. Gross profit, operating profit, cost of sales and several debt and turnover inputs cannot be inferred from nearby labels. Average-balance metrics require two evidenced endpoints, and day-count metrics use the actual reporting interval. Reported zero remains distinct from missing evidence. Provisional calculations must retain exact record versions and original producers, carry upstream restrictions and require explicit draft consent. [Financial analysis design](financial_analysis_design.md)

### Task 8.2 operand resolution

Equal normalized amounts across reports do not establish an authoritative source. The resolver keeps independent observations and their citations available for explicit pinning, and prevents one source cell from filling multiple slots through historical versions. In the saved Mold-Tek assessment, three metrics had complete operands but were still restricted by upstream analytical-use checks. [Financial operand resolution](financial_operand_resolution.md)

### Task 8.3 deterministic profitability and growth

The calculator checks the resolved operand assignments and original use restrictions before applying Decimal arithmetic. A positive prior base permits growth into a loss, while a nonpositive prior base leaves conventional growth undefined. Revenue CAGR needs explicit evidence of the fiscal span and exact positive annual endpoints. Saved runtime observations stayed blocked. One explicitly pinned benchmark-assisted basic EPS pair yielded provisional growth of −9.22% at two display places, with both company bindings still unverified. [Financial calculations](financial_calculations.md)

### Task 8.4 balance composition

Total liabilities do not establish interest-bearing debt. Gross debt requires evidence for current and noncurrent borrowings and leases without overlap. Cash classification depends on the metric: the cash ratio uses reported cash and cash equivalents, while net debt requires independently evidenced unrestricted cash. The resolver checks the exact component pins and carries their source evidence into the provisional result. [Financial calculations](financial_calculations.md#task-84-liquidity-leverage-and-solvency)

### Task 8.5 cash flow and earnings quality

Keep signed operating cash separate from gross purchases, disposal proceeds and net investing movements. Capex direction may be converted to a magnitude only with exact source evidence. Free cash flow conversion recomputes the pinned dependency before use. Synthetic inputs verified all five formulas, while both saved Mold-Tek modes remained blocked by missing capex or existing account-context restrictions. [Cash flow calculations](financial_calculations.md#task-85-cash-flow-and-earnings-quality)

### Task 8.6 efficiency and working capital

Turnover needs both observed endpoint balances and a compatible duration flow. Collection and payable days use actual inclusive dates and explicitly evidenced net credit flows. Cost of sales is still unavailable in the taxonomy, so DIO and the cash conversion cycle remain blocked. Net working capital may be negative while its inputs remain valid. [Efficiency and working capital](financial_calculations.md#task-86-efficiency-and-working-capital)

### Task 8.7 trend analysis and risk indicators

Two comparable periods quantify a change. A sustained classification requires consecutive observations, and relative percentage change and percentage-point change answer different questions. A restricted evaluation or missing input leaves the risk condition unknown. The saved Mold-Tek evidence reproduced two provisional benchmark-assisted point results and retained original validation identities, participants and outcomes. Source-backed context for revenue, earnings and operating cash flow remains a priority for runtime analysis. [Trend and risk analysis](financial_trend_risk_analysis.md)

### Task 8.8 integrated analysis

Original page text and bounded source fragments supported eight context attestations for revenue and operating cash flow. The existing validator resolved those checks on replay, while company binding and financial approval retained their separate gates. Runtime coverage rose from zero to one unpinned draft metric and two with explicit pins. Dependency execution exposed DSO ambiguity in the cash conversion cycle, and the exact statement identity preserved reconciliation findings that had no participant rows. [Integrated financial analysis evaluation](financial_analysis_evaluation.md)

### Task 9 Phase 1 closure

Synthetic tests establish defined behavior, source annotations check selected real PDF values, and PostgreSQL runs establish behavior in the observed transaction and database environment. The closure audit matched saved financial evidence back to the original cells and checked the four reported draft metrics independently. Future semantic retrieval can bring supporting disclosures into view. Exact citations, existing validation and review still govern whether those disclosures can support a financial result. [Phase 1 evaluation](phase1_evaluation.md)
