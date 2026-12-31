# Experimental reference-relative float PPK (GPS L1 / Galileo E1)

This optional offline stage estimates *real-valued* carrier-phase
ambiguities on continuous rover/reference arcs, with noisy raw code
position priors. It is not integer-fixed RTK/PPK, not a 10 Hz output,
and is not validated for absolute positioning accuracy. It does not
replace the existing multi-constellation/TDCP/inertial pipeline, or use
that pipeline's carrier-phase output as a prior (which would reuse the
same observations). No APK change, no recurring or hardware expense.

## Run locally

From the repository root, install the optional pinned numerical
dependencies. Existing processor needs only NumPy; PPK adds SciPy sparse
linear algebra (Python 3.11+ with a supported SciPy wheel).

```powershell
python -m pip install -r processing/requirements-ppk.txt
python processing/gnss_multi.py "recording.zip" --nav "gps.26n" "galileo.26l" "beidou.26f" "glonass.26g" --base "station.rnx" --use-header-position --output "multi-primary.csv"
python processing/gnss_ppk.py "recording.zip" --nav "gps.26n" "galileo.26l" --base "station.rnx" --use-header-position --positions "multi-primary.csv" --position-source differential --output "float-ppk.csv"
```

Use verified surveyed **antenna reference point** ECEF X Y Z (metres)
instead of the explicit provisional header opt-in, through --base-ecef.
Header opt-in rejects a nonzero ANTENNA: DELTA H/E/N. Antenna phase
center calibration is not applied. The reference observation file must
be decompressed RINEX 3 with explicit GPS time. The current CLI accepts
one reference observation file; if a field test crosses an hourly
boundary, process each overlapping hour separately or prepare a verified
merged same-station file preserving events/phase continuity. Do not
silently splice different stations or reset arcs. Keep inputs and outputs
private, not in Git.

Use --position-source standalone for a raw standalone code solution;
the phase reference is still required. Use --systems G to isolate GPS;
GE is default, E is also accepted. Raw code priors from gnss_multi.py
or gnss_differential.py only, not smoothed, inertial or prior PPK output.
Default baseline cap 30km (configurable up to 50km), default minimum
10 valid observations per joint phase arc (5–60 configurable). More
distant stations can have significant residual atmosphere. GPST UTC
leap second --leap (default 18) must match recording.

## Phase model

- Reuse tested GPS/Galileo code eligibility/orbit models and clock
  correction from gnss_multi. Only primary C1C/L1C matched signals;
  legacy Android tracking code assumption remains flagged.
- Rover ADR in metres has increasing-range sign. Require valid/resolved
  full cycle with neither reset nor slip, phase uncertainty in (0,1]m,
  satellite elevation >=10deg, satellite measurement within 20ms of raw
  epoch. Use precise integer raw UTC and monotonic identity; do not
  bridge epoch, receiver discontinuity or missing code seed.
- Reference L1C cycles multiplied by wavelength c/1575.42MHz. Require
  code and phase present, RINEX loss-of-lock bits 0/1 clear. Galileo
  bit 2 (BOC tracking, not a slip) allowed with enlarged phase floor;
  breaking the arc on mode change. Reference power/events and missing
  observations break arcs; reject unapplied clock offset >0.1ms; allow
  no bracket >5.1s, no extrapolation, no different ephemeris or base arc.
  At fixed base subtract geometric range and phase atmosphere, add
  satellite clock; interpolate this residual, not raw phase/range.
  Reference per-system median residual change detects gross satellite-
  specific jumps >0.35m when >=3 continuous satellites exist.
- Rover-reference arc changes with missing data, clock/epoch gaps,
  ephemeris or reference arc changes, satellite time-offset change
  >5ms, Android reset/slip and gross ADR vs trapezoidal Doppler
  increment inconsistency: remove per-system median when at least
  three satellites, break at >max(0.75m, four estimated Doppler
  uncertainty contributions). Not all undetected one-cycle slips can
  be recognized. Phase wind-up, antenna phase centers, instrument
  phase biases and residual differential atmosphere not calibrated.
- Approximate atmosphere = modeled tropo minus modeled ionosphere
  (opposite sign to code); GPS Klobuchar applied provisionally to both
  systems. Same satellite clock convention cancels in rover-minus-base
  phase residual up to model and timing differences. No dual-frequency
  ionosphere estimation in this stage. No precision orbit products.
- Code priors provide absolute scale/location and a position at each
  epoch; phase observations provide relative constraints across arcs.
  Prior per-axis horizontal sigma max(5m, formal code horizontal
  sigma/sqrt(2)), vertical double that, not a measured error. Priors
  are spatially/temporally correlated and may share systematic errors
  with phase; not a surveyed reference on the rover.

For satellite s / epoch i, compute y = rover ADR + satellite clock
(m) - rover geometric range - rover phase atmosphere - interpolated
reference residual, linearized around the noisy raw code ECEF
position. In local ENU coordinates, fit

y_is - y_arc_initial = gradient_is · displacement_i + clock_i,system + float_bias_arc + error.

The arc-initial scalar removes large numerical offsets only; the
associated real ambiguity is still fitted. Each epoch/system receives
its own phase clock nuisance variable; equivalent to removing the
common single-difference clock by differencing within system, without
forcing one reference satellite. Fix one arbitrary arc gauge per
connected clock/arc component; this is not physical ambiguity fixing.
Code priors penalize displacement from each measured code position.
One sparse weighted least-squares batch, five Huber iterations (2.5
normalized residual threshold for phase; fixed code priors). No
integer rounding, integer search or fix-and-hold; ambiguity gauges
are unobservable offsets, not integer constraints. Sparse normal
equations and direct solve, explicit singular/nonfinite rejection.
Phase per-observation model sigma max(0.10m, hypot(ADR uncertainty,
reference floor 0.06m or BOC 0.10m) + 0.005m/km baseline), divided by
max(0.3,sin elevation). Preliminary weights, not a calibrated model.
No TDCP, Doppler or IMU motion prior; Doppler only screens arc jumps.

Iterative pruning of short arcs and weak clock groups (>=2 satellites
per system). Require >=1 redundant observation beyond 3 coordinates
and each system clock, full rank and unweighted condition <100.
Postfit reject epoch without surviving inlier geometry (residual <=
max(0.40m,4sigma)), RMS >1m, displacement >100m or implausible height.
Residual-only gates are not integrity guarantees. Output raw epoch
rows, failed float positions blank. Raw code positions preserved for
comparison. No hidden fallback, no interpolated fix or hold in gaps.
Float positions cannot be treated as independent measurements for
subsequent TDCP/IMU smoothing without accounting for phase correlation.
No calibrated covariance, ambiguity success rate or precision claim.

## Validation

Tests include exact reference bracket/arc checks, Galileo BOC and LLI
flags, ionosphere sign, synthetic two-constellation fractional
ambiguities and clock gauges, short-arc/geometry rejection and
synthetic RINEX + Android ZIP moving rover, known reference, modeled
phase, cycle-slip flags and missing code anchor. See PROGRESS.md for
real archival comparison. The TLL1 baseline (~24.3km) is not short
enough to assume atmospheric cancellation, and the 18cm shared-board
test measures agreement rather than absolute error. Do not use for
race adjudication.

Next: independent measured course, assess reference station separation
and phase stability on the boat, validate residual atmosphere/antenna
and phase wind-up, multi-frequency and other constellation phase
models, and integer ambiguity fixing only with a defensible ambiguity
covariance/model and independent check. See docs/FIELD_TEST_PLAN.md
for the test procedure.

References: Android GnssMeasurement
https://developer.android.com/reference/android/location/GnssMeasurement ;
RINEX 3.04 Appendix A3 https://files.igs.org/pub/data/format/rinex304.pdf ;
ESA GNSS observables https://gssc.esa.int/navipedia/index.php/GNSS_Basic_Observables ;
ESA ambiguity fixing https://gssc.esa.int/navipedia/index.php/Carrier_Phase_Ambiguity_Fixing .
