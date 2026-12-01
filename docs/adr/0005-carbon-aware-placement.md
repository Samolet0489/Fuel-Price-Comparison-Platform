# ADR 0005: Reconcile worker placement from simulated carbon conditions

- Date: 28 November 2026
- Status: Automatic signal, draining, and rollback implemented in the isolated
  local carbon demo. Physical-node relocation awaits verification.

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

## Automatic checkpoint demo

The simulator publishes timestamped readings automatically. The checkpoint
overlay requires a 20% improvement sustained for 10 seconds and a 60-second
cooldown. When readings are stale, placement holds and the job controller
continues using healthy workers. PostgreSQL coordinates the drain with job
claiming for the mobile Deployment, including replacement pods. A separate
reserve Deployment continues serving jobs while active work finishes.
The controller cancels the move on drain timeout. It resumes assignments
after checking the replacement's node, readiness, and image digest.
Grafana exposes reading age, job activity, and the relocation lifecycle.

## Verification

The [local placement lab](../simulation.md) verified that a change to the
simulated conditions caused a real pod rollout between virtual nodes.
The [recovery check](../../scripts/check_recovery.py) demonstrated rollback
after a readiness failure and successful retry on another worker after an
interruption. The [automatic demo script](../../scripts/run_carbon_demo.py)
exercises a drained move, stale-reading hold, and recovery from an injected
readiness fault. The two-laptop overlay has separate worker Services
([ADR 0004](0004-kubernetes-topologies.md)). The automatic demo currently
runs on virtual kind nodes.
