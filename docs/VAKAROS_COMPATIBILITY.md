# Vakaros compatibility — observed legacy schema

The owner provided an original Vakaros CSV, examined locally without placing its rows, boat track or coordinates in Git. The file is for format compatibility, not a simultaneous reference for phone accuracy.

## Observed structure
Header (exact order):
```csv
timestamp,latitude,longitude,sog_kts,cog,hdg_true,heel,trim
```

| Column | Meaning / format | Observed precision |
|---|---|---|
| timestamp | ISO-like datetime with milliseconds and numeric UTC offset, e.g. synthetic 2026-01-01T12:00:00.000+0000 | Milliseconds |
| latitude | Latitude decimal degrees | 15 decimals |
| longitude | Longitude decimal degrees | 15 decimals |
| sog_kts | Speed over ground (knots) | 3 decimals |
| cog | Course over ground degrees | 1 decimal |
| hdg_true | True heading degrees | 1 decimal |
| heel | Heel angle degrees | 1 decimal |
| trim | Trim/pitch angle degrees | 1 decimal |

Observed file statistics: 2,129,320 bytes, 21,634 data rows, duration 10,816.525 s (3 h 16.525 s), median successive interval 0.500 s, min 0.467 s, max 0.533 s. No nonpositive intervals, intervals >1 s or empty fields observed. Timestamps all include an explicit +0800 offset. Decimal formatting is not a measure of sensor accuracy. These are aggregate statistics only; no original measurements are stored in the repository.

## Compatibility output
- Export matching header/order, millisecond timestamps with explicit numeric offset (UTC +0000 by default; optional selected local offset), lat/lon decimal degrees, knots for SOG, circular true angles normalized to [0,360), heel and trim degree values.
- Generate regular 2 Hz timeline from canonical synchronized data for the legacy adapter (0.500 s target separation; do not reproduce the original jitter). Preserve native observations separately. When source fixes are 1 Hz, the intermediate 2 Hz positions are interpolated/estimated, not independent GPS fixes. Never extrapolate across a gap/segment boundary or invent missing values; apply defined time tolerance and use blanks if unavailable.
- The sample demonstrates the schema but cannot independently establish sign conventions for heel and trim. Confirm with user/official reference or known-pose paired comparison; adapter must explicitly apply a documented sign convention, not infer one from ranges. Canonical convention remains starboard-down positive heel and bow-up positive pitch.
- The legacy CSV has no accuracy, source, flags or accelerometer fields. Include a paired quality sidecar or manifest linking per-field observed/interpolated/fused/missing provenance, age and declared conventions. Keep richer raw ZIP and standard synchronized export available separately.
- Test synthetic file round-trip, circular interpolation across 359/0 degrees, knots conversion, explicit zone offset, missing fields, segment gaps and known heel/trim signs. Verify compatibility with original Race Reports reader when available.
