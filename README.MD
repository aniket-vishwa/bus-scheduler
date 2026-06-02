# Bus Charging Scheduler

A Streamlit app that schedules electric bus charging along the Bengaluru–Kochi corridor.

**Live app:** [your-streamlit-url]  
**Stack:** Python 3.11 · Streamlit · Pure stdlib (no external solver)

---

## Running locally

```bash
git clone <repo-url>
cd bus_scheduler
pip install -r requirements.txt
streamlit run app.py
```

Open http://localhost:8501 in your browser. Pick any scenario from the dropdown.

---

## How to change a weight

Open the relevant scenario file in `scenarios/`, e.g. `scenarios/scenario_4.json`:

```json
"weights": {
  "individual": 1.0,
  "operator": 2.0,
  "overall": 1.0
}
```

Change the number and reload. That's it — no code change needed.

**What the weights do:**
- `individual` — penalises long waits for a single bus. Higher → scheduler tries harder to keep any one bus from waiting too long.
- `operator` — penalises operators whose fleet average wait is high. Higher → buses from disadvantaged operators jump the queue.
- `overall` — penalises high total system wait. Higher → scheduler favours throughput over fairness.

---

## How to add a new rule

### Soft rule (changes priority scoring)

1. Add a field to `Weights` in `scheduler/models.py`:
   ```python
   priority_bus: float = 0.0   # weight for "priority" bus flag
   ```

2. Add the term in `_priority_score()` in `scheduler/engine.py`:
   ```python
   priority_penalty = 1000.0 if bus.tags.get("priority") else 0.0
   score = -(
       w.individual * individual_penalty
       + w.operator * operator_penalty
       + w.overall * overall_penalty
       + w.priority_bus * priority_penalty   # ← new line
   )
   ```

3. Add the field to your scenario JSON:
   ```json
   "weights": { "individual": 1.0, "operator": 1.0, "overall": 1.0, "priority_bus": 5.0 }
   ```

4. Done. No engine rewrite.

### Hard rule (blocks a bus from proceeding)

Add a check in `_candidate_plans()` to filter invalid plans, or add a guard
in the simulation loop before allocating charger time. Example: "no charging
between 23:00 and 05:00" would be a check on `charge_start_min % 1440`.

---

## Project structure

```
bus_scheduler/
├── app.py                  # Streamlit UI
├── requirements.txt
├── scenarios/              # One JSON file per scenario
│   ├── scenario_1.json
│   ├── scenario_2.json
│   ├── scenario_3.json
│   ├── scenario_4.json
│   └── scenario_5.json
├── scheduler/
│   ├── __init__.py
│   ├── models.py           # Data classes (pure data, no logic)
│   ├── loader.py           # JSON → Scenario
│   └── engine.py           # Scheduling algorithm
├── README.md
└── ARCHITECTURE.md
```

---

## Assumptions made

- **Speed is constant at 60 km/h.** The spec says "use a consistent speed" — 60 km/h gives clean numbers (100 km = 100 min, 120 km = 120 min).
- **Buses wait at the station if the charger is busy.** A bus that arrives early doesn't skip to the next station — it waits for the charger. This is the physically realistic behaviour.
- **Every bus needs exactly 2 charging stops** (the minimum valid plan). The total route is 540 km; with a 240 km range a bus must charge at least twice. The scheduler picks 2 stations by default, distributing load evenly across A/B/C/D.
- **"Operator fairness" means fleet-average wait, not per-bus wait.** The operator weight penalises operators whose buses are *collectively* waiting longer than average — not individual outliers.
- **Charging times are wall-clock times.** A bus that arrives at 23:50 and waits 30 min starts charging at 00:20. No special handling for midnight rollover in display (times can exceed 24:xx and display as e.g. 26:30).
- **Priority is resolved at arrival time.** When two buses arrive at the same station at the same instant, the priority score determines who charges first.