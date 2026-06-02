"""
scheduler/engine.py

The scheduling engine.

APPROACH: Greedy priority-queue simulation with weighted cost scoring.

Each bus independently builds a list of candidate charging plans (which stations
to stop at).  When multiple buses want the same charger at the same time, a
priority score — computed from the three configurable weights — determines who
goes first.  The simulation advances bus-by-bus in event order (earliest
"wants charger" time first).

WHY THIS APPROACH:
- Greedy simulation is O(N log N) and handles any number of buses/stations.
- The cost function is a single weighted sum; changing a weight is one number.
- Adding a new rule = adding one term to the cost function (or a pre-filter).
- No global search / branch-and-bound needed for this problem size; if the
  problem grows large, the same framework can be wrapped in a local-search or
  LP layer without rewriting the core.

ADDING A NEW SOFT RULE:
  1. Add a field to Weights (models.py).
  2. Compute a penalty term in _priority_score() below.
  3. Done — no other file changes needed.

ADDING A NEW HARD RULE:
  1. Add a check in _candidate_plans() (filters invalid plans) or
     in _can_proceed() (blocks a bus from moving until condition met).
  2. Done.
"""

from __future__ import annotations

import heapq
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from scheduler.models import (
    Bus,
    BusResult,
    ChargeEvent,
    Physics,
    Route,
    ScheduleResult,
    Scenario,
    Weights,
)


# ── Charging-plan generation ───────────────────────────────────────────────────

def _candidate_plans(
    bus: Bus,
    route: Route,
    physics: Physics,
) -> List[List[str]]:
    """
    Enumerate all valid sets of charging stations for this bus.
    A plan is valid iff no consecutive gap exceeds battery_range_km.

    Returns a list of plans, each plan = ordered list of station IDs to stop at.
    We return the minimal set (fewest stops, then next-minimal) to keep
    wait pressure low and let the cost function choose among tied options.
    """
    stations = route.charging_stations_in_direction(bus.direction)
    all_stops = route.stops_in_direction(bus.direction)
    origin = all_stops[0]
    destination = all_stops[-1]
    max_range = physics.battery_range_km

    def gap_ok(from_stop: str, to_stop: str) -> bool:
        d = route.distance_between(from_stop, to_stop, bus.direction)
        return d <= max_range

    # Generate all subsets of stations (ordered) and keep valid ones.
    # For 4 stations that's 2^4 = 16 subsets — perfectly tractable.
    # For large N, replace with DP.
    n = len(stations)
    valid = []
    for mask in range(1 << n):
        plan = [stations[i] for i in range(n) if mask & (1 << i)]
        # Check all consecutive gaps
        checkpoints = [origin] + plan + [destination]
        ok = all(gap_ok(checkpoints[i], checkpoints[i + 1])
                 for i in range(len(checkpoints) - 1))
        if ok:
            valid.append(plan)

    # Sort by fewest stops first (prefer fewer charges to minimise total wait),
    # then by station order (deterministic tie-break).
    valid.sort(key=lambda p: (len(p), p))
    return valid


# ── Priority scoring ───────────────────────────────────────────────────────────

def _priority_score(
    bus: Bus,
    current_wait_min: float,
    operator_avg_wait: Dict[str, float],
    global_avg_wait: float,
    weights: Weights,
) -> float:
    """
    Lower score = higher priority (bus jumps the queue).

    Three terms, each weighted independently:
      individual: penalise buses already waiting a long time → push them forward
      operator:   penalise operators whose fleet average wait is high
      overall:    penalise adding more total wait to the system

    To add a new soft rule, add a term here and a matching field in Weights.
    """
    w = weights

    # Individual: normalised wait time for this bus
    individual_penalty = current_wait_min  # already in minutes

    # Operator: how much above/below the operator fleet average this bus is
    op_avg = operator_avg_wait.get(bus.operator, 0.0)
    operator_penalty = op_avg  # buses from high-average operators get priority

    # Overall: system-level pressure (global average wait)
    overall_penalty = global_avg_wait

    # Lower score = higher priority → negate so that high-wait buses go first
    score = -(
        w.individual * individual_penalty
        + w.operator * operator_penalty
        + w.overall * overall_penalty
    )
    return score


# ── Simulation state ───────────────────────────────────────────────────────────

class _ChargerState:
    """Tracks when each charger slot at a station is next free."""

    def __init__(self, station_id: str, charger_count: int):
        self.station_id = station_id
        # Min-heap of (free_at_min,) for each charger slot
        self._slots: List[float] = [0.0] * charger_count

    def earliest_free(self) -> float:
        return min(self._slots)

    def allocate(self, not_before: float, duration: float) -> Tuple[float, float]:
        """
        Allocate the earliest available charger slot starting no earlier than
        not_before.  Returns (charge_start, charge_end).
        """
        # Find the slot that becomes free soonest after not_before
        best_idx = min(
            range(len(self._slots)),
            key=lambda i: max(self._slots[i], not_before),
        )
        start = max(self._slots[best_idx], not_before)
        end = start + duration
        self._slots[best_idx] = end
        return start, end


# ── Main scheduler ─────────────────────────────────────────────────────────────

def run_scheduler(scenario: Scenario) -> ScheduleResult:
    route = scenario.route
    physics = scenario.physics
    weights = scenario.weights

    # Build charger state for each station
    charger_states: Dict[str, _ChargerState] = {
        st.id: _ChargerState(st.id, st.charger_count)
        for st in route.charging_stations
    }

    # Per-bus state tracking
    # bus_id → accumulated wait so far
    accumulated_wait: Dict[str, float] = {b.id: 0.0 for b in scenario.buses}

    bus_results: List[BusResult] = []

    # For each bus, pick best plan then simulate its journey
    # We process buses greedily: the bus whose *first* charging need arrives
    # earliest goes first.  Ties broken by priority score.

    # Build events: (earliest_arrive_at_first_station, bus)
    # We simulate all buses, handling queueing at each station.

    # For accurate operator/global averages during scheduling, we do a
    # two-pass approach: first pass assigns plans and computes arrivals
    # naively (no contention), second pass resolves contention in time order.
    # This gives the priority score real data to work with.

    # ── Step 1: Assign charging plans ─────────────────────────────────────────
    # Pick minimum-stop plans, distributing load across stations.
    # Among plans with the same number of stops, prefer the one that uses
    # stations with the lightest current load (fewest buses already assigned).

    station_load: Dict[str, int] = defaultdict(int)

    bus_plans: Dict[str, List[str]] = {}
    for bus in scenario.buses:
        plans = _candidate_plans(bus, route, physics)
        if not plans:
            raise ValueError(f"No valid charging plan for bus {bus.id}")

        min_stops = len(plans[0])
        min_plans = [p for p in plans if len(p) == min_stops]

        def plan_load_score(plan: List[str], sl=station_load) -> float:
            return sum(sl[st] for st in plan)

        best_plan = min(min_plans, key=plan_load_score)
        bus_plans[bus.id] = best_plan

        for st in best_plan:
            station_load[st] += 1

    # ── Step 2: Simulate journey with contention resolution ───────────────────
    # For each bus, compute the timeline in event order.
    # We process each bus's *next charging stop* as an event.

    # Event: (arrive_at_station_min, bus, station_idx_in_plan, current_time, charge_events_so_far)
    # Use a heap for time-ordered processing.

    # operator wait accumulator (updated as we go, used for priority scoring)
    operator_total_wait: Dict[str, float] = defaultdict(float)
    operator_count: Dict[str, int] = defaultdict(int)

    def get_operator_avg_wait() -> Dict[str, float]:
        return {
            op: operator_total_wait[op] / max(operator_count[op], 1)
            for op in operator_total_wait
        }

    def get_global_avg_wait() -> float:
        total = sum(accumulated_wait.values())
        n = len(scenario.buses)
        return total / n if n else 0.0

    # Build initial heap: each bus starts at its origin at departure time,
    # then travels to its first charging station.
    # heap entries: (arrive_time, bus_id, plan_step_idx, current_time, events_so_far)
    heap = []
    bus_map: Dict[str, Bus] = {b.id: b for b in scenario.buses}

    for bus in scenario.buses:
        plan = bus_plans[bus.id]
        if not plan:
            # No charging needed (impossible given route length, but handle it)
            bus_results.append(BusResult(
                bus_id=bus.id,
                operator=bus.operator,
                direction=bus.direction,
                departure_min=bus.departure_min(),
                charge_events=[],
                arrival_min=bus.departure_min() + physics.travel_time_min(
                    route.distance_between(
                        route.stops_in_direction(bus.direction)[0],
                        route.stops_in_direction(bus.direction)[-1],
                        bus.direction,
                    )
                ),
            ))
            continue

        origin = route.stops_in_direction(bus.direction)[0]
        first_station = plan[0]
        dist = route.distance_between(origin, first_station, bus.direction)
        arrive = bus.departure_min() + physics.travel_time_min(dist)
        heapq.heappush(heap, (arrive, bus.id, 0, bus.departure_min(), []))

    # Buses with no charging (edge case)
    scheduled_ids = {b.id for b in scenario.buses if bus_plans[b.id]}

    # Process events
    # To handle priority at same station at same time, collect simultaneous
    # arrivals and score them before allocating charger time.

    while heap:
        # Peek all events at the same station arriving at the same time
        arrive_time, bus_id, step_idx, current_time, events_so_far = heapq.heappop(heap)

        bus = bus_map[bus_id]
        plan = bus_plans[bus_id]
        station_id = plan[step_idx]

        # Check if there are other buses arriving at the same station at the same time
        # → collect them, sort by priority, process in order
        simultaneous = [(arrive_time, bus_id, step_idx, current_time, events_so_far)]
        while heap and heap[0][0] == arrive_time and heap[0][2] == step_idx:
            # Only batch if same station
            candidate = heap[0]
            cand_station = bus_plans[candidate[1]][candidate[2]]
            if cand_station == station_id:
                simultaneous.append(heapq.heappop(heap))
            else:
                break

        # Sort simultaneous arrivals by priority score (ascending = highest priority)
        op_avg = get_operator_avg_wait()
        global_avg = get_global_avg_wait()

        def score_entry(entry):
            _, bid, _, _, _ = entry
            b = bus_map[bid]
            return _priority_score(
                b,
                accumulated_wait[bid],
                op_avg,
                global_avg,
                weights,
            )

        simultaneous.sort(key=score_entry)  # lowest score = highest priority

        # Re-push all but the first back onto the heap
        for entry in simultaneous[1:]:
            heapq.heappush(heap, entry)

        # Process the highest-priority bus at this station
        arrive_time, bus_id, step_idx, current_time, events_so_far = simultaneous[0]
        bus = bus_map[bus_id]
        plan = bus_plans[bus_id]
        station_id = plan[step_idx]

        charger = charger_states[station_id]
        charge_start, charge_end = charger.allocate(arrive_time, physics.charge_duration_min)
        wait = charge_start - arrive_time

        # Update wait tracking
        accumulated_wait[bus_id] += wait
        operator_total_wait[bus.operator] += wait
        operator_count[bus.operator] += 1

        event = ChargeEvent(
            station_id=station_id,
            arrive_min=arrive_time,
            wait_min=wait,
            charge_start_min=charge_start,
            charge_end_min=charge_end,
        )
        new_events = events_so_far + [event]

        # Schedule next station or final destination
        stops = route.stops_in_direction(bus.direction)
        if step_idx + 1 < len(plan):
            # Travel to next charging station
            next_station = plan[step_idx + 1]
            dist = route.distance_between(station_id, next_station, bus.direction)
            next_arrive = charge_end + physics.travel_time_min(dist)
            heapq.heappush(heap, (next_arrive, bus_id, step_idx + 1, charge_end, new_events))
        else:
            # Travel to final destination
            destination = stops[-1]
            dist = route.distance_between(station_id, destination, bus.direction)
            arrival_min = charge_end + physics.travel_time_min(dist)
            bus_results.append(BusResult(
                bus_id=bus_id,
                operator=bus.operator,
                direction=bus.direction,
                departure_min=bus_map[bus_id].departure_min(),
                charge_events=new_events,
                arrival_min=arrival_min,
            ))

    # ── Build station queues ───────────────────────────────────────────────────
    station_queues: Dict[str, List[tuple]] = defaultdict(list)
    for br in bus_results:
        for event in br.charge_events:
            station_queues[event.station_id].append((br.bus_id, event.charge_start_min))

    for sid in station_queues:
        station_queues[sid].sort(key=lambda x: x[1])

    return ScheduleResult(
        scenario_id=scenario.id,
        bus_results=sorted(bus_results, key=lambda r: r.bus_id),
        station_queues=dict(station_queues),
    )