"""
app.py — Bus Charging Scheduler
Streamlit app: pick a scenario → see input → see schedule.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import streamlit as st
import pandas as pd
from collections import defaultdict

from scheduler.loader import load_all_scenarios
from scheduler.engine import run_scheduler
from scheduler.models import _min_to_hhmm

# ── Page config ────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Bus Charging Scheduler",
    page_icon="⚡",
    layout="wide",
)

# ── CSS ────────────────────────────────────────────────────────────────────────
st.markdown("""
<style>
    /* Main palette */
    :root {
        --green: #00c853;
        --dark: #0d1117;
        --card: #161b22;
        --border: #30363d;
        --text: #e6edf3;
        --muted: #8b949e;
    }
    .stApp { background: var(--dark); }

    /* Metric cards */
    .metric-row { display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 16px; }
    .metric-card {
        background: var(--card);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 14px 20px;
        min-width: 140px;
        flex: 1;
    }
    .metric-card .label { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.8px; }
    .metric-card .value { color: var(--text); font-size: 24px; font-weight: 700; margin-top: 4px; }
    .metric-card .value.green { color: var(--green); }

    /* Operator badge */
    .badge {
        display: inline-block;
        padding: 2px 8px;
        border-radius: 4px;
        font-size: 11px;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }
    .badge-kpn      { background: #1a3a5c; color: #58a6ff; }
    .badge-freshbus { background: #1a3a2a; color: #3fb950; }
    .badge-flixbus  { background: #3a2a1a; color: #d29922; }

    /* Direction badge */
    .dir-bk { background: #1a2a3a; color: #79c0ff; }
    .dir-kb { background: #2a1a3a; color: #d2a8ff; }

    /* Station badge */
    .station-badge {
        display: inline-block;
        width: 24px; height: 24px;
        line-height: 24px;
        text-align: center;
        border-radius: 50%;
        background: #21262d;
        border: 1px solid var(--border);
        font-size: 11px;
        font-weight: 700;
        color: var(--green);
        margin-right: 2px;
    }

    /* Hide streamlit chrome */
    #MainMenu, footer, header { visibility: hidden; }
    .block-container { padding-top: 1.5rem; }

    /* Table tweaks */
    .dataframe { font-size: 13px !important; }
    .dataframe th { background: #21262d !important; }
</style>
""", unsafe_allow_html=True)


# ── Data loading ───────────────────────────────────────────────────────────────
@st.cache_data
def get_scenarios():
    return load_all_scenarios(Path(__file__).parent / "scenarios")


scenarios = get_scenarios()

# ── Header ─────────────────────────────────────────────────────────────────────
st.markdown("## ⚡ Bus Charging Scheduler")
st.markdown("<p style='color:#8b949e;margin-top:-12px;'>Bengaluru ↔ Kochi · 540 km · 4 charging stations</p>",
            unsafe_allow_html=True)
st.divider()

# ── Scenario selector ──────────────────────────────────────────────────────────
scenario_options = {sid: s.name for sid, s in scenarios.items()}
selected_id = st.selectbox(
    "Select scenario",
    options=list(scenario_options.keys()),
    format_func=lambda k: scenario_options[k],
)

scenario = scenarios[selected_id]

# ── Run scheduler ──────────────────────────────────────────────────────────────
result = run_scheduler(scenario)

# ── Scenario info ──────────────────────────────────────────────────────────────
with st.expander("📋 Scenario Input", expanded=True):
    st.markdown(f"**{scenario.name}**  \n{scenario.description}")

    col1, col2, col3 = st.columns(3)
    with col1:
        st.markdown("**Physics**")
        st.markdown(f"- Range: {scenario.physics.battery_range_km:.0f} km")
        st.markdown(f"- Charge time: {scenario.physics.charge_duration_min:.0f} min")
        st.markdown(f"- Speed: {scenario.physics.speed_kmph:.0f} km/h")

    with col2:
        st.markdown("**Weights**")
        w = scenario.weights
        st.markdown(f"- Individual: `{w.individual}`")
        st.markdown(f"- Operator: `{w.operator}`")
        st.markdown(f"- Overall: `{w.overall}`")

    with col3:
        st.markdown("**Route**")
        stops = scenario.route.stops
        segs = scenario.route.segments
        route_str = ""
        for i, seg in enumerate(segs):
            route_str += f"`{seg.from_stop}` →({seg.distance_km:.0f}km)→ "
        route_str += f"`{segs[-1].to_stop}`"
        st.markdown(route_str)

    # Bus departure table
    st.markdown("**Departure Schedule**")
    dep_data = []
    for bus in scenario.buses:
        direction_label = "Bengaluru→Kochi" if bus.direction == "BK" else "Kochi→Bengaluru"
        dep_data.append({
            "Bus ID": bus.id,
            "Operator": bus.operator.upper(),
            "Direction": direction_label,
            "Departure": bus.departure,
        })
    dep_df = pd.DataFrame(dep_data)
    st.dataframe(dep_df, use_container_width=True, hide_index=True)

# ── Summary metrics ────────────────────────────────────────────────────────────
waits = [br.total_wait_min for br in result.bus_results]
travel_times = [br.total_travel_min for br in result.bus_results]

st.markdown("### Summary")
col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Buses Scheduled", len(result.bus_results))
col2.metric("Avg Wait", f"{sum(waits)/len(waits):.1f} min")
col3.metric("Max Wait", f"{max(waits):.1f} min")
col4.metric("Avg Journey", f"{sum(travel_times)/len(travel_times):.0f} min")
col5.metric("Max Journey", f"{max(travel_times):.0f} min")

# ── Per-bus timetable ──────────────────────────────────────────────────────────
st.markdown("### Per-Bus Timetable")

bus_map = {b.id: b for b in scenario.buses}

rows = []
for br in result.bus_results:
    bus = bus_map[br.bus_id]
    origin = "Bengaluru" if bus.direction == "BK" else "Kochi"
    dest = "Kochi" if bus.direction == "BK" else "Bengaluru"

    stations_used = " → ".join(e.station_id for e in br.charge_events)

    charge_detail_parts = []
    for e in br.charge_events:
        arrive = _min_to_hhmm(e.arrive_min)
        start = _min_to_hhmm(e.charge_start_min)
        end = _min_to_hhmm(e.charge_end_min)
        wait_str = f" (wait {e.wait_min:.0f}min)" if e.wait_min > 0 else ""
        charge_detail_parts.append(
            f"{e.station_id}: arrive {arrive}{wait_str} · charge {start}–{end}"
        )

    rows.append({
        "Bus ID": br.bus_id,
        "Operator": bus.operator.upper(),
        "Dir": "B→K" if bus.direction == "BK" else "K→B",
        "Departs": br.departure_hhmm(),
        "Charges at": stations_used,
        "Total Wait": f"{br.total_wait_min:.0f} min",
        "Arrives": br.arrival_hhmm(),
        "Journey Time": f"{br.total_travel_min:.0f} min",
    })

bus_df = pd.DataFrame(rows)

# Colour coding by operator
def colour_row(row):
    colours = {"KPN": "#e8f4f8", "FRESHBUS": "#e8f8ec", "FLIXBUS": "#f8f4e8"}
    return [f"background-color: {colours.get(row['Operator'], '')}" if False else "" for _ in row]

st.dataframe(bus_df, use_container_width=True, hide_index=True)

# ── Detailed charge timeline per bus ──────────────────────────────────────────
with st.expander("🔍 Detailed Charge Timeline (per bus)"):
    for br in result.bus_results:
        bus = bus_map[br.bus_id]
        origin = "Bengaluru" if bus.direction == "BK" else "Kochi"
        dest = "Kochi" if bus.direction == "BK" else "Bengaluru"

        with st.container():
            st.markdown(
                f"**{br.bus_id}** &nbsp;·&nbsp; `{bus.operator.upper()}` &nbsp;·&nbsp; "
                f"{origin} → {dest} &nbsp;·&nbsp; Departs `{br.departure_hhmm()}`"
            )

            detail_rows = []
            detail_rows.append({
                "Event": "Depart",
                "Location": origin,
                "Time": br.departure_hhmm(),
                "Wait": "—",
                "Notes": "Full charge (240 km range)",
            })
            for e in br.charge_events:
                detail_rows.append({
                    "Event": "Arrive station",
                    "Location": e.station_id,
                    "Time": _min_to_hhmm(e.arrive_min),
                    "Wait": f"{e.wait_min:.0f} min" if e.wait_min > 0 else "—",
                    "Notes": "",
                })
                detail_rows.append({
                    "Event": "Charge",
                    "Location": e.station_id,
                    "Time": f"{_min_to_hhmm(e.charge_start_min)} – {_min_to_hhmm(e.charge_end_min)}",
                    "Wait": "25 min",
                    "Notes": "Charged to full",
                })
            detail_rows.append({
                "Event": "Arrive",
                "Location": dest,
                "Time": br.arrival_hhmm(),
                "Wait": "—",
                "Notes": f"Total wait: {br.total_wait_min:.0f} min · Journey: {br.total_travel_min:.0f} min",
            })
            st.dataframe(pd.DataFrame(detail_rows), use_container_width=True, hide_index=True)
            st.markdown("---")

# ── Per-station view ───────────────────────────────────────────────────────────
st.markdown("### Per-Station Charging Queue")

station_ids = scenario.route.station_ids
cols = st.columns(len(station_ids))

for col, station_id in zip(cols, station_ids):
    with col:
        st.markdown(f"#### Station {station_id}")
        queue = result.station_queues.get(station_id, [])
        if not queue:
            st.markdown("*No buses charged here*")
            continue

        station_rows = []
        for rank, (bus_id, charge_start_min) in enumerate(queue, 1):
            br = result.bus_by_id(bus_id)
            bus = bus_map[bus_id]
            event = next(e for e in br.charge_events if e.station_id == station_id)
            station_rows.append({
                "#": rank,
                "Bus": bus_id,
                "Op": bus.operator.upper(),
                "Dir": "B→K" if bus.direction == "BK" else "K→B",
                "Arrive": _min_to_hhmm(event.arrive_min),
                "Wait": f"{event.wait_min:.0f}m" if event.wait_min > 0 else "—",
                "Start": _min_to_hhmm(event.charge_start_min),
                "Done": _min_to_hhmm(event.charge_end_min),
            })
        st.dataframe(pd.DataFrame(station_rows), use_container_width=True, hide_index=True)

        # Gantt-style text timeline
        st.markdown("**Charger timeline:**")
        charger_count = next(s.charger_count for s in scenario.route.charging_stations if s.id == station_id)
        st.markdown(f"*{charger_count} charger(s)*")