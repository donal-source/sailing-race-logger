# Experimental GNSS motion and trajectory smoothing

Python 3.11+, existing pinned NumPy dependency (requirements-gnss.txt).
For Android recordings with raw GPS L1 measurements and receiver clock.
No APK or canonical export changes. No PPK, absolute carrier ambiguity
resolution, multi-constellation, dual-frequency, native/fused fixes as anchors,
or inertial fusion yet. Not for navigation or racing adjudication.

## Run locally

First obtain the broadcast navigation file covering the recording. Run the
existing code-position solver, with optional reference observations:

```powershell
python -m pip install -r processing/requirements-gnss.txt
python processing/gnss_differential.py solve "recording.zip" --nav "broadcast.rnx" --base "station.rnx" --use-header-position --base-interpolation-span 5.1 --output "comparison.csv"
python processing/gnss_motion.py "recording.zip" --nav "broadcast.rnx" --positions "comparison.csv" --position-source differential --output "motion.csv"
```

Use --base-ecef X Y Z for verified station antenna coordinates instead of
the provisional header option. Without base data, omit all base options on
the first command and use --position-source standalone on the second.
Use the same recording and navigation files for both commands. The
comparison CSV is checked against every raw epoch ID, monotonic timestamp,
receiver discontinuity counter and integer UTC time. Use new output paths,
keep originals and generated private tracks outside Git.

## Motion observations

- The GPS L1 code eligibility/ephemeris and satellite clock model from
  gnss_differential.py is reused; legacy signal code assumption flagged.
- TDCP estimates interval-average ENU velocity from the change in Android
  accumulated delta range (ADR), minus modeled satellite range change and
  plus satellite clock change. It fits common receiver clock change.
  Both endpoints must have valid half-cycle-resolved ADR (SDK flags),
  neither with reset or slip, same ephemeris and satellite; no bridging
  across missing epochs, receiver discontinuity, nonmonotone UTC, dt outside
  0.5–1.5s, or UTC/monotonic interval mismatch >20ms. Reject per-satellite
  time-offset change >5ms, duplicate satellite observations, uncertainties
  >1m and low elevation (<10 degrees).
- Doppler is the native pseudorange rate (positive increasing range).
  Subtract the range rate to a fixed receiver from broadcast orbit/clock
  using a centered 0.5s finite difference and Earth rotation model,
  then solve ENU velocity and receiver clock rate. Reject invalid or
  >2m/s reported rate uncertainty. Short atmospheric changes and
  light-time rate derivative approximated/neglected.
- Both solutions require >=5 satellites, weighted least squares, bounded
  outlier exclusion (up to two), geometry and residual checks. Maximum
  model velocity 40m/s. Per-axis model sigma floor 0.05m/s TDCP, 0.15m/s
  Doppler. These are engineering defaults, not accuracy guarantees.
- Satellite geometry evaluated at latest selected code position; ENU frame
  fixed at first valid anchor, max extent 50km. Course is approximate
  true-north in that local frame, blank at speed <0.3m/s. TDCP speed
  represents the interval, not instantaneous endpoint; Doppler is at epoch.
  Displacement edge uses TDCP if accepted, else trapezoidal integration
  of both independent endpoint Doppler estimates. Do not combine as
  independent measurements because receiver errors are correlated.

## Horizontal trajectory

For each contiguous motion piece, estimate positions p_i (east,north).
Minimize a weighted least-squares objective:

- absolute anchors: ||p_i - z_i||² / sigma_i², where z_i is from **one
  explicitly selected** standalone or differential code solution;
- motion: ||p_i - p_(i-1) - delta_i||² / q_i².

Use tridiagonal linear system (linear memory), robust Huber reweighting
of anchor residuals (four passes) and conservative noise floors. Thin
absolute code anchors to at least 10s by default (configurable 1–60s);
per-axis sigma max(5m, formal horizontal sigma / sqrt(2)); motion edge
noise floor 0.05m TDCP and 0.30m Doppler. Thinning reduces but does not
eliminate correlation. This is a relative-motion smoother, not an
accurate absolute positioning solution. No unanchored pieces,
no connection across missing motion or invalid clocks, no output further
than 60s from a selected anchor (configurable 1–120s). An isolated anchor
is labelled anchor_only, not smoothed. Offline two-sided estimation can
use future anchors inside a continuous motion piece. No altitude output.
The formal model horizontal sigma ignores systematic biases and
remaining correlations; it is NOT calibrated positioning accuracy.

Output one row per raw epoch, original integer monotonic/receiver UTC and
clock discontinuity, TDCP / Doppler ENU velocity, satellite list/count,
status, residual RMS and model sigma, selected displacement edge/source,
edge interval midpoint UTC and speed/course, selected anchor source,
availability/use/age/sigma, trajectory piece, fused lat/lon and model sigma.
Missing data remain blank. All positions are antenna estimates, not hull
center, and the CSV is separate from original telemetry.

## Tests and limitations

Run `PYTHONPATH=processing python -m unittest discover -s processing/tests -v`
(PowerShell: set $env:PYTHONPATH="processing" first). Tests include synthetic
moving receiver satellite geometry, velocity/clock sign, phase flags,
ephemeris changes, outliers, rank, tridiagonal solver vs dense solution,
anchor/clock gaps, bounded anchor age, and ZIP-to-CSV identity checks.
See PROGRESS.md for real shared-board comparisons. Those are in-sample
repeatability/error-to-zero-speed results, not surveyed absolute accuracy
or independently measured walking speed.

Next: validate against held-out open-sky known locations/displacements and
sailing runs; integrate calibrated IMU with verified device-to-true-ENU
rotation, timing and bias, and investigate multi-frequency PPK. Do not
force stationary constraints or use the known interphone separation to
fit individual tracks; separation remains an evaluation metric.
Android ADR/sign definitions:
https://developer.android.com/reference/android/location/GnssMeasurement
