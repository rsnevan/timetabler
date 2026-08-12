"""
GKIT Scheduler -- GUI

Run with:
    streamlit run app.py

Then open the local URL it prints (usually http://localhost:8501) in a browser.
This is a local web app, not something that renders inside a chat -- Streamlit
starts a small server on your machine and you interact with it there.
"""

import base64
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
from templates import Template, list_templates, save_template
from components.timetable_grid import timetable_grid

# On-screen employee colors -- kept in the same order as write_timetable's
# _PALETTE in gk_scheduler.py (both assign by alphabetical employee order),
# so a given employee is the same color here and in the downloaded workbook.
EMPLOYEE_PALETTE = [
    "#3D5A80", "#6B8F4E", "#A6484B", "#B08642", "#5C6B7A",
    "#7A6BA6", "#3E8577", "#9C6B3E", "#4B6C6F", "#8A5A6B",
]

st.set_page_config(page_title="Timetabler", layout="wide", page_icon="docs/images/TimetablerLogo.png")

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');

    :root {
        --tt-bg: #F5F6F8;
        --tt-surface: #FFFFFF;
        --tt-border: #DFE3E8;
        --tt-ink: #1A2129;
        --tt-ink-soft: #4B5563;
        --tt-muted: #8A93A0;
        --tt-accent: #234E52;
        --tt-accent-strong: #163538;
        --tt-accent-tint: #E4EEEC;
    }

    html, body, [class^="st-"], [class*=" st-"] { font-family: 'Inter', system-ui, sans-serif; }

    /* Streamlit renders icons as Material Symbols ligature text (e.g. the literal
       text "upload" is turned into a glyph by that icon font) -- the blanket Inter
       rule above breaks that, so restore the icon font specifically. */
    [data-testid="stIconMaterial"],
    .material-symbols-rounded,
    .material-symbols-outlined {
        font-family: 'Material Symbols Rounded', 'Material Symbols Outlined' !important;
    }

    .stApp { background: var(--tt-bg); }

    .block-container,
    [data-testid="block-container"],
    [data-testid="stAppViewBlockContainer"],
    [data-testid="stMainBlockContainer"] {
        max-width: 1180px;
        padding-top: 3.5rem;
        padding-bottom: 4rem;
    }

    h1, h2, h3, h4 {
        font-family: 'Space Grotesk', system-ui, sans-serif !important;
        color: var(--tt-ink);
        letter-spacing: -0.01em;
    }

    /* Step eyebrow + title, used in place of bare st.header() calls */
    .tt-eyebrow {
        font-family: 'IBM Plex Mono', ui-monospace, monospace;
        font-size: 0.72rem;
        font-weight: 500;
        letter-spacing: 0.09em;
        text-transform: uppercase;
        color: var(--tt-accent);
        margin: 0 0 0.3rem 0;
    }
    .tt-step-title {
        font-family: 'Space Grotesk', system-ui, sans-serif;
        font-size: 1.4rem;
        font-weight: 600;
        color: var(--tt-ink);
        margin: 0 0 0.2rem 0;
        line-height: 1.3;
    }
    .tt-step-caption {
        font-family: 'Inter', sans-serif;
        font-size: 0.9rem;
        color: var(--tt-ink-soft);
        max-width: 68ch;
        line-height: 1.55;
        margin: 0 0 0.75rem 0;
    }

    /* Card containers -- every st.container(border=True) becomes a step's card */
    [data-testid="stVerticalBlockBorderWrapper"] {
        background: var(--tt-surface) !important;
        border: 1px solid var(--tt-border) !important;
        border-radius: 12px !important;
        padding: 0.25rem 0.25rem !important;
        box-shadow: 0 1px 2px rgba(20, 24, 29, 0.03);
    }

    /* Buttons */
    .stButton > button, .stDownloadButton > button {
        font-family: 'Inter', sans-serif;
        font-weight: 600;
        font-size: 0.88rem;
        border-radius: 7px;
        border: 1px solid var(--tt-border);
        padding: 0.45rem 1rem;
    }
    .stButton > button[kind="primary"] {
        background: var(--tt-accent);
        border-color: var(--tt-accent);
    }
    .stButton > button[kind="primary"]:hover {
        background: var(--tt-accent-strong);
        border-color: var(--tt-accent-strong);
    }

    /* Header wordmark */
    .tt-brand-sub { font-family: 'Inter', sans-serif; font-size: 0.8rem; color: var(--tt-muted); }
    </style>
    """,
    unsafe_allow_html=True,
)


def step_header(title: str, step: int | None = None, caption: str | None = None):
    """Renders a step eyebrow + title (+ optional caption), replacing bare
    st.header() calls so every step gets the same deliberate type hierarchy."""
    eyebrow = f"Step {step}" if step is not None else None
    html = ""
    if eyebrow:
        html += f'<div class="tt-eyebrow">{eyebrow}</div>'
    html += f'<div class="tt-step-title">{title}</div>'
    if caption:
        html += f'<div class="tt-step-caption">{caption}</div>'
    st.markdown(html, unsafe_allow_html=True)


@st.cache_data
def _logo_data_uri() -> str:
    with open("docs/images/TimetablerLogo_light.png", "rb") as f:
        encoded = base64.b64encode(f.read()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


st.markdown(
    f"""
    <div style="display:flex; align-items:center; gap:0.75rem; margin-bottom:1rem;">
        <img src="{_logo_data_uri()}" style="height:46px; width:auto;" />
        <div class="tt-brand-sub" style="margin-top: 4px;">GKIT Lab Scheduler</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# --------------------------------------------------------------------------
# Stage machine: pick/define a template, then upload availability files
# against it. A template is just the time-slot shape (see templates.py) --
# saved once, reused across quarters instead of re-verified from scratch
# every run.
# --------------------------------------------------------------------------

st.session_state.setdefault("stage", "landing")        # "landing" | "upload"
st.session_state.setdefault("template", None)           # Template in use this run
st.session_state.setdefault("seed_employees", {})       # employee parsed while creating a template, carried into the upload stage
st.session_state.setdefault("pending_seed_file", None)  # {"name", "bytes"} when a mismatched upload is promoted into a new template


def _parse_upload_bytes(filename: str, data: bytes):
    """parse_availability_file reads from a path, so write the upload to a temp file first.
    Returns (employee_name, time_slot_labels, availability)."""
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
        tmp.write(data)
        tmp_path = tmp.name
    try:
        _, file_labels, avail = parse_availability_file(tmp_path)
    finally:
        os.unlink(tmp_path)
    # parse_availability_file names the employee from the temp path -- use the real
    # uploaded filename instead
    employee_name = os.path.splitext(filename)[0]
    return employee_name, file_labels, avail


# --------------------------------------------------------------------------
# Stage: landing -- use an existing template or define a new one
# --------------------------------------------------------------------------

if st.session_state.stage == "landing":
    step_header(
        "Template", step=1,
        caption="A template is the time-slot shape of an availability workbook -- the "
                "day columns and the time-slot label in each row. Reuse a saved template "
                "across quarters, or define a new one from a sample file.",
    )
    with st.container(border=True):
        existing = list_templates()
        modes = ["Use an existing template", "Create a new template"]
        default_mode = 1 if st.session_state.pending_seed_file else 0
        mode = st.radio("Start from", modes, index=default_mode, horizontal=True)

        if mode == "Use an existing template":
            st.session_state.pending_seed_file = None
            if not existing:
                st.info("No saved templates yet -- switch to 'Create a new template' to make one.")
            else:
                chosen_name = st.selectbox("Template", [t.name for t in existing])
                if st.button("Continue", type="primary"):
                    st.session_state.template = next(t for t in existing if t.name == chosen_name)
                    st.session_state.seed_employees = {}
                    st.session_state.stage = "upload"
                    st.rerun()

        else:
            st.caption(
                "Upload one sample availability file. Its time slots are parsed "
                "automatically -- review them below (fixing any minor cell differences, "
                "like a typo or extra space) before saving as a template."
            )

            seed = st.session_state.pending_seed_file
            if seed:
                st.info(f"Using **{seed['name']}** -- the file that didn't match the template "
                         f"you picked earlier -- to define this one.")
                if st.button("Use a different file instead"):
                    st.session_state.pending_seed_file = None
                    st.rerun()
                sample_name, sample_bytes = seed["name"], seed["bytes"]
            else:
                sample = st.file_uploader("Sample availability file", type="xlsx", key="template_sample")
                sample_name = sample.name if sample else None
                sample_bytes = sample.getvalue() if sample else None

            if sample_bytes:
                try:
                    employee_name, file_labels, avail = _parse_upload_bytes(sample_name, sample_bytes)
                except Exception as e:
                    st.error(f"Couldn't parse this file: {e}")
                else:
                    st.subheader("Review parsed time slots")
                    edited = st.data_editor(
                        pd.DataFrame({"Time slot": file_labels}),
                        num_rows="fixed",
                        key="template_slot_editor",
                    )
                    new_labels = [str(v).strip() for v in edited["Time slot"].tolist()]

                    template_name = st.text_input("Template name", value=f"Template {datetime.now():%Y-%m-%d}")

                    if st.button("Save template and continue", type="primary"):
                        problems = []
                        if not template_name.strip():
                            problems.append("Give the template a name.")
                        elif any(t.name == template_name.strip() for t in existing):
                            problems.append("A template with that name already exists -- choose another name.")
                        try:
                            parse_time_slots(new_labels)
                        except ValueError as e:
                            problems.append(f"Invalid time slot: {e}")

                        if problems:
                            for p in problems:
                                st.error(p)
                        else:
                            tmpl = Template(name=template_name.strip(), slot_labels=new_labels)
                            save_template(tmpl)
                            st.session_state.template = tmpl
                            st.session_state.seed_employees = {employee_name: avail}
                            st.session_state.pending_seed_file = None
                            st.session_state.stage = "upload"
                            st.rerun()

    st.stop()

# --------------------------------------------------------------------------
# Stage: upload -- availability files, verified against the chosen template
# --------------------------------------------------------------------------

tmpl = st.session_state.template

step_header(
    "Availability files", step=2,
    caption=f"Template: {tmpl.name} -- {len(tmpl.slot_labels)} time slots, "
            f"\"{tmpl.slot_labels[0]}\" to \"{tmpl.slot_labels[-1]}\".",
)
with st.container(border=True):
    if st.button("← Use a different template"):
        st.session_state.stage = "landing"
        st.session_state.template = None
        st.session_state.seed_employees = {}
        st.rerun()

    uploaded = st.file_uploader(
        "Upload one availability .xlsx per employee",
        type="xlsx", accept_multiple_files=True,
    )

    employees = dict(st.session_state.seed_employees)
    slots = None
    labels = None
    problems = []
    mismatched = []

    for f in uploaded:
        try:
            name, file_labels, avail = _parse_upload_bytes(f.name, f.getvalue())
        except Exception as e:
            problems.append(f"{f.name}: {e}")
            continue
        if file_labels != tmpl.slot_labels:
            mismatched.append({"name": f.name, "bytes": f.getvalue()})
            continue
        employees[name] = avail

    if problems:
        st.error("Some files couldn't be read:\n" + "\n".join(problems))

    if mismatched:
        names = [m["name"] for m in mismatched]
        st.error(f"These files don't match the **{tmpl.name}** template's time slots: {', '.join(names)}.")
        pick_name = names[0] if len(names) == 1 else st.selectbox(
            "Which file's format is actually right, so a new template can be made from it?", names,
        )
        col1, col2 = st.columns(2)
        with col1:
            if st.button("Choose a different template"):
                st.session_state.stage = "landing"
                st.session_state.template = None
                st.session_state.seed_employees = {}
                st.rerun()
        with col2:
            if st.button(f"Create a new template from {pick_name}"):
                st.session_state.pending_seed_file = next(m for m in mismatched if m["name"] == pick_name)
                st.session_state.stage = "landing"
                st.session_state.template = None
                st.session_state.seed_employees = {}
                st.rerun()

    if employees:
        labels = tmpl.slot_labels
        slots = parse_time_slots(labels)
        st.success(f"Loaded {len(employees)} employees: {', '.join(sorted(employees))}")

if not employees:
    st.info("Upload availability files to continue.")
    st.stop()

# --------------------------------------------------------------------------
# 3. Configuration
# --------------------------------------------------------------------------

step_header("Configuration", step=3)
with st.container(border=True):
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
# 4. Solve (with case-by-case deviation prompts)
# --------------------------------------------------------------------------

step_header("Solve", step=4)
with st.container(border=True):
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
