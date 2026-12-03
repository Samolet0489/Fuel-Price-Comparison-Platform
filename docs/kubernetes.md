# Local Kubernetes

The single-node kind cluster runs the API, job controller, PostgreSQL, OSRM and one planner worker. OSRM and the worker mount the prepared host data read-only. PostgreSQL uses a separate persistent volume that survives pod replacement. Deleting the cluster deletes its local database storage.

## Start and use

Use PowerShell 7, Docker Desktop with Linux containers, `uv`, `kubectl` and `kind`. Put kind on PATH or at `.local/kubernetes/kind.exe`. Prepare `data/osrm` with the [routing setup](deployment.md#prepare-routing-data), then run:

```powershell
./scripts/start_kubernetes.ps1
kubectl --kubeconfig .local/kubernetes/config --context kind-fuel-stop -n fuel-stop get pods,svc,pvc
```

Open the [trip map](http://127.0.0.1:18001/) or [API](http://127.0.0.1:18001/docs). On an idle cluster, `./scripts/check_kubernetes.ps1` submits trips and restarts the worker and database pods to check persistence.

For multiple workers, use [regional placement](simulation.md) or the [two-node K3s configuration](k3s-two-laptops.md).
