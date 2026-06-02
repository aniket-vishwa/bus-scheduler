# Architecture

## Scheduling approach

**Greedy priority-queue simulation with weighted cost scoring.**

### How it works

1. **Plan generation.** For each bus, enumerate all valid charging plans (subsets of stations such that no consecutive gap exceeds the battery range). For 4 stations this is 2⁴ = 16 subsets, trivially fast. For N stations, a DP sweep over stops runs in O(N²).

2. **Plan selection.** Among minimum-stop plans (fewest charges = least total wait), pick the one that spreads load across stations. This is done greedily by tracking station assignment counts as buses are processed in order.

3. **Simulation.** Run a min-heap event loop. Each event is "bus X wants to charge at station Y at time T". The heap processes events in time order. When multiple buses want the same station at the same time, a **priority score** — a weighted sum of three penalty terms — determines who goes first.

4. **Priority score.** Lower score = higher priority (jump the queue):
   ```
   score = -(
     w_individual * this_bus_total_wait_so_far
     + w_operator  * this_operator_fleet_avg_wait
     + w_overall   * global_avg_wait
   )
   ```
   Changing a weight is changing one number in one JSON file.

### Why this approach

| Property | This approach |
|---|---|
| Correctness | Range constraint checked at plan-generation time, not scheduling time |
| Weight tunability | One float per weight, read from data file, passed through as a struct |
| Adding a new rule | Add one term to `_priority_score()` (soft) or one filter in `_candidate_plans()` (hard) |
| Scale | O(N log N) in buses; O(2^S) in stations (S≤~20 before needing DP) |
| Explainability | Every decision traces back to a specific score comparison |

Alternatives considered:
- **Linear programming / ILP.** More optimal but requires a solver dependency, much harder to add soft rules incrementally, and overkill for this problem size.
- **Genetic algorithm / simulated annealing.** Flexible but non-deterministic; hard to debug and explain to ops teams.
- **Rule-based FCFS.** Simple but ignores weights entirely; not the right fit once operators have SLAs.

---

## Data structure design

The scenario JSON is the single source of truth. It encodes:

```json
{
  "id": "scenario_1",
  "name": "...",
  "description": "...",

  "route": {
    "id": "bengaluru_kochi",
    "origin": "Bengaluru",
    "destination": "Kochi",
    "segments": [
      {"from": "Bengaluru", "to": "A", "distance_km": 100},
      ...
    ],
    "charging_stations": [
      {"id": "A", "charger_count": 1},
      ...
    ]
  },

  "physics": {
    "battery_range_km": 240,
    "charge_duration_min": 25,
    "speed_kmph": 60
  },

  "weights": {
    "individual": 1.0,
    "operator": 1.0,
    "overall": 1.0
  },

  "buses": [
    {"id": "bus-BK-01", "operator": "kpn", "direction": "BK", "departure": "19:00"},
    ...
  ]
}
```

**Key design decisions:**

- `segments` encodes distances, not a distance matrix. Adding a new stop between existing stops = adding one segment entry, no code change.
- `charging_stations` is a separate list from `segments`. A stop can be on the route without being a charging station (e.g. a layover point). The station list drives scheduling; the segment list drives distance arithmetic.
- `charger_count` on each station. Default 1. Doubling chargers at station B = change `"charger_count": 2`. No code change.
- `physics` is a block, not global constants. Different routes (or future seasonal variants) can have different physics without touching code.
- `weights` lives in the scenario, not in code. Engineers change weights by editing the data file and reloading.
- `direction` is `"BK"` or `"KB"` — a string, not a boolean. Extensible to multi-leg routes where direction has more than two values.

---

## Anticipated future changes and how the design handles them

I sat with this problem and listed every "what if" I could think of. For each one, the question is: **does it require a code change, or just a data change?**

### 1. Different segment distances (route adjustment, road works)
**Handled by data.** Change `distance_km` in the relevant segment. Zero code.

### 2. More charging stations added to the route
**Handled by data.** Add an entry to `charging_stations` and a corresponding segment entry if it's a new stop. The plan generator iterates over whatever stations are in the list.

### 3. A station gets a second (or third) charger
**Handled by data.** Change `"charger_count": 2` on that station. `_ChargerState` already manages N slots.

### 4. A new operator added
**Handled by data.** Add buses with the new operator name. The engine groups by operator string; it has no hardcoded operator list.

### 5. More buses (50, 100, 500)
**Handled automatically.** The heap simulation is O(N log N). No rewrite needed. At very large N (1000s of buses), the plan pre-assignment heuristic may need upgrading to a proper load-balancing pass, but the engine loop itself scales fine.

### 6. Priority buses (ambulances, VIP charters)
**One new field + one new weight term.** Add `"priority": true` to a bus in JSON, add a `priority_bus` field to `Weights`, add one term in `_priority_score()`. Nothing else changes.

### 7. Time-of-day electricity cost (peak/off-peak charging)
**One new rule in the plan evaluator.** Add a `time_windows` block to the scenario JSON defining cost bands. Add a cost term to the plan scoring function that prefers plans whose charge times fall in cheap windows. The engine loop doesn't change.

### 8. Driver shift constraints (can't drive more than X hours)
**One new hard rule.** Add `max_drive_hours` to the bus object. Add a check in the simulation loop: if the bus's elapsed drive time exceeds the limit, force a stop (even at a non-charging station) until a relief driver "arrives". The rest of the engine is unchanged.

### 9. Multiple routes sharing stations (e.g. a Chennai spur)
**Handled by data.** Each scenario has its own route. Stations are identified by ID strings. If two routes share station "B", they both reference `"id": "B"` and the `_ChargerState` for "B" will naturally queue buses from both routes. The engine operates on station IDs, not route membership.

### 10. Variable charging time (fast charger = 10 min, slow = 25 min)
**One new field.** Add `charge_duration_min` to each `ChargingStation` in the JSON. The engine already reads `physics.charge_duration_min`; the loader can override it per-station. One small change to `_ChargerState.allocate()` to accept duration as a parameter.

### 11. Partial charging (charge to 80% for faster turnaround)
**One new field + one formula.** Add `charge_to_pct: 80` to a station or bus. Adjust the range calculation accordingly. The constraint check in `_candidate_plans()` uses the resulting range figure.

### 12. Different speeds for different operators or road segments
**One new field per segment.** Add `speed_kmph` to individual segments. `Physics.travel_time_min()` becomes a per-segment call rather than a global constant. Two-line change to the loader and the distance→time conversion.

### 13. Real-time delay injection (a bus is running 20 min late)
**Handled by architecture.** The scheduler is a pure function: `run_scheduler(scenario) → result`. To re-schedule after a delay, mutate the bus's departure time and call `run_scheduler` again. No state is held between calls. This makes real-time re-scheduling trivial.

### 14. Changing the weight formula entirely (multiplicative, min-max, etc.)
**One function.** `_priority_score()` is 10 lines. Replace it entirely without touching the simulation loop.

### 15. Persisting results to a database
**Zero code change in the scheduler.** `ScheduleResult` is a plain dataclass. Serialise it to JSON with `dataclasses.asdict()` and write to any store. The scheduler doesn't know or care about persistence.

---

## How you'd change a weight

```json
// scenarios/scenario_4.json
"weights": {
  "individual": 1.0,
  "operator": 2.0,   // ← change this number
  "overall": 1.0
}
```

Reload the app. The new weight takes effect immediately. No code touched.

---

## How you'd add a new rule (example: priority buses)

**Step 1 — Add field to Weights (models.py):**
```python
@dataclass
class Weights:
    individual: float = 1.0
    operator: float = 1.0
    overall: float = 1.0
    priority_bus: float = 0.0   # ← new
```

**Step 2 — Add term to _priority_score() (engine.py):**
```python
priority_penalty = 1000.0 if getattr(bus, 'tags', {}).get('priority') else 0.0

score = -(
    w.individual * individual_penalty
    + w.operator * operator_penalty
    + w.overall * overall_penalty
    + w.priority_bus * priority_penalty   # ← new term
)
```

**Step 3 — Mark buses in the scenario JSON:**
```json
{"id": "bus-BK-01", "operator": "kpn", "direction": "BK", "departure": "19:00", "tags": {"priority": true}}
```

**Step 4 — Add `tags` field to Bus dataclass and loader (one line each).**

Total: ~5 lines of code, no structural changes, no existing tests break.

---

## Assumptions

1. **Speed = 60 km/h constant.** Gives clean integer travel times (100 km = 100 min).
2. **Every bus needs exactly 2 charging stops** given 540 km route and 240 km range.
3. **Buses wait at a station** if the charger is busy; they don't skip ahead to the next one. Physically realistic: a bus can't "decide" it won't charge until it's already there.
4. **Operator fairness = fleet-average wait**, not min-max fairness. Average is more stable and less gameable.
5. **Times can exceed 24:00.** Displayed as e.g. `26:30`. No midnight-rollover logic needed.
6. **Plan assignment is greedy (not globally optimal).** For 20 buses this is indistinguishable from optimal. If contention is very high, a second-pass reassignment could improve it — but the problem size doesn't warrant the complexity.