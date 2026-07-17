"""
GKIT Scheduler -- GUI

Run with:
    streamlit run app.py

Then open the local URL it prints (usually http://localhost:8501) in a browser.
This is a local web app, not something that renders inside a chat -- Streamlit
starts a small server on your machine and you interact with it there.
"""

import io
import os
import tempfile
from datetime import datetime

import pandas as pd
import streamlit as st

from gk_scheduler import (
    DAYS, parse_time_slots, parse_availability_file,
    ScheduleConfig, solve_schedule, write_timetable, force_exact_hours,
    relax_exclusivity, exclusive_pairs, enable_station_d,
)
from components.timetable_grid import timetable_grid

# Muted palette derived from the Timetabler and University of Pretoria brand
# marks -- cycled by alphabetical employee order, same approach write_timetable
# uses for the downloaded workbook, just a different (on-screen) color set.
EMPLOYEE_PALETTE = [
    "#4a72a0", "#8fae55", "#b6535d", "#b3915f",
    "#7d8fa6", "#8a7ab0", "#5fa693", "#a67c52",
]

st.set_page_config(page_title="Timetabler", layout="wide", page_icon="docs/images/TimetablerLogo.png")

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&display=swap');
    .tt-mono, .tt-mono * { font-family: 'JetBrains Mono', ui-monospace, monospace !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.image("docs/images/TimetablerLogo_transparent.png", width=260)

# --------------------------------------------------------------------------
# 1. Upload availability files
# --------------------------------------------------------------------------

st.header("1. Availability files")
uploaded = st.file_uploader(
    "Upload one .xlsx per employee, in the Nevan.xlsx template format",
    type="xlsx", accept_multiple_files=True,
)

employees = {}
slots = None
labels = None

if uploaded:
    reference_labels = None
    problems = []
    for f in uploaded:
        # parse_availability_file reads from a path, so write the upload to a temp file
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp.write(f.getvalue())
            tmp_path = tmp.name
        try:
            name, file_labels, avail = parse_availability_file(tmp_path)
        except Exception as e:
            problems.append(f"{f.name}: {e}")
            continue
        finally:
            os.unlink(tmp_path)

        # employee name comes from the filename in parse_availability_file, which used
        # the temp file's name -- override it with the real uploaded filename instead
        name = os.path.splitext(f.name)[0]

        if reference_labels is None:
            reference_labels = file_labels
        elif file_labels != reference_labels:
            problems.append(f"{f.name}: time slots don't match the first file's.")
            continue
        employees[name] = avail

    if problems:
        st.error("Some files couldn't be used:\n" + "\n".join(problems))

    if employees:
        labels = reference_labels
        slots = parse_time_slots(labels)
        st.success(f"Loaded {len(employees)} employees: {', '.join(sorted(employees))}")

if not employees:
    st.info("Upload availability files to continue.")
    st.stop()

# --------------------------------------------------------------------------
# 2. Configuration
# --------------------------------------------------------------------------

st.header("2. Configuration")

col1, col2 = st.columns(2)
with col1:
    max_shift_hours = st.number_input("Max consecutive hours per shift", value=5.5, step=0.5)
    min_staff = st.number_input("Minimum people working at any time slot (hard floor)", value=2, min_value=0, step=1)

st.caption("Stations A and B are staffed all day. C is a standard peak-hour station. "
           "D is not used by default -- it's only ever offered as a fix during the "
           "solve step below, if opening it would resolve a deviation.")
colc1, colc2, colc3 = st.columns(3)
with colc1:
    include_c = st.checkbox("Include station C", value=True)
with colc2:
    c_start = st.text_input("C starts", value="09:30")
with colc3:
    c_end = st.text_input("C ends", value="15:30")

cold1, cold2 = st.columns(2)
with cold1:
    d_start = st.text_input("D window starts (only used if offered as a fix)", value="09:30")
with cold2:
    d_end = st.text_input("D window ends", value="15:30")

st.subheader("Target hours per employee")
st.caption("The exact number of hours each person should work -- not a ceiling. "
           "The solver only deviates from these if there's truly no other way to "
           "meet the minimum-staff floor, and will ask you about it below.")
target_hours = {}
cols = st.columns(min(len(employees), 4) or 1)
for i, name in enumerate(sorted(employees)):
    with cols[i % len(cols)]:
        target_hours[name] = st.number_input(name, value=18.0, step=0.5, key=f"target_{name}")

st.subheader("Manual pins (optional)")
st.caption("Force a person into a block of time in one row, e.g. Monday 10:30-15:30 station A -- "
           "covers every slot in that range, no need for one row per hour. "
           "Set 'Day to' past 'Day from' to repeat the same block across a range of days "
           "(e.g. Monday to Friday) instead of adding one row per day -- leave it blank to "
           "pin just the one day. "
           "Check 'Only this block' if that person should NOT work anywhere else that day, "
           "even if they're available elsewhere -- leave it unchecked to let them also pick "
           "up other slots that day alongside the pin.")
pins_df = st.data_editor(
    pd.DataFrame(columns=["Day from", "Day to", "Start", "End", "Station", "Employee", "Only this block"]),
    num_rows="dynamic",
    column_config={
        "Day from": st.column_config.SelectboxColumn(options=DAYS),
        "Day to": st.column_config.SelectboxColumn(options=DAYS, help="Leave blank to pin only 'Day from'"),
        "Start": st.column_config.SelectboxColumn(options=[s.start for s in (slots or [])]),
        "End": st.column_config.SelectboxColumn(options=[s.end for s in (slots or [])]),
        "Station": st.column_config.TextColumn(),
        "Employee": st.column_config.SelectboxColumn(options=sorted(employees)),
        "Only this block": st.column_config.CheckboxColumn(default=False),
    },
    key="pins_editor",
)


def stations_required(day, slot):
    stations = ["A", "B"]
    try:
        t = datetime.strptime(slot.start, "%H:%M")
        if include_c and datetime.strptime(c_start, "%H:%M") <= t < datetime.strptime(c_end, "%H:%M"):
            stations.append("C")
    except ValueError:
        pass
    return stations


def min_staff_per_slot(day, slot):
    return int(min_staff)


manual_pins = []
pin_problems = []
for _, row in pins_df.iterrows():
    day_from = row.get("Day from")
    if not (day_from and row.get("Start") and row.get("End") and row.get("Station") and row.get("Employee")):
        continue
    day_to = row.get("Day to") or day_from
    i_from, i_to = DAYS.index(day_from), DAYS.index(day_to)
    if i_to < i_from:
        pin_problems.append(f"{row['Employee']} {day_from}-{day_to}: 'Day to' is before 'Day from'.")
        continue
    for day in DAYS[i_from:i_to + 1]:
        manual_pins.append((day, row["Start"], row["End"], row["Station"], row["Employee"],
                             bool(row.get("Only this block", False))))

if pin_problems:
    st.error("Some pins couldn't be used:\n" + "\n".join(pin_problems))

# --------------------------------------------------------------------------
# 3. Solve (with case-by-case deviation prompts)
# --------------------------------------------------------------------------

st.header("3. Solve")

if "solved" not in st.session_state:
    st.session_state.solved = None
if "decided" not in st.session_state:
    st.session_state.decided = set()
if "tried_relaxations" not in st.session_state:
    st.session_state.tried_relaxations = set()
if "pin_fix_cache" not in st.session_state:
    st.session_state.pin_fix_cache = {}
if "d_fix_cache" not in st.session_state:
    st.session_state.d_fix_cache = {}
if "d_enabled" not in st.session_state:
    st.session_state.d_enabled = False
if "config" not in st.session_state:
    st.session_state.config = None

if st.button("Run scheduler", type="primary"):
    st.session_state.config = ScheduleConfig(
        max_shift_hours=max_shift_hours,
        employee_target_hours=target_hours,
        stations_required=stations_required,
        manual_pins=manual_pins,
        min_staff_per_slot=min_staff_per_slot,
        # A/B are core stations and should be filled before C, which should be
        # filled before D (D is the last-resort station anyway). Without this,
        # the solver is indifferent about which named station goes unfilled --
        # it only cares about total unfilled count.
        unfilled_penalty_by_station={"A": 5_000, "B": 5_000, "C": 2_000},
    )
    st.session_state.decided = set()
    st.session_state.tried_relaxations = set()
    st.session_state.pin_fix_cache = {}
    st.session_state.d_fix_cache = {}
    st.session_state.d_enabled = False
    try:
        st.session_state.solved = solve_schedule(employees, slots, st.session_state.config)
    except ValueError as e:
        st.error(str(e))
        st.session_state.solved = None

if st.session_state.solved:
    assignment, unfilled, hours, deviations, status = st.session_state.solved
    config = st.session_state.config

    if assignment is None:
        st.error(f"No feasible schedule found (solver status: {status}). "
                 f"The minimum-staff floor likely can't be met given who's available -- "
                 f"try lowering it or checking availability coverage.")
    else:
        pending = {
            name: dev for name, dev in deviations.items()
            if name not in st.session_state.decided
            and abs(dev) > config.accepted_deviations.get(name, 0) + 1e-9
        }

        if pending:
            name, dev = next(iter(pending.items()))
            direction = "more" if dev > 0 else "less"

            # pin_fix / d_fix are cached per pending employee name once found, rather than
            # only recorded as "tried" -- otherwise the button that appears after a
            # successful test vanishes on the very rerun that clicking it triggers (the
            # re-check right below sees the name already marked "tried" and skips
            # recreating the button, so Streamlit has nothing to attach the click to).
            if name not in st.session_state.pin_fix_cache:
                found = None
                for (pinned_emp, pinned_day) in exclusive_pairs(config) - st.session_state.tried_relaxations:
                    candidate = relax_exclusivity(config, pinned_day, pinned_emp)
                    c_assignment, c_unfilled, c_hours, c_deviations, c_status = solve_schedule(employees, slots, candidate)
                    st.session_state.tried_relaxations.add((pinned_emp, pinned_day))
                    if c_assignment is not None and abs(c_deviations.get(name, 0)) <= config.accepted_deviations.get(name, 0) + 1e-9:
                        found = (pinned_emp, pinned_day, candidate)
                        break
                st.session_state.pin_fix_cache[name] = found
            pin_fix = st.session_state.pin_fix_cache[name]

            if name not in st.session_state.d_fix_cache:
                found = None
                if not st.session_state.d_enabled:
                    candidate = enable_station_d(config, d_start, d_end)
                    c_assignment, c_unfilled, c_hours, c_deviations, c_status = solve_schedule(employees, slots, candidate)
                    if c_assignment is not None and abs(c_deviations.get(name, 0)) <= config.accepted_deviations.get(name, 0) + 1e-9:
                        found = candidate
                st.session_state.d_fix_cache[name] = found
            d_fix = st.session_state.d_fix_cache[name]

            st.warning(
                f"The only way to keep every station at the minimum staff level is for "
                f"**{name}** to work {abs(dev):.1f}h {direction} than target "
                f"({hours[name]:.1f}h instead of {config.employee_target_hours[name]}h). "
                f"This is the smallest deviation that resolves it."
            )
            if pin_fix:
                st.info(f"Alternative: relaxing **{pin_fix[0]}**'s exclusive pin on {pin_fix[1]} "
                        f"(letting them also work outside that block) fixes this without anyone losing hours.")
            if d_fix:
                st.info("Alternative: opening **station D** during its window fixes this "
                         "without anyone losing hours.")

            n_cols = 2 + (1 if pin_fix else 0) + (1 if d_fix else 0)
            cols = st.columns(n_cols)
            i = 0
            if cols[i].button(f"Accept -- let {name} work {hours[name]:.1f}h"):
                config.accepted_deviations[name] = abs(dev)
                st.session_state.decided.add(name)
                st.rerun()
            i += 1
            if cols[i].button(f"Reject -- keep {name} at exactly {config.employee_target_hours[name]}h"):
                st.session_state.config = force_exact_hours(config, [name])
                st.session_state.decided.add(name)
                st.session_state.pin_fix_cache = {}
                st.session_state.d_fix_cache = {}
                st.session_state.solved = solve_schedule(employees, slots, st.session_state.config)
                st.rerun()
            i += 1
            if pin_fix:
                pinned_emp, pinned_day, candidate = pin_fix
                if cols[i].button(f"Relax {pinned_emp}'s pin instead"):
                    st.session_state.config = candidate
                    st.session_state.pin_fix_cache = {}
                    st.session_state.d_fix_cache = {}
                    st.session_state.solved = solve_schedule(employees, slots, candidate)
                    st.rerun()
                i += 1
            if d_fix:
                if cols[i].button("Open station D instead"):
                    st.session_state.config = d_fix
                    st.session_state.d_enabled = True
                    st.session_state.pin_fix_cache = {}
                    st.session_state.d_fix_cache = {}
                    st.session_state.solved = solve_schedule(employees, slots, d_fix)
                    st.rerun()
        else:
            st.success("Schedule finalized.")

            st.subheader("Scheduled hours")
            rows = []
            for name in sorted(hours):
                rows.append({
                    "Employee": name,
                    "Scheduled": hours[name],
                    "Target": config.employee_target_hours.get(name, "-"),
                    "Deviation": deviations.get(name, 0) or "-",
                })
            st.dataframe(pd.DataFrame(rows), hide_index=True)

            if unfilled:
                st.subheader(f"{len(unfilled)} station-slots left unfilled")
                st.dataframe(pd.DataFrame(
                    [{"Day": d, "Slot": slots[s].label, "Station": st_} for d, s, st_ in unfilled]
                ), hide_index=True)
            else:
                st.info("Every station is covered.")

            st.subheader("Timetable")
            stations_by_day = {day: sorted(set(s for slot in slots for s in config.stations_required(day, slot))) for day in DAYS}
            all_stations = sorted(set(s for v in stations_by_day.values() for s in v)) or ["A"]
            cells = {}
            for day in DAYS:
                for slot in slots:
                    required = set(config.stations_required(day, slot))
                    for s in all_stations:
                        key = f"{day}|{slot.index}|{s}"
                        cells[key] = "-" if s not in required else assignment.get((day, slot.index, s))
            employee_colors = {
                name: EMPLOYEE_PALETTE[i % len(EMPLOYEE_PALETTE)]
                for i, name in enumerate(sorted(hours))
            }
            timetable_grid(
                days=DAYS,
                stations=all_stations,
                slot_labels=[s.label for s in slots],
                cells=cells,
                employee_colors=employee_colors,
            )

            with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
                write_timetable(tmp.name, slots, assignment, unfilled, hours, config, deviations,
                                 title="GKIT Timetable")
                tmp_path = tmp.name
            with open(tmp_path, "rb") as f:
                st.download_button("Download timetable (.xlsx)", f, file_name="GK_Timetable.xlsx")
            os.unlink(tmp_path)
