# Development progress
Last updated 2026-12-25 (specification revision 0.2).

## Phase 0 — requirements and specification
- [x] Requirements questionnaire answered.
- [x] Document MVP, shared data approach, field validation and data contract.
- [x] Document known constraints and actionable milestones.
- [x] Owner confirmed no Mac access; Android-only field tests initially, iOS later.
- [x] Representative Vakaros CSV received and schema/cadence documented; original recording retained outside Git.
- [ ] Confirm proposed key defaults after first hardware tests (rates, countdown presets, min OS, storage).

## Phase 1 — Android technical proof
- [x] Created native Kotlin Android project, pinned tooling, minimal UI.
- [x] Implemented native sensor/location foreground recording spike with independent timestamps and sample health diagnostics; actual device cadence pending.
- [ ] Build/test on owned Galaxy S24 FE and borrowed Android phones; verify locked-screen streams.
- [x] Compiled and debug-signed APK with Android SDK 35, Gradle-distributed Kotlin compiler 1.9.23, d8/aapt2; signature, zip alignment, archive integrity and manifest verified. Standard Gradle plugin resolution failed in hosted environment; direct build script provided. Install/test pending.

## Phase 2 — reliable Android MVP
- [ ] Common schema and SQLite batched capture, segment recovery, availability and diagnostics.
- [ ] Offline profiles, arbitrary mounting calibration and basic heading/heel/pitch, low-power and optional display mode.
- [ ] Continuous recording, race countdown/marker/cancel/finish and external UTC race alignment.
- [ ] ZIP exporters and Python import/quality validation; tests and synthetic fixtures.
- [ ] Two-hour recording/locked-screen/battery/export/failure tests on Android.

## Phase 3 — field pilot
- [ ] Firefly mounting and controlled tests; compare aluminium support and low mast if suitable.
- [ ] Compare phones side by side and observer race events; document limitations.
- [ ] Python synchronized export, GNSS-aided smoothing and validated improvements after data available.
- [ ] Vakaros-compatible export using observed CSV schema; verify heel/trim conventions and prior report ingestion. Separate Race Reports integration.

## Phase 4 — later
- [ ] Revisit architecture and develop iOS using same export/schema when Mac/signing access is practical. Validate locked-screen high-rate motion separately.
- [ ] Event-organiser tooling, complete fleet ingest/team comparisons.
- [ ] External sensors, multiple phones on one boat, advanced calibration; optional onboard analyses and tactical functions much later.

## Current blockers/risks
- Actual iOS device signing path not established; free Xcode provisioning limited, no Apple membership purchase authorised. Deferred, not an Android blocker.
- Different phones expose different rates/accuracies/clock information. Test alignment, don't claim raw GPS receiver time on iOS.
- No Vakaros or surveyed ground truth. Accuracy validation limited to controlled tests, repeatability and observer comparisons initially. Uploaded historical CSV defines format, not a simultaneous truth reference.
- Heel/trim sign conventions in the Vakaros export require confirmation before declaring semantic equivalence; column names and rate verified.
- Android alpha 0.1.0 code and privately delivered signed APK built; no device or emulator tests yet. Next: S24 FE installation, outdoor 10-minute screen-lock test, ZIP inspection, then two-hour test. Partial Phase 2 work: SQLite batch capture, ZIP, basic metadata and markers implemented; calibration, exact full contract, resume, standardized export and Python processing remain. See app/README.md. APK SHA-256: fb402311384b596ef7b8f94865f05cc7e4f280110ec4a7c96277014328f57af3.

## 0.1.1 Android startup hotfix
- User reported S24 FE startup failed: SQLite query-only error (code 0) immediately after Start recording.
- Replaced row-returning PRAGMA execSQL with Android OpenParams journal/synchronous settings; transactional initialization and failed-new-file cleanup added.
- Built versionCode 2, versionName 0.1.1-alpha; APK signature, ZIP and alignment verified; host SQLite schema/insert/read smoke passed. Android runtime recording retest pending.
- New private debug signer differs from 0.1.0; user must uninstall first after exporting any needed data. No key committed. SHA-256 APK: 2c23da4d2378a4c54fc11688371d30106a7efb1ffc84b13206f48e01e2ddb5e0.
