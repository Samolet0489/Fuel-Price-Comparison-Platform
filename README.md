# Fuel Price Comparison Platform

FuelRoute plans driving trips within Austria. Enter a route, fuel type, starting fuel, tank size, consumption and arrival reserve. The map shows whether you can drive directly or need fuel, where to stop and how much to buy. The default prices are generated.

## Run locally

From the repository root in PowerShell, start Docker Desktop with Linux containers and run:

```powershell
uv sync --frozen
uv run --frozen python -m scripts.prepare_osrm
if ($LASTEXITCODE -ne 0) { throw 'Routing data preparation failed' }
docker compose up --build -d --wait --wait-timeout 120
```

Data preparation is needed on first use. Open the [trip map](http://127.0.0.1:8001/) and choose the endpoints and vehicle settings, or submit a trip in the [public API](http://127.0.0.1:8001/docs).

| Component | Guide |
| --- | --- |
| Public API, job queue and controller | [Architecture and UML](docs/architecture.md) |
| Route calculation, refuelling and prices | [Planner worker](docs/component-guide.md) |
| Routing graph and station data | [OSRM and station catalogue](docs/station-retrieval.md) |
| Local services and storage | [Compose](docs/deployment.md) · [Kubernetes](docs/kubernetes.md) · [Two-node K3s](docs/k3s-two-laptops.md) |
| Regional worker scheduling and metrics | [Placement](docs/simulation.md) · [Monitoring](docs/monitoring.md) |
| Application tests and CI | [Run the checks](docs/verification.md) |
