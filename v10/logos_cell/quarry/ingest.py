import argparse
import hashlib
import io
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from math import ceil, floor
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np
import shapefile
from pyproj import CRS, Transformer
from rasterio import Env
from rasterio import open as open_raster
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds
from rasterio.vrt import WarpedVRT
from shapely import make_valid, orient_polygons, transform, union_all
from shapely.geometry import GeometryCollection, MultiPoint, box, mapping, shape

from .model import CASE_DIR, SCENARIOS, write_snapshot_file

ARCHIVE_URL = "https://pubs.usgs.gov/ds/0912/downloads/Shapefiles.zip"
ELEVATION_URL = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
PERMITS_URL = "https://gis.deq.wyo.gov/arcgis/rest/services/LQD_DATA/Permits/FeatureServer/2"
SENTINEL_ITEMS_URL = "https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items"
DEFAULT_BOUNDS = (-105.45, 44.115, -105.37, 44.175)
PROJECT_CRS = 26913
SEAM = "ANDERSON"
FEET_M = 0.3048
BLOCK_M = 400
BLOCK_SAMPLES_PER_SIDE = 4
RELIEF_LIMIT_M = 45
SUPPORT_M = 1200
HOLDOUT_M = 1200
DENSITY_T_M3 = 1.3


def download(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "Logos-Quarry-Research/1.0"})
    with urlopen(request, timeout=60) as response:
        return response.read()


def dataset(url: str, data: bytes) -> dict:
    return {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def permit_layer(bounds: tuple, district, to_wgs84) -> tuple[list[dict], dict]:
    query = {
        "f": "geojson",
        "where": "MINERAL = 'CO'",
        "geometry": ",".join(map(str, bounds)),
        "geometryType": "esriGeometryEnvelope",
        "spatialRel": "esriSpatialRelIntersects",
        "inSR": PROJECT_CRS,
        "outSR": 4326,
        "outFields": "PERMIT,MINE,COMPANY,PERMIT_STA,SHP_DATE",
        "orderByFields": "PERMIT",
    }
    url = f"{PERMITS_URL}/query?{urlencode(query)}"
    data = download(url)
    response = json.loads(data)
    if (response.get("type") != "FeatureCollection" or response.get("exceededTransferLimit")
            or (response.get("properties") or {}).get("exceededTransferLimit")):
        raise ValueError("WDEQ did not return a complete GeoJSON feature collection")
    to_project = Transformer.from_crs(4326, PROJECT_CRS, always_xy=True)
    permits = []
    for feature in response["features"]:
        geometry = make_valid(transform(shape(feature["geometry"]), to_project.transform, interleaved=False))
        clipped = geometry.intersection(district)
        if clipped.area <= 0:
            continue
        info = feature["properties"]
        date = info["SHP_DATE"]
        permits.append({
            "id": info["PERMIT"], "mine": info["MINE"], "company": info["COMPANY"], "status": info["PERMIT_STA"],
            "source_shape_date": datetime.fromtimestamp(date / 1000, UTC).date().isoformat() if date else None,
            "geometry": mapping(clipped),
            "geometry_wgs84": mapping(orient_polygons(transform(clipped, to_wgs84.transform, interleaved=False))),
        })
    source = {**dataset(url, data), "publication": "Wyoming DEQ Land Quality Division",
              "layer": PERMITS_URL, "scope": "Published active coal permit boundaries in Wyoming"}
    return sorted(permits, key=lambda permit: permit["id"]), source


def reader(archive: ZipFile, layer: str, geometry: bool = False):
    names = ("dbf", "shp", "shx") if geometry else ("dbf",)
    parts = {suffix: io.BytesIO(archive.read(f"Shapefiles/{layer}.{suffix}")) for suffix in names}
    return shapefile.Reader(encodingErrors="replace", **parts)


def projected_layer(archive: ZipFile, layer: str, district):
    crs = CRS.from_wkt(archive.read(f"Shapefiles/{layer}.prj").decode())
    project = Transformer.from_crs(crs, PROJECT_CRS, always_xy=True)
    geometries = []
    with reader(archive, layer, geometry=True) as shapes:
        for record in shapes.iterShapes():
            feature = make_valid(transform(shape(record.__geo_interface__), project.transform, interleaved=False))
            if feature.intersects(district):
                clipped = feature.intersection(district)
                if clipped.area > 0:
                    geometries.append(clipped)
    return union_all(geometries)


def merged_intervals(intervals):
    merged = []
    for top, bottom in sorted(intervals):
        if merged and top <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], bottom)
        else:
            merged.append([top, bottom])
    return merged


def observations(archive: ZipFile, bounds: tuple, to_wgs84) -> tuple[list[dict], list[dict]]:
    project = Transformer.from_crs(26713, PROJECT_CRS, always_xy=True)
    west, south, east, north = bounds
    collars = {}
    with reader(archive, "drill_holes") as holes:
        for row in holes.iterRecords(fields=["UNIQUE_ID", "HOLE_ID", "UTME_NAD27", "UTMN_NAD27",
                                             "ELEVATION", "DH_DEPTH", "TYPE", "DAT_SOURCE"]):
            if not row.UTME_NAD27 or not row.UTMN_NAD27:
                continue
            x, y = project.transform(row.UTME_NAD27, row.UTMN_NAD27)
            if west <= x < east and south <= y < north:
                collars[row.UNIQUE_ID] = (row, x, y)

    intervals = defaultdict(list)
    with reader(archive, "drill_hole_strat") as strata:
        for row in strata.iterRecords(fields=["UNIQUE_ID", "TOP_DEPTH", "BOT_DEPTH", "PRIME_LITH", "BED"]):
            if row.UNIQUE_ID not in collars or row.BED != SEAM or row.PRIME_LITH != "COAL":
                continue
            if row.TOP_DEPTH is not None and row.BOT_DEPTH is not None and 0 <= row.TOP_DEPTH < row.BOT_DEPTH:
                intervals[row.UNIQUE_ID].append((row.TOP_DEPTH, row.BOT_DEPTH))

    holes = []
    unused = []
    for uid, (row, x, y) in sorted(collars.items()):
        collar = {
            "id": uid, "name": row.HOLE_ID, "x": round(x - west, 2), "y": round(y - south, 2),
            "lonlat": [round(value, 7) for value in to_wgs84.transform(x, y)],
            "type": row.TYPE, "data_source": row.DAT_SOURCE,
            "depth_reference": "kelly_bushing_possible" if row.TYPE == "OIL&GAS" else "as_logged",
            "collar_m": round(row.ELEVATION * FEET_M, 2) if row.ELEVATION and row.ELEVATION > 0 else None,
            "logged_depth_m": round(row.DH_DEPTH * FEET_M, 3) if row.DH_DEPTH and row.DH_DEPTH > 0 else None,
        }
        if uid not in intervals:
            unused.append({**collar, "reason": "no_usable_anderson_interval"})
            continue
        merged = merged_intervals(intervals[uid])
        roof, floor_depth = merged[0][0], merged[-1][1]
        if row.DH_DEPTH and row.DH_DEPTH > 0 and floor_depth > row.DH_DEPTH:
            unused.append({**collar, "reason": "interval_below_logged_depth"})
            continue
        net = sum(bottom - top for top, bottom in merged)
        holes.append({
            **collar,
            "roof_m": round(roof * FEET_M, 3), "floor_m": round(floor_depth * FEET_M, 3),
            "coal_m": round(net * FEET_M, 3), "parting_m": round((floor_depth - roof - net) * FEET_M, 3),
            "coal_intervals_m": [[round(depth * FEET_M, 3) for depth in interval] for interval in merged],
        })
    return holes, unused


def estimate(point, samples, values) -> tuple[np.ndarray, float]:
    dist = np.linalg.norm(samples - point, axis=1)
    closest = np.argsort(dist, kind="stable")[:8]
    weights = 1 / np.maximum(dist[closest], 20) ** 2
    return np.average(values[closest], weights=weights, axis=0), float(dist[closest[0]])


def validation_row(index, train, holes, samples, values) -> dict:
    point = samples[index]
    fitted, distance = estimate(point, samples[train], values[train])
    nearest = values[train][np.argmin(np.linalg.norm(samples[train] - point, axis=1))]
    return {
        "id": holes[index]["id"], "observed_m": values[index].tolist(), "predicted_m": fitted.round(3).tolist(),
        "error_m": (fitted - values[index]).round(3).tolist(),
        "nearest_error_m": (nearest - values[index]).round(3).tolist(), "nearest_training_m": round(distance, 1),
    }


def validate(holes, samples, values) -> dict:
    groups = np.floor(samples / HOLDOUT_M).astype(int)
    spatial = []
    coal_tests = np.array([hole["type"] == "COAL TEST" for hole in holes])
    source_checks = []
    for index in range(len(samples)):
        train = np.any(groups != groups[index], axis=1)
        if np.count_nonzero(train) >= 8:
            spatial.append(validation_row(index, train, holes, samples, values))
        if coal_tests[index] and np.count_nonzero(~coal_tests) >= 8:
            source_checks.append(validation_row(index, ~coal_tests, holes, samples, values))
    if len(spatial) < 12:
        raise ValueError("Too few spatially held-out observations to estimate sensitivity")
    errors = np.array([row["error_m"] for row in spatial])
    mae_nearest = np.abs([row["nearest_error_m"] for row in spatial]).mean(axis=0)
    p80 = np.quantile(np.abs(errors), .8, axis=0).round(3).tolist()
    adverse = [max(value, max((abs(row["error_m"][i]) for row in source_checks), default=0))
               for i, value in enumerate(p80)]
    return {"holdout_grid_m": HOLDOUT_M, "samples": len(spatial),
            "mae_m": np.abs(errors).mean(axis=0).round(3).tolist(),
            "mae_nearest_m": mae_nearest.round(3).tolist(), "bias_m": errors.mean(axis=0).round(3).tolist(),
            "p80_error_m": p80, "adverse_error_m": adverse,
            "spatial_holdouts": spatial, "coal_test_holdouts": source_checks}


def terrain_grid(bounds: tuple, cols: int, rows: int) -> tuple[np.ndarray, dict]:
    endpoint = ELEVATION_URL + "?" + urlencode({
        "bbox": ",".join(map(str, bounds)), "bboxSR": PROJECT_CRS, "imageSR": PROJECT_CRS,
        "size": f"{cols * 12},{rows * 12}", "format": "tiff", "pixelType": "F32", "f": "image",
        "adjustAspectRatio": "false",
    })
    data = download(endpoint)
    with MemoryFile(data) as memory, memory.open() as raster:
        if (raster.crs.to_epsg() != PROJECT_CRS or raster.shape != (rows * 12, cols * 12)
                or not np.allclose(raster.bounds, bounds, atol=0.05, rtol=0)):
            raise ValueError("3DEP returned an unexpected CRS, extent or grid")
        elevations = raster.read(1, masked=True).astype(float).filled(np.nan)[::-1].copy()
    if not np.isfinite(elevations).all():
        raise ValueError("3DEP returned missing elevations within the pilot district")
    return elevations, dataset(endpoint, data)


def sentinel_crop(bounds: tuple, url: str, spacing_m: int) -> np.ndarray:
    cols = (bounds[2] - bounds[0]) // spacing_m
    rows = (bounds[3] - bounds[1]) // spacing_m
    affine = from_bounds(*bounds, cols, rows)
    with open_raster(url) as source, WarpedVRT(
        source, crs=f"EPSG:{PROJECT_CRS}", transform=affine, height=rows, width=cols, resampling=Resampling.nearest,
    ) as cropped:
        return cropped.read()


def sentinel_imagery(bounds: tuple, item_id: str) -> tuple[dict, dict[str, bytes]]:
    item_url = f"{SENTINEL_ITEMS_URL}/{quote(item_id, safe='')}"
    raw = download(item_url)
    item = json.loads(raw)
    if item.get("collection") != "sentinel-2-l2a" or item.get("id") != item_id:
        raise ValueError("The catalog did not return the requested Sentinel-2 L2A item")
    rgb = item["assets"]["visual"]["href"]
    scl = item["assets"]["scl"]["href"]
    with Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="20", GDAL_HTTP_MAX_RETRY="1"):
        classification = sentinel_crop(bounds, scl, 20)[0]
        if np.any(classification == 0):
            raise ValueError("Sentinel scene does not fully cover the study area. Choose another scene.")
        photo = sentinel_crop(bounds, rgb, 10)
    if photo.shape[0] != 3 or photo.dtype != np.uint8:
        raise ValueError("Expected the Sentinel RGB 8-bit visual product")
    clear = np.isin(classification, [4, 5, 6]).mean()
    with MemoryFile() as geotiff, MemoryFile() as preview:
        _, rows, cols = photo.shape
        with geotiff.open(
            driver="GTiff", count=3, height=rows, width=cols, dtype="uint8", photometric="RGB", compress="deflate",
            crs=f"EPSG:{PROJECT_CRS}", transform=from_bounds(*bounds, cols, rows),
        ) as image:
            image.write(photo)
        with preview.open(driver="JPEG", count=3, height=rows, width=cols, dtype="uint8", quality=86) as image:
            image.write(photo)
        files = {"sentinel.tif": geotiff.read(), "sentinel.jpg": preview.read()}
    info = {
        **dataset(item_url, raw), "publication": "Copernicus Sentinel-2 L2A · Earth Search",
        "item": item_id, "acquired_at": item["properties"]["datetime"], "pixel_m": 10,
        "clear_ground_fraction": round(float(clear), 5), "visual_url": rgb, "classification_url": scl,
        "files": {},
    }
    for name, data in files.items():
        digest = hashlib.sha256(data).hexdigest()
        info["files"][name] = {"file": f"sentinel-{digest[:16]}{Path(name).suffix}", "sha256": digest, "bytes": len(data)}
    return info, files


def local_disturbance(source: Path, surveyed_on: date, district) -> tuple[object, dict]:
    raw = source.read_bytes()
    collection = json.loads(raw)
    features = collection.get("features")
    if (collection.get("type") != "FeatureCollection" or not isinstance(features, list)
            or not features or collection.get("crs") is not None):
        raise ValueError("Supply a nonempty RFC 7946 GeoJSON FeatureCollection in WGS84")
    to_project = Transformer.from_crs(4326, PROJECT_CRS, always_xy=True)
    polygons = []
    for feature in features:
        geometry = shape(feature["geometry"])
        if (geometry.geom_type not in ("Polygon", "MultiPolygon") or geometry.is_empty
                or not geometry.is_valid
                or not box(-180, -90, 180, 90).covers(geometry)):
            raise ValueError("The surveyed disturbance layer needs valid WGS84 polygons")
        polygons.append(transform(geometry, to_project.transform, interleaved=False))
    layer = union_all(polygons).intersection(district)
    if not np.isfinite(layer.bounds).all() or layer.area <= 0:
        raise ValueError("No surveyed disturbance polygon intersects the study area")
    meta = {"file": source.name, "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw), "surveyed_on": surveyed_on.isoformat()}
    return layer, meta


def make_blocks(bounds, cols, rows, holes, terrain, masks, permits, to_wgs84) -> tuple[list[dict], dict]:
    samples = np.array([(hole["x"], hole["y"]) for hole in holes])
    values = np.array([(hole["roof_m"], hole["coal_m"], hole["parting_m"]) for hole in holes])
    hull = MultiPoint(samples).convex_hull
    quality = validate(holes, samples, values)
    direction = np.array([1, -1, 1])
    adjustments = (-direction * quality["p80_error_m"], np.zeros(3), direction * quality["adverse_error_m"])
    offsets = (np.arange(BLOCK_SAMPLES_PER_SIDE) + .5) * BLOCK_M / BLOCK_SAMPLES_PER_SIDE
    sample_offsets = np.array([(east, north) for east in offsets for north in offsets])
    block_area = BLOCK_M**2
    blocks = []
    for row in range(rows):
        for col in range(cols):
            x, y = col * BLOCK_M, row * BLOCK_M
            center = (x + BLOCK_M / 2, y + BLOCK_M / 2)
            zone = box(x + bounds[0], y + bounds[1], x + bounds[0] + BLOCK_M, y + bounds[1] + BLOCK_M)
            local_zone = box(x, y, x + BLOCK_M, y + BLOCK_M)
            estimates = [estimate(point, samples, values) for point in sample_offsets + [x, y]]
            predictions = np.array([value for value, _ in estimates])
            max_distance = max(distance for _, distance in estimates)
            distances = np.linalg.norm(samples - center, axis=1)
            nearest = np.argsort(distances, kind="stable")[:3]
            patch = terrain[row * 12:(row + 1) * 12, col * 12:(col + 1) * 12]
            relief = float(np.ptp(patch))
            exclusions = []
            if not hull.covers(local_zone) or max_distance > SUPPORT_M:
                exclusions.append("support")
            exclusions.extend(reason for reason, mask in masks.items() if mask.intersection(zone).area > 1)
            if relief > RELIEF_LIMIT_M:
                exclusions.append("relief")
            permit_hits = []
            for permit, geometry in permits:
                overlap = geometry.intersection(zone).area
                if overlap > 1:
                    permit_hits.append({"id": permit["id"], "overlap_m2": round(overlap, 1)})
            scenario_rows = []
            for adjustment in adjustments:
                depth_m, coal_m, parting_m = np.maximum(0, predictions + adjustment).mean(axis=0)
                scenario_rows.append({
                    "roof_m": round(depth_m, 2), "coal_m": round(coal_m, 2), "parting_m": round(parting_m, 2),
                    "coal_t": round(coal_m * block_area * DENSITY_T_M3),
                    "rock_m3": round((depth_m + parting_m) * block_area),
                })
            blocks.append({
                "id": row * cols + col, "row": row, "col": col, "x": x, "y": y,
                "lonlat": [round(value, 7) for value in to_wgs84.transform(center[0] + bounds[0],
                                                                          center[1] + bounds[1])],
                "relief_m": round(relief, 2), "nearest_m": round(float(distances[nearest[0]]), 1),
                "support_max_m": round(max_distance, 1), "exclusions": exclusions, "permits": permit_hits,
                "nearby_wells": [{"id": holes[index]["id"], "distance_m": round(float(distances[index]), 1)}
                                 for index in nearest],
                "scenarios": scenario_rows,
            })
    return blocks, quality


def build_case(bounds: tuple, archive_bytes: bytes, disturbance: tuple[Path, date] | None = None,
               sentinel_item: str | None = None) -> tuple[dict, dict[str, bytes]]:
    project = Transformer.from_crs(4326, PROJECT_CRS, always_xy=True)
    x0, y0, x1, y1 = project.transform_bounds(*bounds)
    bounds = (floor(x0 / BLOCK_M) * BLOCK_M, floor(y0 / BLOCK_M) * BLOCK_M,
              ceil(x1 / BLOCK_M) * BLOCK_M, ceil(y1 / BLOCK_M) * BLOCK_M)
    cols = (bounds[2] - bounds[0]) // BLOCK_M
    rows = (bounds[3] - bounds[1]) // BLOCK_M
    if not (4 <= cols <= 32 and 4 <= rows <= 32):
        raise ValueError("Choose a local study area between 4 and 32 cells per side")
    district = box(*bounds)
    to_wgs84 = Transformer.from_crs(PROJECT_CRS, 4326, always_xy=True)
    with ZipFile(io.BytesIO(archive_bytes)) as archive:
        holes, unused = observations(archive, bounds, to_wgs84)
        if len(holes) < 20:
            raise ValueError("The area needs at least 20 Anderson seam observations")
        mined = projected_layer(archive, "prb_prev_mine", district)
        restricted = projected_layer(archive, "prb_restric", district)
    terrain, terrain_source = terrain_grid(bounds, cols, rows)
    permits, permit_source = permit_layer(bounds, district, to_wgs84)
    masks = {"mined": mined, "historical_restriction": restricted}
    sources = {
        "geology": {**dataset(ARCHIVE_URL, archive_bytes), "publication": "USGS Data Series 912 / 713",
                    "observations": "drill_holes and drill_hole_strat", "masks": "prb_prev_mine and prb_restric",
                    "historical_extent": "2013-12"},
        "terrain": {**terrain_source, "publication": "USGS 3DEP National Map", "elevation_unit": "m"},
        "permits": permit_source,
    }
    current = GeometryCollection()
    if disturbance is not None:
        current, sources["surveyed_disturbance"] = local_disturbance(*disturbance, district)
        masks["surveyed_disturbance"] = current
    files = {}
    if sentinel_item is not None:
        sources["sentinel"], files = sentinel_imagery(bounds, sentinel_item)
    blocks, quality = make_blocks(
        bounds, cols, rows, holes, terrain, masks, [(permit, shape(permit["geometry"])) for permit in permits], to_wgs84,
    )
    grid_wgs84 = [
        [[round(value, 7) for value in to_wgs84.transform(bounds[0] + col * BLOCK_M, bounds[1] + row * BLOCK_M)]
         for col in range(cols + 1)] for row in range(rows + 1)
    ]
    case = {
        "name": "Gillette · Powder River Basin", "seam": SEAM, "crs": f"EPSG:{PROJECT_CRS}",
        "bounds": bounds, "cols": cols, "rows": rows, "block_m": BLOCK_M, "sources": sources,
        "observations": holes, "unused_collars": unused, "collar_count": len(holes) + len(unused),
        "validation": quality, "blocks": blocks, "grid_wgs84": grid_wgs84, "permits": permits,
        "scenarios": [name for name, _ in SCENARIOS], "density_t_m3": DENSITY_T_M3,
        "support_m": SUPPORT_M, "relief_limit_m": RELIEF_LIMIT_M, "samples_per_block": BLOCK_SAMPLES_PER_SIDE**2,
        "terrain": terrain[1::2, 1::2].round(1).tolist(),
        "historical_mined": mapping(mined.simplify(8)), "historical_restrictions": mapping(restricted.simplify(8)),
        "surveyed_disturbance": mapping(current),
        "masks_wgs84": {reason: mapping(orient_polygons(transform(mask, to_wgs84.transform, interleaved=False)))
                        for reason, mask in masks.items() if not mask.is_empty},
    }
    signature = hashlib.sha256(json.dumps(case, sort_keys=True, allow_nan=False).encode()).hexdigest()[:16]
    return {"revision": f"prb-{signature}", "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"), **case}, files


def main() -> None:
    parser = argparse.ArgumentParser(description="Snapshot USGS coal observations and live 3DEP terrain.")
    parser.add_argument("--bbox", nargs=4, type=float, default=DEFAULT_BOUNDS, metavar=("W", "S", "E", "N"))
    parser.add_argument("--archive", type=Path, help="Reuse a downloaded copy of the official DS 912 shapefile ZIP.")
    parser.add_argument("--surveyed-disturbance", type=Path, help="WGS84 GeoJSON polygons of surveyed disturbance.")
    parser.add_argument("--surveyed-on", type=date.fromisoformat, help="Survey date for the disturbance layer.")
    parser.add_argument("--sentinel-item", help="Earth Search Sentinel-2 L2A item ID covering the study area.")
    parser.add_argument("--output", type=Path, default=CASE_DIR)
    args = parser.parse_args()
    if bool(args.surveyed_disturbance) != bool(args.surveyed_on):
        parser.error("--surveyed-disturbance and --surveyed-on must be provided together")
    disturbance = (args.surveyed_disturbance, args.surveyed_on) if args.surveyed_disturbance else None
    archive = args.archive.read_bytes() if args.archive else download(ARCHIVE_URL)
    case, files = build_case(tuple(args.bbox), archive, disturbance, args.sentinel_item)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        write_snapshot_file(args.output / case["sources"]["sentinel"]["files"][name]["file"], data)
    write_snapshot_file(
        args.output / "case.json", json.dumps(case, separators=(",", ":"), allow_nan=False).encode("utf-8"),
    )
    print(f"{case['revision']}: {len(case['observations'])} Anderson wells, "
          f"{sum(not block['exclusions'] for block in case['blocks'])} candidate blocks")


if __name__ == "__main__":
    main()
