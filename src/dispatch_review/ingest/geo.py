"""Convert the TLC taxi-zone shapefile (EPSG:2263) to a simplified WGS84 GeoJSON + centroids.

Needs the optional `geo` extras (pyshp, pyproj, shapely). The outputs are small and
committed to the data snapshot, so the app never needs these libraries.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path


def shapefile_to_geojson(zip_path: Path, out_geojson: Path, out_centroids: Path,
                         tolerance_ft: float = 60.0) -> int:
    import numpy as np
    import shapefile  # pyshp
    import shapely
    from pyproj import Transformer
    from shapely.geometry import mapping, shape

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        base = next(n[:-4] for n in names if n.lower().endswith(".shp"))
        reader = shapefile.Reader(shp=io.BytesIO(zf.read(base + ".shp")),
                                  shx=io.BytesIO(zf.read(base + ".shx")),
                                  dbf=io.BytesIO(zf.read(base + ".dbf")))
    proj = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True)

    def transform(fn, geom):
        return shapely.transform(geom, lambda xy: np.column_stack(fn(xy[:, 0], xy[:, 1])))
    to_wgs = proj.transform
    fields = [f[0] for f in reader.fields[1:]]
    features, centroids = [], []
    for rec in reader.shapeRecords():
        props = dict(zip(fields, rec.record))
        geom = shape(rec.shape.__geo_interface__).buffer(0)
        simple = geom.simplify(tolerance_ft, preserve_topology=True)
        wgs = transform(to_wgs, simple)
        cen = transform(to_wgs, geom.representative_point())
        raw_id = props.get("LocationID") or props.get("OBJECTID")
        if raw_id is None:
            raise ValueError("zone shape without LocationID or OBJECTID")
        loc = int(raw_id)
        features.append({"type": "Feature", "id": loc,
                         "properties": {"LocationID": loc, "zone": props.get("zone"),
                                        "borough": props.get("borough")},
                         "geometry": mapping(wgs)})
        centroids.append({"LocationID": loc, "lon": round(cen.x, 6), "lat": round(cen.y, 6),
                          "area_sq_mi": round(geom.area / 27_878_400, 4)})
    out_geojson.write_text(json.dumps({"type": "FeatureCollection", "features": features},
                                      separators=(",", ":")))
    import csv
    with open(out_centroids, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["LocationID", "lon", "lat", "area_sq_mi"])
        w.writeheader()
        # a few LocationIDs appear as multiple polygons in the shapefile: keep the largest
        best: dict[int, dict] = {}
        for c in centroids:
            if c["LocationID"] not in best or c["area_sq_mi"] > best[c["LocationID"]]["area_sq_mi"]:
                best[c["LocationID"]] = c
        for c in sorted(best.values(), key=lambda r: r["LocationID"]):
            w.writerow(c)
    return len(features)
