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
- No raw file or coordinates committed. Owner confirmed first test screen on throughout. Second test described below. Mark transition times if practical. Short test demonstrates recording/export, not background endurance or absolute GNSS accuracy.

## Second physical test (0.1.1, screen lock and walking)
- Complete 22-minute recording (1320 s), 1,181,056 observations. Owner reports ~5 min stationary screen on, knock then ~10 min stationary locked, ~5 min walking with mixed screen states/app not foreground. Accelerometer spike at 311.930 s and sustained motion onset at 1006.287 s support approximate periods 0–312, 312–1006, 1006–1320 s. Screen state not logged directly.
- Per variant native mean Hz awake/locked/moving: accel and gyro 125.07/124.83/124.51; magnetometer 94.22/69.53/124.43; attitude/gravity/linear acceleration 50.03/49.93/49.81; pressure 12.51/12.48/12.45. Largest accel/gyro gap 8.10 ms, attitude 20.24 ms, magnetometer 23.99 ms. No backwards timestamps within individual variants; aggregate accel one out-of-order callback between variants. All checked sequences contiguous. Inertial background capture passes this short test.
- Raw GNSS 1320 epochs (1 Hz, longest interval 1.000048 s) and 69,951 signal observations over entire test; no interruption during screen lock. Processed location 807 fixes: 310 awake, 183 locked, 314 moving; 253.443 s and 260.059 s gaps between fixes at approximately 493.034, 746.478 and 1006.537 s, with corresponding arrival times also spaced, so not just a queued timestamp batch. Location recovered to 1 Hz with movement. Cause not proven; consistent with stationary-provider suppression while locked. Cannot label missing GPS as measured or blindly interpolate; preserve raw GNSS, add screen/app state diagnostics, explicit stale fix flag, investigate modern location request options and reconstruct raw GNSS positions in Python with verified ephemerides. Do not claim forced 2 Hz.
- Awake stationary processed positions mostly identical; locked period one distinct coordinate across 183 fixes (not ground truth). Moving median reported horizontal accuracy 1.53 m, 95th percentile 3.06 m, max 5.10 m; median reported speed 2.06 kt, plotted path length 350.8 m vs integrated SOG 310.6 m, not independently measured (walking handheld/pocket not rigid boat installation). Raw median satellite count per epoch 31/30/38, median C/N0 36/36/34.7 dB-Hz; moving clean valid ADR proportion lower. GNSS receiver time converted using full-bias, bias, leap-second fields differed from app wall-clock estimate by median -349 ms (range -351 to -347 ms), assuming receiver clock convention; cross-device UTC must be validated rather than assuming app wall time is exact.
- Battery 65 to 63% (~2 percentage points in 22 min, rough), free storage dropped ~286 MB; ZIP 31.51 MB, raw CSV+manifest 227.57 MB. Two-hour extrapolation ZIP ~172 MB, internal storage use ~1.56 GB based on observed free-space change (not necessarily exclusively logger). Next: storage/configuration optimization, stale location diagnostics, GNSS time mapping, Python validation/boat-frame calibration, controlled rigid mounted moving test and 2-hour test after storage check. No real locations or raw data committed.


## 0.1.2 Android storage and location diagnostics (2026-12-25)
- Added lossless gzip-framed per-stream chunks in SQLite (bounded transaction, original source timestamps/CSV rows preserved), retaining the same exported stream schema and a legacy database export path. New manifests declare storage encoding; old sessions not migrated or rewritten. Full-rate profile retains prior sensor requests; optional balanced profile requests 50 Hz accel/gyro, 25 Hz mag/attitude/gravity/linear acceleration, 1 Hz pressure. Actual delivered rates hardware-dependent; no artificial resampling. Both retain all received GNSS and sensor observations.
- Android 12+ explicit high-accuracy GPS_PROVIDER request, 500 ms interval/min interval, no batching/distance threshold; legacy fallback. Flag delayed/non-increasing fixes, log stale/recovered (3 s), callback gaps, raw-GNSS age, screen interactive/app resumed, power saver/idle/thermal and DB bytes. Refresh GPS request no more than once/minute if >10 s stale while raw receiver callbacks continue; this may or may not overcome vendor suppression. Raw receiver stream preserved; never fill missing GPS fixes.
- Replayed prior private 22-minute capture locally using Python equivalent gzip framing and SQLite schema, grouping by stream and one-second arrival buckets: 227.57 MB raw CSV, 43.05 MB compressed payload, 60.81 MB SQLite (approx 332 MB projected for 2 h), vs earlier observed free-space decline ~286 MB (not exact DB size). Estimate only; no raw data committed. ZIP size unchanged in principle at same rates. Full-rate profile recommended for controlled comparison.
- JVM ChunkCodec test passed round trip (large integer timestamps, UTF-8/embedded newline, full 2048-row batch), count mismatches and corrupt payload rejection. Native Android compilation, APK signing, zipalign and archive integrity passed; versionCode 3, 0.1.2-alpha, Android 10+. Signing certificate SHA-256 matches 0.1.1. APK SHA-256 a509648e7af825fc3f3939f2a352604b03b7086bc226fb5d11f22a66cb0ecaa8. No runtime test on 0.1.2 yet; legacy/new DB export path needs real-device validation.
- Next: repeat prior stationary/locked/walking test with full-rate mode, then balanced profile and 2-hour test after confirming storage/continuity. Validate clock mapping and calibration/Python processing separately; neither implemented by this patch.


## Third physical test (0.1.2 full-rate, repeated screen-lock/walking)
- Successful complete ZIP, archive CRC passed, manifest 0.1.2-alpha, compressed-chunk encoding; 1,385,193 rows, all checked sequence counters contiguous, manifest shows no backwards timestamps. 24m52.2s IMU span. Screen interactive first 560.96s (~9m21s), then locked; sustained movement inferred from linear acceleration at ~1144s (~19m04s), then ~5m48 walking/mixed screen state. App resumed near end. Actual periods differ from intended 5/10/5; comparison not perfectly controlled.
- Processed GPS: 1273 fixes vs 807 previously; first fix 2.679s, last 1479.683s. Maximum gap 60.032s vs 260.059s (77% shorter); excess time above nominal 1s in inter-fix intervals >1.5s, 203.48s vs 511.50s (60% smaller; excludes leading/trailing time). Phase observed fix counts 556/381/336; actual throughput in first two phases ~0.99/0.65Hz, moving ~0.97Hz over entire phase (~1.00Hz between moving fixes). Four recovery requests at ~753, 814, 875, 935s each followed by fix within ~1s, then suppression resumed; natural recovery ~953s before sustained walk. Final refresh near 1490s with no subsequent fix before stop. Modern request does not cure stationary vendor suppression; no unflagged data fabrication. Stale health flag and screen/app diagnostics work. No delayed/non-increasing flags on actual fixes.
- All ten sensors registered; calibrated per-variant accel/gyro ~125Hz in all phases, magnetometer ~99/98/125Hz, quaternion/gravity/linear ~50Hz, pressure ~12.5Hz. Longest accel/gyro interval 8.112ms, attitude 20.280ms, magnetometer 24.175ms. No evidence of inertial sample loss in source timestamps. Raw GNSS 1490 epochs, 78,393 signal rows, mean ~1Hz, longest interval 1.694s near start (not at retry); median distinct sats 28/28/36. App wall estimate vs converted GNSS clock where all fields present (1478 epochs) median -353ms, range -357.659 to -349.306ms; still not independently synchronised.
- Source/arrival latency: accel median 3.13ms p95 21.62ms p99 97.29ms vs prior 3.21/30.79/94.39ms; max 1529.79ms vs 253.23ms. 2018 of 372913 accel observations >500ms arrival latency (~0.54%), 693 >1s. Source cadence unaffected; rare backlogs need investigation (compression/DB contention or OS scheduling not established). GPS maximum arrival lag 1612.5ms. Health thermal status 0 throughout, battery saver/idle false.
- Final preflush DB size 66.58 MB, free space decline 67.78 MB over 24m52; projected two hours ~321 MB internal DB vs ~1560 MB prior free-space projection, consistent with model. ZIP 36.48 MB (~176 MB/2h), uncompressed 265.49 MB; compressed export remains above proposed 100 MB/2h target at full rates. Battery 55 to 52%, rough ~14.5 percentage points/2h, not controlled. Moving median reported GPS horizontal accuracy 1.02m p95 2.55m max 4.59m; not absolute truth.
- Compression and GPS diagnostics pass practical short test; legacy export not specifically tested. Next controlled full-rate 2h endurance with periodic motion (ensure adequate storage), then balanced comparison when useful. Focus on reliable moving fixes, isolated writer/compression latency diagnostics, offline GNSS clock mapping, mounting calibration and Python quality/import; do not pursue fabricated GPS fixes or aggressive retry before sailing tests. No raw tracks or coordinates committed.
