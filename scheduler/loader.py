"""
scheduler/loader.py
Reads a scenario JSON file and returns a fully-populated Scenario object.
The JSON schema is deliberately flexible — unknown keys are ignored so
future fields (priority flags, electricity costs, etc.) don't break old code.
"""
import json
from pathlib import Path
from typing import Union

from scheduler.models import (
    Bus, ChargingStation, Physics, Route, Scenario, Segment, Weights
)


def load_scenario(path: Union[str, Path]) -> Scenario:
    with open(path) as f:
        data = json.load(f)

    route_data = data["route"]
    segments = [
        Segment(
            from_stop=s["from"],
            to_stop=s["to"],
            distance_km=float(s["distance_km"]),
        )
        for s in route_data["segments"]
    ]
    stations = [
        ChargingStation(
            id=cs["id"],
            charger_count=int(cs.get("charger_count", 1)),
        )
        for cs in route_data["charging_stations"]
    ]
    route = Route(
        id=route_data["id"],
        origin=route_data["origin"],
        destination=route_data["destination"],
        segments=segments,
        charging_stations=stations,
    )

    phys_data = data["physics"]
    physics = Physics(
        battery_range_km=float(phys_data["battery_range_km"]),
        charge_duration_min=float(phys_data["charge_duration_min"]),
        speed_kmph=float(phys_data["speed_kmph"]),
    )

    w = data.get("weights", {})
    weights = Weights(
        individual=float(w.get("individual", 1.0)),
        operator=float(w.get("operator", 1.0)),
        overall=float(w.get("overall", 1.0)),
    )

    buses = [
        Bus(
            id=b["id"],
            operator=b["operator"],
            direction=b["direction"],
            departure=b["departure"],
        )
        for b in data["buses"]
    ]

    return Scenario(
        id=data["id"],
        name=data["name"],
        description=data["description"],
        route=route,
        physics=physics,
        weights=weights,
        buses=buses,
    )


def load_all_scenarios(scenarios_dir: Union[str, Path]) -> dict:
    """Returns {scenario_id: Scenario} for every .json in the directory."""
    scenarios_dir = Path(scenarios_dir)
    result = {}
    for path in sorted(scenarios_dir.glob("*.json")):
        scenario = load_scenario(path)
        result[scenario.id] = scenario
    return result