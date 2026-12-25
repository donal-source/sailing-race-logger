# Sailing Race Logger

Private, offline-first mobile sailing telemetry logger for Donal Walsh's Race Reports / coaching workflow. Initial field trials: Firefly dinghies in Irish team and match racing (Samsung Galaxy S24 FE plus borrowed Android phones; iOS later). The app is a personal coaching/analysis tool, not a public subscription product.

**Status:** Requirements captured; implementation has not started. No installable app yet.

## Start here
- [SPECIFICATION.md](SPECIFICATION.md): requirements and architectural decisions.
- [AGENTS.md](AGENTS.md): durable development instructions.
- [PROGRESS.md](PROGRESS.md): milestones, unresolved decisions and implementation status.
- [Data contract](docs/DATA_CONTRACT.md): raw streams, timestamps, events, metadata and exports.
- [Vakaros compatibility](docs/VAKAROS_COMPATIBILITY.md): observed legacy CSV format and adapter requirements.
- [Field test plan](docs/FIELD_TEST_PLAN.md): commissioning and accuracy validation.

## Planned layout
- `app/`: native Kotlin Android recorder and UI; eventual iOS implementation separate.
- `processing/`: Python ingestion, validation, time alignment, calibration, resampling and eventual sensor fusion.
- `tests/`: shared fixtures and integration tests.
- `test_data/`: synthetic fixtures only (real recordings kept off GitHub).
- `docs/`: design and field testing.

Build/install instructions will be added when working code exists. Android APKs are the immediate priority; iOS is deferred until Mac/signing access is practical. The existing Race Reports project remains separate; exports form the interface.

No server, subscription, analytics SDK, public publishing or external hardware is required for the initial prototype. Platform signing/distribution costs may apply to iOS.
