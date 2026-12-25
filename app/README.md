# Android alpha 0.1.3

Android 10+; target API 35. Native Kotlin UI, foreground location service, partial wake lock, single capture handler, batched SQLite, ZIP export with CSV native streams and manifest. No Internet permission or external services.

Install the signed APK supplied privately. Allow precise location and notifications. Set boat/sail number, common event code, optional team. Start outdoors; wait for location fix. Lock screen, test for 10 minutes, then stop and export ZIP using Android's file picker. Record a 2-hour test only after confirming the first short test. Check app battery settings on Samsung if continuity fails. Export every recording before uninstalling or replacing a build signed with a different key.

## Build
Open repository root in Android Studio (JDK 17+, Android SDK 35; AGP 8.7.3, Kotlin 1.9.23, Gradle 8.9). Build debug APK via Gradle 8.9 `gradle :app:assembleDebug`. No Gradle wrapper is committed yet.

For the first artifact, Gradle plugin dependency resolution failed in the hosted environment. The alternative `scripts/build-direct.sh` compiles the same native sources with the Kotlin compiler in Gradle 8.9, Android SDK 35, build-tools 35.0.0, d8/aapt2/zipalign/apksigner. Set ANDROID_HOME and GRADLE_HOME; BUILD_TOOLS may override the path. Needs java, zip and keytool. A local debug signing key is used; private signing keys are excluded from Git. No release signing or reproducible key continuity is established.

## Recorded
- GPS native fix lat/lon, altitude, speed, bearing, accuracy, UTC/elapsed clock.
- Accelerometer, gyro, magnetometer calibrated API and optional uncalibrated variants (separate variant labels in each CSV); gravity, linear acceleration, rotation-vector quaternion, pressure, raw GNSS epochs and satellite measurements if available.
- Source/arrival timestamps; clock anchor and jump diagnostics, sensor availability, battery/storage, GNSS status, magnetic field magnitude.
- Race markers: 3/5 minute prestart stores calculated target; cancel, observed start, finish. Target is not an observed gun. No live countdown/tactical information. Marker button request time is processed on recorder thread rather than hardware timestamp.
- ZIP manifest has row counts and stream-wide mean rate/gaps; combined calibrated and uncalibrated rows can overstate cadence, so analyse each variant independently. Raw GNSS measurement rows are per satellite, not epochs.

## Not yet implemented
Boat-frame orientation/heading, true heading estimates, arbitrary mount calibration, detailed profiles, arbitrary/custom sample rates, cumulative gap analysis, resuming same session after termination, full schedule reconciliation, standard 2 Hz export, Vakaros adapter and Python fusion. Interrupted DB exports retain committed batches and are labelled unfinalized. The 0.1.1 build recorded on the Galaxy S24 FE with screen on and locked; raw GNSS and motion continued, but processed location stalled during stationary locked periods. 0.1.2 is compiled, not yet phone-tested. Use in training only until reliability and rules are verified.

## 0.1.1 hotfix
Android rejected `execSQL("PRAGMA journal_mode=DELETE")` because that statement returns rows. Database initialization now uses `SQLiteDatabase.OpenParams.Builder` for journal and synchronous modes, performs schema/metadata creation in one transaction, and removes only a newly created failed database. Tested host SQLite DDL/insert/read smoke and Android APK compilation, signature verification, archive and alignment. The original debug key was unavailable, so export any existing recordings and uninstall 0.1.0 before installing 0.1.1. A new debug key is retained in private workspace scratch (not Git); continuity still depends on retaining that key.


## 0.1.2
Same debug certificate as 0.1.1: update in place (export important recordings first). Lossless compressed SQLite chunks; existing recordings stay exportable. CSV exports unchanged; the full profile requests prior sensor rates, balanced requests 50 Hz accel/gyro and 25 Hz mag/attitude/gravity/linear acceleration. Actual hardware rates can differ. Both preserve received observations. New GPS request is high-accuracy and unbatched on Android 12+, stale fix health and screen/app state diagnostics, rate-limited stale request refresh. Do not interpret stale coordinates as new observations.

For comparison keep Full-rate checked. Repeat stationary outdoor screen-on 5 min, locked 10 min (knock at transition), walking 5 min, and export. Confirm an earlier recording can still export. After reviewing data, test balanced profile and long session. Tests: `tests/ChunkCodecTest.kt` runs on JVM with Kotlin compiler and stdlib (no Android dependencies).


## 0.1.3
Add optional mount ID and upright/starboard-down reference-pose markers; hold each steady for 8 seconds, no pitch change during heel. Offline Python calibration and baseline export described in [processing README](../processing/README.md). No live calibrated heading or heel yet. Use 0.1.2 for the controlled two-hour endurance test, then upgrade to 0.1.3 for calibration. Same signer verified. Android runtime for 0.1.3 pending.
