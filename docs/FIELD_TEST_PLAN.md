# MVP validation plan

No Vakaros or other precision reference is currently available. Test data quality first; agreement or repeatability is not absolute accuracy. Record test procedure, device/OS/app version, mount/calibration, condition, capture profile, clock source and actual rate/gaps for every recording. Keep actual user recordings off Git.

## 1. Earliest platform gates
- On Samsung S24 FE and representative borrowed Android phones: preflight/permissions; 10-minute stationary outdoor recording screen on, then locked; no network; confirm all available motion and location streams actually continue. Test Android battery optimization and foreground service notification. Verify location permission changes detected. Repeat equivalent tests when iOS is eventually implemented; check dim-screen fallback if iOS suspends.
- Two-hour run screen locked, then under realistic foreground fallback if necessary; compare sensor rate distributions, longest gaps, sample count, battery, temperature, storage and compressed export size. No overheating or water exposure tests intentionally. Abrupt app termination and reboot: explicit gap + recover previous data + resume as new segment. GPS loss: motion remains when allowed, location absent flagged.
- Export/share and laptop import; validate manifest, file integrity, counts, timestamp ordering, known gaps and missing sensors; verify user can delete with confirmation.

## 2. Controlled accuracy/repeatability without expensive gear
- Stationary open-sky trials at multiple locations; report position cloud CEP/percentiles and drift, not accuracy without surveyed coordinate. Speed at rest noise, course validity near zero. Compare repeated mount angles (level, ±known heel/pitch via simple measured jig) and 90/180 degree rotations; report bias, noise, sign and repeatability. Compass test near fixtures, away from metal, compare known physical directions only where independently established. Do not treat phone compass or COG as ground truth heading.
- Walk/transport a measured straight course at steady speeds safely; compare known distance, elapsed time independently and reciprocal runs. Use repeat lines, mapped fixed landmarks where known, measure uncertainty; not precision ground truth.
- Mount two phones together, same boat reference, same event code; use common deliberately marked stationary/turn events and GNSS time cross-check. Compare clock offsets and uncertainty, relative position/SOG/COG and manoeuvre timing. Two phones may share GNSS errors and agreement alone does not establish accuracy.
- Prestart countdown and finish markers on two devices; pretend one misses interaction; support-boat UTC interval CSV, cancelled/postponed start, multiple races. Ensure segmentation and export, target vs observed distinction, no dependence on pressing gun.

## 3. Firefly pilot
Secure pouch/mount to fixed hull structure with safety tether, clear sky and no crew obstruction, avoid moving rig. Compare Firefly aluminium triangular mast support (preferred if fixed/rigid) and low mast (secondary if rigid and not rotating/flexing). Test before racing: with fixed physical boat heading compare magnetic field vector/magnitude and compass readings free of metal versus at intended mount with assembled fittings/case; repeat at several known headings, check for changes when nearby rig/fittings/crew move and compare GNSS reported accuracy/cadence. Prefer plastic/non-magnetic fasteners and stand-off if needed; avoid magnetic latches and steel hardware close to phone. A magnet test of fittings screens only some risks; actual magnetometer/heading repeatability is decisive. Aluminium can obscure/reflect GNSS radio signals, so choose an exposed phone face and compare signal quality. Prefer training first and ensure permissions/competition rules. Start whole session before prestart. Enter event code, boat IDs and teams. Record prestart, repeated tacks/gybes, straight legs, marks and finish; observer on support boat keeps UTC race start/finish and notes. Multiple boats when permission and installs available. Analyse continuity, speed/course, manoeuvre detection, relative track, estimated spacing and limits.
- With no reference, record repeatability, speed/position uncertainty and relative agreement, not claimed sub-metre accuracy. Team/match racing distances can be comparable to phone position uncertainty: do not infer rule breaches or exact line crossing from these data.
- Later compare GNSS-only vs GNSS + inertial smoothing on held-out recordings; score against independent observations where available (tack/gybe timestamps from observer/video, measured course etc). Position bias cannot be removed by gyro/accelerometer alone; unknown drift/heading uncertainty must be reported. Retain raw data and baseline. Reference-device comparison optional when accessible.

## Proposed acceptance metrics (targets to refine against pilot evidence)
Per-stream achieved Hz, completeness relative to effective cadence, longest gap, clock mapping uncertainty/profile, total export bytes, two hour battery/heat, calibration repeatability, position scatter percentiles, known-course distance error, inter-phone differences, event alignment and tack/gybe timing agreement. Aim for >99% completeness in supported uninterrupted intervals, motion cadence >=80% requested, location median >=0.8 Hz where available, default compressed export <100 MB. Track failures and hardware-dependent rates; never mask missing observations or claim these targets have been met before tests.


### Owner's next endurance and mounting trials
Full-rate 0.1.2 two-hour test: 0–5 min screen on stationary; 5–30 locked stationary; 30–35 walking/slow stops locked; 35–60 locked stationary; 60–65 walking with deliberate turns; 65–115 locked stationary; 115–120 walking/app switch. At least 1GB free and preferably >50% battery, no charger, unchanged power settings, safe dry open-sky location. Approximate timings fine; diagnose per-stream cadence, gaps, callback delays, battery/DB/ZIP. Then 0.1.3 mounted practice: independent tape-fixed bracket port/starboard of fixed mast support, waterproof retention and independent safety tether, record mount ID per installation. Upright level and then pure starboard-down stable 10–60° reference pose markers (hold at least 8 s); verify return upright, deliberate port/starboard heel and pitch angles against independent known references, repeat calibration after remount. Test two phones simultaneously using shared deliberate motions and GNSS time; no claimed synchronization without evidence.


### iOS initial device gate (2026-12-26)
See ios/README.md for installation and first 3min foreground / 5min locked / 3min other-app-plus-moving test, dim-screen fallback, two-pose calibration and shared-board test. Validate interruption recovery, native sample rate/age and uptime clock alignment, field magnitude/heading and ZIP import, then two-hour locked and fallback tests separately. The owner clarified prior Android shared-board test outdoors ~3–4m from house, phones ~20cm apart; possible GNSS multipath/obstruction, not confirmed. Repeat co-mounted outdoors away from buildings. No claim of iOS suitability until physical tests pass.


### Independent measured-distance outdoor test (PPK and previous pipelines)

Aim: compare recovered A–B displacement, speed and repeatability against a
physical measured reference rather than merely agreement between phones.
No external GNSS or new APK necessary. A measured line provides relative
distance truth, not a surveyed absolute position.

- Choose a flat, straight, unobstructed safe field or athletics straight
  with broad sky view; ideally well away from buildings, tall trees,
  fences and overhead structures. Avoid traffic, private access without
  permission and steep ground. Use a known marked 100m athletics straight
  (correct start/finish lines in same lane) or measure 100m with a borrowed
  tape, marking points A and B. 50m is acceptable if room is limited.
  Do not measure distance by the phones, pacing or online map estimates.
  Record length, measuring method and approximate uncertainty.
- Attach S24 FE and A33 (or other available phone) to the same rigid
  non-metal board, note antenna/phone spacing and orientation. Mark the
  board midpoint; maintain same height and compass-facing orientation
  at A and B, especially during stationary holds (avoid rotation or
  lever-arm change). Hold still or set the board on a stable nonmetal
  support at consistent height, board midpoint vertically over each
  mark. Keep sky visible, avoid touching/moving phones during holds.
  Walk the straight line safely, note unavoidable turns/tilt separately.
- Charge both phones, use Full capture profile, precise location, disable
  power saver and permit background recording, enter common event code
  and distinct boat/device labels, start continuous recordings outdoors.
  Let GNSS acquire a fix first. Internet is not required for satellite
  signals; leave ordinary Wi-Fi/mobile data settings unchanged for
  consistency and note their state. Lock screens after recording starts.
  Keep both running for the whole test, no stop/restart at endpoints.
- Initial stationary hold at A for **5 minutes**. Walk A→B at ordinary
  pace, stop exactly over B and hold 2 minutes. Walk B→A, hold 2 minutes.
  Repeat this normal-speed round trip. Then one brisk-walking round trip
  (no running required). Hold 2 minutes after each arrival except final
  A hold **5 minutes** instead of 2. Total six legs, typically 25–30
  minutes for 100m. Do not pause recordings or force motion profiles to
  fit planned times exactly. Delay/interruptions should be noted.
- If possible, a helper with independent stopwatch records departure
  and arrival times (actual crossing of board midpoint over endpoint)
  and local clock/UTC at start, with timezone; otherwise use a separate
  stopwatch or note exact times after each stop without disturbing the
  mount. Record each leg: A→B or B→A, normal/brisk, departure and arrival,
  elapsed seconds, anomalies. Note start/final hold times and distance.
  Do not use phone GNSS distance or derived speed as ground truth.
- Export both original ZIPs, send measured length/method/uncertainty,
  notes/times, phone spacing and model. Download matching Tailte Éireann
  RINEX observation and broadcast navigation archives from a nearby
  reference station for the entire session (both UTC hours if crossed;
  no need to share a precise home location). Reference coordinate
  verification and closer baseline desirable. Do not alter ZIPs.
- Compare on identical supported epochs/legs across native GNSS,
  primary multi-constellation code, TDCP/IMU reconstruction and float
  PPK. Score endpoint displacement from robust stationary centers
  (exclude first/last 10–15s around stops; no path-sum as primary
  distance), signed/absolute measured-distance errors for six legs,
  reciprocal-direction bias, repeated returns to A/B, within-hold
  radial scatter (median/P90), velocity versus length/stopwatch
  elapsed time (mean over leg, not instantaneous ground truth),
  missing/float coverage, interphone position/velocity disagreement.
  If measured line endpoints are not surveyed, cross-track against
  estimated A–B centers is repeatability only. Keep test held-out:
  report original parameters before tuning. Repeat separate day or
  second location for out-of-sample validation. Only independent
  surveyed coordinates can establish absolute position error.
