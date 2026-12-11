"""The real place under the film: where it is, which public data it is built from, and the fetch.

The hills above Figueroa Creek in the Santa Ynez Valley, California: the demo's Oak Bench Ranch
(apps/api/app/seed/demo_ranch.json), oak savanna on golden annual grassland. The swath sits on an
open south-facing slope just south of the ranch's demo outline, with scattered blue oaks and
brush to its east and south and a ranch road above it.

Two US public-domain datasets, both flown in 2018, so the trees in the imagery stand where the
lidar saw the ground between them:

- USGS 3DEP 1 m bare-earth DEM, lidar project CA_SoCal_Wildfires_B4_2018 (flown 2018-05-27 to
  2018-10-12), tiles x76y385 and x77y385 (and y384 for the horizon), read as windows from the published cloud GeoTIFFs;
- USDA NAIP 0.6 m four-band imagery, 2018-07-15 and 2018-07-22 (dry season, cured grass), from
  Microsoft Planetary Computer's copy of the USDA tiles, read the same way.

Only the windows the film needs are downloaded (about 60 MB), into ~/.cache/hex-film/assets/site,
never into git. Downloads are data only: nothing fetched is executed.

    uv run --with rasterio,numpy,pyproj python -I tools/film/site/sources.py [--check]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tomllib
from pathlib import Path

NAME = (
    "Figueroa Creek hills, Santa Ynez Valley, California (the demo's Oak Bench Ranch)"
)
EPSG = 26910  # NAD83 / UTM zone 10N, the DEM's and the NAIP tiles' own grid
# The swath centre (UTM metres) and the film frame's rotation: film +y (up the slope) points
# 3 degrees west of true north, so the swath's rows run along the real contour (a fitted plane
# over the swath: 11.6 % up film +y, under 0.2 % along the rows) and the slope faces film south.
# The film's sun, low in the film's west-north-west, is then low in the true west, raking across
# the slope, and no ridge shades the swath. (Two first picks were rejected on the renders: one 1.6
# km north lay in a spur's shadow at that sun, one 40 m north had a gully across its west end.)
CENTRE = (772110.0, 3842070.0)
CENTRE_LONLAT = (-120.029857, 34.684483)
ROTATION_DEG = 3.0

CACHE = Path(
    os.environ.get("HEX_FILM_ASSETS", Path.home() / ".cache/hex-film/assets")
) / ("site/oak-bench")
RAW = CACHE / "raw"
DERIVED = CACHE / "derived"

DEM_BASE = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SoCal_Wildfires_B4_2018/TIFF/"
DEM_TILES = [
    DEM_BASE + f"USGS_one_meter_x{x}y385_CA_SoCal_Wildfires_B4_2018.tif"
    for x in (76, 77)
]
# The horizon reaches 2 km south of row 385 of the tiles.
DEM_TILES_WIDE = DEM_TILES + [
    DEM_BASE + f"USGS_one_meter_x{x}y384_CA_SoCal_Wildfires_B4_2018.tif"
    for x in (76, 77)
]
NAIP_BASE = "https://naipeuwest.blob.core.windows.net/naip/v002/ca/2018/ca_060cm_2018/"
NAIP_NEAR = [
    NAIP_BASE + "34120/m_3412024_ne_10_060_20180715_20190209.tif",
    NAIP_BASE + "34120/m_3412024_se_10_060_20180715_20190209.tif",
]
NAIP_FAR = [
    NAIP_BASE + "34120/m_3412024_ne_10_060_20180715_20190209.tif",
    NAIP_BASE + "34120/m_3412024_se_10_060_20180715_20190209.tif",
    NAIP_BASE + "34120/m_3412024_nw_10_060_20180722_20190209.tif",
    NAIP_BASE + "34120/m_3412024_sw_10_060_20180722_20190209.tif",
    NAIP_BASE + "34119/m_3411917_nw_11_060_20180722_20190209.tif",
    NAIP_BASE + "34119/m_3411917_sw_11_060_20180722_20190209.tif",
]


def half_box(half: float) -> float:
    """Half-width of the axis-aligned UTM box that holds a film square of this half-width."""
    a = math.radians(ROTATION_DEG)
    return half * (abs(math.cos(a)) + abs(math.sin(a)))


def box(half: float, snap: float, origin: tuple[float, float] = (0.0, 0.0)):
    """UTM bounds (W, S, E, N) around the centre, snapped outward to a raster's own grid."""
    h = half_box(half)
    cx, cy = CENTRE
    ox, oy = origin

    def lo(v, o):
        return o + math.floor((v - o) / snap) * snap

    def hi(v, o):
        return o + math.ceil((v - o) / snap) * snap

    return (lo(cx - h, ox), lo(cy - h, oy), hi(cx + h, ox), hi(cy + h, oy))


# Each window: what it is, where from, the film half-width it must cover, and its resolution.
# The DEM tiles' pixel edges sit on whole metres (origin 759994, 3850006); NAIP's on 0.6 m steps
# from 768756, 3849570, so the native windows need no resampling.
WINDOWS = [
    {
        "id": "dem_1m",
        "file": "dem_1m.tif",
        "urls": DEM_TILES,
        "half": 1420.0,
        "res": 1.0,
        "origin": (759994.0, 3850006.0),
        "resampling": "nearest",
    },
    {
        "id": "dem_10m",
        "file": "dem_10m.tif",
        "urls": DEM_TILES_WIDE,
        "half": 3050.0,
        "res": 10.0,
        "origin": (759994.0, 3850006.0),
        "resampling": "average",
    },
    {
        "id": "naip_06m",
        "file": "naip_06m.tif",
        "urls": NAIP_NEAR,
        "half": 1020.0,
        "res": 0.6,
        "origin": (768756.0, 3849570.0),
        "resampling": "nearest",
    },
    {
        "id": "naip_48m",
        "file": "naip_48m.tif",
        "urls": NAIP_FAR,
        "half": 3050.0,
        "res": 4.8,
        "origin": (768756.0, 3849570.0),
        "resampling": "average",
    },
]

# Out to the horizon (7 km): USGS's seamless 3DEP service (1 m lidar where flown, 1/3 arc-second
# elsewhere), one exportImage request at 30 m.
DEM_SERVICE = (
    "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer"
)
WINDOWS.append(
    {
        "id": "dem_30m",
        "file": "dem_30m.tif",
        "urls": [DEM_SERVICE],
        "half": 7050.0,
        "res": 30.0,
        "origin": (0.0, 0.0),
        "resampling": "bilinear",
        "service": True,
    }
)

LICENCES = {
    "dem": {
        "licence": "US-PD",
        "licence_url": "https://prd-tnm.s3.amazonaws.com/StagedProducts/Elevation/1m/Projects/CA_SoCal_Wildfires_B4_2018/metadata/USGS_one_meter_x77y385_CA_SoCal_Wildfires_B4_2018_meta.xml",
        "terms": "U.S. Government work, public domain. Metadata use constraints: acknowledge the "
        "originating agencies, describe any modification, do not imply USGS endorsement.",
    },
    "naip": {
        "licence": "US-PD",
        "licence_url": "https://naipeuwest.blob.core.windows.net/naip/v002/ca/2018/ca_fgdc_2018/34120/m_3412024_ne_10_060_20180715.txt",
        "terms": "USDA public domain. Metadata use constraints: none; the USDA-FPAC-BC Aerial "
        "Photography Field Office asks to be credited in derived products.",
    },
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def export_window(w: dict, dest: Path) -> None:
    """One exportImage request to an ArcGIS image service: a GeoTIFF of the window, as served."""
    import urllib.parse
    import urllib.request

    b = box(w["half"], w["res"], w["origin"])
    n = round((b[2] - b[0]) / w["res"])
    q = urllib.parse.urlencode(
        {
            "bbox": ",".join(f"{v:.1f}" for v in b),
            "bboxSR": EPSG,
            "imageSR": EPSG,
            "size": f"{n},{n}",
            "format": "tiff",
            "pixelType": "F32",
            "interpolation": "RSP_BilinearInterpolation",
            "f": "image",
        }
    )
    req = urllib.request.Request(
        f"{w['urls'][0]}/exportImage?{q}", headers={"User-Agent": "hex-film-fetch/1"}
    )
    tmp = dest.with_suffix(".part.tif")
    with urllib.request.urlopen(req, timeout=300) as r, tmp.open("wb") as f:
        f.write(r.read())
    tmp.rename(dest)


def fetch_window(w: dict, dest: Path) -> None:
    """Read one window from the published GeoTIFFs (HTTP range reads) into a local GeoTIFF."""
    if w.get("service"):
        export_window(w, dest)
        return
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.merge import merge
    from rasterio.vrt import WarpedVRT

    os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif")
    bounds = box(w["half"], w["res"], w["origin"])
    srcs = []
    for url in w["urls"]:
        ds = rasterio.open("/vsicurl/" + url)
        # The tiles east of 120 W are in UTM zone 11: warp them onto zone 10.
        srcs.append(
            ds
            if ds.crs.to_epsg() == EPSG
            else WarpedVRT(ds, crs=f"EPSG:{EPSG}", resampling=Resampling.bilinear)
        )
    nodata = np.nan if srcs[0].dtypes[0].startswith("float") else 0
    data, transform = merge(
        srcs,
        bounds=bounds,
        res=w["res"],
        resampling=Resampling[w["resampling"]],
        nodata=nodata,
    )
    profile = {
        "driver": "GTiff",
        "width": data.shape[2],
        "height": data.shape[1],
        "count": data.shape[0],
        "dtype": data.dtype,
        "crs": f"EPSG:{EPSG}",
        "transform": transform,
        "nodata": nodata,
        "tiled": True,
        "blockxsize": 512,
        "blockysize": 512,
        "compress": "deflate",
        "predictor": 3 if data.dtype.kind == "f" else 2,
    }
    tmp = dest.with_suffix(".part.tif")
    with rasterio.open(tmp, "w", **profile) as out:
        out.write(data)
    tmp.rename(dest)
    for s in srcs:
        s.close()


MANIFEST = Path(__file__).resolve().parents[1] / "assets.toml"


def expected() -> dict[str, str]:
    """sha256 of each window as recorded in assets.toml ([[source]], keyed by cache file)."""
    with MANIFEST.open("rb") as f:
        found = tomllib.load(f).get("source", [])
    return {Path(s["file"]).name: s["sha256"] for s in found}


def fetch(check_only: bool = False) -> int:
    """Fetch every missing window; return the number of windows missing or not as recorded."""
    RAW.mkdir(parents=True, exist_ok=True)
    manifest_path = RAW / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    bad = 0
    want = expected()
    for w in WINDOWS:
        dest = RAW / w["file"]
        if dest.exists():
            got = sha256(dest)
            if want.get(w["file"]) not in (None, got):
                # Same window, other bytes: another GDAL, or the source changed. Flag, keep.
                print(
                    f"MISMATCH {w['file']}: sha256 {got} is not the one in assets.toml"
                )
                bad += 1
            else:
                print(f"ok      {w['file']}")
            continue
        if check_only:
            print(f"missing {w['file']}")
            bad += 1
            continue
        print(f"fetch   {w['file']} from {len(w['urls'])} file(s) ...", flush=True)
        fetch_window(w, dest)
        manifest[w["file"]] = {
            "sha256": sha256(dest),
            "bytes": dest.stat().st_size,
            "bounds": box(w["half"], w["res"], w["origin"]),
            "res": w["res"],
            "urls": w["urls"],
        }
        manifest_path.write_text(json.dumps(manifest, indent=1) + "\n")
        print(f"fetched {w['file']} ({dest.stat().st_size / 1e6:.1f} MB)")
    return bad


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", help="verify only, download nothing")
    args = p.parse_args()
    sys.exit(1 if fetch(args.check) else 0)


if __name__ == "__main__":
    main()
