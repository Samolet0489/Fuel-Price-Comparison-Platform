# FuelRoute on two laptops with K3s

This runbook documents the earlier physical deployment design. The current
[assessment demo](demo.md) runs on virtual kind nodes on one host.

Use a dedicated K3s lab with one Linux VM on each physical laptop. Laptop A runs
the K3s server, PostgreSQL, the public API, the controller, OSRM and worker A.
Laptop B joins as a K3s agent and runs worker B. Each worker has its own Deployment
and Service. The controller probes both and rotates assignments across ready workers.
The shared catalogue Service serves the map's station requests.

## 1. Connect the Linux VMs

Use two Linux x86-64 VMs with stable, mutually reachable private IPs. Verify
their addresses and connectivity before installing. With default Flannel VXLAN,
allow TCP 6443 from the agent to the server and UDP 8472 and TCP 10250 between
the VMs. Keep these ports on the lab network. See the
[K3s network requirements](https://docs.k3s.io/installation/requirements#networking).

On laptop A's VM:

```bash
curl -fsSLo /tmp/install-k3s.sh https://get.k3s.io
sudo sh /tmp/install-k3s.sh server --node-name fuelroute-a --disable traefik --disable servicelb
sudo k3s --version
sudo k3s kubectl get nodes -o wide
```

Transfer `/var/lib/rancher/k3s/server/agent-token` from A to B over an authorized
private channel. Store it on B in a root-owned file with mode `0600`, for example
`/etc/rancher/k3s/fuelroute-agent-token`. On B, use A's private VM IP and the same
K3s version reported on A:

```bash
SERVER_IP='<laptop-a-vm-ip>'
K3S_VERSION='<exact-version-from-a>'
curl -fsSLo /tmp/install-k3s.sh https://get.k3s.io
sudo env INSTALL_K3S_VERSION="$K3S_VERSION" sh /tmp/install-k3s.sh agent \
  --server "https://$SERVER_IP:6443" --node-name fuelroute-b \
  --token-file /etc/rancher/k3s/fuelroute-agent-token
```

On A, wait for both nodes and label them:

```bash
sudo k3s kubectl wait --for=condition=Ready node/fuelroute-a node/fuelroute-b --timeout=180s
sudo k3s kubectl label node fuelroute-a fuelroute.io/laptop=a --overwrite
sudo k3s kubectl label node fuelroute-b fuelroute.io/laptop=b --overwrite
sudo k3s kubectl get nodes -o wide -L fuelroute.io/laptop
```

## 2. Build once and provision both VMs

Build from the same committed checkout you will deploy. The following PowerShell
commands use Docker Desktop with Linux containers and the prepared `data/osrm`
directory. If needed, run `uv run --frozen python -m scripts.prepare_osrm` first.

```powershell
$release = (git rev-parse HEAD).Trim()
New-Item -ItemType Directory -Force .local/k3s | Out-Null
docker buildx build --platform linux/amd64 --provenance=false --load -t "fuel-stop-worker:$release" .
if ($LASTEXITCODE -ne 0) { throw 'Worker build failed' }
docker buildx build --platform linux/amd64 --provenance=false --load -f Dockerfile.jobs -t "fuel-stop-jobs:$release" .
if ($LASTEXITCODE -ne 0) { throw 'API/controller build failed' }
docker save -o .local/k3s/images.tar "fuel-stop-worker:$release" "fuel-stop-jobs:$release"
if ($LASTEXITCODE -ne 0) { throw 'Image export failed' }
$graph = (Get-ChildItem data/osrm -File | Where-Object Name -match '^austria\.osrm(\.|$)').Name
if (-not ($graph -contains 'austria.osrm.partition')) { throw 'Prepare the OSRM graph first' }
tar.exe -czf .local/k3s/routing-a.tar.gz -C data/osrm @graph austria-boundary.geojson stations.json
if ($LASTEXITCODE -ne 0) { throw 'Routing data export failed' }
"Release: $release"
```

Copy `images.tar` to the home directory of the administrator on **both** VMs.
Copy `routing-a.tar.gz` to A. Copy `data/osrm/austria-boundary.geojson` and
`data/osrm/stations.json` directly to B. Use SSH/SCP or your normal private
file-transfer method. On **both** VMs:

```bash
sudo k3s ctr -n k8s.io images import "$HOME/images.tar"
sudo k3s ctr -n k8s.io images list | grep 'fuel-stop-'
sudo install -d -m 0755 /fuel-stop-routing-data
```

On A:

```bash
sudo tar -xzf "$HOME/routing-a.tar.gz" -C /fuel-stop-routing-data
sudo chmod a+r /fuel-stop-routing-data/austria.osrm* /fuel-stop-routing-data/*.geojson /fuel-stop-routing-data/stations.json
```

On B:

```bash
sudo install -m 0644 "$HOME/austria-boundary.geojson" "$HOME/stations.json" /fuel-stop-routing-data/
```

Compare `sha256sum /fuel-stop-routing-data/austria-boundary.geojson /fuel-stop-routing-data/stations.json`
on both VMs. The workers mount their local copies read-only and both use the OSRM
Service on A. PostgreSQL uses a K3s `local-path` volume on A. The database, control
plane and OSRM depend on A. See [K3s image imports](https://docs.k3s.io/add-ons/import-images).

## 3. Deploy and capture evidence

On A's VM, from the same committed checkout used to build the images:

```bash
set -eo pipefail
release=$(git rev-parse HEAD)
sudo k3s kubectl apply -f deploy/kubernetes/base/platform/namespace.yaml
existing=$(sudo k3s kubectl -n fuel-stop get secret fuel-stop-db --ignore-not-found -o name)
if [ -z "$existing" ]; then
  printf 'PGPASSWORD=%s\n' "$(openssl rand -hex 24)" |
    sudo k3s kubectl -n fuel-stop create secret generic fuel-stop-db --from-env-file=/dev/stdin
fi
sudo k3s kubectl kustomize deploy/kubernetes/k3s |
  sed -e "s/fuel-stop-worker:0\.2\.0/fuel-stop-worker:$release/g" \
      -e "s/fuel-stop-jobs:local/fuel-stop-jobs:$release/g" > /tmp/fuelroute-k3s.yaml
sudo k3s kubectl apply --dry-run=server -f /tmp/fuelroute-k3s.yaml
sudo k3s kubectl apply -f /tmp/fuelroute-k3s.yaml
sudo k3s kubectl -n fuel-stop rollout status statefulset/postgres --timeout=10m
for deployment in osrm fuel-stop-api fuel-stop-controller fuel-stop-worker-a fuel-stop-worker-b; do
  sudo k3s kubectl -n fuel-stop rollout status "deployment/$deployment" --timeout=10m
done
sudo k3s kubectl get nodes -o wide -L fuelroute.io/laptop
sudo k3s kubectl -n fuel-stop get pods -o wide
sudo k3s kubectl -n fuel-stop get pods -l app=fuel-stop-worker \
  -o 'custom-columns=POD:.metadata.name,NODE:.spec.nodeName,IMAGE:.status.containerStatuses[0].imageID'
sudo k3s kubectl -n fuel-stop port-forward service/fuel-stop-api 18001:8001
```

Run the following in a second terminal on A, from the repository:

```bash
uv run --frozen python -m scripts.check_k3s_workers --node-a fuelroute-a --node-b fuelroute-b
```

The check submits Vienna to Graz through the public API and requires a `SUCCEEDED`
job from each named worker and node. Keep the job IDs, pod names, image IDs,
and `get nodes` output for the demo. Match each reported node to its physical laptop.
If you prefer to run the test on Windows, keep the port-forward running in the
VM and use an SSH tunnel from Windows: `ssh -N -L 18001:127.0.0.1:18001 user@VM_A`.

This overlay uses a new namespace on a dedicated lab cluster. It is separate from
the local placement simulation. Registry publishing, monitoring on the physical
cluster, and controller-managed relocation are separate milestones.
