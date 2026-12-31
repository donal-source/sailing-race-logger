# Experimental moving-phone relative GNSS (GPS L1 / Galileo E1)

Offline two-device processing. Direct common-view code differences estimate
the vector B minus A; a joint float carrier-phase batch refines that
vector, with direct code priors. Both phones may be moving independently.
No fixed separation, zero-motion constraint, reference-station observations,
or known absolute position is used. Broadcast navigation is required.
Do not equate float ambiguity fitting with integer-fixed RTK.

## Run
From repository root, install processing/requirements-ppk.txt. Generate raw
standalone code position CSVs from the two recordings with gnss_multi.py
(use broadcast nav files for the full recording; --base is not required).
Then:

```powershell
python processing/gnss_multi.py "a.zip" --nav "gps.26n" "galileo.26l" --systems GE --output "a-code.csv"
python processing/gnss_multi.py "b.zip" --nav "gps.26n" "galileo.26l" --systems GE --output "b-code.csv"
python processing/gnss_relative.py "a.zip" "b.zip" --positions-a "a-code.csv" --positions-b "b-code.csv" --nav "gps.26n" "galileo.26l" --output "relative.csv"
```

Existing four-system raw code comparison files also work (standalone
columns only). Both files must match the exact raw recording's epoch,
monotonic and receiver clock identities. Do not feed TDCP/IMU/PPK
positions into this processor. Keep inputs/output private. No APK changes.

Output one row per A raw epoch: A/B epoch IDs, exact UTC ns, signed time
skew ms, status, code/phase counts/RMS, and independent/code/float
east/north/up/horizontal displacements in metres (B minus A, local ENU at
A's standalone estimate). Missing data remain blank. Float outputs are
not absolute lat/lon and never imply a fixed solution. Direct estimates
are antenna-to-antenna; no hull reference or mounting-offset correction.
GPS-only --systems G is an experimental control, not automatic fallback.
Default minimum arc 10 samples, configurable 5–60. Default leap 18.

## Model / limits
- Validate Android raw clocks and code CSV identity, exclude duplicate
  recorded segments/device IDs. Mutual nearest raw UTC matching within 2ms,
  no interpolation, no ambiguous matches, no reuse. Per-satellite matching
  also within 2ms of other receiver and 20ms of its own epoch, same signal
  and ephemeris. Matching tolerances are engineering assumptions, not
  certified accuracy. Reuse existing code quality thresholds.
- Limit independent estimated baseline and derived absolute vector to 1km.
  Use common C1C/GPS, E1C/Galileo; 10° elevation floor. Two receiver code
  residuals computed around A's raw standalone position with their own
  broadcast geometry, satellite clocks and approximate atmosphere.
  Difference them to estimate B−A and per-system clock via weighted linear
  least squares, Huber weights, rank/condition/inlier/RMS gates.
- Compute phase residuals around A and A + direct code baseline estimate,
  using corresponding orbit, satellite clock and phase atmosphere model.
  Difference B−A; fit correction to baseline with real-valued arc biases
  and epoch/system clocks using existing sparse float PPK solver.
  Relative code position prior sigma floor 5m horizontal,
  10m vertical, not calibrated; phase noise max(0.05m, hypot(ADR uncertainties))
  elevation adjusted. No integer rounding or exact ambiguity covariance.
  Phase flags are checked on both devices; gaps, receiver discontinuity,
  missing signals, orbit/time offset changes break arcs. Screen gross
  per-receiver phase increment vs Doppler jumps after per-system common
  clock removal; not all cycle slips or antenna phase errors detectable.
  Explicit short arc/geometry and residual gates; no silent float fallback.
  Geometry linearized for sub-km baselines. No phase wind-up compensation,
  inter-device antenna calibration, lever-arm correction or precision
  products. Residual biases can remain even in common view; receiver phase
  clocks, tracking mode, multipath and code prior errors need investigation.
- Two-device results are relative antenna positions, not independently
  surveyed. Direct float and independently referenced PPK / TDCP reuse
  carrier observations; do not combine as independent measurements.
  No absolute accuracy or sub-metre relative guarantee, no rule adjudication.

## Test status
Synthetic moving pair with changing baseline, satellite-specific common code
bias, separate clocks, fractional ambiguities, flagged slip and missing
anchor; known truth is not supplied to the solver. Tests also cover UTC
ambiguity/reuse, duplicate device and mismatched code identity. Real
co-mounted trial gave better median relative agreement but worse P90 than
TDCP; final hold showed a persistent displacement. This is not a validated
replacement for prior track methods. See PROGRESS.md.

## Next independent relative-position trial
Use a safe open field, borrowed measuring tape and two rigid individual mounts.
Set A and B at consistent antenna height and orientation. Mark measured
horizontal baselines 0.5m, 2m, 5m, 10m with tape; include a known east/west
and north/south direction only if independently measured (otherwise score
unsigned distance). Keep A fixed; move B through the positions in randomized
order, hold 2 min each; include return to first point, swap physical phones
and repeat, keep orientations fixed; repeat with both phones moving
independently, if possible with a helper and notes. Record start/end times
and exact spacing/uncertainty, screens off and power saving off. A second
test day and physical device swap help separate receiver-specific bias
from environment; do not fit measured baselines then evaluate on the same
data. For true independent motion, known stationary endpoints are easier
to validate than hand-walking instantaneous separation. Export original
ZIPs and matching broadcast nav data; optional station observations for
independently referenced comparison. No hardware purchases required.
