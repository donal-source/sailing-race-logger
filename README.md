# Sailing Race Logger

Private offline mobile sailing telemetry tool for Race Reports / coaching; initial field testing on Firefly dinghies with Android phones. iOS later.

**Status:** Android 0.1.1-alpha sensor recording prototype compiled, signed and statically verified. Initial S24 FE test exposed SQLite initialization failure; 0.1.1 fixes it, retest pending. See [app/README.md](app/README.md) for installing, testing, build instructions and limitations.

- [Specification](SPECIFICATION.md)
- [Data contract](docs/DATA_CONTRACT.md)
- [Vakaros compatibility](docs/VAKAROS_COMPATIBILITY.md)
- [Field test plan](docs/FIELD_TEST_PLAN.md)
- [Progress](PROGRESS.md)
- [Coding instructions](AGENTS.md)

No cloud service, external sensor or public publishing needed. Keep real telemetry and signing keys out of Git. Python ingestion and analysis are planned separately.
