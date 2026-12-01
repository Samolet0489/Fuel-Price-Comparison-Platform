# ADR 0005: Use simulated carbon readings for trip dispatch and worker placement

- Date: 28 November 2026
- Status: Carbon-aware dispatch, automatic relocation, and rollback verified
  in the carbon demo on virtual kind nodes.

## Context

The assessment uses two virtual worker nodes on one host. The same carbon
reading informs two decisions with different costs. Assigning the next trip
to an existing worker is cheap. Moving a worker changes available capacity and
requires Kubernetes to replace a pod safely. Operators need to see the signal,
the assigned worker, and the actual placement.

## Decision

Keep dispatch and placement in separate controllers. In `-CarbonDemo`, the
simulator sends timestamped regional readings to the placement controller. The
trip job controller reads its `GET /api/state` endpoint for the readings and
node-to-region mapping. It prefers the lower-intensity node when eligible
workers are available in both regions. Readiness, capacity, and drain checks
still govern worker eligibility. Equal readings use round-robin to break
ties. A missing, stale, or unavailable feed or incomplete node mapping falls
back to round-robin. Readings are stale after 12 seconds.

The placement controller requires at least a 20% improvement sustained for
10 seconds and a 60-second cooldown between moves. PostgreSQL stops new
assignments to the mobile Deployment while its active work finishes. The reserve
worker continues serving trips. A drain that hits the 20-second timeout is
cancelled. Once the drain finishes, the placement controller changes the
Deployment's node selector. It checks the replacement's node, readiness, and
image digest before resuming assignments. A failed rollout restores the
previous placement when it is still eligible. Stale readings hold placement.

## Alternatives and trade-offs

Round-robin is a reliable baseline when the signal is unavailable. Carbon
preference adds a read of the simulator state to dispatch when workers span
both regions. The request has a one-second timeout, so a slow simulator adds
bounded latency to assignment. A sustained improvement threshold and a
cooldown limit unnecessary pod rollouts. Draining and rollback add
coordination but let the reserve continue serving work during a move.

Simulated intensity in grams of CO₂ equivalent per kilowatt-hour makes the
assessment repeatable. Grafana shows the signal, its age, job activity, and
actual placement. Estimating emissions would require measuring energy use and
using appropriate carbon data.

## Verification

The [automatic demo script](../../scripts/run_carbon_demo.py) verifies the
cleaner-node preference, round-robin after the feed goes stale, and dispatch
to the other node after the signal flips. It also checks the drained move,
stale-placement hold, and a successful trip after rollback. See the
[demo guide](../demo.md) and [topology decision](0004-kubernetes-topologies.md).
