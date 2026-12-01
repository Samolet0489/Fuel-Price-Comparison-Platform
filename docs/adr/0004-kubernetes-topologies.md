# ADR 0004: Use independent workers for the virtual-node assessment

- Date: 28 November 2026
- Status: Two-node trip acceptance and the automatic carbon demo passed on
  virtual kind nodes.
- Supersedes: The two-replica, shared Deployment choice in [ADR 0001](0001-first-worker.md)
  for the two-node assessment.

## Context

Development needs a reproducible cluster on one machine. The assessment uses
virtual Kubernetes nodes and needs evidence that a worker on each of two
nodes completed a trip. It also needs a safe way to move one worker while
another can continue serving jobs.

## Decision

Keep the single-node kind overlay for development. It runs one worker and
mounts the prepared routing data from the host.

For the two-node trip acceptance check, use the application overlay at
`deploy/kubernetes/k3s` on a two-node kind cluster. Both nodes use the same
worker image. Each worker has its own Deployment and Service on a labelled
node. Stable Service names let the dispatcher probe and select a specific
worker across pod replacements. A shared catalogue Service serves station
requests. PostgreSQL, OSRM, the public API, and the trip controller run on
node A, and the API records the worker pod and node for each trip.

For the automatic carbon demo, use the `fuel-stop-carbon` kind cluster on
one host. It has two virtual worker nodes labelled Austria and Germany and
a separate infrastructure node for the API, PostgreSQL, OSRM, controllers,
and monitoring. The mobile worker can move between regions. The reserve stays
in place and can take jobs during the move. See [ADR 0005](0005-carbon-aware-placement.md).

## Alternatives and trade-offs

One Deployment with anti-affinity can spread pods across nodes. It manages
them as one workload, which makes targeting a single worker for a controlled
move harder. Independent Deployments add manifests and explicit node labels
while giving each worker a stable identity and a separate rollout.

Each setup keeps shared services on one node. Losing that node affects both
workers' ability to complete trips. Replicating those services would require
additional infrastructure and storage.

## Verification

The overlay passed server-side validation in a two-node kind cluster. Both
worker pods used the same image digest and each completed a live
Vienna-to-Graz trip through the public API. The carbon lab verified
carbon-aware dispatch, draining, relocation, and rollback.

[Two-node verification](../verification.md#two-node-deployment-acceptance-1-december-2026) ·
[Automatic carbon demo](../simulation.md#automatic-carbon-demo)
