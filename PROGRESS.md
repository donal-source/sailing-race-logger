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
- Android alpha 0.1.1 installed and first stationary test passed on S24 FE. Next: controlled screen-lock and moving test, ZIP inspection, then longer test after storage check. Partial Phase 2 work: SQLite batch capture, ZIP, basic metadata and markers implemented; calibration, exact full contract, resume, standardized export and Python processing remain. See app/README.md. APK SHA-256: fb402311384b596ef7b8f94865f05cc7e4f280110ec4a7c96277014328f57af3.

## 0.1.1 Android startup hotfix
- User reported S24 FE startup failed: SQLite query-only error (code 0) immediately after Start recording.
- Replaced row-returning PRAGMA execSQL with Android OpenParams journal/synchronous settings; transactional initialization and failed-new-file cleanup added.
- Built versionCode 2, versionName 0.1.1-alpha; APK signature, ZIP and alignment verified; host SQLite schema/insert/read smoke passed. Android runtime startup/record/export retest completed (see below).
- New private debug signer differs from 0.1.0; user must uninstall first after exporting any needed data. No key committed. SHA-256 APK: 2c23da4d2378a4c54fc11688371d30106a7efb1ffc84b13206f48e01e2ddb5e0.

## First physical test (0.1.1, stationary outdoors)
- Complete export; approximately 69.4 s of IMU data, 67 GNSS location fixes across 66 s, all ten sensor registrations succeeded. All sequence counters contiguous, no backwards timestamps. Raw GPS receiver epochs 69 and 3,781 per-signal observations; 35 distinct constellation/SVID pairs, signals include 1575.42 and 1176.45 MHz. Physical precision not established.
- Mean actual rates per variant: accelerometer 124.85 Hz, gyro 124.85 Hz, magnetometer 124.70 Hz, attitude/gravity/linear acceleration 49.94 Hz, pressure 12.48 Hz, GNSS fixes 1 Hz. No >2x median gaps for accel/gyro/attitude/location; seven per magnetometer variant (max 20.1 ms). Aggregate counts across variants are not actual sensor rates.
- Stationary GPS position spread maximum pairwise 10.59 m; RMS around centroid 3.44 m; first to last 8.58 m, 17 distinct positions across 67 fixes, last 37 fix positions identical. Reported horizontal accuracy fell from 12.24 m to 0.51 m; no surveyed truth. Maximum reported SOG 0.02 m/s. Warm-up and position repetition/filtering should be investigated in motion.
- Fused device attitude change from first observation 95th percentile 0.044 degrees, max 0.163 degrees; does not establish absolute heading accuracy. Heading accuracy field absent. Raw magnetometer field magnitude median 52.81 µT, SD 0.44 µT. No boat calibration yet.
- Compressed ZIP 1.66 MB; CSVs and manifest 12.83 MB uncompressed; free storage fell by approximately 17 MB over the test (not necessarily exclusively logger). Extrapolated two-hour ZIP ~173 MB; internal storage may approach 1.8 GB. Before longer test free at least 3–4 GB, then optimize data rates/export/storage as indicated.
- No raw file or coordinates committed. Lock-screen status not confirmed; next test 5 min stationary awake, 10 min stationary locked, 5 min moving locked, then export. Mark transition times if practical. Short test demonstrates recording/export, not background endurance or absolute GNSS accuracy.
