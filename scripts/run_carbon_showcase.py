"""Replay five minutes of simulated carbon readings for a screen recording."""

from math import sin
from time import monotonic, sleep, time

import httpx

from fuel_stop.carbon_demo import MOBILE_PREFIX

CONTROLLER_URL = "http://127.0.0.1:28010"
DURATION = 300
SAMPLE_INTERVAL = 2
REGION_NAMES = {"at": "Austria", "de": "Germany"}


def ready_mobile_region(state):
    for pod in state["pods"]:
        if (pod["pod"].startswith(MOBILE_PREFIX) and pod["ready"]
                and not pod["terminating"] and pod["region"] == state["target"]
                and state["target_ready"]):
            return pod["region"]
    return None


def readings(origin, elapsed, reverse_at):
    """Keep modest variation between two gradual, sustained reversals."""
    first = max(0, min(1, (elapsed - 18) / 22))
    second = max(0, min(1, (elapsed - reverse_at) / 22))
    transition = first - second
    other = "de" if origin == "at" else "at"
    return {
        origin: round(145 + 181 * transition + 9 * sin(elapsed / 11), 1),
        other: round(315 - 154 * transition + 12 * sin(elapsed / 14 + 1), 1),
    }


def run(controller):
    initial = controller.get("/api/state").raise_for_status().json()
    if not initial.get("healthy") or not initial.get("carbon_demo"):
        raise RuntimeError("Start the healthy automatic cluster with start_simulation.ps1 -CarbonDemo.")
    scenario = initial["scenario"]
    ready_regions = {node["region"] for node in initial["nodes"] if node["ready"]}
    if not scenario["enabled"] or any(
        region not in ready_regions or not scenario["locations"][region]["available"]
        for region in REGION_NAMES
    ):
        raise RuntimeError("Enable placement and make sure both simulated regions are eligible and ready.")
    origin = ready_mobile_region(initial)
    if origin not in REGION_NAMES:
        raise RuntimeError("Wait for the mobile planner worker to become ready, then retry.")

    started = monotonic()
    reverse_at = float("inf")
    previous_region = origin
    moves = 0
    state = initial
    print(f"Starting in {REGION_NAMES[origin]}. Publishing simulated readings for five minutes.", flush=True)

    while (elapsed := monotonic() - started) < DURATION:
        values = readings(origin, elapsed, reverse_at)
        controller.put("/api/carbon", json={
            "observed_at": time(),
            **values,
            "fail_replacement": False,
        }).raise_for_status()
        state = controller.get("/api/state").raise_for_status().json()
        region = ready_mobile_region(state)
        if region in REGION_NAMES and region != previous_region:
            moves += 1
            print(f"{elapsed:5.1f}s  Move {moves}: mobile worker ready in {REGION_NAMES[region]}.", flush=True)
            if moves == 1:
                reverse_at = max(108, elapsed + 12)
            previous_region = region
        sleep(min(SAMPLE_INTERVAL, max(0, DURATION - (monotonic() - started))))

    if moves < 2:
        raise RuntimeError(f"Only {moves} completed move(s) in five minutes. Last controller status: {state['reason']}")
    print(f"Showcase complete. Verified {moves} mobile worker moves.", flush=True)


def main():
    with httpx.Client(base_url=CONTROLLER_URL, timeout=5, trust_env=False) as controller:
        run(controller)


if __name__ == "__main__":
    main()
