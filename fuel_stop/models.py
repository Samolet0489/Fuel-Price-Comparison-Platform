import math
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Point(Model):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)

    def coordinates(self):
        return [self.lon, self.lat]

    def distance_km(self, other: "Point") -> float:
        lat1, lat2 = math.radians(self.lat), math.radians(other.lat)
        dlon = math.radians(other.lon - self.lon)
        haversine = (math.sin((lat2 - lat1) / 2) ** 2
                     + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2)
        return 6371.0088 * 2 * math.asin(math.sqrt(min(1, haversine)))


class Trip(Model):
    origin: Point
    destination: Point
    fuel_type: Literal["diesel", "petrol95"]
    current_fuel_l: Decimal = Field(ge=0)
    tank_capacity_l: Decimal = Field(gt=0, le=200)
    consumption_l_per_100km: Decimal = Field(gt=0, le=100)
    arrival_reserve_l: Decimal = Field(ge=0)
    minimum_buffer_l: Decimal = Field(default=Decimal("1"), ge=0)
    max_detour_km: Decimal | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_tank(self):
        if max(self.current_fuel_l, self.arrival_reserve_l, self.minimum_buffer_l) > self.tank_capacity_l:
            raise ValueError("Current fuel, reserve and buffer must fit in the tank")
        return self


class Station(Model):
    id: str
    name: str
    point: Point
    fuel_types: list[str]
    opening_hours: str
    source: str = "OpenStreetMap"


class StationCatalogue(Model):
    source: str
    data_timestamp: datetime
    stations: list[Station]
    generated_prices: dict[str, dict[str, Decimal]] | None = None


class Route(Model):
    distance_km: Decimal = Field(ge=0)
    duration_s: Decimal = Field(ge=0)
    leg_distances_km: list[Decimal]
    geometry: dict
    attribution: str


class Quote(Model):
    station_id: str
    fuel_type: Literal["diesel", "petrol95"]
    eur_per_l: Decimal = Field(gt=0, le=10)
    observed_at: datetime

    @model_validator(mode="after")
    def timezone_required(self):
        if self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
            raise ValueError("observed_at requires a timezone")
        return self


class PlanningInputs(Model):
    catalogue: StationCatalogue
    supports_multi_stop: bool
    sampled_at: AwareDatetime
    price_source: str
    price_retrieved_at: datetime | None = None
    observed_quotes: list[Quote] | None = None


class PinnedPlanRequest(Model):
    trip: Trip
    inputs: PlanningInputs
    price_revision: int = Field(ge=0)


class PricedStop(Model):
    station: Station
    route: Route
    litres_to_buy: Decimal
    estimated_cost_eur: Decimal
    arrival_fuel_l: Decimal
    detour_km: Decimal
    price_eur_per_l: Decimal
    price_timestamp: datetime


class FuelStop(Model):
    station: Station
    arrival_fuel_l: Decimal
    litres_to_buy: Decimal
    departure_fuel_l: Decimal
    price_eur_per_l: Decimal | None = None
    price_timestamp: datetime | None = None


class Plan(Model):
    status: Literal["direct", "stop", "no_feasible_stop", "prices_unavailable"]
    mode: Literal["live", "replay"]
    route: Route | None = None
    station: Station | None = None
    stops: list[FuelStop] = Field(default_factory=list)
    litres_to_buy: Decimal | None = None
    fuel_burned_l: Decimal | None = Field(default=None, ge=0)
    estimated_cost_eur: Decimal | None = None
    arrival_fuel_l: Decimal | None = None
    detour_km: Decimal | None = None
    price_eur_per_l: Decimal | None = None
    price_timestamp: datetime | None = None
    runner_up: PricedStop | None = None
    savings_eur: Decimal | None = None
    price_source: str | None = None
    price_retrieved_at: datetime | None = None
    station_source: str | None = None
    station_data_timestamp: datetime | None = None
    stations_compared: int = 0
    feasible_stations: int = 0
    priced_stations: int = 0
    ranking_complete: bool = True
    scope: str = "Public OSM stations with explicit fuel tags and 24/7 opening hours"
    message: str
