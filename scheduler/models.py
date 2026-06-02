"""
scheduler/models.py
Data classes that represent the world. These are pure data — no logic.
Designed to be forward-compatible: adding new fields never breaks old code.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict


@dataclass
class Segment:
    """One road segment between two stops."""
    from_stop: str
    to_stop: str
    distance_km: float


@dataclass
class ChargingStation:
    """A station that can charge buses. charger_count > 1 = multi-charger station."""
    id: str
    charger_count: int = 1


@dataclass
class Route:
    """
    A full route. Bidirectional: BK buses travel segments forward,
    KB buses travel them in reverse.
    Forward stop order is derived from segments automatically.
    """
    id: str
    origin: str
    destination: str
    segments: List[Segment]
    charging_stations: List[ChargingStation]

    @property
    def stops(self) -> List[str]:
        """All stops in forward (origin→destination) order."""
        stops = [self.segments[0].from_stop]
        for seg in self.segments:
            stops.append(seg.to_stop)
        return stops

    @property
    def station_ids(self) -> List[str]:
        return [s.id for s in self.charging_stations]

    def distance_between(self, from_stop: str, to_stop: str, direction: str) -> float:
        """
        Total km between two stops (in route order for direction).
        direction: 'BK' (origin→destination) or 'KB' (destination→origin)
        """
        stops = self.stops if direction == "BK" else list(reversed(self.stops))
        segs = self.segments if direction == "BK" else list(reversed(self.segments))

        from_idx = stops.index(from_stop)
        to_idx = stops.index(to_stop)
        assert from_idx < to_idx, f"from_stop must come before to_stop in direction {direction}"

        total = 0.0
        for i in range(from_idx, to_idx):
            total += segs[i].distance_km
        return total

    def stops_in_direction(self, direction: str) -> List[str]:
        return self.stops if direction == "BK" else list(reversed(self.stops))

    def charging_stations_in_direction(self, direction: str) -> List[str]:
        """Charging station IDs in travel order for the given direction."""
        all_stops = self.stops_in_direction(direction)
        return [s for s in all_stops if s in self.station_ids]


@dataclass
class Physics:
    """Physical constants of the world. Change here → everything adapts."""
    battery_range_km: float = 240.0
    charge_duration_min: float = 25.0
    speed_kmph: float = 60.0

    def travel_time_min(self, distance_km: float) -> float:
        return (distance_km / self.speed_kmph) * 60.0


@dataclass
class Weights:
    """
    Soft-rule weights. Add new dimensions here without touching the engine.
    individual: penalize long waits for a single bus
    operator:   penalize uneven waits within an operator's fleet
    overall:    penalize high total makespan across all buses
    """
    individual: float = 1.0
    operator: float = 1.0
    overall: float = 1.0

    def as_dict(self) -> Dict[str, float]:
        return {
            "individual": self.individual,
            "operator": self.operator,
            "overall": self.overall,
        }


@dataclass
class Bus:
    """One bus in the scenario."""
    id: str
    operator: str
    direction: str   # "BK" or "KB"
    departure: str   # "HH:MM" string, e.g. "19:00"

    def departure_min(self) -> float:
        """Convert departure time to minutes since midnight."""
        h, m = self.departure.split(":")
        return int(h) * 60 + int(m)


@dataclass
class Scenario:
    """
    The full description of one scheduling problem.
    This is the single source of truth — the scheduler reads nothing else.
    """
    id: str
    name: str
    description: str
    route: Route
    physics: Physics
    weights: Weights
    buses: List[Bus]


# ── Output structures ──────────────────────────────────────────────────────────

@dataclass
class ChargeEvent:
    """One charge stop in a bus's journey."""
    station_id: str
    arrive_min: float    # when bus physically arrives at station
    wait_min: float      # time spent waiting for charger to free up
    charge_start_min: float
    charge_end_min: float


@dataclass
class BusResult:
    """Full timeline for one bus."""
    bus_id: str
    operator: str
    direction: str
    departure_min: float
    charge_events: List[ChargeEvent]
    arrival_min: float   # at final destination

    @property
    def total_wait_min(self) -> float:
        return sum(e.wait_min for e in self.charge_events)

    @property
    def total_travel_min(self) -> float:
        return self.arrival_min - self.departure_min

    def departure_hhmm(self) -> str:
        return _min_to_hhmm(self.departure_min)

    def arrival_hhmm(self) -> str:
        return _min_to_hhmm(self.arrival_min)


@dataclass
class ScheduleResult:
    """The full output of the scheduler for one scenario."""
    scenario_id: str
    bus_results: List[BusResult]
    # station_id → list of (bus_id, charge_start_min) in order
    station_queues: Dict[str, List[tuple]]

    def bus_by_id(self, bus_id: str) -> Optional[BusResult]:
        for b in self.bus_results:
            if b.bus_id == bus_id:
                return b
        return None


def _min_to_hhmm(minutes: float) -> str:
    total = int(round(minutes))
    h = total // 60
    m = total % 60
    return f"{h:02d}:{m:02d}"