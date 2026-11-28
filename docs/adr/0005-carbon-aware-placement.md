# ADR 0005: Reconcile worker placement from simulated carbon conditions

- Date: 28 November 2026
- Status: Placement and rollback implemented in the local lab. Automatic signal
  generation and graceful relocation of independent workers are proposed.

## Context

The course demo needs to show how a change in regional carbon intensity
triggers a worker move. Operators need to see the signal, the requested
placement, and the node where a ready worker actually runs. Active trip jobs
also need a defined recovery path during a move or failure.

## Decision

Keep the placement controller separate from the trip job controller. The
placement controller evaluates eligible Kubernetes nodes and patches the
planner Deployment's scheduling selector. Kubernetes rolls out the replacement.
The job controller keeps checking worker readiness and dispatching trip
attempts. Prometheus and Grafana expose the configured simulated conditions
and observed worker placement separately.

The local lab reads operator-entered carbon or electricity-price values from
a scenario ConfigMap and reacts automatically to qualifying changes. It uses
a 10% improvement threshold and a 30-second cooldown for voluntary moves.
The controller observes rollout progress and can restore the previous
eligible placement after a failed rollout.

## Alternatives and trade-offs

Moving pods manually gives the operator control but breaks the link between
the signal and the scheduling decision. Preferring an existing worker at job
dispatch would avoid a rollout and may suit workloads already deployed in
both regions. The course demo also needs to show automatic redeployment.
The controller-based approach makes the decision and resulting placement
observable, at the cost of rollout delay and coordination with active jobs.

Simulated intensity makes the demonstration repeatable. It represents a
regional input in grams of CO₂ equivalent per kilowatt-hour. Measuring actual
emissions would also require energy use and appropriate carbon data.

## Proposed checkpoint behavior

Add a simulator that publishes timestamped readings automatically. Require a
20% improvement sustained for 10 seconds and a 60-second cooldown. When readings
are stale, hold placement and keep dispatching round-robin among healthy
workers. Before moving one independently addressable worker, stop assigning
it new jobs, let its in-flight attempt finish, and keep the other worker
available. Cancel on drain timeout. Resume assignments after verifying the
replacement's node, readiness, and image. Restore the previous placement on a
failed rollout. Add Grafana panels for reading age and relocation outcomes.

## Verification

The [local placement lab](../simulation.md) verified that a change to the
simulated conditions caused a real pod rollout between virtual nodes.
The [recovery check](../../scripts/check_recovery.py) demonstrated rollback
after a readiness failure and successful retry on another worker after an
interruption. The two-laptop overlay has separate worker Services
([ADR 0004](0004-kubernetes-topologies.md)). It still needs the automatic
signal, drain workflow, and physical-node relocation demo.
