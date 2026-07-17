# GKIT Lab Scheduler -- Architecture & Design Decisions

Automates shift scheduling for the Groenkloof IT Lab: reads per-employee
availability workbooks, solves a CP-SAT model for who works which station
at which time, and writes a filled timetable. This document exists so
the reasoning behind the non-obvious decisions below doesn't have to be
re-derived from the code every time something changes.

## Files

- `gk_scheduler.py` -- the engine. Parsing, the CP-SAT model, output
  writing. Nothing quarter-specific or person-specific lives here.
- `run_demo.py` -- CLI driver + config block you edit per quarter
  (station windows, target hours, pins). Interactive: prompts in the
  terminal when the solver needs a decision.
- `app.py` -- Streamlit GUI, same engine, browser-based interaction
  instead of terminal prompts.
- `generate_demo_data.py` -- fabricates synthetic availability files for
  testing. Not real data.

## Availability file format

One `.xlsx` per employee, matching the `Nevan.xlsx` template: a sheet
with a "Monday" header row, days as columns to the right of it, time
slot labels ("06:30 - 07:30" etc.) in the column immediately left of the
day columns, and each cell one of `Available` / `Unavailable` / `Class`
(anything not "Available" is treated as unavailable). The parser
(`parse_availability_file`) finds the header row by searching for the
literal string "Monday" -- it hasn't been tested against files laid out
differently by other employees. If real files vary (extra rows, merged
cells, a renamed sheet), that function is the first place to look.

## Core design decisions (read before changing the objective or constraints)

**Max shift length (5.5h default) is a sliding-window constraint, not a
block split.** It enforces "no more than N consecutive hours," so someone
can do a 3h morning block and a separate 2h afternoon block same day.
Implemented in `solve_schedule` by finding, for every starting slot, the
minimal run of consecutive slots whose duration first exceeds the cap,
and forbidding that whole run from being worked simultaneously.

**Target hours are exact, not a ceiling.** `employee_target_hours` is
the number each person SHOULD work. The model enforces
`scheduled_hours == target + over - under` with `over`/`under` as
penalized slack, not a `<=` cap. Deviation is only supposed to appear
when there's genuinely no other way to satisfy the hard staffing floor.

**Objective priority order (highest to lowest weight):**
1. `min_staff_per_slot` -- HARD constraint, never traded away, never
   penalized (it's not even in the objective; violating it makes the
   model infeasible, full stop).
2. Hitting `employee_target_hours` exactly -- `deviation_penalty` is
   ~1000x `unfilled_penalty` specifically so the solver never asks
   someone to overwork just to fill an optional (non-floor) station.
3. Filling stations beyond the hard floor -- `unfilled_penalty`, cheap
   relative to deviation. `min_staff_per_slot` is headcount-only (it
   doesn't know which named station someone fills), so without further
   help the solver is indifferent between leaving A or D empty as long
   as the total unfilled count is the same. `unfilled_penalty_by_station`
   (set in `app.py`/`run_demo.py`, e.g. `{"A": 5000, "B": 5000, "C":
   2000}`) breaks that tie so core stations (A/B) outrank C, which
   outranks D (D falls back to the base `unfilled_penalty` since it's
   not in the dict -- appropriate, as it's already the last-resort
   station). Keep any such override well below `deviation_penalty` and
   above `concentration_penalty`, same reasoning as `unfilled_penalty`
   itself.
4. Concentrating any unavoidable deviation onto as few people as
   possible (`concentration_penalty`) -- prefer "1 person -1h" over
   "3 people -20min each."
5. Fewer shift-starts per person per day (prefer long contiguous blocks
   over choppy hour-by-hour rotation) -- lowest priority, pure tie-break.

If you're tempted to raise `unfilled_penalty` to "make the solver try
harder to fill stations," don't -- that's what caused the original bug
where the solver had people work 15+ hours over target just to cover an
optional station. Fix understaffing via `min_staff_per_slot` (hard) or
by adding more people/availability, not by cranking that weight.

**Manual pins are time RANGES with an exclusivity flag:**
`(day, start_time, end_time, station, employee, exclusive)`. One entry
covers every slot in the range (no per-hour rows). `exclusive=True`
locks that person OUT of every other slot that day, even where they're
otherwise available -- use this when a pin should mean "only this,
nothing else," not just "at least this."

**Station D is never pre-included.** Unlike A/B/C (which are always
part of `stations_required()`), D only gets tested and offered as a
resolution option during the accept/reject prompt flow -- exactly like
relaxing an exclusive pin. It's surfaced ONLY when opening it would
fully eliminate the specific pending deviation, never applied silently
or included by default. See `enable_station_d()` and the prompt loop in
both `run_demo.py` (`resolve_with_prompts`) and `app.py`.

**The deviation-resolution flow is genuinely case-by-case.** When the
model needs someone to deviate from target, it's handled one employee at
a time: solve, surface exactly one deviation, offer up to four choices
(accept / reject-and-lock-exact / relax-an-exclusive-pin-if-it-fixes-this
/ open-station-D-if-it-fixes-this), apply the decision, and only
re-solve if the decision actually changed the model (accepting doesn't
require a re-solve; rejecting or relaxing does). This loops until no
deviations remain. See `resolve_with_prompts()` in `run_demo.py` -- the
GUI's version in `app.py` is the same logic driven by button clicks and
`st.session_state` instead of `input()`.

In `app.py`, the "found a fix" results (relaxing a pin, opening station
D) are cached per pending employee name in `st.session_state` rather
than just recorded as "tried." Streamlit reruns the whole script on
every interaction, including the rerun triggered by clicking the fix
button itself -- if the code only remembered "already tested" and threw
away the result, a successful fix's button would vanish on that very
rerun before the click could register. The caches are cleared whenever
the underlying config is swapped out (reject / relax / open D / new
solve) so stale candidates don't leak into later prompts.

**`closed_slots`** exists in `ScheduleConfig` (`(day, slot_index,
station)` tuples) for blocking out a station/time as not needing
coverage at all -- removed from `stations_required()` output before
anything else is built, so it's not penalized as unfilled and doesn't
count against the min-staff floor. Built but **not yet wired into
`run_demo.py` or `app.py`'s UI** -- if it's needed, it'll need a config
entry / UI element added.

## Known gaps / not yet done

- No automated test suite -- verification so far has been targeted
  reproduction scripts per change, not a committed suite. Worth building
  a real `pytest` suite before relying on this for a live schedule,
  especially around the deviation-resolution loop and the
  exclusivity/D-relaxation fix-detection.
- Only tested against ONE real availability file (`Nevan.xlsx`) plus
  synthetic data. Real multi-employee files haven't been run through
  it yet -- do that before trusting output for an actual quarter.
- `closed_slots` has no UI/CLI config surface yet (see above).
- D currently supports one single time window; no support for multiple
  disjoint D windows in a day.
- `write_timetable()`'s color palette just cycles through a fixed list
  by alphabetical employee order -- not matched to the original
  workbook's per-person colors.
- No auth/multi-tenancy -- one deployment currently serves one
  organization's data with no login.

## Running it locally

```bash
pip install -r requirements.txt
python run_demo.py                              # CLI, edit config at top of file first
python -m streamlit run app.py                   # GUI, opens a local browser URL
```

## Dependencies

`ortools` (CP-SAT solver), `openpyxl` (reading/writing `.xlsx`),
`pandas` + `streamlit` (GUI only). See `requirements.txt`.
