# DueDilly
AI-powered financial due diligence platform for private equity investment analysis

## PDF ingestion

Run from the repository root with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m src.ingestion.pipeline "data/raw/report.pdf"
.\.venv\Scripts\python.exe -m src.ingestion.pipeline "data/raw/report.pdf" --save
.\.venv\Scripts\python.exe -m pytest -q
```

The CLI emits JSON to stdout and a short summary to stderr. With `--save`, JSON goes to the Git-ignored `data/processed/ingestion/` directory. The filename includes the document hash prefix when loading succeeds.

`ingest_document(path)` returns an `IngestionResult`. It loads and validates the PDF once, resolves statement sets and reporting scope once, then hands both results to the table extractor. The geometry readers open the PDF for coordinates and orientation correction. The result includes loaded pages, statement sets with detections and scope evidence, extracted tables, eligibility and raw evidence, stage outcomes, and typed errors. `to_dict()` returns JSON-ready data.

| Overall status | Meaning | CLI exit |
|---|---|---:|
| `completed` | All required stages completed without warnings. | 0 |
| `completed_with_warnings` | All required stages completed and emitted review warnings. | 0 |
| `no_statements` | The PDF loaded and detection found no primary-statement candidates. Notes detections, if present, are retained. Table extraction is skipped. | 0 |
| `partial` | The PDF loaded, but detection or required table extraction failed, or a requested page/block was missing or unrecoverable. Available results are retained. | 3 |
| `failed` | The PDF could not be loaded and validated. | 1 |

Exit code 2 is reserved for CLI argument errors and 4 indicates an output write failure. Each stage has its own monotonic duration and can also be marked `skipped`. A table stage with both successful and failed blocks is `partial`; a table stage that produced no usable blocks is `failed`.

Metrics distinguish loaded pages, detection hits, distinct detected pages, primary pages, statement sets, extracted statements, table blocks, and value slots. Stage timings exclude JSON serialization and saved-output writes. The total includes orchestration overhead. Warning counts use the level where a warning originates, so a row warning repeated on its block and a scope warning inherited by a statement are counted once at their origin. Cell review indicators remain in the cells.

Eligibility permits entry into normalization. Financial calculations still require validation of scope, currency, units, and other financial requirements. Unresolved equity values remain withheld.
