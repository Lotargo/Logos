import csv
import io
import json
from zipfile import ZIP_DEFLATED, ZipFile

from ..contract import QuarryResult

METRICS = ("roof_m", "coal_m", "parting_m")


def feature(geometry: dict, properties: dict) -> dict:
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def collection(features: list[dict]) -> dict:
    return {"type": "FeatureCollection", "features": features}


def block_feature(case: dict, block: dict, selected: set[int]) -> dict:
    row, col = block["row"], block["col"]
    grid = case["grid_wgs84"]
    corners = [grid[row][col], grid[row][col + 1], grid[row + 1][col + 1], grid[row + 1][col]]
    lon, lat = block["lonlat"]
    mask_hits = ", ".join(block["exclusions"])
    props = {
        "block_id": block["id"], "block_label": block["id"] + 1,
        "center_lon": lon, "center_lat": lat,
        "center_easting_m": case["bounds"][0] + block["x"] + case["block_m"] / 2,
        "center_northing_m": case["bounds"][1] + block["y"] + case["block_m"] / 2,
        "eligible": not block["exclusions"], "exclusions": mask_hits,
        "selected": block["id"] in selected, "relief_m": block["relief_m"],
        "nearest_m": block["nearest_m"], "support_max_m": block["support_max_m"],
        "permit_ids": ", ".join(hit["id"] for hit in block["permits"]),
        "permit_overlap_m2": json.dumps({hit["id"]: hit["overlap_m2"] for hit in block["permits"]}),
        "nearest_well_ids": ", ".join(str(well["id"]) for well in block["nearby_wells"]),
    }
    for name, scenario in zip(case["scenarios"], block["scenarios"], strict=True):
        for key, value in scenario.items():
            props[f"{name}_{key}"] = value
    return feature({"type": "Polygon", "coordinates": [[*corners, corners[0]]]}, props)


def well_feature(well: dict) -> dict:
    props = {key: value for key, value in well.items() if key not in {"lonlat", "x", "y", "coal_intervals_m"}}
    props["used_in_model"] = "reason" not in props
    props["coal_intervals_m"] = json.dumps(well["coal_intervals_m"]) if props["used_in_model"] else None
    return feature({"type": "Point", "coordinates": well["lonlat"]}, props)


def holdout_csv(validation: dict) -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    columns = [f"{group}_{metric}" for group in ("observed", "predicted", "error", "nearest_error") for metric in METRICS]
    writer.writerow(["check", "well_id", "nearest_training_m", *columns])
    for name, key in (("spatial", "spatial_holdouts"), ("coal_test_source", "coal_test_holdouts")):
        for item in validation[key]:
            writer.writerow([name, item["id"], item["nearest_training_m"], *item["observed_m"], *item["predicted_m"],
                             *item["error_m"], *item["nearest_error_m"]])
    return stream.getvalue()


def field_package(case: dict, result: QuarryResult, method: str, task_id: str | None,
                  imagery: dict[str, bytes]) -> bytes:
    selected = set(getattr(result, method).blocks)
    blocks = [block_feature(case, block, selected) for block in case["blocks"]]
    validation = {key: value for key, value in case["validation"].items() if not key.endswith("_holdouts")}
    manifest = {
        "case_revision": case["revision"], "retrieved_at": case["retrieved_at"], "seam": case["seam"],
        "purpose": "desk_study_field_verification",
        "analysis_crs": case["crs"], "geojson_coordinates": "WGS84 longitude, latitude",
        "grid_step_m": case["block_m"], "samples_per_block": case["samples_per_block"],
        "assumed_density_t_m3": case["density_t_m3"], "selected_method": method,
        "task_id": task_id, "result": result.model_dump(mode="json"),
        "validation": validation, "sources": case["sources"],
        "field_checks": ["mapped_extraction_extent", "ground_reference_and_seam_intervals", "coal_assays",
                         "density_and_recovery", "site_access_and_geotechnical_inputs"],
    }
    layers = {
        "blocks.geojson": collection(blocks),
        "selected.geojson": collection([block for block in blocks if block["properties"]["selected"]]),
        "wells.geojson": collection([well_feature(well) for well in case["observations"] + case["unused_collars"]]),
        "permits.geojson": collection([
            feature(permit["geometry_wgs84"], {key: value for key, value in permit.items()
                                              if key not in {"geometry", "geometry_wgs84"}})
            for permit in case["permits"]
        ]),
        "exclusions.geojson": collection([
            feature(geometry, {"reason": reason}) for reason, geometry in case["masks_wgs84"].items()
        ]),
    }
    guide = """# Проверка участков пласта Anderson

Откройте `selected.geojson` и `wells.geojson` в QGIS. Первый слой показывает блоки выбранного расчёта.
Второй содержит журналы скважин с идентификаторами USGS. Поле `used_in_model` отмечает записи,
в которых найден пригодный интервал Anderson. `blocks.geojson` содержит всю сетку и причины отклонения.
Координаты в GeoJSON записаны в WGS84 (долгота, широта). Площади и расстояния рассчитаны в NAD83 / UTM 13N.

`permits.geojson` содержит опубликованные контуры разрешений WDEQ. `source_shape_date` относится к
полигону в реестре. Пересечение разрешения показывает, чьи исходные материалы следует сверить.
`exclusions.geojson` содержит архивную выемку и ограничения USGS, а при наличии и контур фактической
выемки из переданной съёмки. Файл `manifest.json` хранит источники, контрольные суммы и параметры расчёта.

`holdouts.csv` сопоставляет измеренные и предсказанные глубины и мощности в метрах.
`spatial` исключает пространственную ячейку проверяемой скважины. `coal_test_source` проверяет
угольные разведочные скважины, оставив в подгонке журналы прочих типов. Ошибка равна прогнозу минус наблюдение.
Глубина отсчитана по журналам. В нефтегазовых записях репером могла служить втулка ротора буровой установки.

Центры выбраны для навигации по данным. Для точки полевого обследования нужно уточнить доступ
и координаты по съёмке. Тоннаж относится к углю в пласте при допущенной плотности, а сценарии
показывают чувствительность к ошибкам модели. Подтверждение остатка требует свежей съёмки выемки,
сверки опорных интервалов, проб качества и измерений плотности.
"""
    if "sentinel.tif" in imagery:
        guide += """
`sentinel.tif` содержит цветной снимок в NAD83 / UTM 13N с шагом 10 м.
Снимок помогает просмотреть состояние поверхности. Дата съёмки и ссылка на продукт указаны в манифесте.
Contains modified Copernicus Sentinel-2 data.
"""
    out = io.BytesIO()
    with ZipFile(out, "w", compression=ZIP_DEFLATED) as archive:
        for name, layer in {**layers, "manifest.json": manifest}.items():
            archive.writestr(name, json.dumps(layer, ensure_ascii=False, separators=(",", ":"), allow_nan=False))
        archive.writestr("holdouts.csv", holdout_csv(case["validation"]))
        archive.writestr("README.md", guide)
        if "sentinel.tif" in imagery:
            archive.writestr("sentinel.tif", imagery["sentinel.tif"])
    return out.getvalue()
