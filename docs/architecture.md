# Application architecture

## Use cases

Drivers plan trips, inspect stations and refresh generated fuel prices. Operators set regional placement conditions and inspect worker locations and job activity.

![Driver and operator use cases](uml/use-cases.svg)

[PlantUML source](uml/use-cases.puml)

## Components

| Component | Role and interface |
| --- | --- |
| Trip map and public API | The browser submits trips and polls for results. The API serves the map at `/` and retrieves the catalogue from the worker at `GET /stations`. |
| PostgreSQL | Stores jobs, attempts, results, station inputs and price revisions. Each job keeps its ID across retries. |
| Job controller | Probes worker readiness, claims a queued job and selects an available worker. With regional carbon inputs configured, it gives priority to the cleaner eligible node. |
| Planner worker and OSRM | The worker calculates fuel purchases and checks Austrian route geometry. OSRM supplies driving distances, legs and routes. [Worker inputs and results](component-guide.md) |
| Placement and monitoring | The optional placement controller reads node and pod state and changes the mobile worker's Deployment. Prometheus scrapes metrics and Grafana displays them. [Placement](simulation.md) · [Metrics](monitoring.md) |

![Components and the interfaces between them](uml/components.svg)

[PlantUML source](uml/components.puml)

## Trip job sequence

`POST /trip-plans` returns HTTP 202 and a `Location` header. Poll that URL until the job reaches `SUCCEEDED` or `FAILED`. The response includes the planning result or error and its attempt history. For a retry, the controller reuses the saved catalogue and prices. Each attempt has up to 30 seconds within the 90-second job deadline. A retry needs a different ready worker.

```powershell
$api = 'http://127.0.0.1:8001'
$trip = Get-Content examples/trip.json -Raw
$job = Invoke-RestMethod "$api/trip-plans" -Method Post -ContentType 'application/json' -Body $trip
Invoke-RestMethod "$api/trip-plans/$($job.id)"
```

![Job submission, input capture, execution and polling](uml/trip-planning-sequence.svg)

[PlantUML source](uml/trip-planning-sequence.puml)

## Render the diagrams

Run from the repository root after editing the PlantUML sources:

```powershell
docker run --rm --network none --mount "type=bind,source=$PWD,target=/data" ghcr.io/plantuml/plantuml:1.2026.6 -failfast2 -nometadata -tsvg /data/docs/uml
```
