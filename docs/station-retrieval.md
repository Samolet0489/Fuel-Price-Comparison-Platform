# Routing and station data

OSRM serves the driving graph built from a pinned Geofabrik Austria extract. The worker uses a separate Austrian boundary polygon to check endpoints, snapped waypoints and the full route. It reads station locations from `data/osrm/stations.json` and serves them at `GET /stations`.

The catalogue contains public locations inside Austria explicitly tagged for diesel or petrol 95 and `24/7` opening. These tags describe the OSM snapshot. The map timestamp identifies its age. Map data is from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

## Prepare or refresh

- For a new installation, run `uv run --frozen python -m scripts.prepare_osrm` with Docker running. Routing files and source hashes are stored under `data/osrm`.
- With the PBF and boundary already present, run `uv run --frozen python -m scripts.prepare_stations` to rebuild only the catalogue.
- Inspect candidates for the example trip with `uv run --frozen python -m scripts.check_live_stations --full-range`. This checks catalogue coverage. The planner verifies road reachability separately.

The default lookup reads the local file. For an explicit online diagnostic, use `--source overpass` with the station check. [Preparation script](../scripts/prepare_osrm.py) · [Station extraction](../scripts/extract_stations.py)
