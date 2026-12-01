# FuelRoute assessment demo

The assessment covers Austrian trip planning, carbon-aware dispatch, automatic
worker relocation, monitoring, and CI/CD. The live demo uses two virtual kind
worker nodes on one host. Forecasting and the physical two-laptop deployment
were dropped from the project scope.

## Plan a trip on the map

Start the [automatic placement lab](simulation.md#automatic-carbon-demo) and
open the [trip planner](http://127.0.0.1:38001/). Select **Try direct trip** to
show that Vienna → Graz takes **192.4779 km** with sufficient starting fuel.
Then select **Try low fuel** to show the recommended stop, the amount to buy,
the estimated price, the quote age, the fuel burned, and the runner-up.

The captured example starts with **8 L**, uses **6 L/100 km**, and requires
**3 L** on arrival. It recommends buying **6.734 L** at BP for an estimated
**€9.10** and shows **11.733 L** of fuel burned. The station prices are generated
for the application. Regenerating prices can change which station wins.

![Vienna to Graz map with the BP stop, the price and quote age, and fuel burned](demo-evidence/trip-map.jpg)

## Show that both workers complete jobs

In a separate acceptance run, the K3s application overlay ran on two virtual
kind nodes. Each worker had its own Deployment and Service. Both used the same
image and completed a live Vienna → Graz trip through the public API.

| Virtual node | Successful job ID |
|---|---|
| A · `fuel-stop-two-node-acceptance-control-plane` | `d8172a0a-b4a4-4d31-8843-7d4cc8b36801` |
| B · `fuel-stop-two-node-acceptance-worker` | `9adf4dd7-b23c-41cc-b1ef-0b471a46fa67` |

[Acceptance record with pod names and image digest](verification.md#two-node-deployment-acceptance-1-december-2026)

## Demonstrate carbon-aware dispatch, relocation, and rollback

Open the [placement page](http://127.0.0.1:28010/) and the
[Grafana dashboard](http://127.0.0.1:23000/d/fuel-placement). Wait for the map
examples to finish, then run the automatic scenario from the repository root.

```powershell
uv run --frozen python -u -m scripts.run_carbon_demo
```

With the workers on separate nodes, the script sends two consecutive trips to
the cleaner Germany-labelled node, then pauses the readings and checks that
assignments return to round-robin.
After a signal flip, a trip starts on the cleaner Austria-labelled node. The
script uses that active trip to demonstrate draining before redeployment, then
checks the stale-placement hold and successful rollback. See the [run
record](verification.md#carbon-aware-dispatch-and-relocation-1-december-2026)
for the verified job IDs.

In the earlier run shown in the screenshots below, the simulator made the
Austria-labelled node more favourable. The controller waited for **20%
improvement sustained for 10 seconds**. The active mobile job `a0d7483c-8184-4248-b985-26ba31827cc1`
finished before the move, while the reserve completed
`7bc262e8-7449-4973-8601-5b0beca613b0` during the drain. The replacement became
ready in Austria. Placement held when readings became stale through the
**60-second cooldown**. The next replacement failed its readiness check.
The controller restored the Austria placement and the recovered worker
completed job `c0c856a5-32d2-441e-be2e-a7e88efa4cc2`.

The placement timeline shows ready worker counts by simulated region. Germany
started with two ready workers. After the move, each region had one ready
worker. The lifecycle panel records the drain, rollout and rollback counters.
The rollback request and readiness counts overlap at one.

![Grafana timeline showing ready workers in Austria and Germany after relocation](demo-evidence/grafana-placement.jpg)

![Grafana relocation lifecycle with move and rollback counters](demo-evidence/grafana-relocation.jpg)

[Automatic demo runbook](simulation.md#automatic-carbon-demo) ·
[Carbon placement decision](adr/0005-carbon-aware-placement.md)

## Show delivery and team contributions

GitHub Actions passed tests and smoke checks, published the worker and
API/controller images with commit SHA tags, and deployed the exact published
digests to a temporary kind cluster. The API acceptance trip reached
`SUCCEEDED`. Open the workflow's `deploy-test` job to show the rollout
and trip verification.

[Successful GitHub Actions run](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/actions/runs/46673427913)

Use the merged pull requests as contribution evidence. The links show the PR
authors and the individual commits.

| GitHub account | Contribution evidence |
|---|---|
| `Krasimir1234` | [Two-node deployment and automated carbon demo](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/3), [automated delivery](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/5), [trip and placement audit details](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/6), [UML](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/7), [two-node test results](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/8) |
| `Samolet0489` | [Grafana monitoring for the trip job lifecycle](https://github.com/Samolet0489/Fuel-Price-Comparison-Platform/pull/2) |

[UML use-case, sequence, and component diagrams](architecture.md) ·
[Architecture decision records](adr/)
