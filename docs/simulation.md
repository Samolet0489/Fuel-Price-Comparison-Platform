# Regional placement lab

This is a **local simulation with real Kubernetes placement**. Austria and Germany
are labels on two virtual kind worker nodes on the same physical laptop. Entered
electricity prices and carbon intensities are invented scenario inputs. They are
not live grid readings, measured emissions, cloud bills or fuel prices.

Only the planner worker relocates. The public API, trip controller, PostgreSQL,
OSRM and monitoring stay on an infrastructure node. The existing `fuel-stop`
single-node cluster on port 18001 is independent and is not recreated.

## Automatic carbon demo

Start Docker Desktop and prepare the Austrian routing data as described in
the [Kubernetes setup](kubernetes.md). From PowerShell 7 at the repository root:

```powershell
./scripts/start_simulation.ps1 -CarbonDemo
uv run --frozen python -u -m scripts.run_carbon_demo
```

Open the [placement timeline](http://127.0.0.1:28010/) and
[Grafana dashboard](http://127.0.0.1:23000/d/fuel-placement) before the second
command if you want to watch the run. It prints job IDs and a PASS line for
each phase. Keep other trip traffic idle during the scripted run.

1. The dispatcher prefers the lower-intensity node when eligible workers are
   available in both regions. The script checks consecutive trips to the
   cleaner node, round-robin after the feed goes stale, and a trip to the
   other node after the signal flips.
2. The simulator publishes timestamped readings every two seconds during the
   move. The placement controller requires at least 20% improvement sustained
   over 10 seconds of readings and imposes a 60-second cooldown between moves.
3. PostgreSQL pauses assignments to the mobile worker while its active trip
   finishes, and the reserve serves other jobs. The mobile worker has a
   test delay to make this visible. A drain times out after 20 seconds.
4. Kubernetes rolls out the mobile worker. The controller verifies the
   replacement's node, readiness, and image digest before resuming assignments.
5. The simulator pauses updates until the readings age beyond 12 seconds and
   the cooldown elapses. Placement holds while healthy workers keep serving jobs.
6. Fresh readings trigger a second move with a readiness fault injected into
   the replacement. The controller rolls back, then the script verifies that
   the restored worker completes a new public API trip.

Grafana shows carbon intensity, reading age and freshness, the pod-to-node
mapping, drain state, and relocation outcomes. The public API's metrics
provide queue depth, retries, latency, and completed and failed jobs by node.
This mode uses the separate `fuel-stop-carbon` kind cluster and localhost
ports 28010, 23000, 29090 (Prometheus), and 38001 (trip API). The readiness
fault and test delay are confined to this overlay.

## Start

Use PowerShell 7 in the repository root with Docker Desktop running Linux
containers. Reuse the prepared Austria map and the project-local kind binary
from the [Kubernetes setup](kubernetes.md).

```powershell
./scripts/start_simulation.ps1
```

The script creates a separate cluster named `fuel-stop-sim`, labels its nodes,
mounts the existing map read-only into each virtual node, loads application
images and provisions the monitoring configuration. Public images are downloaded
on first start; cold startup can take many minutes. Three Kubernetes nodes and
monitoring need more Docker RAM and disk than the single-node setup. If resources
are tight, stop the original kind node and Compose services while using this lab.

| Page | Address |
|---|---|
| Environment controls and actual pod placement | <http://127.0.0.1:18010/> |
| Provisioned Grafana dashboard | <http://127.0.0.1:13000/d/fuel-placement> |
| Prometheus queries and scrape targets | <http://127.0.0.1:19090/> |
| Application trip map in this cluster | <http://127.0.0.1:28001/> |

All host ports bind to localhost. The control page intentionally has no login;
Grafana permits anonymous **Viewer** access. The generated Grafana administrator
password and separate PostgreSQL password live in Kubernetes Secrets. This is a
local lab, not a configuration to expose on a public or shared network.

## Classroom demonstration

1. Open the controls and Grafana side by side.
2. Select **Austria cleaner**, then **Apply conditions**. Wait for the observed
   ready worker to show Austria (`fuel-stop-sim-worker`).
3. Select **Germany cleaner**, then apply. The requested region changes first,
   followed by the observed pod moving to `fuel-stop-sim-worker2`.
4. In Grafana, watch **Actual ready worker location over time** alongside the
   simulated carbon and electricity-price charts.
5. To prove the objective matters, leave Austria cheaper and Germany cleaner,
   then change the objective between carbon intensity and electricity price.
   The preferred location changes even though the input values stay the same.
6. Untick a location's eligibility and apply to exclude it. Untick automatic
   placement to pause changes. These inputs simulate eligibility; they do not
   power off a virtual node.

Expect up to 30 seconds of cooldown plus rollout time for voluntary moves.
Conditions must improve the selected objective by at least 10%. Ties retain the
current region. Real node readiness, cordoning and scheduling taints also affect
eligibility. If the current region becomes unavailable, the controller bypasses
cooldown and selects an eligible region. If neither is eligible, it retains the
existing Deployment and reports the problem rather than deleting the worker.

Kubernetes starts a replacement pod on the selected node. The worker Deployment
uses one extra pod during rollout and keeps the old ready pod until the new one
is ready. If a placement rollout fails or exceeds 60 seconds, the placement
controller restores the previous eligible region and waits for the restored
worker to be ready. Changing the scenario allows a new attempt at the failed
region. A trip interrupted during a move can retry once on a different ready
worker within its 90-second overall deadline.

## What the graphs mean

- **Simulated carbon / price / eligibility:** values entered in the controls.
- **Requested region:** what the placement controller asked Kubernetes to run.
- **Ready workers / placement timeline / pod identity:** observations read from
  the Kubernetes API, including actual node names. A requested location is not
  reported as an observed move before a pod is actually ready there.
- **Worker process memory and CPU:** real process metrics from each worker's
  `/metrics` endpoint, discovered and scraped independently by Prometheus.
- **Planning outcomes:** application requests; send trips to populate these.
- **Trip jobs:** PostgreSQL queue depth, first-attempt and completion latency,
  retry claims, and terminal outcomes by Kubernetes worker node. See
  [how the job metrics are measured](monitoring.md#trip-job-lifecycle).
- **Controller health / node readiness:** operational observations, not scenario
  inputs. A broken controller can leave the last placement in place.

The dashboard does not estimate total energy, monetary savings or actual CO₂
emissions. Carbon intensity alone is not a measurement of the worker's emissions.

## Verify the full flow

```powershell
uv run --frozen python -m scripts.check_simulation
```

This changes scenario inputs and creates real worker rollouts. Run it when no
important trip is in flight. It verifies carbon-driven and price-driven moves,
cross-checks the real pod/node using `kubectl`, checks paused and unavailable
scenarios, checks Prometheus scrapes and Grafana's provisioned data source, and
submits live trip jobs. It restores the previously saved scenario afterward.

### Test a failed move and an interrupted trip

After starting the placement lab, run from the repository root:

```powershell
uv run --frozen python -u -m scripts.check_recovery
```

For a fresh lab used only for recovery tests, start it with
`./scripts/start_simulation.ps1 -RecoveryOnly` to skip starting Prometheus and
Grafana. On a Docker engine using cgroup v1, the startup script sets the
compatibility override inside newly created kind nodes.

Run this with the lab idle and both virtual worker nodes schedulable. The
script uses only the local `kind-fuel-stop-sim` cluster. It makes the replacement
worker reference a missing catalogue, checks for a real readiness probe
returning HTTP 503, and waits for rollback before submitting a fresh trip.
It then temporarily runs two workers, waits for a job to enter its first
attempt, and deletes that worker pod. It checks that the same job ID succeeds
on attempt two on the standby node. The worker settings and scenario are
restored when the script exits.

Keep the monitoring stack running to verify the Grafana **Trip jobs** panels
with this check. In Prometheus, run the following queries before and after the
check and allow at least one five-second scrape after the retry completes.

```promql
fuel_job_queue_depth{job="fuel-stop-jobs"}
fuel_job_first_attempt_seconds_count{job="fuel-stop-jobs"}
fuel_job_retries_total{job="fuel-stop-jobs"}
fuel_job_completion_seconds_count{job="fuel-stop-jobs"}
fuel_job_outcomes_total{job="fuel-stop-jobs"}
```

The retry counter should increase by one. The interrupted trip contributes one
first-attempt and one completion observation. Its successful outcome should
increase the series for the standby node reported by the check. The check also
submits a separate trip after verifying placement rollback.

```powershell
$kc = Join-Path $PWD '.local/simulation/config'
kubectl --kubeconfig $kc --context kind-fuel-stop-sim get nodes -L simulation.fuel-stop/region
kubectl --kubeconfig $kc --context kind-fuel-stop-sim -n fuel-stop get pods -o wide
kubectl --kubeconfig $kc --context kind-fuel-stop-sim -n fuel-stop logs deployment/fuel-stop-simulation --tail=50
```

The default user kubeconfig is unchanged. Simulation commands explicitly select
`.local/simulation/config` and context `kind-fuel-stop-sim`. The scenario ConfigMap
is initialized only if missing, so startup reruns preserve edited conditions.
The selected region and last switch timestamp are stored on the Deployment.

## Components and lifecycle

- `fuel_stop/placement.py`: validated scenario inputs and switching policy.
- `fuel_stop/placement_app.py`: control API, reconciliation and observed metrics.
- `web/simulation.html` and `simulation.js`: browser controls and observations.
- `deploy/kubernetes/simulation`: cluster services, scoped RBAC, Prometheus
  discovery, Grafana provisioning and dashboard.

The placement service has permission to read nodes and pods, update only the
simulation ConfigMap, and patch only the planner worker Deployment. It has no
permission to update the database, API or routing Deployments. The existing trip
controller continues dispatching jobs and is distinct from this placement
controller.

Prometheus and Grafana have PVCs. Prometheus retains up to 24 hours or 1 GB of
history. PostgreSQL keeps the placement events across controller restarts.
The control page displays the latest 30 events. Use `GET /api/events?limit=50`
and pass the returned `next_before` as `before` to read older pages. The
Prometheus process counters reset on controller restart. Deleting this cluster loses its database,
scenario and monitoring history; it leaves host map files and the original
cluster intact.

To stop or resume the lab without deleting its storage:

```powershell
docker stop fuel-stop-sim-worker fuel-stop-sim-worker2 fuel-stop-sim-control-plane
docker start fuel-stop-sim-control-plane fuel-stop-sim-worker fuel-stop-sim-worker2
```

Before using real laptops or countries, replace the shared Windows-host map
mount with appropriate data distribution, make images available through a
registry, provision network access and authentication, and select a real carbon
or price data source. This demonstration does not move workloads between cloud
regions or establish machine-level failover of the whole platform.

References: [kind configuration](https://kind.sigs.k8s.io/docs/user/configuration/),
[Prometheus Kubernetes discovery](https://prometheus.io/docs/prometheus/latest/configuration/#kubernetes_sd_config),
[Grafana provisioning](https://grafana.com/docs/grafana/latest/administration/provisioning/).
