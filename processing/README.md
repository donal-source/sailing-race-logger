# Offline processing, milestone 1

Python 3.10+ standard library only. Run from repository root on Windows/macOS/Linux; no paid services or raw-data upload. Input is an original Sailing Race Logger 0.1-alpha ZIP, never edit it. Use private folders outside Git for inputs, generated CSV and calibration JSON. A 2 Hz export is a baseline, not sensor fusion or a Vakaros file.

## Inspect
```powershell
python processing/srl_process.py inspect "recording.zip"
```
Checks exported row counts/sequence/segment, calculates per-variant cadence and maximum gaps, and compares available GNSS clock anchors to the recorded wall-clock estimate. No raw tracks printed.

## Capture mount reference poses (0.1.3+)
1. Enter boat/sail identifier and mount ID (e.g. port-v1). New ID when position/angle/phone changed; each boat and device treated separately. The mount can be anywhere rigidly attached to the hull, port or starboard. Use waterproof retention and independent tether; avoid controls and structural modifications. Record signed forward/port/up offset separately if known; no lever-arm correction yet.
2. Start a session. Hold the boat upright and stationary in known level trim. Press **Mark upright pose**, then hold still at least 8 s.
3. Safely lower starboard side 10–60 degrees with no change in pitch. Hold still, press **Mark starboard-down pose**, then hold still at least 8 s. Do not shift the bracket. A helper can press markers. Repeat both poses if uncertain. No need for exact tilt angle.
4. Export session after sailing, or use a separate calibration recording from the same unmoved mount. Do not press during an actual race.

Marker stores a five-second window beginning two seconds after service processes it. Calibration uses last complete ordered pair unless superseded by a new incomplete upright. Gravity + gyro stability checks reject short/moving poses and ill-conditioned tilt. Cannot verify actual upright/roll purity automatically; this is a physical reference, not magnetic calibration. Port/forward/up axes are right handed (+X forward, +Y port, +Z up). Positive heel starboard-down, positive trim bow-up; heading magnetic clockwise from north.

```powershell
python processing/srl_process.py calibrate "recording.zip" --output "mount-port-v1.json"
```
For older recordings/reference tests, select five-second stable windows manually, relative to FIRST gravity measurement:
```powershell
python processing/srl_process.py calibrate "recording.zip" --upright 10 --starboard 30 --mount-id port-v1 --output "mount-port-v1.json"
```
Do not apply to handheld/walking data. Profile is bound to boat/device/session/mount ID; reuse across a different session only with explicit confirmation same rigid unchanged mount and same boat/device. Recalibrate after remount.

## Baseline export
```powershell
python processing/srl_process.py export "recording.zip" --output "baseline.csv"
python processing/srl_process.py export "recording.zip" --calibration "mount-port-v1.json" --output "calibrated.csv"
```
If using a separate calibration recording from the same unchanged mount, supply `--confirm-reused-mount port-v1`. No heading/heel/trim without calibration. Optional `--declination DEGREES_EAST` requires independently verified declination for place/date; true heading otherwise blank. Even then compass interference is unvalidated, so heading remains an estimate. No wind, no heading inferred from COG.

UTC grid uses Android GNSS elapsed-realtime receiver anchors with integer GPS epoch/leap/bias conversion; no extrapolation, no bridging >3 s, discontinuity or offset step >20 ms. Requires receiver bias and leap second; does not silently substitute wall clock. `--clock system` explicitly chooses recorded wall/elapsed anchors for devices lacking receiver clock. UTC alignment is not yet validated across devices, and precision of printed timestamp is not accuracy. Raw source timestamps remain in ZIP. Clock gaps blank measurement fields; nonmonotone UTC anchor sets rejected pending segment splitting. All output rows use 500 ms UTC steps; position only exact or interpolated between native fixes <=2.5 s apart, circular longitude and COG, COG omitted at low speed (<0.3 m/s) or missing endpoint speed. Heading/heel/trim use nearest reliable Android attitude within 100 ms and validated rotation matrix. Uncalibrated/missing values blank. Estimated position refers to phone antenna, not boat bow/centre; no absolute accuracy or collision adjudication claim. Quality flags and age distinguish missing/observed/interpolated/estimated. Horizontal accuracy is max endpoint reported uncertainty, not interpolation accuracy. No extrapolation or GNSS/IMU dead reckoning yet. Vakaros compatibility adapter remains pending sign validation and quality-sidecar design.

## iOS 0.1.3-alpha source milestone

Same inspect and calibrate commands. Explicitly select system clock for iOS:
```powershell
python processing/srl_process.py export "iphone.zip" --clock system --calibration "mount-port-v1.json" --output "iphone-baseline.csv"
```
iOS has no receiver clock anchors. Explicit system-clock uncertainty flags are emitted; paired system/uptime anchors are provisional, and raw receiver-quality cross-device UTC is unavailable. Location timestamps are mapped from Apple system-provided Dates, not native monotonic GNSS timestamps. iOS heel and pitch use gravity (converted to device-up convention); magnetic heading uses co-timed reliable calibrated magnetic field, not native quaternion or uncalibrated CLHeading. Preserve native quaternion separately; no assumed Android orientation convention. Missing magnetic field leaves heading blank without losing heel/trim. Synthetic tests only; actual device signs, stability, timing and heading need validation.

## Tests
```powershell
python -m unittest discover -s processing/tests -v
```
From root set PYTHONPATH to processing first (`$env:PYTHONPATH="processing"` in PowerShell; `PYTHONPATH=processing` on POSIX). Synthetic tests only; never commit real observations, derived tracks, profile IDs or calibration files.


## Experimental differential GPS
See [GNSS_DIFFERENTIAL.md](GNSS_DIFFERENTIAL.md) for standalone and code-differential post-processing of Android recordings with RINEX base and broadcast navigation data. Optional NumPy dependency; no changes to the baseline export or APK.


## Experimental GNSS motion and trajectory smoothing
See [GNSS_MOTION.md](GNSS_MOTION.md) for GPS L1 TDCP and Doppler velocity, explicit standalone/differential absolute anchors and offline horizontal smoothing. Separate CSV, no APK changes or accuracy guarantee.


## Experimental GNSS-aided inertial reconstruction
See [GNSS_INERTIAL.md](GNSS_INERTIAL.md) for a bounded 10 Hz reconstruction using Android linear acceleration, attitude and gyro quality checks, TDCP and Doppler. Input is a matching GNSS motion CSV and the original ZIP; absolute GNSS epoch positions unchanged, no dead reckoning across gaps, no APK change.


## Experimental multi-constellation and dual-frequency code positioning
See [GNSS_MULTI.md](GNSS_MULTI.md) for GPS L1, Galileo E1, BeiDou B1I MEO, GLONASS L1 FDMA, and optional GPS L1/L5 differential or Galileo E1/E5a ionosphere-free pairs. The four-system primary-band model is the new module's default; use --systems G for a same-solver control and --dual only for explicit comparison. The output directly supplies labelled code anchors to the existing GPS L1 TDCP/Doppler and inertial processors without replacing their motion models. Original GPS L1 solver retained, no APK changes.


## Experimental float PPK (GPS L1 / Galileo E1)
See [GNSS_PPK.md](GNSS_PPK.md) for reference-relative carrier-phase float ambiguity estimation with raw code-position priors, sparse offline batch solve and explicit missing/quality states. Install optional pinned `requirements-ppk.txt` for PPK and its tests; the rest of the processing still uses the original NumPy dependency. Existing GPS/multi/TDCP/IMU outputs remain available. No integer fixing, accuracy claim, APK or raw export change.
