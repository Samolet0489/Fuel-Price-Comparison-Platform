"""Timestamped simulated carbon input and sustained-improvement policy."""

from math import ceil

from pydantic import BaseModel, ConfigDict, Field

from .placement import Decision, choose

CARBON_IMPROVEMENT = 0.20
CARBON_SUSTAIN_SECONDS = 10
CARBON_COOLDOWN_SECONDS = 60
CARBON_MAX_AGE_SECONDS = 12
DRAIN_TIMEOUT_SECONDS = 20
MOBILE_PREFIX = "fuel-stop-worker-"
FAULT_ANNOTATION = "simulation.fuel-stop/fail-demo-readiness"
EXPECTED_IMAGE = "simulation.fuel-stop/expected-image"


class CarbonReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observed_at: float = Field(gt=0, allow_inf_nan=False)
    at: float = Field(ge=0, le=2000, allow_inf_nan=False)
    de: float = Field(ge=0, le=2000, allow_inf_nan=False)
    fail_replacement: bool = False

    def fresh(self, now):
        return 0 <= now - self.observed_at <= CARBON_MAX_AGE_SECONDS


class CarbonPolicy:
    def __init__(self):
        self.candidate = None
        self.since = 0
        self.source_since = 0
        self.last_reading = None

    def decide(self, reading, scenario, current, eligible, last_move, now):
        if reading is None or not reading.fresh(now):
            self.candidate = None
            return Decision(current, "Carbon readings stale or missing; holding placement")
        if self.last_reading is not None and reading.observed_at - self.last_reading > CARBON_MAX_AGE_SECONDS:
            self.candidate = None
        self.last_reading = reading.observed_at
        # Measure persistence during cooldown so both independent conditions can be observed.
        choice = choose(scenario, current, eligible, last_move, now, improvement=CARBON_IMPROVEMENT, cooldown=0)
        if choice.target is None or choice.target == current:
            self.candidate = None
            return choice
        candidate = (current, choice.target)
        if self.candidate != candidate:
            self.candidate = candidate
            self.since = now
            self.source_since = reading.observed_at
        sustained = min(now - self.since, reading.observed_at - self.source_since)
        wait = max(0, ceil(CARBON_SUSTAIN_SECONDS - sustained))
        if wait:
            return Decision(current, "Waiting for sustained carbon improvement", wait)
        wait = max(0, ceil(CARBON_COOLDOWN_SECONDS - (now - last_move)))
        if wait:
            return Decision(current, "Waiting for the 60-second cooldown", wait)
        return choice
