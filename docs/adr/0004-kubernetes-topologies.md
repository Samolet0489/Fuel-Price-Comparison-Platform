# ADR 0004: Use kind locally and independent workers for the two-laptop K3s lab

- Date: 28 November 2026
- Status: Two-node acceptance passed with the K3s application overlay on
  virtual kind nodes.
- Supersedes: The two-replica, shared Deployment choice in [ADR 0001](0001-first-worker.md)
  for the two-laptop target.

## Context

Development needs a reproducible cluster on one machine. The course assessment
accepts two virtual nodes and requires evidence that a worker on each node
completed a trip. The controller needs an address for each independent worker.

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

The K3s overlay passed server-side validation in a two-node kind cluster.
Both worker pods used the same image digest and each completed a live
Vienna-to-Graz trip through the public API. The verification record gives the
job IDs, pods, and nodes. The physical deployment runbook describes how to
reproduce the topology on two machines.

[Two-node verification](../verification.md#two-node-deployment-acceptance-1-december-2026) ·
[Physical K3s runbook](../k3s-two-laptops.md)
