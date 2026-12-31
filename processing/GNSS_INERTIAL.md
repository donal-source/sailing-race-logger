# Experimental bounded GNSS-aided inertial reconstruction (10 Hz)

This optional Python stage uses an Android recording and its matching
gnss_motion.py CSV. It does **not** replace the GNSS position anchors or
claim improved absolute position accuracy. It estimates sub-second motion
between already-valid GNSS trajectory points. Original raw streams and
the GPS-only trajectory are retained. No APK, service or additional
dependency (existing pinned NumPy) is needed.

## Run

Follow [GNSS_MOTION.md](GNSS_MOTION.md) to create the matching motion CSV.
From repository root, with the local recording and a new private output path:

```powershell
python processing/gnss_inertial.py "recording.zip" --motion "motion.csv" --declination -1.1 --output "inertial.csv"
```

The example declination is illustrative, not a universal Irish value:
supply independently determined magnetic declination in degrees east for
the recording date/location. See NOAA
https://www.ncei.noaa.gov/products/magnetic-declination.
True bearing = magnetic bearing + declination. This correction cannot
remove compass distortion from a phone, mounting hardware or rig fittings.
Default mode requires a positive reported heading uncertainty <=30 deg
and medium/high sensor accuracy. Some recorded phones report a zero or
blank uncertainty; to evaluate these archival data explicitly add
`--allow-unknown-heading-accuracy`. Zero is treated as unknown, not
perfect heading. This override is experimental, not an endorsement of
heading accuracy. The CSV includes the policy and supplied declination.
Android native magnetic ENU orientation is required; no assumed iOS
quaternion conversion. Boat-mount calibration is not needed for phone
motion in earth coordinates, but is needed for hull-relative measurements.

## Sensor preparation and quality

- Uses Android linear acceleration (platform gravity-removed accelerometer
  estimate), calibrated API gyroscope, gravity and rotation-vector
  quaternion (active wxyz, device to magnetic ENU).
- Native monotonic ns, per-stream variant and sequence/recording checks.
  Short-arc normalized quaternion interpolation and vector interpolation
  only within 100ms brackets; invalid rows preserved as missing, not
  deleted/interpolated over. Reject invalid accuracy, non-unit quaternions,
  nonmonotone sensors, wrong frame, gravity not plausible or not within
  10 deg of earth up, >20 m/s² acceleration and missing gyro.
- Relative quaternion increments expressed in previous device frame are
  compared to calibrated gyro at the midpoint. Reject disagreement greater
  than 0.7 rad/s + 0.3 times angular speed. This screens gross jumps and
  convention/timing problems; cannot verify a constant magnetic yaw bias.
  Gyro is used to quality-check platform attitude, not as a second
  independent attitude observation. Platform estimates are correlated.
- Rotate gravity-removed acceleration and gyro to magnetic ENU and apply
  explicit declination rotation. No boat lever-arm correction. Earth-up
  gyro is not calibrated hull heading rate.
- Between GNSS endpoints use piecewise-linear native acceleration,
  including all samples. Require >=10 interior samples, finite quality
  checks and no >100ms bracket. Reject implausible delta-v discrepancy
  (>2.5m/s) relative to endpoint Doppler if available. No assumption of
  stationary start/end, no known baseline fitting. Clock continuity
  reuses original GNSS stage (0.5–1.5s, same discontinuity and <=20ms
  elapsed/UTC interval difference). IMU integrals use elapsed time;
  output grid uses affine UTC/elapsed interpolation in each interval.

## Bounded velocity and position reconstruction

For each uninterrupted piece, fit horizontal endpoint velocities with a
tridiagonal weighted least-squares system. Observations:
1. Doppler at epoch (per-axis sigma floor 0.30m/s).
2. TDCP interval mean velocity (sigma floor 0.15m/s); if using IMU,
   subtract sub-interval acceleration shape correction
   B(T)/T - A(T)/2, where A is integral of acceleration, B integral of A.
   Doppler trapezoid displacement is NOT counted as an independent
   velocity observation.
3. IMU delta-v A(T) minus local earth-frame bias proxy times T; sigma
   max(0.35m/s, 0.5m/s² times T). Bias proxy is median (A(T) - Doppler
   difference)/T across 21 neighboring edges (min 10 valid), clipped
   per-axis at ±0.5m/s²; otherwise zero. This uses future data and noisy
   correlated GNSS velocities, not physical hardware bias calibration.
   It limits drift and contains no forced zero-speed observations.

Weights/thresholds are conservative initial engineering assumptions, not
measured statistical uncertainty. An identical GNSS-only velocity fit
without the IMU factors or shape correction is exported as a control.
Both fits require at least one Doppler observation in the piece.

For each eligible edge, integrate acceleration to A(t), B(t), then
construct a continuous position curve with cubic correction matching
both GNSS position endpoints and fitted endpoint velocities exactly in
the local planar coordinate system. For s=t/T, D=p1-p0-v0*T-B(T),
V=v1-v0-A(T):

p(t) = p0 + v0*t + B(t) + (3*s²-2*s³)*D + (s³-s²)*T*V

The analytic derivative is velocity. If IMU quality fails, use zero A/B
locally (cubic interpolation), retaining continuity with neighboring
fitted velocities; these can still be influenced by neighboring IMU.
Control uses zero A/B everywhere. No long-term dead reckoning, no changed
GNSS epoch positions, no coverage beyond valid smoothed GNSS pieces;
no estimate at isolated anchors, gaps or final unbracketed endpoint.
Reject pathological nonfinite or >40m/s curves rather than filling gaps.
All computations horizontal; local ENU/WGS84 approximation, no altitude
output. No independent bound on accuracy.

## Output

Separate 10 Hz UTC-aligned CSV (timestamps are exact integer ns, not
10 Hz satellite observations). Gaps omitted; do not infer continuity
across missing timestamps. Input GNSS epoch, clock and source UTC
identity checked against original ZIP. Each row includes bracketing
epoch IDs, piece, anchor source, derived lat/lon and velocity/speed,
approximate true COG (blank below 0.3m/s), GPS-only control position/
velocity, motion_status (imu_aided or gnss_local_fallback), imu_status,
velocity_fit_source (whole piece), heading policy and declination,
raw-derived earth acceleration/gyro-up and bias proxy when accepted.
No covariance or calibrated position/velocity uncertainty; no race
adjudication, no claim of improvement in absolute positions.

Tests: `PYTHONPATH=processing python -m unittest discover -s processing/tests -v`.
See PROGRESS.md for archival 30 December replay, including explicit
unknown heading and approximate declination assumptions. Independent
measured straight course, current-free test/reference speed, open-sky
static tests and on-water mounting/magnetic validation are still needed.
Next positioning work: multi-constellation/multi-frequency observations
and carrier-phase absolute/reference PPK.

Android frame/linear acceleration conventions:
https://developer.android.com/reference/android/hardware/SensorEvent
