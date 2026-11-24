import argparse
import hashlib
import json
from datetime import UTC, datetime
from math import ceil, floor
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from pyproj import Transformer
from rasterio.io import MemoryFile
from shapely import contains_xy, make_valid, transform
from shapely.geometry import Polygon, box, shape

WFS = "https://kartta.hel.fi/ws/geoserver/avoindata/wfs"
WCS = "https://kartta.hel.fi/ws/geoserver/avoindata/wcs"
WMS = "https://kartta.hel.fi/ws/geoserver/avoindata/wms"
BUILDINGS = "avoindata:Rakennukset_alue_rekisteritiedot"
ELEVATION = "avoindata:Korkeusmalli_2021_1m"
BASEMAP = "avoindata:PKS_opaskartta_2m_harmaa"
CASE_DIR = Path(__file__).resolve().parent / "case"
DEFAULT_BOUNDS = (24.910, 60.152, 24.932, 60.163)
CELL_M = 10
MAP_CONTEXT_M = 450
CITY_CRS = "EPSG:3879"
ATTRIBUTION = "City of Helsinki · CC BY 4.0"


def fetch(url: str, parameters: dict) -> tuple[bytes, dict]:
    request_url = url + "?" + urlencode(parameters)
    request = Request(request_url, headers={"User-Agent": "Logos-Radio-Research/1.0"})
    with urlopen(request, timeout=40) as response:
        payload = response.read()
    return payload, {"url": request_url, "sha256": hashlib.sha256(payload).hexdigest()}


def polygons(geometry):
    if isinstance(geometry, Polygon):
        yield geometry
    elif hasattr(geometry, "geoms"):
        for part in geometry.geoms:
            yield from polygons(part)


def site_pool(buildings: list[dict], limit: int = 60) -> list[int]:
    eligible = [idx for idx, b in enumerate(buildings) if b["floors"] and b["area"] >= 200]
    if len(eligible) < 6:
        raise ValueError("Too few buildings have the recorded floors and footprint areas required for the pilot")
    # Pick tall roofs with spatial separation so the pool represents the full area.
    points = np.array([buildings[idx]["point"] for idx in eligible])
    heights = np.array([buildings[idx]["height"] for idx in eligible])
    separation = np.full(len(eligible), 600.0)
    available = np.ones(len(eligible), dtype=bool)
    selected = []
    for _ in range(min(limit, len(eligible))):
        score = np.where(available, np.minimum(separation, 600) + heights * 4, -np.inf)
        best = int(np.argmax(score))
        selected.append(eligible[best])
        available[best] = False
        separation = np.minimum(separation, np.linalg.norm(points - points[best], axis=1))
    return selected


def build_case(bounds: tuple, output: Path, name: str, candidate_count: int = 60) -> dict:
    project = Transformer.from_crs("EPSG:4326", CITY_CRS, always_xy=True)
    min_x, min_y, max_x, max_y = project.transform_bounds(*bounds)
    min_x, min_y = [floor(value / CELL_M) * CELL_M for value in (min_x, min_y)]
    max_x, max_y = [ceil(value / CELL_M) * CELL_M for value in (max_x, max_y)]
    width, height = (max_x - min_x) // CELL_M, (max_y - min_y) // CELL_M
    if not (4 <= width <= 300 and 4 <= height <= 300):
        raise ValueError("The pilot accepts a district up to 3 km by 3 km")
    reverse = Transformer.from_crs(CITY_CRS, "EPSG:4326", always_xy=True)
    query_bounds = reverse.transform_bounds(min_x, min_y, max_x, max_y)
    raw, buildings_source = fetch(WFS, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": BUILDINGS,
        "srsName": "EPSG:4326", "outputFormat": "application/json", "count": "5000",
        "bbox": ",".join(map(str, (*query_bounds, "urn:ogc:def:crs:OGC:1.3:CRS84"))),
    })
    source = json.loads(raw)
    if len(source["features"]) != source["numberMatched"]:
        raise ValueError("The building response was incomplete")
    bbox = ",".join(map(str, (min_x, min_y, max_x, max_y)))
    dem, dem_source = fetch(WCS, {
        "service": "WCS", "version": "1.0.0", "request": "GetCoverage", "coverage": ELEVATION,
        "crs": CITY_CRS, "bbox": bbox, "width": width, "height": height, "format": "GeoTIFF",
    })
    with MemoryFile(dem) as memory, memory.open() as raster:
        if raster.crs.to_epsg() != 3879 or raster.shape != (height, width) or not np.allclose(
            raster.bounds, [min_x, min_y, max_x, max_y], rtol=0, atol=0.01,
        ):
            raise ValueError(f"Unexpected elevation grid: {raster.crs}, {raster.shape}, {raster.bounds}")
        terrain = raster.read(1, masked=True).astype(float).filled(np.nan)[::-1].copy()
    water_cells = int(np.count_nonzero(~np.isfinite(terrain)))
    terrain = np.nan_to_num(terrain)
    context_bbox = (min_x - MAP_CONTEXT_M, min_y - MAP_CONTEXT_M, max_x + MAP_CONTEXT_M, max_y + MAP_CONTEXT_M)
    map_width = context_bbox[2] - context_bbox[0]
    map_height = context_bbox[3] - context_bbox[1]
    density = min(0.8, 1700 / max(map_width, map_height))
    backdrop, map_source = fetch(WMS, {
        "service": "WMS", "version": "1.1.1", "request": "GetMap", "layers": BASEMAP,
        "srs": CITY_CRS, "bbox": ",".join(map(str, context_bbox)),
        "width": round(map_width * density), "height": round(map_height * density), "format": "image/png",
    })
    if not backdrop.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The basemap response was not a PNG image")

    buildings = []
    obstacle = np.zeros_like(terrain)
    owner = np.full(terrain.shape, -1, dtype=np.int32)
    district = box(min_x, min_y, max_x, max_y)
    for feature in sorted(source["features"], key=lambda item: item["id"]):
        prop = feature["properties"]
        if not feature["geometry"] or prop["tila_koodi"] != 2:
            continue
        geo = make_valid(transform(shape(feature["geometry"]), project.transform, interleaved=False))
        if not district.covers(geo.representative_point()) or geo.area < 20:
            continue
        local = transform(geo, lambda coords: coords - [min_x, min_y])
        floor_count = prop.get("i_kerrlkm")
        floors = int(floor_count) if floor_count and floor_count > 0 else None
        roof = 3.1 * (floors or 3)
        point = local.representative_point()
        lon, lat = reverse.transform(point.x + min_x, point.y + min_y)
        rings = []
        for poly in polygons(local.simplify(0.8)):
            rings.append([[[round(x, 1), round(y, 1)] for x, y in ring.coords]
                          for ring in (poly.exterior, *poly.interiors)])
        if not rings:
            continue
        idx = len(buildings)
        buildings.append({
            "id": feature["id"], "point": [round(point.x, 2), round(point.y, 2)],
            "coordinates": [round(lon, 7), round(lat, 7)],
            "address": " ".join(str(prop[key]) for key in ("katunimi_suomi", "osoitenumero") if prop.get(key)),
            "floors": floors, "height": round(roof, 1), "area": round(local.area), "rings": rings,
        })
        x0, y0, x1, y1 = local.bounds
        c0, r0 = max(0, floor(x0 / CELL_M)), max(0, floor(y0 / CELL_M))
        c1, r1 = min(width, ceil(x1 / CELL_M)), min(height, ceil(y1 / CELL_M))
        cols, rows = np.meshgrid(np.arange(c0, c1), np.arange(r0, r1))
        inside = contains_xy(local, (cols + 0.5) * CELL_M, (rows + 0.5) * CELL_M)
        higher = inside & (obstacle[rows, cols] < roof)
        obstacle[rows[higher], cols[higher]] = roof
        owner[rows[higher], cols[higher]] = idx

    sources = {
        "buildings": {**buildings_source, "layer": BUILDINGS, "credit": ATTRIBUTION},
        "terrain": {**dem_source, "layer": ELEVATION, "credit": ATTRIBUTION},
        "basemap": {**map_source, "layer": BASEMAP, "credit": ATTRIBUTION},
    }
    candidates = site_pool(buildings, candidate_count)
    identity = {"sources": sources, "name": name, "grid_m": CELL_M, "buildings": buildings, "candidates": candidates}
    revision = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
    case = {
        "revision": "helsinki-" + revision, "name": name,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "bounds": [min_x, min_y, max_x, max_y], "cell_m": CELL_M, "crs": CITY_CRS,
        "map_bounds_m": [-MAP_CONTEXT_M, -MAP_CONTEXT_M, max_x - min_x + MAP_CONTEXT_M, max_y - min_y + MAP_CONTEXT_M],
        "sources": sources, "buildings": buildings, "candidate_indices": candidates,
        "terrain": terrain.round(2).tolist(), "obstacle": obstacle.round(1).tolist(), "owner": owner.tolist(),
        "terrain_missing_cells": water_cells,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "basemap.png").write_bytes(backdrop)
    (output / "case.json").write_text(json.dumps(case, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return case


def main() -> None:
    parser = argparse.ArgumentParser(description="Snapshot Helsinki public geodata for the radio planner.")
    parser.add_argument("--bbox", nargs=4, type=float, default=DEFAULT_BOUNDS, metavar=("W", "S", "E", "N"))
    parser.add_argument("--output", type=Path, default=CASE_DIR)
    parser.add_argument("--name", help="Display name for the selected district.")
    parser.add_argument("--candidates", type=int, choices=range(6, 121), default=60, metavar="6..120")
    args = parser.parse_args()
    name = args.name or ("Яткасаари" if args.bbox == DEFAULT_BOUNDS else "Хельсинки")
    case = build_case(tuple(args.bbox), args.output, name, args.candidates)
    print(f"{case['revision']}: {len(case['buildings'])} buildings, {len(case['candidate_indices'])} sites")


if __name__ == "__main__":
    main()
