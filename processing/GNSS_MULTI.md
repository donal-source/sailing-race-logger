# Experimental multi-constellation and dual-frequency code positioning

Optional Python 3.11+ / existing pinned NumPy module for Android raw
GNSS recordings and RINEX 3 broadcast navigation files. Retains the
original GPS L1 solver as a baseline. No APK, capture/schema change,
additional paid equipment, satellite-phase integer resolution, or
absolute accuracy claim.

## Supported observations

| System | Primary code | Additional band |
|---|---|---|
| GPS (G) | L1 C1C | L5 C5Q, paired IF differential only |
| Galileo (E) | E1 C1C | E5a C5Q, paired IF standalone/differential |
| BeiDou (C) | B1I C2I, MEO only | B1C/B2a not yet modeled |
| GLONASS (R) | L1 FDMA C1C, channel checked | No L2 |

Unsupported signals are rejected explicitly; no invented code IDs or
position fixes. Current recordings lack Android code_type, so the
expected RINEX tracking code is a provisional assumption, not a
verified signal match. If code_type is present, reject nonmatching
codes. Primary mode is default in this new module; dual mode is an
explicit experiment. Four constellations must not be interpreted as
four independent positions; each contributes to a shared fit.

## Run locally

From the repository root, using the matching reference station archive
and decompressed RINEX files:

```powershell
python processing/gnss_multi.py "recording.zip" --nav "gps.26n" "galileo.26l" "beidou.26f" "glonass.26g" --base "station.rnx" --use-header-position --output "multi-primary.csv"
```

Prefer verified surveyed reference antenna ECEF coordinates instead
of the explicit provisional header option (use --base-ecef X Y Z).
Omit --base and coordinate options for standalone processing; no
reference observations needed but corresponding broadcast ephemerides
still required. Add --dual for optional ionosphere-free pairs.
Use --systems G for an identical-solver GPS-only control or e.g.
--systems GE for a restricted constellation experiment. Default GECR.
--leap defaults to 18 seconds and must match the recorded receiver
leap second; do not reuse across a leap transition without splitting.

The output has compatible epoch identity and position columns for the
existing carrier-phase motion module:

```powershell
python processing/gnss_motion.py "recording.zip" --nav "gps.26n" --positions "multi-primary.csv" --position-source differential --output "multi-motion.csv"
python processing/gnss_inertial.py "recording.zip" --motion "multi-motion.csv" --declination -1.1 --output "multi-inertial.csv"
```

Use standalone as --position-source when no base. The declination is
illustrative only; independently verify date/location and heading
quality (see GNSS_INERTIAL.md). The motion solution still uses GPS L1
TDCP/Doppler; the new systems change absolute code anchors, not the
carrier-phase velocity estimator. The additional anchor_model and
anchor_systems fields retain provenance through motion; anchor_model
is also emitted in inertial output. Old input CSVs remain supported
and labeled legacy_code_unspecified. Save outputs and raw data outside Git.

## Observations and orbit models

- Exact integer subtraction at receiver clock before float conversion;
  GPS/Galileo native week, BeiDou BDT = GPST - 14s (week origin +1356),
  GLONASS time-of-day UTC+3h with recorded leap seconds. Match full
  epoch/monotonic sequence; reject unresolved code/TOD/TOW, ms ambiguity,
  duplicates, >100ns time uncertainty, C/N0 <20 dB-Hz, indicated
  multipath, implausible code range or missing navigation.
  Galileo E1BC code lock accepted with known/decoded TOW.
- GPS orbit/clock from legacy solver. Galileo and BDS MEO use
  constellation-appropriate Kepler constants, native TOE (not GPST
  seconds substituted in Earth-rotation term) and clock polynomial/
  relativity. Galileo prefers F/NAV (E1/E5a clock) for both signals;
  I/NAV E1/E5b clock is E1-only fallback. Apply appropriate broadcast
  group delay and frequency scaling; consistent F/NAV pair required.
  BDS B1I uses TGD1. GEO/IGSO not modeled. No BDS B1C/B2a CNAV.
- GLONASS RINEX 3.04 state and clock epoch UTC converted to GPST,
  healthy FDMA frequency channel checked, <=899s from ephemeris;
  RK4 integration of rotating ECEF dynamics with central gravity, J2,
  Coriolis/centrifugal and broadcast acceleration, cached 30s nodes
  with cubic Hermite interpolation. PZ-90 ECEF treated as approximately
  WGS84; no precise datum correction, residual receiver frequency
  channel biases unmodeled. RINEX 3.05 extended GLONASS record length
  not supported. Other RINEX versions outside the original 3.x
  constraints not claimed.
- Satellite geometry includes Earth rotation in flight. Standard
  approximate troposphere model; broadcast GPS Klobuchar ionosphere
  scaled by frequency for *all* primary bands, not system-specific
  NeQuick/BDS/GLONASS ionosphere corrections. Missing GPS broadcast
  coefficients => no modeled ionosphere; differential residuals can
  mitigate but not eliminate it. GPS L5 uses L1 clock convention only
  for same-signal reference differencing, because LNAV files do not
  provide modern L5 inter-signal corrections. Never use as standalone
  L5 or standalone GPS IF positioning.

## Differential and dual-mode behavior

At each reference epoch obtain per-signal code residual from verified
or explicitly provisional antenna coordinates; subtract median
reference receiver bias for each system/band with >=2 observations.
Interpolate matched per-signal residuals only within <=5.1s bracket,
same ephemeris and no flagged reference event, no extrapolation.
Use same satellite/signal/ephemeris at rover; maximum 50km baseline.
This is code DGPS, not RTK/PPK. No common-clock assumption across
systems, no reference carrier phase.

Optional IF combines primary and secondary code for a satellite:
P_IF = (f1² P1 - f5² P5)/(f1² - f5²).
First-order ionosphere term cancels, but code noise is amplified.
Assume independent code uncertainty for the initial propagated
weights (correlation not measured). Reject pairs with incompatible
ephemeris, >5ms measurement mismatch, >10m satellite position
difference or >100m corrected code difference. Use ONE observation
per satellite; never double count a paired primary. Separate receiver
bias for primary/IF classes; require >=2 eligible pairs per class,
otherwise retain primary. A primary straggler without another in its
class may be dropped by the solver. GPS IF differential only; Galileo
IF standalone or differential. Do not equate addition of L5 with
improved accuracy. Modern GPS CNAV ISC and BeiDou modern signals need
additional verified broadcast data/model support.

Weighted iterative least squares estimates ECEF position and separate
system/band receiver clock nuisance parameters. Elevation >=10deg;
>=2 observations per clock class, at least one redundant observation
beyond all unknowns. Unweighted adjusted HDOP <=10, weighted condition
number <=1e4, up to 3 gross outliers excluded at >4 modeled sigma;
RMS residual <=30m. Conservative model floors 4m standalone/2m
differential plus reported code uncertainty/elevation weighting.
These engineering defaults are not calibrated accuracy. No silent
failed-solution fallback. Per-epoch status and accepted satellite,
clock class, IF count, constellation list, residual, HDOP and formal
horizontal model sigma, base bracket/distance, rejection counters.
Native positions initialize only (no hidden regularization).
Geometry/clock/noise models and provisional reference coordinates
must be independently validated. Never use for racing adjudication.

## Verification

Run the existing unittest suite (see processing/README.md).
Synthetic tests cover exact time rollover and flags for all four
systems, Galileo/BDS ephemeris parsing and native TOE, GLONASS state
propagation/channel/age, independent receiver biases, rank rejection,
IF pairing/no double counting/GPS L5 standalone prohibition, reference
interpolation and provenance through the existing motion/IMU pipeline.
See PROGRESS.md for the Dec 30 two-phone real replay and direct same-
solver GPS-only control. Those are in-sample agreement results, not
absolute ground truth. Additional multi-system motion, carrier-phase
PPK and independent surveyed/known-distance validation remain pending.

References:
- Android GnssMeasurement https://developer.android.com/reference/android/location/GnssMeasurement
- RINEX 3.04 https://files.igs.org/pub/data/format/rinex304.pdf
- Galileo OS SIS ICD v2.1 https://www.gsc-europa.eu/sites/default/files/sites/all/files/Galileo_OS_SIS_ICD_v2.1.pdf
- BeiDou B1I ICD v3 https://www.beidou.gov.cn/xt/gfxz/201902/P020190227593621142475.pdf
- GLONASS broadcast orbit https://gssc.esa.int/navipedia/index.php?title=GLONASS_Satellite_Coordinates_Computation
