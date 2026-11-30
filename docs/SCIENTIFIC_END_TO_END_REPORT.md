# TerraAgent — Scientific End-to-End Report

Date: 2026-11-28 UTC  
Real NASA Scientific Download & E2E Status: **PASS (Live Verified on `terragent` & Saved to `terrabase`)**  
Live NASA Auth & Discovery Status: **PASS (`tests/test_e2e_live.py` — 4 passed in 6.11 s)**  
Mocked E2E Pipeline & Validator Status: **PASS (`tests/test_metrics_and_scientific_runner.py`)**

---

## 1. User Request & Conversational Flow

Target Natural-Language Prompt:  
> *"Analyze vegetation conditions in Oaxaca, Mexico, during August 2024 and provide a georeferenced output with its scientific provenance."*

Verified Capabilities (`tests/test_e2e_live.py` live against `terragent`, `$0.00`):
1. Slot extraction resolves place name, month (`2024-08`), and vegetation/NDVI intent; asks for missing region/time slots or disambiguates ambiguous place names.
2. Live NASA Earthdata MCP `tools/list` (`7` discovery tools, `0` transform tools) and CMR REST fallback verify candidate collections and exact `CMR-Hits` granule counts.
3. `HarmonyClient.check_capabilities()` checks server-side subsetting support live instead of guessing.

---

## 2. Live NASA Discovery Findings for Oaxaca, August 2024

| Candidate Product | Collection ID | Harmony Subsetting | Granules (Full Oaxaca) | Granules (Central Valleys `[-96.95, 16.85, -96.55, 17.20]`) | Est. Download (Central Valleys) | Notes |
|---|---|---|---:|---:|---:|---|
| **`VNP13A3` V002** *(VIIRS Monthly NDVI/EVI 1 km SIN Grid)* | `C2631828309-LPCLOUD` | `false` (`earthaccess_local`) | — | **1** (`G3237562296-LPCLOUD`) | **`10.01 MB`** | **Selected & Executed**: HDF5 `.h5` readable via Sprite `h5py`/`netCDF4`; direct NDVI & pixel reliability QA |
| `VNP13A2` V002 *(VIIRS 16-Day NDVI/EVI 1 km SIN Grid)* | `C2519127613-LPCLOUD` | `false` | 12 | 6 | `60.91 MB` | 6x larger download than monthly `VNP13A3` |
| `MOD13A3` V061 *(MODIS Monthly 1 km SIN Grid)* | `C2327962326-LPCLOUD` | `false` | 2 | 1 | `6.96 MB` | Distributed as `.hdf` (HDF-EOS4; GDAL on Sprite lacks HDF4 driver) |
| `MOD13Q1` V061 *(MODIS 16-Day 250 m)* | `C1748066515-LPCLOUD` | `false` | 6 | 3 | `213.94 MB` | Exceeds `100 MB` OB-11 download limit & HDF4 |
| `SPL3SMP_E` V006 *(SMAP 9 km Soil Moisture)* | `C2938664763-NSIDC_CPRD` | `true` | 31 | 31 | `20,115.35 MB` | Soil moisture (not vegetation NDVI) |

**Derived vs Direct NDVI Disclosure**: `VNP13A3` V002 provides pre-computed L3 monthly NDVI (`1 km monthly NDVI`) directly from VIIRS surface reflectance (`scale_factor=0.0001`, `add_offset=0.0`, `_FillValue=-15000.0`) paired with `1 km monthly pixel reliability` QA flags.

---

## 3. Approved Bounded Execution (`job-vnp13a3-oaxaca-202408`)

Executed live on `terragent` using `run_bounded_scientific_workflow()` (`services/processing/scientific_runner.py`):

| Metric / Field | Live Observed Value |
|---|---|
| **Dataset & Collection** | `VNP13A3` V002 (`C2631828309-LPCLOUD`) |
| **Granule ID & Title** | `G3237562296-LPCLOUD` (`VNP13A3.A2024214.h08v07.002.2024257100132`) |
| **Geographic Extent** | Central Valleys of Oaxaca: `[-96.95, 16.85, -96.55, 17.20]` (`EPSG:4326`, `35 × 40` pixels @ `~0.01°` / `1 km`) |
| **Temporal Coverage** | `2024-08` (August 2024 monthly composite) |
| **Downloaded Size & Time** | **`10,492,324` bytes (`10.01 MB`)** in **`2.4371 s`** (`4.11 MB/s`) via authenticated Earthdata Login |
| **End-to-End Processing Duration** | **`4.6746 s`** total (download + Sinusoidal-to-WGS84 subset + QA filtering + export + 11-point QC + Tigris upload) |
| **Tigris Upload Duration & Bytes** | **`1.0729 s`** for **`41,322` bytes** (`7` artifacts) |
| **NDVI Statistics (QA Filtered)** | Mean **`0.72998`**, Min **`0.3835`**, Max **`0.901`**, Std **`0.11675`** (**`371`** valid pixels / **`26.5%`** Good+Marginal QA retained under August rainy-season cloud cover) |

---

## 4. Scientific Validation Results (11/11 Checks Passed)

| Validation Check | Result | Observed Evidence |
|---|---|---|
| GeoTIFF readability (`rasterio`) | **PASS** | `vegetation_ndvi_job-vnp13a3-oaxaca-202408.tif` (`35 × 40`, `float64`) |
| CRS validity | **PASS** | `EPSG:4326` |
| Spatial bounds | **PASS** | `[-96.95, 16.85, -96.55, 17.2]` matching requested `BBox` |
| NetCDF readability (`xarray`) | **PASS** | `vegetation_ndvi_job-vnp13a3-oaxaca-202408.nc` readable with `NDVI` variable |
| Dimensions & dtype | **PASS** | `("lat", "lon")`, `float64` |
| Temporal consistency | **PASS** | `temporal_coverage="2024-08"` preserved in NetCDF attrs & summary |
| Units, scale, offset metadata | **PASS** | `units="dimensionless"`, `scale_factor_applied=0.0001`, `add_offset_applied=0.0`, `fill_value=-15000.0` |
| NoData & QA masking | **PASS** | `qa_variable="VI_QA"` (`1 km monthly pixel reliability`), `valid_qa_values=[0, 1]`, `26.5%` retained |
| Non-empty valid pixels | **PASS** | `371` finite pixels matching summary count |
| Physical NDVI range `[-1.0, 1.0]` | **PASS** | Observed `[0.3835, 0.901]` |
| Independent raw HDF5 comparison | **PASS** | At `(16.995, -96.835)` (`h08v07` row `360`, col `887`): raw DN `6987.0 × 0.0001 = 0.6987`; NetCDF value difference = **`0.0`** |
| Provenance completeness | **PASS** | Validated `Provenance` JSON with `C2631828309-LPCLOUD`, `G3237562296-LPCLOUD`, tool steps, SHA-256 outputs |

---

## 5. Tigris Output Storage & Verification (`terrabase`)

All 7 artifacts are stored privately under `terraagent-e2e-oaxaca/job-vnp13a3-oaxaca-202408/out/` in `terrabase` (`raw tmp/` `.h5` scratch cleaned after upload verification):

| Artifact | Object Key (`terrabase`) | Size (bytes) | SHA-256 Prefix | Verified |
|---|---|---:|---|---|
| NetCDF | `.../vegetation_ndvi_job-vnp13a3-oaxaca-202408.nc` | `23,180` | `78d13753736f64c3` | `verify_checksum()` `True` |
| GeoTIFF | `.../vegetation_ndvi_job-vnp13a3-oaxaca-202408.tif` | `12,078` | `902f72b12f574caa` | `head_object` metadata + presigned `200` + direct `403` |
| GeoJSON | `.../vegetation_ndvi_job-vnp13a3-oaxaca-202408.geojson` | `997` | `51ea10f7e035104e` | `verify_checksum()` `True` |
| Summary JSON | `.../vegetation_ndvi_job-vnp13a3-oaxaca-202408_summary.json` | `705` | `9d18946d0e0c4577` | `verify_checksum()` `True` |
| Manifest | `.../manifest.json` | `840` | `ca1af5893a45faec` | `verify_checksum()` `True` |
| Provenance | `.../provenance.json` | `1,394` | `ae67a950142925c6` | `exists()` `True` & `verify_checksum()` `True` |
| Report | `.../report.json` | `2,128` | `34bd1f1f8903528d` | `verify_checksum()` `True` |

- **Access Controls Verified Live**: Presigned GeoTIFF HTTP `200` fetch matched SHA-256; direct unauthenticated S3 GET returned **`403`**; cross-user `exists("other-user", ...)` returned `False`; `/api/admin/metrics` recorded `completed_scientific_tasks: 1`, `completion_rate: 1.0`, `observed_cost_usd_total: 0.0`.
