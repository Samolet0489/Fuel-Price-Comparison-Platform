# Carbon-aware dispatch and relocation, 1 December 2026

The `fuel-stop-carbon` kind lab ran the [automatic demo](simulation.md#automatic-carbon-demo)
on two virtual worker nodes. The application code is recorded in commit
`645bd67`. The script verified these outcomes through the public trip API:

| Check | Result |
|---|---|
| Fresh readings | Consecutive trips `60ad4c65-d849-4d52-a241-fa6afd3014d4` and `36c5f92c-d40c-4935-845f-dcfe58035836` both went to the cleaner Germany-labelled node. |
| Stale readings | Trips `6390fbae-2d35-416f-8014-9c38b3b7baee` and `574c8910-b3e9-4e70-a6f2-88671f7223b4` went to Austria and Germany in round-robin order. |
| Signal flip and drain | Trip `145d6731-3cf1-47ff-8058-7bc9adc94a5b` started on the cleaner Austria-labelled node and finished before relocation. Reserve trip `5f3007e7-d895-4be5-b638-6a53803d12c8` finished during the drain. |
| Placement and stale-signal hold | The replacement became ready in Germany with the expected image. Trip `2e2b42f1-48f3-41ed-bbfd-23f13f755e3f` succeeded during the stale-signal hold. |
| Rollback | An injected readiness failure triggered rollback. The restored worker completed trip `8faed2a4-13f7-4d26-82fe-6a278dfef94b`. |

The PostgreSQL-backed test suite reported 133 passed and one Linux-only
station extraction test skipped on Windows.

---

# Two-node deployment acceptance, 1 December 2026

The assessment accepts two virtual Kubernetes nodes. The
`fuel-stop-two-node-acceptance` kind cluster ran the
[K3s application overlay](../deploy/kubernetes/k3s) on one laptop. The cluster
used Kubernetes v1.37.0. The runtime code matched commit `6f37c26`. PostgreSQL,
OSRM, the public API, and the trip controller ran on node A. The two workers
had separate Deployments and Services and ran the same worker image.

The server-side dry run passed, all application workloads became ready,
and the station endpoint returned 465 stations. The
[two-worker acceptance script](../scripts/check_k3s_workers.py) submitted
Vienna → Graz through the public API. Both jobs were `SUCCEEDED` with a
192.4779 km direct route.

| Virtual node | Worker pod | Completed job ID |
|---|---|---|
| `fuel-stop-two-node-acceptance-control-plane` (A) | `fuel-stop-worker-a-6dc79659cc-tjbj7` | `d8172a0a-b4a4-4d31-8843-7d4cc8b36801` |
| `fuel-stop-two-node-acceptance-worker` (B) | `fuel-stop-worker-b-656c9f7995-b2srf` | `9adf4dd7-b23c-41cc-b1ef-0b471a46fa67` |

Both pods reported the same image digest in Kubernetes,
`sha256:88436d1f9822ae2580e5f1636a920dc184e2665c4fbc2b080dbd8365abfbe7b6`.
This run verifies the overlay and dispatch across two virtual nodes. The
[physical K3s setup](k3s-two-laptops.md) remains available for a two-machine lab.

---

# Automatic carbon demo, 28 November 2026

The isolated `fuel-stop-carbon` kind cluster rolled out the mobile and reserve
workers on two virtual nodes. One invocation of
`uv run --frozen python -u -m scripts.run_carbon_demo` published the readings,
submitted live trips, paused the feed, and exercised rollback.

- During the first drain, mobile job `b947c587-7463-489e-8376-44ca3b02ee1f`
  finished before relocation and reserve job
  `b5b84bdf-8f78-46f1-ae32-dbab99eeb0e5` finished while the drain was active.
  The mobile replacement became ready in the Germany-labelled region with
  the expected image digest.
- The feed stayed paused through the cooldown. Placement held and public API
  job `b35e1c68-3609-4902-9806-a291b2100273` succeeded with stale readings.
- The next simulated move produced a real Kubernetes readiness probe HTTP
  503. The controller rolled back to the Germany-labelled region. Restored
  pod `fuel-stop-worker-79884b7cf-jnjcb` completed public API job
  `8715a6ed-eb91-43ed-a780-b3ed9739c68c`.
- The provisioned Grafana dashboard loaded and its Prometheus data source
  returned live readings, reading age, pod identity, relocation events, and
  job activity. The PostgreSQL-backed test suite passed 123 tests with one
  Linux-only extraction test skipped on Windows.

This verifies the local lab on virtual nodes. See the
[automatic demo guide](simulation.md#automatic-carbon-demo).

---

# Latest verification: regional placement lab, 21 November 2026

- Created the separate `fuel-stop-sim` kind cluster: one infrastructure node and
  two virtual worker nodes labelled `at` and `de`. The original cluster was not
  recreated. Both country labels refer to nodes on the same physical laptop.
- Regression suite: **94 passed, 1 skipped**. Tests cover objective selection,
  cooldown, improvement threshold, ties/zero values, simulated and real node
  unavailability, unfinished rollouts, truthful observed placement, invalid
  inputs and cross-origin control API writes. The existing upstream TestClient
  deprecation warning remains.
- `uv run --frozen python -u -m scripts.check_simulation` passed: carbon changes
  relocated a real worker pod from Austria to Germany, changing to price moved
  it back, pause held placement, excluding Austria bypassed voluntary cooldown,
  and excluding both regions retained the current deployment. Real node names
  and replacement pod identity were independently checked through `kubectl`.
- Prometheus scraped both the placement service and discovered worker pods.
  The provisioned Grafana dashboard and its data-source proxy returned actual
  metrics. Browser checks confirmed the control presets, saved conditions,
  observed worker/node table and placement timeline. A dashboard fallback query
  was corrected to show one controller-health series.
- Real trip jobs through the simulation cluster's port 28001 succeeded after
  the placement checks: `direct` **192.4779 km** and `prices_unavailable`
  **192.5431 km**. No authorized live-price source was configured or simulated.
- The first cold startup exceeded its initial deadline because public image
  pulls were serialized behind Grafana. Simulation rollout deadlines now allow
  up to 20 minutes. A scenario ConfigMap namespace mismatch found during initial
  bring-up was corrected before the successful live placement checks.
- Kustomize rendering, PowerShell syntax checks and `git diff --check` passed.
  `.local/simulation/config` and generated kind configuration are ignored by Git.
- Rerunning `scripts/start_simulation.ps1` completed successfully, preserved the
  edited scenario and existing Secrets/PVCs, and left all eight application and
  monitoring pods Ready with zero restarts in the final observation.
- This demonstrates simulated regional inputs and real pod replacement on one
  laptop. It does not measure actual energy, cost savings or emissions, move an
  in-flight process, or verify two physical laptops or cloud-country migration.
  See the [regional placement lab guide](simulation.md).

---

# Earlier verification: local Kubernetes, 21 November 2026

- Created an isolated single-node kind v0.33.0 cluster on Docker Desktop, using
  Kubernetes v1.37.0. `kubectl` v1.36.1 is the installed client. The node image is
  pinned by digest in the startup script. Default user kubeconfig is unchanged.
- Kubernetes server-side dry-run accepted the local overlay. All five application
  pods reached Ready; both routing-data and PostgreSQL PVCs bound successfully.
- Real public-API jobs on port 18001 returned `direct` at **192.4779 km** and
  `prices_unavailable` at **192.5431 km**, with Shell fallback and **6.553 L** to buy.
- The served FuelRoute HTML and station API returned successfully; the catalogue
  contained **465 stations**. This checks HTTP delivery, not a browser visual review.
- `scripts/check_kubernetes.ps1` passed after replacing the worker and PostgreSQL
  pods: completed job `75b722bc-92bb-4c14-bd8b-11d2317d3343` retained its result,
  and both example jobs succeeded again after replacement.
- Rerunning `scripts/start_kubernetes.ps1` reused the cluster, Secret and PVCs;
  the same completed job remained `SUCCEEDED`. All five final pods were Ready
  with zero restarts and the public API returned `status=ok`.
- PostgreSQL pod readiness can precede public-API database connectivity briefly
  while service endpoints update. Recovery checks wait up to 60 seconds for a
  successful database-backed `/health/ready` response before checking saved jobs.
- Startup uses an API database-wait init container and a controller API-wait init
  container. The initial API startup without that dependency failed before the
  database became available; the corrected Deployment started without restarts.
- PowerShell syntax checks, kustomize rendering and `git diff --check` passed.
  Application source and Compose configuration are unchanged by this milestone.
- No two-laptop execution, node failure, cluster deletion/recreation persistence,
  deployed Grafana, carbon-aware dispatch or live-price acceptance is claimed.
  PostgreSQL data survives pod replacement but is lost if the kind cluster is
  deleted. See [Kubernetes guide](kubernetes.md).

---

# Earlier verification: station retrieval fix, 21 November 2026

## CI container startup check update

The GitHub run supplied by the user exited with curl 56 immediately after
`docker run -d`. The original probe retried connection refusal, but not connection
resets or empty replies while the application was still starting.

Local reproduction against a fresh CI image returned curl 52 (empty reply) while
the container was running. On the same container, the corrected bounded probe
retried those startup errors and returned HTTP 200 with `status=ok`. Logs confirmed
normal Uvicorn startup on `0.0.0.0:8000`; no application code or binding change
was needed. An intentionally exited test container still failed the corrected
probe with a nonzero curl exit after about 30.5 seconds, preserving failure detection.
Both isolated test containers were removed; the existing application was untouched.

The workflow now uses `--retry-all-errors`, connection/request/retry timeouts and
a two-minute step timeout. Separate diagnostic and unconditional cleanup steps
retain logs and container state before removal, including when the probe fails.
The next GitHub Actions run must still be observed after this workflow change is
pushed. Local reproduction used Windows curl, so GitHub's Ubuntu runner has not
yet executed the revised command. No commit or push was made by the agent.

Reference: [curl retry options](https://curl.se/docs/manpage.html#--retry-all-errors).

## Station retrieval verification

Normal station lookup now uses the existing local Austria PBF rather than public
Overpass. The previous migration record below is historical; its pending station
lookup and Vienna-to-Graz checks are superseded by these results.

- Captured the actual Overpass HTTP 502 response: query workers busy and queue full.
- Prepared a real local catalogue from the full Austria PBF in Linux Docker:
  2,965 fuel objects, 465 eligible Austrian stations, 3 outside-country exclusions,
  and 1 invalid/incomplete geometry exclusion. Map time: 2026-11-01T21:21:36Z.
- Windows blocks the native osmium DLL. The preparation image includes its XML
  runtime libraries; normal Windows dependencies and the worker do not include it.
- Rebuilt the actual worker against the existing local OSRM. The direct example
  returned HTTP 200 `direct` in 0.73 s. The low-fuel example returned HTTP 200
  `prices_unavailable`, 178 compared stations, 50 feasible stations and zero priced
  stations in 6.93 s. These are one-run timings, not performance guarantees.
- The current examples use tested road-accessible Vienna/Graz points. Full-map
  routing works; the prior unsuccessful sample coordinates have been replaced.
- Linux Docker suite: 80 passed. Windows suite: 79 passed, 1 native extraction
  test skipped. One existing Starlette/httpx deprecation warning remains.
- Catalogue metadata is exposed as station_source/station_data_timestamp when
  stations are evaluated. Runtime catalogue access makes no external HTTP call.
- Authorised Austrian prices, two-laptop Kubernetes execution, deployed Grafana
  and a successful GitHub Actions run remain pending. No commit or push was made.

See [station retrieval](station-retrieval.md) for commands and known source limits.

---

# Earlier record: local OSRM migration, 21 November 2026

## Verified

- Inspected repository source, tests, configuration, deployment files and ancestor
  instruction locations. No applicable local AGENTS.md was found.
- `uv run --frozen pytest -q`: **65 passed**. This includes the existing saved fuel
  cases and new OSRM, local-boundary, malformed-response, timeout and API tests.
  One upstream Starlette/httpx test-client deprecation warning remains.
- The saved synthetic replay still chooses 7.000 L at EUR 1.60/L = EUR 11.20,
  arriving with 3.000 L and comparing two candidates. Fuel formulas/ranking are
  unchanged; only endpoint validation moved to the router's local country check.
- Pulled OSRM v5.27.1 and pinned Compose to the resolved image digest:
  `sha256:855614a38f464b0558a2ad6eaa7cb8c139f39887da9b38b485ce453c6e6e6124`.
  Inspected extraction/partition/customization command support in that image.
- Downloaded and assembled the actual Austrian OSM country relation 16239,
  version **1493**. It is a valid MultiPolygon with bounds
  `(9.5307327, 46.3722987, 17.160776, 49.0205249)`. Vienna is inside; Munich is
  outside. The country file remains under ignored local data, not in Git.
- Downloaded one small real Vienna OSM street extract from the official OSM map
  API for bbox `16.365,48.201,16.375,48.205` (4,709,910 XML bytes). The larger first
  map request was rejected, so the smoke test used the smaller area explicitly.
- Ran `osrm-extract`, `osrm-partition`, `osrm-customize` with the pinned image and
  car profile on that small real extract. All three stages succeeded.
- Built the worker and started an isolated stack using the actual `compose.yaml`
  plus an ignored override for the smoke graph and ports 15000/18081. This avoided
  interfering with any existing server on port 8000.
- A real request through worker -> local OSRM on Vienna's Opernring returned:
  `status=direct`, `mode=live`, **0.2694 km**, **26.3 seconds**, **16 geometry points**,
  arrival fuel **34.983836 L** from 35 L at 6 L/100 km, and **zero station lookups**.
  Points: `(16.3692842,48.2024484)` -> `(16.3658369,48.2031961)`.
- A real three-waypoint request through the adapter returned two legs:
  **0.078 km + 0.1914 km**, with **17 geometry points**. The via point was
  `(16.3682888,48.202671)`, a road waypoint used to test routing, not a claimed
  real fuel station. The full country-geometry check passed both real routes.
- Saved that raw OSRM response with OSM attribution and provenance in
  `tests/fixtures/osrm-vienna.json`; an offline regression test consumes it.
- A disconnected route in the tiny extract returned a genuine no-route outcome;
  it was not replaced with a straight line or a fabricated success.
- Final real-container checks passed readiness and metrics HTTP 200. A Munich
  origin returned HTTP 422 `outside_austria` through the real local boundary.
- `docker compose config --quiet` and `git diff --check` passed.
- Git ignore checks confirm the country XML/GeoJSON, road downloads, graph files
  and smoke-test files under `data/` are excluded. Worker image context is still
  restricted to source and runtime dependencies.

Windows sandbox restrictions block network/DNS and the test client's internal
socket in some commands. Network, Docker and HTTP checks were run with the
required execution permission; no application fallback was introduced.

## Not verified or still external

- The full **austria-261101.osm.pbf** has not been downloaded or processed here.
  The documented full-country preparation workflow and Vienna-to-Graz route must
  be run on the target machine. Full-map disk/RAM/time and country-wide coverage
  are unmeasured. A small Vienna route does not establish those results.
- Automated border tests use explicit synthetic polygons to check foreign holes,
  exit/re-entry and snapped points. The actual boundary passed city checks and
  real Vienna route checks. Real border-region travel acceptance and rejection
  have not been surveyed or tested comprehensively.
- Overpass station lookup availability remains a separate unresolved external
  dependency. Direct sufficient-fuel trips no longer require it at all.
- An authorised Austrian price supplier is still required for current cost ranking.
  No prices were fabricated or scraped to claim live end-to-end completion.
- The Kubernetes worker template now requires a separately provisioned OSRM Service
  and boundary PVC. Two-laptop deployment and Grafana ingestion are still untested.
- GitHub Actions execution remains pending. No commit or push has been performed.

The temporary Compose smoke stack is stopped after final verification. Local ignored
smoke data is retained for inspection and cannot be mistaken for the full-country
`data/osrm/austria.osm.pbf` dataset.
