# Experimental post-processed differential GPS

Android 0.1.3 recordings already contain GNSS clock and raw measurements. This
standalone offline milestone does not require an APK update or internet during
sailing. It does not modify the existing baseline export. It uses GPS L1 code
pseudoranges, not carrier phase, RTK, PPP, IMU or multi-constellation fusion.
Never use these tracks for collision avoidance or adjudicating overlaps.

## Inputs and workflow

1. Keep the original Android ZIP locally, outside version control.
2. Get observations from the nearest suitable surveyed reference station
   (Ireland: [Tailte Éireann](https://tailte.ie/services/geodetic/)).
   Request the recording's GPS-time interval, ideally 1 Hz, including a buffer
   around the start/end. GPS time and UTC differ; use the recorded leap value
   when converting. Collect consecutive hours if needed. Obtain GPS broadcast
   navigation RINEX covering the entire recording and preceding two hours.
3. Obtain surveyed station antenna reference-point ECEF X/Y/Z in metres,
   accounting for antenna eccentricity and coordinate frame/epoch. Do not
   silently treat the RINEX approximate marker coordinates as surveyed truth.
4. Use plain RINEX 3 observation (GPS C1C, explicitly GPST) and navigation
   files, optionally gzip-compressed. Unpack ZIP and convert Hatanaka CRINEX
   to ordinary RINEX first. RINEX 2/4 not supported. No download automation.

From repo root, Python 3.11+:
```powershell
python -m pip install -r processing/requirements-gnss.txt
python processing/gnss_differential.py audit "recording.zip"
python processing/gnss_differential.py solve "recording.zip" --nav "broadcast.rnx.gz" --output "raw.csv"
python processing/gnss_differential.py solve "recording.zip" --nav "broadcast.rnx.gz" --base "station.rnx.gz" --base-ecef X Y Z --output "comparison.csv"
```
Replace X Y Z with the verified numerical coordinates. Multiple paths can
follow --nav and --base. For exploratory processing only, explicitly use
--use-header-position instead of --base-ecef; the run summary labels it
provisional. Output paths must be new; never overwrite original inputs.

## Algorithm and quality

- Integer GNSS time subtraction before converting to metres, GPS week
  rollover, GPS L1 code lock/TOW checks; reject duplicates, known multipath,
  weak signals, large satellite time uncertainty or missing receiver clock.
  Older recordings omit Android code_type; their GPS L1 signal is assumed
  C1C and flagged. Capture code type in a future APK to remove this assumption.
- Broadcast ephemeris, satellite clock/relativity/TGD, earth rotation,
  approximate troposphere and Klobuchar ionosphere when available.
- Solve independent weighted least squares epochs with at least five
  satellites, default 10-degree elevation mask, geometry/residual checks
  and bounded outlier exclusion. No smoothing or extrapolation.
- Base code residuals against fixed antenna coordinates, common receiver
  clock removed, apply only common satellite/ephemeris pairs. Match base
  GPST epoch within 0.6 seconds, default baseline limit 50 km; these are
  conservative prototype thresholds, not accuracy guarantees. Base data
  must be from one station; no interpolation between sparse base samples.
  Large uncorrected reference receiver clock offsets are rejected.
- Output per-epoch native, standalone raw, corrected and same-satellite
  standalone estimates (when the same satellite subset can be solved).
  Statuses, candidate count, matched base age, receiver clock discontinuity,
  satellite IDs, HDOP, residual RMS and formal horizontal sigma retained.
  Empty estimates mean unavailable, not zero or fallback. Formal sigma
  is model-dependent, not measured error; difference from native is not
  measured error either. Output positions refer to phone antenna.
- No proof of absolute or relative accuracy: synthetic tests exercise
  mathematical consistency, not genuine reference file interoperability
  or real smartphone signal conditions. Base corrections cannot remove
  rover-specific multipath, antenna effects or all receiver biases.

## Validation plan

First process existing outdoor two-phone logs with actual reference data;
compare availability and same-satellite solutions, then repeat a stationary
open-sky test over a known point and a moving shared-board baseline test
with measured antenna separation. For sailing, compare repeated tracks
and independent surveyed references, accounting for mount offsets and
timestamp uncertainty. Compare to unsmoothed native/raw and then investigate
Doppler/IMU filtering and carrier phase PPK separately. Never commit actual
raw measurements, reference downloads, derived tracks or precise test locations.
