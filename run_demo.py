"""
Demo run of the scheduling engine.

Edit the CONFIG block below for real use:
  - AVAILABILITY_DIR: folder with one .xlsx per employee (Nevan.xlsx format)
  - MAX_SHIFT_HOURS: longest a person can work without a break
  - EMPLOYEE_MAX_HOURS: contracted/target weekly hours per person
  - stations_required(): which stations (A/B/C...) need someone at a given
    day + time slot
  - MANUAL_PINS: force specific people into specific slots; the solver
    fits everyone else around these
"""

from gk_scheduler import (
    DAYS, parse_time_slots, load_all_availability,
    ScheduleConfig, solve_schedule, write_timetable, force_exact_hours,
    relax_exclusivity, exclusive_pairs, enable_station_d,
)
from datetime import datetime

# ---------------------------------------------------------------- CONFIG --

AVAILABILITY_DIR = "demo_availability"
OUTPUT_PATH = "/mnt/user-data/outputs/GK_Timetable_demo.xlsx"

MAX_SHIFT_HOURS = 5.5

# PLACEHOLDER numbers -- replace with the real hours each person SHOULD work this
# week. Not a ceiling: the solver targets these exactly and only deviates if there's
# no other way to cover every station, in which case it'll ask you before finalizing.
EMPLOYEE_TARGET_HOURS = {
    "Nevan": 19,
    "Yasin": 19.5,
    "Katlego": 14.5,
    "Oratile": 10,
    "Vivian": 9.5,
    "Bhekumuzi": 8,
}

# Deviations you've already signed off on from a previous run, so you're not asked
# again for the same person, e.g. {"Yasin": 1.5} lets Yasin land up to 1.5h off target
# without a fresh prompt. Empty by default.
ACCEPTED_DEVIATIONS = {}

# A and B staffed the whole day. C is a standard peak-hour station.
INCLUDE_STATION_C = True
C_PEAK_START, C_PEAK_END = "10:30", "17:30"

# D is NOT included by default and never baked into a solve up front. It only gets
# offered as an option during resolve_with_prompts, and only when actually opening
# it would resolve a pending deviation -- same treatment as relaxing an exclusive pin.
D_PEAK_START, D_PEAK_END = "11:30", "13:30"


def stations_required(day, slot):
    stations = ["A", "B"]
    t = datetime.strptime(slot.start, "%H:%M")
    if INCLUDE_STATION_C:
        if datetime.strptime(C_PEAK_START, "%H:%M") <= t < datetime.strptime(C_PEAK_END, "%H:%M"):
            stations.append("C")
    return stations


# Hard floor -- at least this many people must be working, no matter what. Unlike
# station coverage this can't be waived: if it's not achievable, the solver reports
# infeasible instead of quietly under-staffing. Placeholder: at least 1 person always.
def min_staff_per_slot(day, slot):
    return 2


# Example manual pin: force Nevan onto station A from 08:30 to 10:30 on Monday
# (Nevan is actually marked available then). One entry covers the whole range --
# no need for a separate pin per hour. exclusive=False here, so Nevan can still
# pick up other slots that day if needed to hit their target hours.
# Format: (day, start_time, end_time, station, employee_name, exclusive)
MANUAL_PINS = [
    ("Monday", "08:30", "10:30", "A", "Nevan", False),
]

# ---------------------------------------------------------------------- --

def resolve_with_prompts(employees, slots, config, d_window=None):
    """Solves, then handles hour deviations one at a time: prompts for a single
    employee's deviation, and only re-solves (since the model actually changed) if
    that deviation is rejected. Accepting one doesn't require a re-solve, but may
    reveal or resolve deviations for others once we loop back and check again.

    Before asking for a deviation, also checks two alternatives:
      1. Relaxing an exclusive pin (someone locked to ONLY their pinned block) --
         if their being available elsewhere that day fixes it.
      2. Opening station D during d_window (day, start, end) -- if the extra
         capacity fixes it.
    Either is only offered when it fully resolves the pending deviation, not just
    improves it, and neither is ever active unless one of these actually helps.
    """
    decided = set()
    tried_relaxations = set()
    d_tried_for = set()
    d_enabled = False

    while True:
        assignment, unfilled, hours, deviations, status = solve_schedule(employees, slots, config)
        if assignment is None:
            return assignment, unfilled, hours, deviations, status, config

        pending = {
            name: dev for name, dev in deviations.items()
            if name not in decided and abs(dev) > config.accepted_deviations.get(name, 0) + 1e-9
        }
        if not pending:
            return assignment, unfilled, hours, deviations, status, config

        name, dev = next(iter(pending.items()))

        # option: relax an exclusive pin
        pin_fix = None
        for (pinned_emp, pinned_day) in exclusive_pairs(config) - tried_relaxations:
            candidate = relax_exclusivity(config, pinned_day, pinned_emp)
            c_assignment, c_unfilled, c_hours, c_deviations, c_status = solve_schedule(employees, slots, candidate)
            tried_relaxations.add((pinned_emp, pinned_day))
            if c_assignment is not None and abs(c_deviations.get(name, 0)) <= config.accepted_deviations.get(name, 0) + 1e-9:
                pin_fix = (pinned_emp, pinned_day, candidate)
                break

        # option: open station D
        d_fix = None
        if d_window and not d_enabled and name not in d_tried_for:
            d_start, d_end = d_window
            candidate = enable_station_d(config, d_start, d_end)
            c_assignment, c_unfilled, c_hours, c_deviations, c_status = solve_schedule(employees, slots, candidate)
            d_tried_for.add(name)
            if c_assignment is not None and abs(c_deviations.get(name, 0)) <= config.accepted_deviations.get(name, 0) + 1e-9:
                d_fix = candidate

        direction = "more" if dev > 0 else "less"
        prompt = (f"Can {name} work {abs(dev):.1f}h {direction} than target "
                  f"({hours[name]:.1f}h instead of {config.employee_target_hours[name]}h)? [y/n]")
        if pin_fix:
            prompt += (f", or 'r' to instead let {pin_fix[0]} also work outside their pinned block on "
                       f"{pin_fix[1]} -- fixes it without anyone losing hours")
        if d_fix:
            prompt += ", or 'd' to instead open station D during its window -- fixes it without anyone losing hours"
        answer = input(prompt + ": ").strip().lower()

        if pin_fix and answer == "r":
            print(f"  Relaxing {pin_fix[0]}'s exclusive pin on {pin_fix[1]} and re-solving...")
            config = pin_fix[2]
        elif d_fix and answer == "d":
            print("  Opening station D and re-solving...")
            config = d_fix
            d_enabled = True
        elif answer in ("y", "yes"):
            config.accepted_deviations[name] = abs(dev)
            decided.add(name)
        else:
            print(f"  Locking {name} to exact target hours and re-solving "
                  f"(this may leave more stations unfilled)...")
            config = force_exact_hours(config, [name])
            decided.add(name)


def report(hours, deviations, unfilled, slots, config):
    print("Scheduled hours per employee:")
    for name, h in sorted(hours.items()):
        target = config.employee_target_hours.get(name, "?")
        flag = f"  <-- deviation of {deviations[name]:+.1f}h" if deviations.get(name) else ""
        print(f"  {name}: {h}h (target {target}h){flag}")
    if unfilled:
        print(f"\n{len(unfilled)} station-slots could not be filled:")
        for day, slot_idx, station in unfilled:
            print(f"  {day} {slots[slot_idx].label} station {station}")
    else:
        print("\nAll required stations fully covered.")


if __name__ == "__main__":
    employees, labels = load_all_availability(AVAILABILITY_DIR)
    slots = parse_time_slots(labels)

    config = ScheduleConfig(
        max_shift_hours=MAX_SHIFT_HOURS,
        employee_target_hours=EMPLOYEE_TARGET_HOURS,
        stations_required=stations_required,
        manual_pins=MANUAL_PINS,
        accepted_deviations=dict(ACCEPTED_DEVIATIONS),
        min_staff_per_slot=min_staff_per_slot,
        # A/B are core stations and should be filled before C, which should be
        # filled before D (D is the last-resort station anyway). Without this,
        # the solver is indifferent about which named station goes unfilled --
        # it only cares about total unfilled count.
        unfilled_penalty_by_station={"A": 5_000, "B": 5_000, "C": 2_000},
    )

    assignment, unfilled, hours, deviations, status, config = resolve_with_prompts(
        employees, slots, config, d_window=(D_PEAK_START, D_PEAK_END)
    )
    print("Solver status:", status)

    if assignment is None:
        print("No feasible schedule found. Check availability coverage and target hours.")
    else:
        print()
        report(hours, deviations, unfilled, slots, config)
        write_timetable(OUTPUT_PATH, slots, assignment, unfilled, hours, config, deviations,
                         title="GKIT Timetable (demo)")
        print(f"\nWritten to {OUTPUT_PATH}")
