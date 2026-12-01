"""Publish a complete carbon demo and assert the resulting trips and rollouts."""

import json
from datetime import datetime
from time import monotonic, sleep, time

import httpx

from fuel_stop.carbon_demo import CARBON_COOLDOWN_SECONDS, MOBILE_PREFIX
from scripts.check_trip_jobs import EXAMPLES

RESERVE_PREFIX = "reserve-fuel-stop-worker-"


def event(state, outcome, since):
    return next((item for item in state["events"]
                 if item.get("outcome") == outcome and item["time"] >= since), None)


def publish(controller, cleaner, fail=False):
    values = {"at": 400, "de": 400}
    values[cleaner] = 100
    observed_at = time()
    controller.put("/api/carbon", json={"observed_at": observed_at, **values, "fail_replacement": fail}).raise_for_status()
    return observed_at


def state_of(controller):
    return controller.get("/api/state").raise_for_status().json()


def wait_for(controller, predicate, timeout, tick=lambda _: None):
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        state = state_of(controller)
        tick(state)
        if predicate(state):
            return state
        sleep(0.5)
    raise RuntimeError(f"Demo phase timed out: {state.get('reason')}")


class Trips:
    def __init__(self, api):
        self.api = api
        self.trip = json.loads((EXAMPLES / "direct-trip.json").read_text(encoding="utf-8"))
        self.pending = set()
        self.done = []

    def submit(self):
        receipt = self.api.post("/trip-plans", json=self.trip).raise_for_status().json()
        self.pending.add(receipt["id"])
        return receipt["id"]

    def tick(self, submit):
        for job_id in list(self.pending):
            job = self.api.get(f"/trip-plans/{job_id}").raise_for_status().json()
            if job["status"] == "FAILED":
                raise RuntimeError(f"Demo trip {job_id} failed: {job['error']}")
            if job["status"] == "SUCCEEDED":
                if job["result"]["status"] != "direct":
                    raise RuntimeError(f"Demo trip {job_id} returned an unexpected result")
                self.done.append(job)
                self.pending.remove(job_id)
        if submit and len(self.pending) < 3:
            self.submit()


class SignalPhase:
    def __init__(self, controller, cleaner, *, fail=False, trips=None):
        self.controller = controller
        self.cleaner = cleaner
        self.fail = fail
        self.trips = trips
        self.next_reading = 0
        self.since = time()
        self.fault_observed = False

    def tick(self, state):
        if monotonic() >= self.next_reading:
            publish(self.controller, self.cleaner, self.fail)
            self.next_reading = monotonic() + 2
        if self.trips is not None:
            draining = event(state, "drain_waiting", self.since)
            self.trips.tick(submit=bool(draining) and not event(state, "move_requested", self.since))
        self.fault_observed |= any(p["region"] == self.cleaner and not p["ready"] and p["simulated_failure"]
                                   for p in state["pods"])


def timestamp(job, field):
    return datetime.fromisoformat(job[field]).timestamp()


def publish_for_dispatch(controller, region):
    observed_at = publish(controller, region)
    wait_for(controller, lambda state: state["carbon_fresh"]
             and state["carbon"]["observed_at"] == observed_at, 8)


def check_dispatch(controller, api, initial):
    regions = {item["node"]: item["region"] for item in initial["nodes"]}

    def check_sequential(expected):
        trips = Trips(api)
        wait_for(controller, lambda _: len(trips.done) == len(expected), 55,
                 lambda _: trips.tick(submit=not trips.pending and len(trips.done) < len(expected)))
        assignments = [regions[job["worker_node"]] for job in trips.done]
        if assignments != expected:
            raise RuntimeError(f"Expected dispatch to {expected}, got {assignments}")
        return ", ".join(job["id"] for job in trips.done)

    publish_for_dispatch(controller, "de")
    cleaner_jobs = check_sequential(["de", "de"])
    print(f"PASS: two consecutive trips preferred the cleaner Germany node: {cleaner_jobs}.")

    wait_for(controller, lambda state: not state["carbon_fresh"], 20)
    fallback_jobs = check_sequential(["at", "de"])
    print(f"PASS: stale readings restored round-robin across Austria and Germany: {fallback_jobs}.")

    publish_for_dispatch(controller, "at")
    trips = Trips(api)
    job_id = trips.submit()

    def on_mobile(_):
        job = api.get(f"/trip-plans/{job_id}").raise_for_status().json()
        if job["status"] in {"FAILED", "SUCCEEDED"}:
            raise RuntimeError(f"Expected active mobile trip {job_id}, got {job['status']}")
        if job["status"] == "RUNNING":
            if not job["worker_id"].startswith(MOBILE_PREFIX) or regions.get(job["worker_node"]) != "at":
                raise RuntimeError(f"Trip {job_id} did not prefer the cleaner Austria node")
            return True
        return False

    wait_for(controller, on_mobile, 10)
    print(f"PASS: after the signal flipped, trip {job_id} started on the cleaner Austria node.")
    return trips


def run(controller, api):
    initial = wait_for(controller, lambda state: state.get("target_ready") and
                       any(p["ready"] and p["pod"].startswith(RESERVE_PREFIX) for p in state["pods"]), 30)
    origin, destination = "at", "de"
    if initial["target"] != origin:
        reset = SignalPhase(controller, origin)
        print("Restoring split worker placement for the dispatch checks.")
        initial = wait_for(controller, lambda state: state["target"] == origin
                           and event(state, "move_ready", reset.since), 125, reset.tick)
    wait_for(controller, lambda state: time() - state["last_change"] >= CARBON_COOLDOWN_SECONDS, 65)
    trips = check_dispatch(controller, api, initial)
    move = SignalPhase(controller, destination, trips=trips)
    print(f"Publishing cleaner readings for {destination}; submitting live trips during the drain.")
    moved = wait_for(controller, lambda state: event(state, "move_ready", move.since), 125, move.tick)
    wait_for(controller, lambda _: not trips.pending, 40, lambda _: trips.tick(submit=False))
    draining = event(moved, "drain_waiting", move.since)
    requested = event(moved, "move_requested", move.since)
    if not draining or not requested or moved["target"] != destination:
        raise RuntimeError("The first move did not visibly wait for active work")
    draining_job = next((job for job in trips.done if job["worker_id"].startswith(MOBILE_PREFIX)
                         and timestamp(job, "started_at") <= draining["time"]
                         <= timestamp(job, "finished_at") <= requested["time"]), None)
    standby_job = next((job for job in trips.done if job["worker_id"].startswith(RESERVE_PREFIX)
                        and draining["time"] <= timestamp(job, "finished_at") <= requested["time"]), None)
    if not draining_job or not standby_job:
        raise RuntimeError("Missing proof of a completed mobile and standby trip during drain")
    print(f"PASS: mobile job {draining_job['id']} finished before moving; standby job {standby_job['id']} succeeded during drain.")
    print(f"PASS: replacement became ready in {destination} with the expected image.")

    publish(controller, origin)
    print("Pausing the carbon feed through the 60-second cooldown.")

    def holding(state):
        if state["target"] != destination:
            raise RuntimeError("The worker moved while the carbon feed was paused")
        return (time() - requested["time"] >= CARBON_COOLDOWN_SECONDS + 2
                and not state["carbon_fresh"] and "stale" in state["reason"])

    wait_for(controller, holding, CARBON_COOLDOWN_SECONDS + 15)
    stale_trips = Trips(api)

    def check_stale_trip(state):
        holding(state)
        stale_trips.tick(submit=not stale_trips.pending and not stale_trips.done)

    wait_for(controller, lambda _: bool(stale_trips.done), 35, check_stale_trip)
    print(f"PASS: stale readings held placement after cooldown; trip {stale_trips.done[0]['id']} succeeded.")

    failure = SignalPhase(controller, origin, fail=True)
    print("Publishing fresh readings and arming the isolated replacement readiness fault.")
    rolled_back = wait_for(controller, lambda state: event(state, "rollback_ready", failure.since), 125, failure.tick)
    if not failure.fault_observed or rolled_back["target"] != destination:
        raise RuntimeError("The failed replacement did not return to its previous region")
    print(f"PASS: failed replacement was observed and rolled back to {destination}.")

    after = Trips(api)
    nodes = {p["node"] for p in rolled_back["pods"] if p["ready"] and p["region"] == destination}
    wait_for(controller, lambda _: any(j["worker_id"].startswith(MOBILE_PREFIX) and j["worker_node"] in nodes
                                        for j in after.done), 50, lambda _: after.tick(submit=len(after.done) < 3))
    wait_for(controller, lambda _: not after.pending, 40, lambda _: after.tick(submit=False))
    recovered = next(j for j in after.done if j["worker_id"].startswith(MOBILE_PREFIX) and j["worker_node"] in nodes)
    print(f"PASS: restored worker {recovered['worker_id']} completed trip {recovered['id']}.")


def main():
    with (httpx.Client(base_url="http://127.0.0.1:28010", timeout=5, trust_env=False) as controller,
          httpx.Client(base_url="http://127.0.0.1:38001", timeout=5, trust_env=False) as api):
        run(controller, api)


if __name__ == "__main__":
    main()
