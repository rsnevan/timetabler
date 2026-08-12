"""
GKIT Lab scheduling engine.

Reads one availability workbook per employee (in the "Nevan.xlsx" template
format: a sheet with Monday-Friday columns and time-slot rows, each cell
"Available" / "Unavailable" / "Class" or similar), solves a CP-SAT model
for who works which station at which time, and writes a filled timetable
in .xlsx.

Nothing about station counts, peak hours, employee names, or max hours is
hardcoded in the logic below -- all of it lives in CONFIG at the bottom of
this file (or in run_demo.py), so a new quarter just means editing that
section, not this one.
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from datetime import datetime

import openpyxl
from openpyxl.styles import Font, Alignment, PatternFill
from ortools.sat.python import cp_model

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]

UNAVAILABLE_STATUSES = {"unavailable", "class"}  # anything not "available" blocks the slot


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class Slot:
    index: int
    label: str          # "06:30 - 07:30"
    start: str
    end: str
    duration: float      # hours


def parse_time_slots(labels: list[str]) -> list[Slot]:
    """Turn ['06:30 - 07:30', '07:30 - 08:30', ...] into Slot objects with durations."""
    slots = []
    for i, label in enumerate(labels):
        m = re.match(r"\s*(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})\s*", label)
        if not m:
            raise ValueError(f"Could not parse time slot label: {label!r}")
        start, end = m.group(1), m.group(2)
        t0 = datetime.strptime(start, "%H:%M")
        t1 = datetime.strptime(end, "%H:%M")
        duration = (t1 - t0).total_seconds() / 3600
        slots.append(Slot(index=i, label=label, start=start, end=end, duration=duration))
    return slots


# --------------------------------------------------------------------------
# Parsing an availability workbook (Nevan.xlsx template)
# --------------------------------------------------------------------------

def parse_availability_file(path: str, sheet_name: str | None = None) -> tuple[str, list[str], dict[tuple[str, int], str]]:
    """
    Returns (employee_name, time_slot_labels, availability) where
    availability[(day, slot_index)] = "Available" / "Unavailable" / "Class" / ...

    employee_name is taken from the filename (e.g. "Nevan.xlsx" -> "Nevan").
    sheet_name: which sheet to read. Defaults to the sheet whose header
    (row 1) mentions the current/target quarter, falling back to the first
    sheet if nothing matches.
    """
    employee_name = os.path.splitext(os.path.basename(path))[0]
    wb = openpyxl.load_workbook(path, data_only=True)

    ws = wb[sheet_name] if sheet_name else wb[wb.sheetnames[0]]

    # Day header row: find the row containing "Monday". Matched loosely --
    # case-insensitive and as a whole word within the cell (so "Monday",
    # "Monday:", "Monday (Week 1)" all count, not just an exact "Monday"
    # cell) -- since it just has to mention the day, not look like a
    # formatted header -- and searched over a generous number of rows in
    # case a title/instructions block pushes it down.
    def _day_in_cell(value, day: str) -> bool:
        if value is None:
            return False
        return re.search(rf"\b{day}\b", str(value), re.IGNORECASE) is not None

    day_row = None
    for row in ws.iter_rows(min_row=1, max_row=30):
        if any(_day_in_cell(c.value, "Monday") for c in row):
            day_row = row[0].row
            break
    if day_row is None:
        raise ValueError(f"{path}: could not find a 'Monday' header row in sheet {ws.title!r}")

    # Map day name -> column index (same loose, whole-word matching as
    # above). A cell mentioning more than one day (e.g. "Monday-Friday")
    # is ambiguous as a single day's column, so it's skipped rather than
    # guessed at.
    day_cols = {}
    for cell in ws[day_row]:
        matches = [d for d in DAYS if _day_in_cell(cell.value, d)]
        if len(matches) == 1:
            day_cols[matches[0]] = cell.column

    # Time slot labels live in column B (one to the left of the first day column, typically)
    time_col = min(day_cols.values()) - 1

    labels = []
    availability = {}
    r = day_row + 1
    while True:
        label = ws.cell(row=r, column=time_col).value
        if not label or not re.match(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}", str(label)):
            break
        labels.append(str(label))
        slot_idx = len(labels) - 1
        for day, col in day_cols.items():
            status = ws.cell(row=r, column=col).value
            availability[(day, slot_idx)] = str(status).strip() if status else "Unavailable"
        r += 1

    return employee_name, labels, availability


def load_all_availability(directory: str, sheet_name: str | None = None):
    """Load every .xlsx in `directory` as one employee's availability."""
    paths = sorted(glob.glob(os.path.join(directory, "*.xlsx")))
    if not paths:
        raise ValueError(f"No .xlsx files found in {directory}")

    employees = {}
    reference_labels = None
    for path in paths:
        name, labels, avail = parse_availability_file(path, sheet_name=sheet_name)
        if reference_labels is None:
            reference_labels = labels
        elif labels != reference_labels:
            raise ValueError(
                f"{path}: time slots don't match the first file's. "
                f"Every availability file must use identical time-slot rows."
            )
        employees[name] = avail

    return employees, reference_labels


def slots_in_range(start: str, end: str, slots: list[Slot]) -> list[int]:
    """Returns the indices of every slot fully inside [start, end)."""
    t0 = datetime.strptime(start, "%H:%M")
    t1 = datetime.strptime(end, "%H:%M")
    if t1 <= t0:
        raise ValueError(f"{start}-{end}: end time must be after start time.")
    idxs = []
    for slot in slots:
        s0 = datetime.strptime(slot.start, "%H:%M")
        s1 = datetime.strptime(slot.end, "%H:%M")
        if s0 >= t0 and s1 <= t1:
            idxs.append(slot.index)
    return idxs


def expand_pin_range(day: str, start: str, end: str, station: str, employee: str, slots: list[Slot]):
    """Turns a ('Monday', '10:30', '15:30', 'A', 'Nevan')-style range into a
    (day, slot_index, station, employee) tuple for every slot fully inside [start, end)."""
    idxs = slots_in_range(start, end, slots)
    if not idxs:
        raise ValueError(f"Pin for {day} {start}-{end} station {station}: no time slots fall inside that range.")
    return [(day, i, station, employee) for i in idxs]


# --------------------------------------------------------------------------
# The solver
# --------------------------------------------------------------------------

@dataclass
class ScheduleConfig:
    max_shift_hours: float
    employee_target_hours: dict[str, float]  # hours they SHOULD work -- not a ceiling, an exact target
    # stations_required(day, slot) -> list of station names needed at that day/slot, e.g. ["A", "B"] or ["A", "B", "C"]
    stations_required: "callable"
    # (day, start_time, end_time, station, employee, exclusive) -- e.g.
    # ("Monday", "10:30", "15:30", "A", "Nevan", False)
    # covers every slot in that range, so one entry replaces pinning each hour separately.
    # exclusive=True means this person works ONLY within this range that day -- they
    # won't be scheduled anywhere else on that day even if otherwise available.
    # exclusive=False (default behavior before this flag existed) lets them also pick
    # up other slots that day alongside the pin.
    manual_pins: list[tuple[str, str, str, str, str, bool]] = field(default_factory=list)
    # Blocks where nothing should be staffed at all -- lab closed, station out of
    # service, etc. (day, slot_index, station). These stations are removed from
    # coverage entirely for that slot: no unfilled penalty, and they don't count
    # against min_staff_per_slot either.
    closed_slots: list[tuple[str, int, str]] = field(default_factory=list)
    # Pre-approved deviations from target hours, in hours, e.g. {"Yasin": 1.5} means
    # Yasin's hours may land up to 1.5h away from target without needing a fresh prompt.
    # Anyone not in this dict is assumed to need an exact match unless the solver has
    # to ask for a deviation to make coverage work.
    accepted_deviations: dict[str, float] = field(default_factory=dict)
    # Names for whom a deviation was proposed and REJECTED -- these get hard-locked to
    # their exact target on the next solve, even at the cost of leaving stations unfilled.
    force_exact_for: set = field(default_factory=set)
    # min_staff_per_slot(day, slot) -> int: HARD floor on how many people must be
    # physically working at that day/slot, regardless of how many named stations
    # (A/B/C...) are configured for it. Unlike station coverage, this is never
    # allowed to slide -- if it can't be met, solve_schedule reports infeasible
    # rather than silently under-staffing. Defaults to 0 (no floor) everywhere.
    min_staff_per_slot: "callable" = field(default=lambda day, slot: 0)
    # Priority order, highest to lowest:
    #   1. min_staff_per_slot -- HARD, never traded away (see solve_schedule)
    #   2. employee_target_hours -- exact target hours, protected by a high deviation_penalty
    #   3. filling stations beyond the hard floor -- nice-to-have, unfilled_penalty
    #   4. concentrating any unavoidable deviation onto as few people as possible
    #   5. long contiguous shifts (fewest shift-starts)
    # deviation_penalty is deliberately far larger than unfilled_penalty: filling an
    # optional station is never worth costing someone their target hours. Deviation
    # should only ever show up when the hard staffing floor genuinely can't be met
    # any other way -- and even then, as little of it as possible.
    unfilled_penalty: int = 1_000          # per optional (non-floor) station left empty
    # Per-station override of unfilled_penalty, e.g. {"A": 5000, "B": 5000, "C": 2000} --
    # stations not listed here fall back to unfilled_penalty. Lets core stations
    # outrank secondary ones when only one can be filled with the staff on hand
    # (min_staff_per_slot only cares about total headcount, not which named station,
    # so without this the solver is indifferent between leaving A or D empty).
    # Values must stay well below deviation_penalty -- filling any station is still
    # never worth costing someone their target hours -- and above concentration_penalty.
    unfilled_penalty_by_station: dict[str, int] = field(default_factory=dict)
    deviation_penalty: int = 1_000_000     # per hour of deviation from an employee's target
    concentration_penalty: int = 100       # per person who deviates at all (prefer 1 person -1h over 3 people -20min each)


def solve_schedule(employees: dict[str, dict], slots: list[Slot], config: ScheduleConfig, time_limit_s: float = 30.0):
    """
    employees: {name: {(day, slot_index): status}}
    Returns (assignment, unfilled, employee_hours, status_name)
      assignment[(day, slot_index, station)] = employee name or None
      unfilled: list of (day, slot_index, station) left empty
      employee_hours[name] = total hours scheduled
    """
    model = cp_model.CpModel()
    names = list(employees.keys())

    all_stations = set()
    station_needs = {}  # (day, slot_index) -> [stations]
    closed = set(config.closed_slots)
    for day in DAYS:
        for slot in slots:
            stations = [s for s in config.stations_required(day, slot)
                        if (day, slot.index, s) not in closed]
            station_needs[(day, slot.index)] = stations
            all_stations.update(stations)

    def is_available(name, day, slot_idx):
        status = employees[name].get((day, slot_idx), "Unavailable")
        return status.lower() not in UNAVAILABLE_STATUSES

    # x[name, day, slot, station] -- only created where the employee is available
    x = {}
    for name in names:
        for day in DAYS:
            for slot in slots:
                if not is_available(name, day, slot.index):
                    continue
                for station in station_needs[(day, slot.index)]:
                    x[(name, day, slot.index, station)] = model.NewBoolVar(
                        f"x_{name}_{day}_{slot.index}_{station}"
                    )

    # y[name, day, slot] -- 1 if this person is working *some* station in that slot
    y = {}
    for name in names:
        for day in DAYS:
            for slot in slots:
                relevant = [x[k] for k in x if k[0] == name and k[1] == day and k[2] == slot.index]
                if not relevant:
                    continue
                yv = model.NewBoolVar(f"y_{name}_{day}_{slot.index}")
                model.Add(sum(relevant) == yv)  # also enforces "at most one station" since yv <= 1
                model.Add(sum(relevant) <= 1)
                y[(name, day, slot.index)] = yv

    # Coverage: each required station gets exactly one person, or is flagged unfilled
    unfilled_vars = {}
    for day in DAYS:
        for slot in slots:
            for station in station_needs[(day, slot.index)]:
                candidates = [x[k] for k in x if k[1] == day and k[2] == slot.index and k[3] == station]
                slack = model.NewBoolVar(f"unfilled_{day}_{slot.index}_{station}")
                unfilled_vars[(day, slot.index, station)] = slack
                if candidates:
                    model.Add(sum(candidates) + slack == 1)
                else:
                    model.Add(slack == 1)  # nobody is even available -- guaranteed unfilled

    # Hard floor: at least min_staff_per_slot people must actually be working, no
    # matter how the named stations shake out. Unlike station coverage, this cannot
    # be waived by the solver -- if it's not achievable, we raise before solving
    # rather than silently returning an under-staffed schedule.
    for day in DAYS:
        for slot in slots:
            stations = station_needs[(day, slot.index)]
            min_required = config.min_staff_per_slot(day, slot)
            if min_required <= 0:
                continue
            if min_required > len(stations):
                raise ValueError(
                    f"{day} {slot.label}: minimum staff of {min_required} exceeds the "
                    f"{len(stations)} station(s) configured for that slot -- add more "
                    f"stations via stations_required() or lower the minimum."
                )
            slack_vars = [unfilled_vars[(day, slot.index, st)] for st in stations]
            model.Add(sum(slack_vars) <= len(stations) - min_required)

    # Manual pins -- each config entry is a time RANGE, expand to every slot inside it
    expanded_pins = []
    allowed_slots_per_emp_day = {}  # (name, day) -> set of slot indices covered by ANY pin that day
    exclusive_emp_day = set()       # (name, day) pairs where the employee should work ONLY the pinned range(s)
    for day, start, end, station, name, exclusive in config.manual_pins:
        idxs = slots_in_range(start, end, slots)
        allowed_slots_per_emp_day.setdefault((name, day), set()).update(idxs)
        if exclusive:
            exclusive_emp_day.add((name, day))
        expanded_pins.extend(expand_pin_range(day, start, end, station, name, slots))

    for day, slot_idx, station, name in expanded_pins:
        key = (name, day, slot_idx, station)
        if key not in x:
            slot_label = next(s.label for s in slots if s.index == slot_idx)
            raise ValueError(
                f"Cannot pin {name} to {day} {slot_label} station {station}: "
                f"either they're marked unavailable then, or that station isn't needed then."
            )
        model.Add(x[key] == 1)

    # exclusive=True: this employee works ONLY the pinned range(s) that day -- lock
    # every other slot on that day to 0 for them, even where they're available
    for (name, day) in exclusive_emp_day:
        allowed = allowed_slots_per_emp_day[(name, day)]
        for slot in slots:
            if slot.index not in allowed and (name, day, slot.index) in y:
                model.Add(y[(name, day, slot.index)] == 0)

    # Max shift length: no more than config.max_shift_hours of *consecutive* slots per employee per day
    for name in names:
        for day in DAYS:
            day_slots = [s for s in slots if (name, day, s.index) in y]
            n = len(day_slots)
            for i in range(n):
                total = 0.0
                j = i
                while j < n and total + day_slots[j].duration <= config.max_shift_hours:
                    total += day_slots[j].duration
                    j += 1
                # window [i, j] is the minimal run starting at i that would exceed the cap
                if j < n:
                    window = day_slots[i:j + 1]
                    model.Add(sum(y[(name, day, s.index)] for s in window) <= len(window) - 1)

    # Target weekly hours per employee: hours should land exactly on target.
    # over/under track any deviation the solver is forced into to make coverage work --
    # these get reported back so the caller can ask the user whether to accept them.
    over_vars = {}
    under_vars = {}
    deviates_vars = {}
    for name in names:
        target = config.employee_target_hours.get(name)
        if target is None:
            continue
        terms = []
        for day in DAYS:
            for slot in slots:
                if (name, day, slot.index) in y:
                    terms.append((y[(name, day, slot.index)], slot.duration))
        scaled_target = int(round(target * 2))
        # over/under are normally left with generous bounds and just penalized in the
        # objective -- accepted_deviations only affects whether a landed-on deviation
        # needs a fresh prompt. force_exact_for is different: it's a HARD lock to zero,
        # used after the user explicitly rejects a proposed deviation for someone.
        bound = 0 if name in config.force_exact_for else 999
        over = model.NewIntVar(0, bound, f"over_{name}")
        under = model.NewIntVar(0, bound, f"under_{name}")
        model.Add(sum(int(round(dur * 2)) * var for var, dur in terms) == scaled_target + over - under)
        over_vars[name] = over
        under_vars[name] = under
        deviates = model.NewBoolVar(f"deviates_{name}")
        model.Add(over + under >= 1).OnlyEnforceIf(deviates)
        model.Add(over + under == 0).OnlyEnforceIf(deviates.Not())
        deviates_vars[name] = deviates

    # Objective: fill every station, then hit target hours exactly, then prefer long
    # contiguous blocks (fewer shift starts) as the lowest-priority tie-break.
    shift_starts = []
    for name in names:
        for day in DAYS:
            day_slots = [s for s in slots if (name, day, s.index) in y]
            for i, s in enumerate(day_slots):
                yv = y[(name, day, s.index)]
                if i == 0:
                    shift_starts.append(yv)  # starting at the first slot of the day counts as a start
                else:
                    prev = y[(name, day, day_slots[i - 1].index)]
                    start_var = model.NewBoolVar(f"start_{name}_{day}_{s.index}")
                    # start_var = 1 if this slot worked AND previous slot NOT worked
                    model.Add(start_var >= yv - prev)
                    model.Add(start_var <= yv)
                    shift_starts.append(start_var)

    deviation_terms = list(over_vars.values()) + list(under_vars.values())
    unfilled_term = sum(
        config.unfilled_penalty_by_station.get(station, config.unfilled_penalty) * slack
        for (day, slot_idx, station), slack in unfilled_vars.items()
    )
    model.Minimize(
        unfilled_term
        + config.deviation_penalty * sum(deviation_terms)  # scaled *2 (half-hours), so this is per half-hour: real per-hour cost is 2x this
        + config.concentration_penalty * sum(deviates_vars.values())
        + sum(shift_starts)
    )

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    status_name = solver.StatusName(status)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return None, None, None, {}, status_name

    assignment = {}
    unfilled = []
    employee_hours = {name: 0.0 for name in names}
    deviations = {}
    for name in names:
        if name in over_vars:
            over_h = solver.Value(over_vars[name]) / 2
            under_h = solver.Value(under_vars[name]) / 2
            net = over_h - under_h
            if net != 0:
                deviations[name] = net  # positive = worked more than target, negative = less
    for day in DAYS:
        for slot in slots:
            for station in station_needs[(day, slot.index)]:
                filled_by = None
                for name in names:
                    key = (name, day, slot.index, station)
                    if key in x and solver.Value(x[key]):
                        filled_by = name
                        employee_hours[name] += slot.duration
                        break
                assignment[(day, slot.index, station)] = filled_by
                if filled_by is None:
                    unfilled.append((day, slot.index, station))

    return assignment, unfilled, employee_hours, deviations, status_name


def enable_station_d(config: ScheduleConfig, d_start: str, d_end: str) -> ScheduleConfig:
    """Returns a copy of config where station D is additionally available during
    [d_start, d_end) on top of whatever stations_required() already returns. Doesn't
    touch the original config -- use this to test whether opening D would resolve a
    deviation before actually committing to it."""
    import copy
    base_stations_required = config.stations_required

    def new_stations_required(day, slot):
        stations = list(base_stations_required(day, slot))
        t0 = datetime.strptime(d_start, "%H:%M")
        t1 = datetime.strptime(d_end, "%H:%M")
        t = datetime.strptime(slot.start, "%H:%M")
        if t0 <= t < t1 and "D" not in stations:
            stations.append("D")
        return stations

    new_config = copy.deepcopy(config)
    new_config.stations_required = new_stations_required
    return new_config


def force_exact_hours(config: ScheduleConfig, names: list[str]) -> ScheduleConfig:
    """Returns a copy of config that hard-locks the given employees to their exact
    target hours -- use this to re-solve after the user rejects a proposed deviation."""
    import copy
    new_config = copy.deepcopy(config)
    new_config.force_exact_for = set(new_config.force_exact_for) | set(names)
    return new_config


def relax_exclusivity(config: ScheduleConfig, day: str, employee: str) -> ScheduleConfig:
    """Returns a copy of config where an exclusive pin for (employee, day) has its
    exclusivity removed -- the pin itself still holds (they're still guaranteed that
    block), but they may also pick up other slots that day if it helps."""
    import copy
    new_config = copy.deepcopy(config)
    new_config.manual_pins = [
        (d, start, end, station, name, (False if (name == employee and d == day) else excl))
        for (d, start, end, station, name, excl) in new_config.manual_pins
    ]
    return new_config


def exclusive_pairs(config: ScheduleConfig) -> set:
    """(employee, day) pairs currently locked to their pinned block only."""
    return {(name, day) for (day, start, end, station, name, excl) in config.manual_pins if excl}


# --------------------------------------------------------------------------
# Output workbook
# --------------------------------------------------------------------------

_PALETTE = [
    "FF3D5A80", "FF6B8F4E", "FFA6484B", "FFB08642", "FF5C6B7A",
    "FF7A6BA6", "FF3E8577", "FF9C6B3E", "FF4B6C6F", "FF8A5A6B",
]


def write_timetable(path: str, slots: list[Slot], assignment: dict, unfilled: list,
                     employee_hours: dict, config: ScheduleConfig, deviations: dict | None = None,
                     title: str = "GKIT Timetable"):
    deviations = deviations or {}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Timetable"

    all_stations_by_day = {}
    for day in DAYS:
        stations = sorted(set(s for slot in slots for s in config.stations_required(day, slot)))
        all_stations_by_day[day] = stations
    max_stations = max((len(v) for v in all_stations_by_day.values()), default=1)
    # keep column widths uniform across days: pad every day to max_stations columns
    stations_display = sorted(set(s for day in DAYS for s in all_stations_by_day[day])) or ["A"]
    n_st = len(stations_display)

    ws.cell(row=1, column=1, value=title).font = Font(bold=True, size=13)

    day_header_row = 3
    station_row = 4
    first_slot_row = 5

    col = 2  # column A is the time label
    day_start_col = {}
    for day in DAYS:
        day_start_col[day] = col
        ws.merge_cells(start_row=day_header_row, start_column=col,
                        end_row=day_header_row, end_column=col + n_st - 1)
        c = ws.cell(row=day_header_row, column=col, value=day)
        c.font = Font(bold=True)
        c.alignment = Alignment(horizontal="center")
        for i, st in enumerate(stations_display):
            sc = ws.cell(row=station_row, column=col + i, value=st)
            sc.font = Font(bold=True)
            sc.alignment = Alignment(horizontal="center")
        col += n_st + 1  # 1 blank spacer column between days

    color_for = {}
    for i, name in enumerate(sorted(employee_hours.keys())):
        color_for[name] = _PALETTE[i % len(_PALETTE)]

    for r, slot in enumerate(slots):
        row = first_slot_row + r
        ws.cell(row=row, column=1, value=slot.label)
        for day in DAYS:
            required = set(config.stations_required(day, slot))
            for i, st in enumerate(stations_display):
                cell = ws.cell(row=row, column=day_start_col[day] + i)
                if st not in required:
                    cell.value = "-"
                    continue
                who = assignment.get((day, slot.index, st))
                if who is None:
                    cell.value = "#"
                    cell.font = Font(bold=True, color="FFFF0000")
                else:
                    cell.value = who
                    cell.font = Font(bold=True, color=color_for[who])

    # Summary table
    summary_row = first_slot_row + len(slots) + 2
    ws.cell(row=summary_row, column=1, value="Employee").font = Font(bold=True)
    ws.cell(row=summary_row, column=2, value="Scheduled hrs").font = Font(bold=True)
    ws.cell(row=summary_row, column=3, value="Target hrs").font = Font(bold=True)
    ws.cell(row=summary_row, column=4, value="Deviation").font = Font(bold=True)
    for i, name in enumerate(sorted(employee_hours.keys())):
        rr = summary_row + 1 + i
        ws.cell(row=rr, column=1, value=name).font = Font(color=color_for[name], bold=True)
        ws.cell(row=rr, column=2, value=employee_hours[name])
        ws.cell(row=rr, column=3, value=config.employee_target_hours.get(name, ""))
        dev = deviations.get(name, 0)
        cell = ws.cell(row=rr, column=4, value=dev if dev else "")
        if dev:
            cell.font = Font(bold=True, color="FFFF0000")

    if unfilled:
        r0 = summary_row + len(employee_hours) + 3
        ws.cell(row=r0, column=1, value="UNFILLED SLOTS").font = Font(bold=True, color="FFFF0000")
        for i, (day, slot_idx, station) in enumerate(unfilled):
            slot = slots[slot_idx]
            ws.cell(row=r0 + 1 + i, column=1,
                    value=f"{day} {slot.label} station {station}")

    for col_cells in ws.columns:
        length = max((len(str(c.value)) for c in col_cells if c.value is not None), default=8)
        ws.column_dimensions[col_cells[0].column_letter].width = max(10, length + 2)

    wb.save(path)
