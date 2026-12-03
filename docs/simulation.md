# Regional worker placement

The placement controller reads the Kubernetes nodes and pods, chooses a region and updates the planner Deployment's node selector. The Austria and Germany regions are labels on kind nodes on one host. The inputs are simulated. The pod locations come from Kubernetes.

| Mode | How it works | Start from PowerShell |
| --- | --- | --- |
| Manual conditions | Set carbon intensity, electricity price and region availability. The controller places the worker according to the selected objective. | `./scripts/start_simulation.ps1` |
| Automatic carbon placement | The job controller prefers ready workers on the lower-intensity node. The placement controller can relocate a mobile worker while a reserve handles trips. | `./scripts/start_simulation.ps1 -CarbonDemo` |

Both modes require the tools and routing files in the [Kubernetes guide](kubernetes.md).

**Manual use.** Open [placement controls](http://127.0.0.1:18010/), change the regional conditions and apply them. Compare the requested region with the node of the ready pod. The [trip map](http://127.0.0.1:28001/) uses this cluster.

**Automatic use.** On an idle cluster, run `uv run --frozen python -m scripts.run_carbon_demo` to publish readings, submit trips and exercise rollback. Use the [automatic placement controls](http://127.0.0.1:28010/) and [trip map](http://127.0.0.1:38001/). A move needs at least 20% improvement sustained for 10 seconds and a 60-second cooldown. The controller drains the mobile worker, checks the replacement and restores the previous eligible placement if rollout fails. Stale readings hold placement and return dispatch to round-robin.

For programmatic access, `GET /api/state` returns readings and placement, and `GET /api/events` pages through stored events. [Placement API](../fuel_stop/placement_app.py) · [Monitoring](monitoring.md)
