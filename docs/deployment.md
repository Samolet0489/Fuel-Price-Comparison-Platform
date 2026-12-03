# Docker Compose

Compose starts the public API and map (port 8001), worker (8000), OSRM (5000), job controller and PostgreSQL. The controller and database run on the internal network. Road data is mounted read-only from `data/osrm`. Jobs persist in the `trip-jobs` volume.

## Prepare routing data

With Docker Desktop running Linux containers and `uv` installed, run `uv run --frozen python -m scripts.prepare_osrm` from the repository root. It downloads the Austrian map, verifies its checksum and prepares the graph, boundary and station catalogue. Allow several GB of disk space. [Routing and station files](station-retrieval.md)

## Start and stop

```powershell
docker compose up --build -d --wait --wait-timeout 120
docker compose ps
```

Open the [trip map](http://127.0.0.1:8001/). If the worker stays unready, inspect `docker compose logs osrm worker` and confirm the graph, boundary and catalogue are present. The worker's `GET /health/ready` checks these dependencies. Stop the services with `docker compose down`.

Use [the configuration example](../.env.example) for price settings. Compose loads `.env` when it creates the services.
