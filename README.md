<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/TimetablerLogo_transparent.png">
    <img alt="Timetabler" src="docs/images/TimetablerLogo_light.png" width="280">
  </picture>
</p>

<p align="center"><i>by nr/</i></p>

# Timetabler

Automated shift scheduling: upload each employee's availability, set target
hours and station coverage rules, and Timetabler solves for who works which
station at which time — asking you case-by-case whenever it can't hit
everyone's target hours exactly, instead of silently overworking someone.

## How it works

1. **Upload availability** — one `.xlsx` per employee (see the format below).
2. **Configure** — max shift length, minimum staff per time slot, which
   stations run when, and each employee's target hours. Optional manual pins
   force specific people into specific blocks.
3. **Solve** — a CP-SAT solver finds an assignment that fills every station
   at the hard staffing floor and hits everyone's target hours exactly, if
   that's achievable. If it isn't, it surfaces the smallest possible
   deviation one employee at a time and lets you accept it, reject it, or
   pick an alternative fix (relaxing a pin, opening the overflow station).
4. **Download** — a filled `.xlsx` timetable, color-coded per employee.

## Running locally

```bash
pip install -r requirements.txt
python -m streamlit run app.py
```

Opens a local browser tab. No account or network access needed.

## Availability file format

One `.xlsx` per employee: a sheet with a "Monday" header row, days as
columns, time slot labels ("06:30 - 07:30" etc.) in the column immediately
to the left, and each cell one of `Available` / `Unavailable` / `Class`
(anything other than "Available" is treated as unavailable).

## Deployment

Live at **[nrtimetabler.streamlit.app](https://nrtimetabler.streamlit.app)**,
deployed via [Streamlit Community Cloud](https://streamlit.io/cloud),
connected to this repo — `app.py` as the entry point, `requirements.txt`
for dependencies. No Docker or separate backend needed.

## Project structure

- `gk_scheduler.py` — the scheduling engine (parsing, the CP-SAT model,
  output writing). Nothing quarter- or person-specific lives here.
- `app.py` — the Streamlit app.
- `run_demo.py` — a CLI alternative to the GUI, useful for scripted runs.
- `components/timetable_grid/` — a small custom-rendered React component
  for the results grid.
- `generate_demo_data.py` — fabricates synthetic availability files for
  local testing.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the reasoning behind
the less obvious design decisions (objective priorities, pin semantics,
station-D handling) before changing the solver or its constraints.
