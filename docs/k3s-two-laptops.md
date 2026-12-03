# Two-node K3s deployment

The [K3s overlay](../deploy/kubernetes/k3s) gives each worker its own Deployment and Service. Node A hosts PostgreSQL, OSRM, the public API, the job controller and worker A. Node B hosts worker B. Each completed trip identifies its worker and node. Physical deployment requires a K3s server and agent on connected Linux machines. The two-node topology has been exercised on virtual kind nodes.

## Provision

1. Join the agent to the server on a private network using the [K3s installation guide](https://docs.k3s.io/quick-start). Label the nodes `fuelroute.io/laptop=a` and `fuelroute.io/laptop=b` using `kubectl label node <node-name> <label>`.
2. Build `fuel-stop-worker:0.2.0` from `Dockerfile` and `fuel-stop-jobs:local` from `Dockerfile.jobs` for the nodes' CPU architecture. Export them with `docker save` and import them into containerd on each node with `sudo k3s ctr images import images.tar`. The overlay expects these local image tags.
3. Put the [prepared routing files](deployment.md#prepare-routing-data) under `/fuel-stop-routing-data`. Node A needs the OSRM graph, boundary and station catalogue. Node B needs matching copies of `austria-boundary.geojson` and `stations.json`. Enable the `local-path` storage class for PostgreSQL.
4. Apply `deploy/kubernetes/base/platform/namespace.yaml`. In the `fuel-stop` namespace, create the `fuel-stop-db` Secret with a `PGPASSWORD` key on first installation. Reuse it with an existing database.

## Start and check

From a checkout on the server:

```bash
sudo k3s kubectl apply -k deploy/kubernetes/k3s
sudo k3s kubectl -n fuel-stop get pods -o wide
sudo k3s kubectl -n fuel-stop port-forward service/fuel-stop-api 18001:8001
```

Once the pods are ready, run `uv run --frozen python -m scripts.check_k3s_workers --node-a <server-node-name> --node-b <agent-node-name>` in a second terminal. The check submits trips and requires a successful job on each named node.
