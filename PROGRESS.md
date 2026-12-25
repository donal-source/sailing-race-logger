# Development progress
Last updated 2026-12-25.

## Phase 0 — requirements and specification
- [x] Requirements questionnaire answered.
- [x] Document MVP, shared platform approach, field validation and data contract.
- [x] Document known constraints and actionable milestones.
- [ ] Confirm practical macOS/Xcode and iOS signing access (does not block Android development).
- [ ] Confirm proposed key defaults after first hardware tests (rates, countdown presets, min OS, storage).
- [ ] Receive original representative Vakaros CSV schema (non-blocking; later adapter).

## Phase 1 — early technical proof
- [ ] Create Flutter project with Android/iOS targets, pinned tooling, minimal interface.
- [ ] Native Kotlin sensor/location foreground recording spike; native Swift Core Location/Core Motion spike; record source timestamps and actual rates.
- [ ] Build/test on owned Galaxy S24 FE and borrowed iPhone; verify locked-screen streams (critical iOS gate); documented fallback.
- [ ] Set up repeatable free builds/tests and direct Android APK install; iOS signed installation path subject to device/Mac access and provisioning.
   
## Phase 2 — reliable MVP
- [ ] Common schema and SQLite batched capture, segment recovery, availability and diagnostics.
- [ ] Offline profiles, arbitrary mounting calibration and basic heading/heel/pitch, low-power and optional display mode.
- [ ] Continuous recording, race countdown/marker/cancel/finish and external UTC race alignment.
- [ ] ZIP exporters and Python import/quality validation; tests and synthetic fixtures.
- [ ] Two-hour recording/locked-screen/battery/export/failure tests on both platforms.
   
## Phase 3 — field pilot
- [ ] Firefly mounting and controlled tests; multiple boats where devices/install access permit.
- [ ] Compare phones side by side and observer race events; document limitations.
- [ ] Python synchronized export, GNSS-aided smoothing and validated improvements after data available.
- [ ] Vakaros schema adapter when source sample supplied; separate Race Reports integration.
   
## Phase 4 — later
- [ ] Event-organiser tooling, complete fleet ingest/team comparisons.
- [ ] External sensors, multiple phones on one boat, advanced calibration; optional onboard analyses and tactical functions much later.

## Current blockers/risks
- Actual iOS device signing path not established; free Xcode provisioning limited, no Apple membership purchase authorised.
- iOS locked-screen high-rate motion logging not guaranteed; must measure.
- Different phones expose different rates/accuracies/clock information. Test alignment, don't claim raw GPS receiver time on iOS.
- No Vakaros or surveyed ground truth. Accuracy validation limited to controlled tests, repeatability and observer comparisons initially.
- Exact Vakaros CSV is missing; canonical raw and standardized outputs can be built independently.
- No source code, builds or actual device tests yet. Current next task: cross-platform technical spike and minimal installable capture.
