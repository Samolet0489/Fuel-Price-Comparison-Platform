# ADR 0004: Use kind locally and independent workers for the two-laptop K3s lab

- Date: 28 November 2026
- Status: Local topology implemented. Two-laptop manifests exercised on virtual
  nodes. Physical K3s deployment awaits verification.
- Supersedes: The two-replica, shared Deployment choice in [ADR 0001](0001-first-worker.md)
  for the two-laptop target.

## Context

Development needs a reproducible cluster on one machine. The course
demonstration requires proof that each physical laptop completed a trip and
a topology where the controller can address each planned worker independently.

## Decision

Keep the single-node kind overlay for development. It runs one worker and
mounts the prepared routing data from the host. The regional placement lab
uses separate virtual kind nodes to exercise scheduling and rollback.

For the two-laptop K3s target, use a separate overlay with one Deployment and
Service per worker. Give both Deployments the same planner image and schedule
them on different labelled nodes. Stable Service names let the job controller
probe and select a specific worker even when Kubernetes replaces its pod.
Record the actual pod and node from the worker health response. A shared
catalogue Service serves the map's station requests.

Laptop A runs the K3s server, PostgreSQL, OSRM, API, and job controller.
Laptop B joins as an agent. PostgreSQL uses a node-local `local-path` volume
on A. Both workers have read-only local copies of the catalogue and boundary
and use the OSRM graph served from A. For the initial lab, import the same
commit-tagged image archive on both VMs. Registry-based delivery is a separate
CI/CD milestone.

## Alternatives and trade-offs

One Deployment with anti-affinity can spread pods across nodes. It manages
them as one workload, which makes targeting a single worker for a controlled
move harder. Independent Deployments add manifests and explicit node labels
while giving each worker a stable endpoint and a separate rollout.

Node-local storage is straightforward for the lab. Losing laptop B can leave
the worker on A available. Losing A removes the control plane, database,
and routing service, so B alone cannot finish public trip jobs. Replicating
those services would require additional infrastructure and storage.

## Verification

The K3s overlay passed server-side validation in a temporary two-node kind
cluster. Both worker pods used the same image digest on different virtual
nodes. Public API jobs `37f993ef-b36b-4b27-a3f5-37bf49fec9f2` and
`54c60f60-2c4e-46b5-bac4-370b5bae62cb` both reached `SUCCEEDED`, one per
worker. The physical acceptance check still requires two joined K3s VMs,
one per laptop, and a completed job associated with each node. See the
[two-laptop runbook](../k3s-two-laptops.md).
