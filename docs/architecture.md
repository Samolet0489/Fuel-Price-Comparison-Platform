# FuelRoute UML diagrams

## Use-case diagram

The driver plans an Austrian trip, views the recommended fuel stops and
estimated cost, and explores stations on the map. In generated-price mode the
driver can regenerate station prices. The lab operator starts the simulated
carbon scenario and observes worker placement and trip activity.

![UML use-case diagram for FuelRoute](uml/use-cases.svg)

[Editable PlantUML source](uml/use-cases.puml)

## Sequence diagram

The public API validates the trip and returns its job ID immediately after
queueing it. PostgreSQL records the price revision at submission. The job
controller captures and stores the station catalogue and any applicable observed
quotes before the first route calculation. A retry reuses any inputs already
pinned to that job. The deadline covers queueing and execution.

The worker returns a plan even when a fuel stop is unnecessary or usable prices
are unavailable. Those are successful job results. A retryable worker failure
can requeue the same job up to once, with a different ready worker and a new
attempt ID. If no eligible worker is ready, the job waits until one is available
or the deadline expires. The map polls for the saved result.

![UML sequence diagram for asynchronous trip planning](uml/trip-planning-sequence.svg)

[Editable PlantUML source](uml/trip-planning-sequence.puml) ·
[Job queue decision](adr/0003-persistent-trip-jobs.md)

## Component diagram

The public API handles browser traffic. The trip job controller reads the queue
and dispatches work. The workers calculate routes through local OSRM and read
the Austrian station and boundary files. PostgreSQL stores the job records and
attempt history. Workers access the required trip inputs through the controller's
requests and their local files.

In the automatic placement lab, the simulator publishes timestamped readings.
The trip job controller reads the placement controller's `GET /api/state`
endpoint for the carbon readings and node-to-region mapping. It prefers eligible
workers on the lower-intensity node. Equal, stale, or unavailable readings use
round-robin.

When an improvement of at least 20% lasts 10 seconds and the 60-second cooldown
permits a move, the placement controller pauses new assignments to the mobile worker
through PostgreSQL, waits for active work, and patches the Deployment through
Kubernetes. The reserve worker can continue taking jobs. Once the replacement is
ready and verified, assignments resume. With stale readings placement holds.
On failed rollout the controller restores the previous placement. Grafana
queries Prometheus for the feed, actual pod placement, relocations and job
metrics.

![UML component diagram depicting trip planning and the automatic placement lab](uml/components.svg)

[Editable PlantUML source](uml/components.puml) ·
[Carbon placement decision](adr/0005-carbon-aware-placement.md)

The assessment lab uses two virtual worker nodes and a shared infrastructure
node in kind on one host. The separate two-node acceptance check used the K3s
application overlay in kind, with one Deployment and Service per worker. Both
workers completed a trip. In that setup, PostgreSQL and OSRM ran on node A.

[Kubernetes topology decision](adr/0004-kubernetes-topologies.md) ·
[Two-node verification](verification.md#two-node-deployment-acceptance-1-december-2026)

## Update the diagrams

Edit the corresponding `.puml` file and regenerate the SVGs from the repository
root. The checked-in SVGs render directly on GitHub.

```powershell
docker run --rm --network none --mount "type=bind,source=$PWD,target=/data" ghcr.io/plantuml/plantuml:1.2026.6 -failfast2 -nometadata -tsvg /data/docs/uml
```
