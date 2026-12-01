"""Local-demo controls, Kubernetes reconciliation and Prometheus observations."""
import json
import logging
import os
import ssl
import threading
import time
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response
from prometheus_client import CollectorRegistry, Counter, Gauge, generate_latest, CONTENT_TYPE_LATEST

from .carbon_demo import (CARBON_COOLDOWN_SECONDS, CARBON_IMPROVEMENT, DRAIN_TIMEOUT_SECONDS,
                          EXPECTED_IMAGE, FAULT_ANNOTATION, MOBILE_PREFIX, CarbonPolicy, CarbonReading)
from .placement import (COOLDOWN_SECONDS, LAST_CHANGE, MIN_IMPROVEMENT,
                        REGION_LABEL, REGIONS, Scenario, choose)

logger = logging.getLogger(__name__)
NAMESPACE = os.getenv("POD_NAMESPACE", "fuel-stop")
ROOT = f"/apis/apps/v1/namespaces/{NAMESPACE}/deployments/fuel-stop-worker"
CONFIG = f"/api/v1/namespaces/{NAMESPACE}/configmaps/fuel-stop-simulation"
SA = Path("/var/run/secrets/kubernetes.io/serviceaccount")
PREVIOUS_REGION = "simulation.fuel-stop/previous-ready-region"
MOVE_PENDING = "simulation.fuel-stop/move-pending"
FAILED_REGION = "simulation.fuel-stop/failed-region"
FAILED_SCENARIO = "simulation.fuel-stop/failed-scenario"
PLACEMENT_EVENT = "simulation.fuel-stop/audit-event"
MOVE_TIMEOUT_SECONDS = 60


class Kubernetes:
    def __init__(self):
        self.client = httpx.Client(
            base_url="https://kubernetes.default.svc",
            verify=ssl.create_default_context(cafile=str(SA / "ca.crt")), timeout=5)

    def request(self, method, path, payload=None):
        response = self.client.request(method, path, json=payload, headers={
            "Authorization": f"Bearer {(SA / 'token').read_text().strip()}",
            "Content-Type": "application/merge-patch+json" if method == "PATCH" else "application/json"})
        response.raise_for_status()
        return response.json()

    def scenario(self):
        obj = self.request("GET", CONFIG)
        return Scenario.model_validate_json(obj["data"]["scenario.json"])

    def save(self, scenario):
        obj = self.request("GET", CONFIG)
        return self.request("PATCH", CONFIG, {
            "metadata": {"resourceVersion": obj["metadata"]["resourceVersion"]},
            "data": {"scenario.json": scenario.model_dump_json()}})

    def worker_idle(self, pod_ip):
        host = f"[{pod_ip}]" if ":" in pod_ip else pod_ip
        try:
            with httpx.Client(trust_env=False, timeout=1) as client:
                response = client.get(f"http://{host}:8000/health/idle")
                return response.raise_for_status().json().get("idle") is True
        except (httpx.HTTPError, ValueError):
            return False


def placement_event(now, target, outcome, reason):
    return {"key": str(uuid4()), "time": now, "target": target, "outcome": outcome, "reason": reason}


class Placement:
    def __init__(self, kube, demo_jobs=None, history=None):
        self.kube = kube
        self.demo_jobs = demo_jobs
        self.history = history
        self.history_loaded = False
        self.last_kube_event = None
        self.carbon_reading = None
        self.carbon_policy = CarbonPolicy()
        self.drain_started = False
        self.drain_waited = False
        self.cancelled_signal = None
        self.lock = threading.Lock()
        self.snapshot = {"healthy": False, "reason": "Starting controller", "pods": [], "nodes": []}
        self.events = []
        self.registry = CollectorRegistry()
        self.carbon = Gauge("fuel_sim_carbon_g_per_kwh", "Simulated carbon intensity, not measured emissions", ["region"], registry=self.registry)
        self.price = Gauge("fuel_sim_price_eur_per_kwh", "Simulated electricity price", ["region"], registry=self.registry)
        self.available = Gauge("fuel_sim_available", "Simulated location availability", ["region"], registry=self.registry)
        self.target = Gauge("fuel_placement_target", "Requested worker region", ["region"], registry=self.registry)
        self.running = Gauge("fuel_worker_ready_pods", "Observed ready non-terminating worker pods", ["region"], registry=self.registry)
        self.node_ready = Gauge("fuel_placement_node_ready", "Observed Kubernetes node readiness", ["node", "region"], registry=self.registry)
        self.pod_info = Gauge("fuel_worker_pod_info", "Observed worker pod identity and readiness", ["pod", "node", "region"], registry=self.registry)
        self.enabled = Gauge("fuel_placement_enabled", "Automatic placement enabled", registry=self.registry)
        self.objective = Gauge("fuel_placement_objective", "Selected simulated objective", ["objective"], registry=self.registry)
        self.healthy = Gauge("fuel_placement_controller_healthy", "Last Kubernetes reconciliation succeeded", registry=self.registry)
        self.changes = Counter("fuel_placement_changes_total", "Requested placement changes", ["region"], registry=self.registry)
        self.last_change = Gauge("fuel_placement_last_change_timestamp_seconds", "Last requested placement change", registry=self.registry)
        self.carbon_age = Gauge("fuel_sim_carbon_reading_age_seconds", "Age of simulated carbon reading", registry=self.registry)
        self.carbon_fresh = Gauge("fuel_sim_carbon_reading_fresh", "Carbon reading is fresh", registry=self.registry)
        self.outcomes = Counter("fuel_placement_outcomes_total", "Placement lifecycle events",
                                ["outcome"], registry=self.registry)
        for phase in ("drain_started", "drain_waiting", "drain_cancelled", "move_requested", "move_ready",
                      "rollback_requested", "rollback_ready"):
            self.outcomes.labels(phase)
        self.draining = Gauge("fuel_placement_draining", "Mobile worker dispatch is paused", registry=self.registry)

    def record(self, now, target, outcome, reason):
        self.store_event(placement_event(now, target, outcome, reason))

    def store_event(self, event):
        entry = {field: value for field, value in event.items() if field != "key"}
        if self.history is not None:
            event_id = self.history.save_placement_event(event)
            if event_id is None:
                return
            entry["id"] = event_id
        self.outcomes.labels(event["outcome"]).inc()
        with self.lock:
            self.events = ([entry] + self.events)[:30]

    def patch_with_event(self, patch, event):
        # Journal Kubernetes transitions in the same patch as the move. If the
        # DB write fails, the next reconciliation replays this UUID before moving again.
        if self.history is not None:
            patch["metadata"]["annotations"][PLACEMENT_EVENT] = json.dumps(event)
        self.kube.request("PATCH", ROOT, patch)
        self.store_event(event)
        self.last_kube_event = event["key"]

    def resume(self):
        if self.demo_jobs is not None:
            self.demo_jobs.resume(MOBILE_PREFIX)
            self.draining.set(0)
            self.drain_started = self.drain_waited = False

    def reconcile(self):
        scenario = self.kube.scenario()
        demo = self.demo_jobs is not None
        with self.lock:
            reading = self.carbon_reading
        if demo:
            scenario = scenario.model_copy(deep=True)
            scenario.enabled = True
            scenario.objective = "carbon"
            if reading:
                scenario.locations.at.carbon_g_kwh = reading.at
                scenario.locations.de.carbon_g_kwh = reading.de
        deployment = self.kube.request("GET", ROOT)
        if self.history is not None:
            if not self.history_loaded:
                events = self.history.placement_events(30)
                with self.lock:
                    self.events = events
                self.history_loaded = True
            audit = deployment["metadata"].get("annotations", {}).get(PLACEMENT_EVENT)
            if audit:
                event = json.loads(audit)
                if event["key"] != self.last_kube_event:
                    self.store_event(event)
                    self.last_kube_event = event["key"]
        nodes = self.kube.request("GET", "/api/v1/nodes")["items"]
        pods = self.kube.request("GET", f"/api/v1/namespaces/{NAMESPACE}/pods?labelSelector=app%3Dfuel-stop-worker")["items"]
        node_regions, ready_regions, observations = {}, set(), []
        self.node_ready.clear()
        for node in nodes:
            region = node["metadata"].get("labels", {}).get(REGION_LABEL)
            if region not in REGIONS:
                continue
            name = node["metadata"]["name"]
            ready = any(c["type"] == "Ready" and c["status"] == "True" for c in node.get("status", {}).get("conditions", []))
            ready = ready and not node.get("spec", {}).get("unschedulable", False)
            # Do not choose a node with an untolerated scheduling taint.
            ready = ready and not any(t["effect"] in ("NoSchedule", "NoExecute") for t in node.get("spec", {}).get("taints", []))
            node_regions[name] = region
            observations.append({"node": name, "region": region, "ready": ready})
            self.node_ready.labels(name, region).set(ready)
            if ready:
                ready_regions.add(region)
        counts = dict.fromkeys(REGIONS, 0)
        all_ready = dict.fromkeys(REGIONS, 0)
        pod_observations = []
        mobile_pods = []
        standby_ready = False
        self.pod_info.clear()
        for pod in pods:
            node = pod.get("spec", {}).get("nodeName", "pending")
            region = node_regions.get(node, "unassigned")
            terminating = bool(pod["metadata"].get("deletionTimestamp"))
            ready = not terminating and any(c["type"] == "Ready" and c["status"] == "True" for c in pod.get("status", {}).get("conditions", []))
            name = pod["metadata"]["name"]
            pod_observations.append({"pod": name, "node": node, "region": region, "ready": ready, "terminating": terminating,
                                     "simulated_failure": pod["metadata"].get("annotations", {}).get(FAULT_ANNOTATION) == "true"})
            self.pod_info.labels(name, node, region).set(ready)
            if ready and region in counts:
                all_ready[region] += 1
                if not demo or name.startswith(MOBILE_PREFIX):
                    counts[region] += 1
                    mobile_pods.append(pod)
                elif name.startswith("reserve-fuel-stop-worker-") and region in ready_regions:
                    standby_ready = True
        current = deployment["spec"]["template"]["spec"].get("nodeSelector", {}).get(REGION_LABEL)
        annotations = deployment["metadata"].get("annotations", {})
        last = float(annotations.get(LAST_CHANGE, "0"))
        now = time.time()
        scenario_id = sha256(scenario.model_dump_json().encode()).hexdigest()
        if demo and reading and reading.fail_replacement:
            scenario_id += "-fault"
        if self.cancelled_signal != scenario_id:
            self.cancelled_signal = None
        failed_region = annotations.get(FAILED_REGION) if annotations.get(FAILED_SCENARIO) == scenario_id else None
        eligible = ready_regions - {failed_region}
        decision = (self.carbon_policy.decide(reading, scenario, current, eligible, last, now) if demo
                    else choose(scenario, current, eligible, last, now))
        desired = deployment["spec"].get("replicas", 1)
        status = deployment.get("status", {})
        observed = status.get("observedGeneration", 0) >= deployment["metadata"]["generation"]
        settled = (observed
                   and status.get("updatedReplicas", 0) == desired
                   and status.get("replicas", 0) == desired
                   and counts.get(current, 0) == desired)
        expected_image = annotations.get(EXPECTED_IMAGE)
        ready_images = {container["imageID"].rsplit("@", 1)[-1]
                        for pod in mobile_pods for container in pod.get("status", {}).get("containerStatuses", [])
                        if container.get("name") == "worker" and container.get("imageID")}
        if demo and expected_image:
            settled = settled and ready_images == {expected_image}
        previous = annotations.get(PREVIOUS_REGION)
        environments = scenario.locations.model_dump()
        deadline_exceeded = observed and any(
            c.get("type") == "Progressing" and c.get("status") == "False"
            and c.get("reason") == "ProgressDeadlineExceeded" for c in status.get("conditions", [])
        )
        pending = annotations.get(MOVE_PENDING) == current and current in REGIONS
        failed = not settled and (deadline_exceeded or (pending and now - last >= MOVE_TIMEOUT_SECONDS))
        reason = decision.reason
        target = None
        changes = {}
        outcome = "move_requested"
        if failed:
            # The annotation survives a controller restart. Older deployments
            # may still have the original ready pod during a failed rollout.
            if previous not in REGIONS and not annotations.get(FAILED_REGION):
                previous = next((region for region in REGIONS if region != current and counts[region]), None)
            if previous in ready_regions and previous != current and environments[previous]["available"]:
                target = previous
                changes = {PREVIOUS_REGION: None, FAILED_REGION: current, FAILED_SCENARIO: scenario_id}
                reason = "Worker rollout failed; restoring the previous healthy placement"
                outcome = "rollback_requested"
            else:
                reason = "Worker rollout failed; no previous eligible placement to restore"
        elif failed_region and current != failed_region and not settled:
            reason = "Waiting for the restored worker to become ready"
        elif decision.target and decision.target != current:
            unavailable = current not in ready_regions or not environments.get(current, {}).get("available", False)
            if settled or (unavailable and not demo):
                target = decision.target
                changes = {PREVIOUS_REGION: current if counts.get(current) else None,
                           FAILED_REGION: None, FAILED_SCENARIO: None}
            else:
                reason = "Waiting for the previous worker rollout to finish"
        elif failed_region and settled:
            reason = "Previous placement is ready; change the scenario to retry the failed region"
        if demo and target and outcome == "move_requested":
            if not standby_ready or len(ready_images) != 1 or self.cancelled_signal == scenario_id:
                target = None
                reason = ("Drain timed out; waiting for a new carbon scenario" if self.cancelled_signal == scenario_id
                          else "Waiting for a ready standby and a verified mobile image")
            else:
                elapsed, active = self.demo_jobs.drain(MOBILE_PREFIX)
                self.draining.set(1)
                if not self.drain_started:
                    self.record(now, target, "drain_started", "Stopped assigning new jobs to the mobile worker")
                    self.drain_started = True
                if elapsed >= DRAIN_TIMEOUT_SECONDS:
                    self.cancelled_signal = scenario_id
                    self.record(now, target, "drain_cancelled", "Drain timed out; worker remains at its current node")
                    self.resume()
                    target = None
                    reason = "Drain timed out; holding placement"
                elif active or not all(pod.get("status", {}).get("podIP") and
                                       self.kube.worker_idle(pod["status"]["podIP"]) for pod in mobile_pods):
                    if not self.drain_waited:
                        self.record(now, target, "drain_waiting", "Waiting for the mobile worker's active job to finish")
                        self.drain_waited = True
                    target = None
                    reason = "Draining mobile worker; waiting for active work"
                else:
                    changes[EXPECTED_IMAGE] = next(iter(ready_images))
        if target:
            patch = {
                "metadata": {"resourceVersion": deployment["metadata"]["resourceVersion"],
                             "annotations": {LAST_CHANGE: str(now), MOVE_PENDING: target, **changes}},
                "spec": {"template": {"spec": {"nodeSelector": {REGION_LABEL: target}}}}}
            if demo:
                fault = "true" if outcome == "move_requested" and reading and reading.fail_replacement else None
                patch["spec"]["template"]["metadata"] = {"annotations": {FAULT_ANNOTATION: fault}}
            self.patch_with_event(patch, placement_event(now, target, outcome, reason))
            current, last = target, now
            settled = False
            self.changes.labels(current).inc()
        elif settled and pending:
            outcome = "rollback_ready" if annotations.get(FAILED_REGION) else "move_ready"
            self.patch_with_event({"metadata": {
                "resourceVersion": deployment["metadata"]["resourceVersion"],
                "annotations": {MOVE_PENDING: None, PREVIOUS_REGION: None, EXPECTED_IMAGE: None},
            }}, placement_event(now, current, outcome, "Worker ready on requested node"))
            self.resume()
        elif demo and not pending and (not self.drain_started or not standby_ready or not ready_images or decision.target == current
                                       or decision.target is None):
            if self.drain_started:
                self.record(now, current, "drain_cancelled", reason)
            self.resume()
        if demo:
            self.carbon_age.set(max(0, now - reading.observed_at) if reading else float("nan"))
            self.carbon_fresh.set(bool(reading and reading.fresh(now)))
        for region, environment in environments.items():
            self.carbon.labels(region).set(environment["carbon_g_kwh"])
            self.price.labels(region).set(environment["price_eur_kwh"])
            self.available.labels(region).set(environment["available"])
            self.target.labels(region).set(current == region)
            self.running.labels(region).set(all_ready[region])
        self.enabled.set(scenario.enabled)
        for objective in ("carbon", "price"):
            self.objective.labels(objective).set(scenario.objective == objective)
        self.last_change.set(last)
        self.healthy.set(1)
        with self.lock:
            self.snapshot = {"healthy": True, "scenario": scenario.model_dump(), "target": current,
                             "target_ready": settled,
                             "reason": reason, "wait_seconds": decision.wait_seconds,
                             "last_change": last, "nodes": observations, "pods": pod_observations,
                             "observed_at": now, "carbon_demo": demo, "carbon": reading.model_dump() if reading else None,
                             "carbon_fresh": bool(reading and reading.fresh(now)),
                             "cooldown_seconds": CARBON_COOLDOWN_SECONDS if demo else COOLDOWN_SECONDS,
                             "minimum_improvement_percent": (CARBON_IMPROVEMENT if demo else MIN_IMPROVEMENT) * 100}

    def run(self, stop):
        while not stop.is_set():
            try:
                self.reconcile()
            except Exception as exc:
                logger.warning("Placement reconciliation failed (%s)", type(exc).__name__)
                self.healthy.set(0)
                with self.lock:
                    self.snapshot = {**self.snapshot, "healthy": False, "reason": "Cannot reconcile Kubernetes state; no new placement requested"}
            stop.wait(2)


@asynccontextmanager
async def lifespan(app):
    kube = Kubernetes()
    demo = os.getenv("CARBON_DEMO") == "true"
    history = None
    if demo or os.getenv("PGHOST") or os.getenv("DATABASE_URL"):
        from .jobs import JobStore

        history = JobStore()
    app.state.placement = Placement(kube, demo_jobs=history if demo else None, history=history)
    stop = threading.Event()
    thread = threading.Thread(target=app.state.placement.run, args=(stop,), daemon=True)
    thread.start()
    yield
    stop.set()
    thread.join(timeout=10)
    kube.client.close()


app = FastAPI(title="Simulated regional placement", lifespan=lifespan)
web = Path(__file__).resolve().parents[1] / "web"


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(web / "simulation.html")


@app.get("/simulation.js", include_in_schema=False)
def script():
    return FileResponse(web / "simulation.js", media_type="text/javascript")


@app.get("/api/state")
def state():
    placement = app.state.placement
    with placement.lock:
        return {**placement.snapshot, "events": list(placement.events)}


@app.get("/api/events")
def placement_history(limit: int = Query(50, ge=1, le=100), before: int | None = Query(None, gt=0)):
    history = app.state.placement.history
    if history is None:
        raise HTTPException(503, "Placement event storage is unavailable")
    events = history.placement_events(limit + 1, before)
    return {"events": events[:limit], "next_before": events[limit - 1]["id"] if len(events) > limit else None}


@app.put("/api/scenario")
def update(scenario: Scenario, request: Request):
    # The demo binds only to localhost. Also reject browser cross-origin writes.
    origin = request.headers.get("origin")
    if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Cross-origin scenario changes are not allowed")
    if app.state.placement.demo_jobs is not None:
        raise HTTPException(409, "This lab uses timestamped automatic carbon readings")
    try:
        app.state.placement.kube.save(scenario)
    except httpx.HTTPError:
        raise HTTPException(503, "Could not save scenario; retry after checking controller health") from None
    return {"saved": True, "scenario": scenario.model_dump()}


@app.put("/api/carbon")
def publish_carbon(reading: CarbonReading, request: Request):
    placement = app.state.placement
    if placement.demo_jobs is None:
        raise HTTPException(404, "Carbon demo mode is disabled")
    if request.headers.get("origin") or not reading.fresh(time.time()):
        raise HTTPException(422, "Use the local simulator and a fresh observation timestamp")
    with placement.lock:
        previous = placement.carbon_reading
        if previous and reading.observed_at <= previous.observed_at:
            raise HTTPException(409, "Carbon readings must advance in time")
        placement.carbon_reading = reading
    return {"published": True}


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    if not app.state.placement.snapshot["healthy"]:
        raise HTTPException(503, "Waiting for successful Kubernetes reconciliation")
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(app.state.placement.registry), media_type=CONTENT_TYPE_LATEST)
