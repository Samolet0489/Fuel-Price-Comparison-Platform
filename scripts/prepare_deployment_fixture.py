"""Build a tiny synthetic routing graph for the Kubernetes deployment check."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "deployment"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path, help="directory for generated routing files")
    output = parser.parse_args().output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE / "austria.osm.xml", output / "austria.osm")
    for filename in ("austria-boundary.geojson", "stations.json"):
        shutil.copyfile(FIXTURE / filename, output / filename)

    configuration = subprocess.run(
        ["docker", "compose", "config", "--format", "json"], cwd=ROOT, check=True, capture_output=True, text=True,
    )
    image = json.loads(configuration.stdout)["services"]["osrm"]["image"]
    for command in (
        ["osrm-extract", "--threads", "2", "-p", "/opt/car.lua", "/data/austria.osm"],
        ["osrm-partition", "--threads", "2", "/data/austria.osrm"],
        ["osrm-customize", "--threads", "2", "/data/austria.osrm"],
    ):
        subprocess.run(["docker", "run", "--rm", "--mount", f"type=bind,source={output},target=/data", image,
                        *command], check=True)


if __name__ == "__main__":
    main()
