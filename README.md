# Tariff Audit Engine

[![CI](https://github.com/Sudharsan0320/tariff-audit-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/Sudharsan0320/tariff-audit-engine/actions/workflows/ci.yml)

A personal portfolio project that audits electricity bills. It reads utility
tariff books into a versioned database, recomputes what a bill should have
charged, and reports each line against what was billed.

## What it does

- Parses tariff PDFs into draft versions of rate components and rules, then
  activates a version after it passes its checks.
- Ingests monthly bill history from a Dominion Energy Virginia account report
  (native PDF text, no OCR).
- Recomputes bill lines with `Decimal` arithmetic and stores a verdict per line.
- Reprices a bill under other schedules, compares tariff versions, and serves
  the results through a FastAPI service and a single-page web UI.

## Verified numbers

These are recorded in
[`docs/tariff-extraction-design.md`](docs/tariff-extraction-design.md), except
the Pepco SOS update, which was recorded at its 2026-11-11 primary-database
landing and is not yet in the design doc. The data behind them is local-only, so
they cannot be reproduced from this repository alone.

- The Dominion tariff set has 448 components and 112 tariff rules.
  - The 448 is the whole Dominion set: 245 Amendment 12 schedule components,
    181 Amendment 12 rider components, and 22 from a separate `RIDER GEN` sheet.
    The 112 are the tariff rule rows stored in `tariff_rules`.
- The pilot bills are on schedule VE-120.
- Usage history: 31 bills, 894 charge rows.
- Pilot: 93 of 96 pilot lines matched; the other 3 are Virginia Tax Surcharge
  lines, itemized out of scope (one per pilot bill); no misbills found in the
  in-scope lines.
  - The pilot is three bills (August to October 2025) for one account.
- Pilot totals: $95.75, $101.67, $114.45. These in-scope totals exclude that tax.

Tariff books stored in the primary database, as recorded on 2026-11-11:

| Utility | Active versions | Components | Rules | How it was read |
|---|---:|---:|---:|---|
| Dominion Energy Virginia | 41 | 448 | 112 | hand-written parsers |
| Appalachian Power (VA) | 44 | 573 | 153 | AI extraction |
| Pepco (DC) | 43 (plus 24 superseded) | 539 | 290 | AI extraction |

Real bills have been audited for Dominion only.

## How it works

1. **Intake.** An uploaded PDF is saved by content hash, identified from its own
   text, and routed by utility. An unidentified document creates no rows.
2. **Extraction.** Dominion uses hand-written parsers. Other detected tariff
   books go to an AI adapter (Anthropic API) that reads one schedule at a time.
   Code stores a rate only if both the quoted text and the number are found on
   the cited page; rules need the quote. Rejected items go to a review queue.
3. **Lifecycle.** Versions start as `draft`, are validated, become `active`, and
   are marked `superseded` when replaced. On the AI extraction route, activation
   is automatic when both gates and draft validation pass; there is no human
   approval step. Dominion uploads through the API stay as validated drafts until
   the operator activates them. Rejected items go to the review queue for the
   operator.
4. **Audit.** The billing engine picks the active version covering the bill
   period and evaluates its components. Bill labels are mapped to components in
   the reviewed file [`docs/bill-label-mapping.json`](docs/bill-label-mapping.json).
   Bills with no loaded and activated version are refused; the refusal keeps
   unchecked verdicts out.
5. **Analysis.** Separate database schemas hold marts, features, forecasts,
   segments, anomaly scores and monitoring findings, built from the stored data.

ML/AI never calculates charges or verdicts; AI extraction proposes rates that
must pass the validation gate before activation. AI extraction does supply
the stored rates for the non-Dominion books, after the page checks above; the
checks show that a number is on the page, not that it was labelled correctly.
The anomaly model (an IsolationForest) only ranks bills for a person to look at.
The Q&A assistant and the forecasts use no language model.

## Project structure

### Core spine

Database, validation, activation, billing and audit.

- `src/db.py` — SQLite or Postgres connection, chosen by environment variable
- `src/create_db.py` — creates the tables
- `src/validate_draft.py` — checks draft versions, components and rules
- `src/activate_version.py` — activates a validated draft and closes the
  version it replaces
- `src/billing_engine.py` — resolves versions and evaluates components
- `src/audit_bills.py` — recomputes bills and stores audit runs and verdicts
- `src/normalize_schedule.py` — `VE-120` on a bill to schedule `120`
- `src/run_pipeline.py` — runs the Dominion build from
  [`docs/pipeline-manifest.json`](docs/pipeline-manifest.json)

### Parsers, intake and loading

- `src/document_intake.py` — save, identify and route an upload
- `src/parser_contract.py` — the contract a tariff adapter must meet
- `src/parse_schedule.py`, `src/parse_rider.py`, `src/parse_rider_gen.py` —
  Dominion schedules, riders and the `RIDER GEN` sheet
- `src/create_cross_reference_versions.py` — versions for schedules that are
  referenced but have no sheet
- `src/load_rules.py` — loads the reviewed Dominion rules inventory
- `src/parse_apco.py` — hand-written Appalachian parser (not the upload route)
- `src/csv_rate_parser.py` — second adapter, showing the contract is not
  PDF-only
- `src/parse_account_profile.py`, `src/parse_usage.py`,
  `src/validate_usage.py`, `src/ingest_usage_history.py`,
  `src/enrich_determinants.py` — account, usage and bill ingestion
- `src/ingest_usage.py` — earlier account-profile loader, kept separately
- `src/read_pdf.py`, `src/explore_amendment.py`, `src/inspect_db.py` —
  exploration helpers

### AI extraction

- `src/ai_extract.py` — model client, response cache and page verification
- `src/packet_pipeline.py` — runs the rates and rules passes per schedule
- `src/structured_proposals.py` — AI-proposed structured rules, verified in code
- `src/structured_rules.py` — structured rules derived from stored rule text by
  fixed patterns
- `src/extraction_eval.py` — replays cached readings and records a run ledger

### Audit features

- `src/audit_report.py`, `src/citations.py` — Markdown report and page citations
- `src/schedule_review.py`, `src/schedule_comparison.py`,
  `src/repricing_reasons.py` — reprice under other schedules and explain the
  difference
- `src/lookback.py`, `src/line_validation.py`, `src/portfolio.py` — back-bill
  lookback, line flags, multi-site ranking
- `src/tariff_diff.py`, `src/tariff_alerts.py`, `src/impact_analysis.py` —
  version differences and their effect on a bill
- `src/anomaly.py`, `src/weather_check.py` — rule-based anomaly flags with
  degree-day context
- `src/urdb_reconcile.py` — compares stored rates with a URDB extract
- `src/parse_review.py`, `src/review_status.py` — review queue

### Data and ML

- `src/mart_build.py`, `src/store_util.py` — star schema with reconciliation
- `src/feature_pipeline.py` — versioned per-bill features
- `src/ds_analysis.py` — HTML analysis report
- `src/forecasting.py` — three-month usage and cost estimates
- `src/segmentation.py` — rule-based bill segments
- `src/anomaly_detection.py` — IsolationForest ranking
- `src/monitoring.py` — staleness, queue and coverage findings
- `src/qa_assistant.py` — pattern-matched tariff questions, answered with
  citations or refused

### API and UI

- `src/api.py` — FastAPI service
- `src/static/index.html` — web UI (tariffs, bills, audits, upload)
- `src/tariff_catalog.py` — read-only catalog behind the Tariffs page

### Operator

- `src/operator_actions.py` — command-line list, correct and dismiss for review
  items; corrections pass the same verifier, and actions are logged append-only

### One-off backfills and migrations

- `src/book_label_backfill.py`, `src/schedule_kind_backfill.py`
- `src/citation_backfill.py`, `src/tariff_rules_citations_backfill.py`
- `src/pepco_terms.py` — derives Pepco season and tier bounds (the billing
  engine reads the result)
- `src/migrate_source_file_paths.py`
- `src/compare_databases.py` — content comparison of two pipeline databases

### Airflow and docs

- `dags/account_audit.py`, `dags/tariff_book_ingestion.py`,
  `dags/daily_checks.py`, `dags/mart_build.py`, `dags/feature_build.py`,
  `dags/analytics_builds.py` (forecast, segment, anomaly and extraction-eval
  DAGs), `dags/tariff_common.py` (shared helpers). All are manual except
  `daily_checks`; all are created paused.
- `docs/` — design notes, phase summaries, the label mapping, the pipeline
  manifest and the rules inventory

## How to run it

The source PDFs, databases and extraction caches are not in the repository. A
fresh clone builds and boots, but holds no tariffs or bills until you supply the
files named in `docs/pipeline-manifest.json`.

Docker (Postgres and the API):

```sh
cp .env.example .env    # set your own password
docker compose up -d
docker compose run --rm api python src/run_pipeline.py
```

Then open `http://127.0.0.1:8000/` (API explorer at `/docs`).

Without Docker the database defaults to `data/tariffs.db` (SQLite); set
`TARIFF_DB_URL` to use Postgres.

```sh
pip install -r requirements.txt
python src/run_pipeline.py --dry-run
python src/run_pipeline.py
uvicorn src.api:app
```

Airflow is optional: `docker compose --profile airflow up -d`. Set the
`AIRFLOW_*` values in `.env` first. DAGs target a scratch database
(`AIRFLOW_TARIFF_DB`) that you create yourself.

AI extraction needs `ANTHROPIC_API_KEY`. The stock Docker stack does not pass it
to the containers, so there a non-Dominion tariff upload is saved but not
extracted.

## Tests, CI and security posture

- `tests/` and `data/` are local-only and not in the repository.
- The last recorded local suite result is 552 passed, 2 skipped (2026-11-11, end of
  [`docs/tariff-extraction-design.md`](docs/tariff-extraction-design.md)).
- `public_tests/` holds the synthetic seeded-misbill suite (13 tests), and CI
  runs it on every push.
- CI is a build-and-boot smoke test plus those public tests; it does not run the
  full local suite.
- The API binds to localhost with no authentication (deliberate single-user
  posture). Inside Docker it listens on `0.0.0.0` in the container, and Compose
  publishes it on the host's `127.0.0.1` only. Do not expose it to a network.

## Status

### Roadmap (complete)

1. Project setup
2. Versioned tariff database
3. Tariff PDF ingestion (Dominion Amendment 12)
4. Validated usage ingestion
5. Billing engine and pilot audit (`378e077`)
6. Test phase (`eba6778`)
7. Idempotent pipeline (`ee73546`)
8. Postgres, FastAPI, Docker, CI (`2a24ec0`, `86a9842`, `5f4cf0e`)

### After the roadmap

In commit order. Each "doc" name is a section of
[`docs/tariff-extraction-design.md`](docs/tariff-extraction-design.md).

| Stage | What it added | Commit | Doc section |
|---|---|---|---|
| 1 (B1) | Page citation on every parsed component | `8241f9e` | Stage 1 |
| 2 (B2) | Audit report | `ca91a50` | Stage 2 |
| 3 (B16) | All-schedule repricing with human review | `af6e0b5` | Stage 3 |
| 4 | Web UI | `7c5f36a` | Continuation complete |
| 5 (B3+B4) | Version diff and change alerts | `c1d33e1` | Stage 5 |
| 6 (B5+B6) | Lookback and line validation | `dd1869d` | Stage 6 |
| 5.5 | `superseded` status | `be39a7a` | Stage 5.5 |
| 7 (B7) | URDB reconciliation | `411fdf0` | Stage 7 |
| 8 (B9+B15) | Review queue and parser contract | `6c35628` | Stage 8 |
| 9 (B11+B12) | Anomaly flags and weather check | `2cae4a7` | Stage 9 |
| 10 (B14) | Portfolio view | `b0ada1a` | Stage 10 |
| 11A, 11B | Universal upload, AI extraction | `2ebba26`, `6eebd02` | Stage 11, Stage 11B |
| 11C, 11D | Calculation for another utility, schedule sweep, plain upload results | `91ec22f` | Stage 11C, Task 4f |
| 12 (to 12k) | Packet pipeline, structured rules, Pepco DC, repricing reasons | `91ec22f` | Tasks 12a–12k, Promotions A and B |
| 12s, 12t | Book labels and Tariffs page | `4e97fa9` | Tasks 12s, 12t |
| B19 | Airflow | `4e97fa9` | B19 |
| B20, B27, B17 | Marts, features, analysis | `4e97fa9` | B20, B27, B17 |
| B21, B23, B18 | Forecasts, segments, ML anomaly ranking | `4e97fa9` | B21, B23, B18 |
| B24, B25, B26 | Monitoring, extraction evaluation, Q&A | `4e97fa9` | B24, B25, B26 |
| B22 | Tariff-change impact (on Pepco rate years) | `4e97fa9` | B22 completion |
| B30 | Python 3.12 and pinned requirements | `4e97fa9` | B30 re-run, Task C |
| — | Operator tool | `4e97fa9` | Staff console removal |

A staff console with accounts was built in Stage 12 and then removed
(`4e97fa9`, `16eab48`).

## Known limits

- Bill ingestion reads only the Dominion account report, and the audit evidence
  is one account and three pilot bills.
- Only Amendment 12 is loaded for Dominion, so there is no older Dominion version
  to audit earlier or July 2025 straddle bills against, or to diff.
- Taxes are not recomputed. Contracted minimum charges and optional elections
  are not applied without the data for them.
- The engine does not evaluate tiered `usd_per_kw` groups or `usd_per_rkva`.
- AI extraction is incomplete for some schedules (unreadable pages, truncated
  output, missing rate years). The review queue had 113 open items as last
  recorded (2026-11-11).
- Forecasts and anomaly scores rest on 31 bills and are estimates or
  prioritization, not findings.

## License

MIT. See [`LICENSE`](LICENSE).
