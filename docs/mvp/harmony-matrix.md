# Per-Collection NASA Harmony Capability Matrix

Date: 2026-11-27 UTC (verified live via `GET https://harmony.earthdata.nasa.gov/capabilities?collectionId=<id>`)

| Collection ID | Short Name | BBox | Temporal | Variable | Reproject | Output Formats | Harmony Services | Selected Execution Path |
|---|---|---|---|---|---|---|---|---|
| `C2565807736-LPCLOUD` | `MCD19A3CMG` | No | No | No | No | `[]` | None | `earthaccess_local` (download + `vegetation_ndvi` plugin) |
| `C2938664585-NSIDC_CPRD` | `SPL3SMP` | Yes | Yes | Yes | Yes (`EPSG:4326`) | `image/tiff`, `application/netcdf` | `sds/HOSS-regridder-reformatter` | `harmony_server` |
| `C3565574177-NSIDC_CPRD` | `ATL08` | Yes | Yes | Yes | No | `application/x-hdf` | `sds/trajectory-subsetter` | `harmony_server` |
