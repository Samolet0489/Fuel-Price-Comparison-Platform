# ADR 0001: Start with a stateless fuel-stop worker

- Date: 21 November 2026
- Status: Accepted for the worker boundary. Routing and deployment choices superseded.

## Context

The first milestone needed to establish a fuel-planning contract and verify the
calculation independently of how the browser submitted trips. Road distance
matters because a detour can make a lower pump price more expensive overall.

## Decision

Implement a stateless FastAPI worker with a synchronous `POST /plan` endpoint.
Separate the fuel calculation from routing, station, and price providers. Use
saved provider responses to test reachability, tank limits, arrival reserve,
and cost ranking deterministically. Keep trip persistence outside the worker.

The first design selected hosted OpenRouteService and one worker Deployment
with two replicas constrained to different nodes. [ADR 0002](0002-local-osrm.md)
replaced hosted routing with local OSRM. [ADR 0004](0004-kubernetes-topologies.md)
replaced the shared Deployment topology for the virtual-node assessment.
[ADR 0003](0003-persistent-trip-jobs.md) records the later public API and database
boundary. [ADR 0005](0005-carbon-aware-placement.md) records worker placement.

## Alternatives and trade-offs

Straight-line distance was simpler to obtain, but could not establish road
reachability or account for detour fuel. Combining the public API, persistence,
and planning in a single process would have simplified the first deployment.
The separate worker made routing providers replaceable and allowed the same
planner image to run on multiple nodes. It added an internal HTTP contract that
the services must maintain.

## Verification

[Planner regression tests](../../tests/test_planner.py) exercise the worker's
calculation with repeatable inputs. The worker contract remains in use by the
job controller. The linked ADRs record the evidence for the later services.
