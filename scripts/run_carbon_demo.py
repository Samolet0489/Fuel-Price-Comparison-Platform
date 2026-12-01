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
    controller.put("/api/carbon", json={"observed_at": time(), **values, "fail_replacement": fail}).raise_for_status()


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
            receipt = self.api.post("/trip-plans", json=self.trip).raise_for_status().json()
            self.pending.add(receipt["id"])


class SignalPhase:
    def __init__(self, controller, cleaner, *, fail=False, trips=None):
        self.controller = controller
        self.cleaner = cleaner
        self.fail = fail
        self.trips = trips
        self.next_reading = 0
        self.since = time()
        self.fault_observed = False
        self.load_started = False

    def tick(self, state):
        if monotonic() >= self.next_reading:
            publish(self.controller, self.cleaner, self.fail)
            self.next_reading = monotonic() + 2
        if self.trips is not None:
            cooldown = CARBON_COOLDOWN_SECONDS - (time() - state.get("last_change", 0))
            waiting = state["reason"].startswith(("Waiting for sustained", "Waiting for the 60-second"))
            self.load_started |= waiting and max(state["wait_seconds"], cooldown) <= 7
            self.trips.tick(submit=self.load_started and not event(state, "move_requested", self.since))
        self.fault_observed |= any(p["region"] == self.cleaner and not p["ready"] and p["simulated_failure"]
                                   for p in state["pods"])


def timestamp(job, field):
    return datetime.fromisoformat(job[field]).timestamp()


def run(controller, api):
    initial = wait_for(controller, lambda state: state.get("target_ready") and
                       any(p["ready"] and p["pod"].startswith(RESERVE_PREFIX) for p in state["pods"]), 30)
    origin = initial["target"]
    destination = "de" if origin == "at" else "at"
    trips = Trips(api)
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
