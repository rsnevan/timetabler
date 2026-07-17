"""Creates synthetic availability files in the Nevan.xlsx template format,
purely so the demo has a realistic multi-employee pool to solve against.
Delete this directory and point run_demo.py at your real availability
files when you're ready to use this for real."""

import os
import random

import openpyxl
from openpyxl.styles import Font

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
TIME_SLOTS = [
    "06:30 - 07:30", "07:30 - 08:30", "08:30 - 09:30", "09:30 - 10:30",
    "10:30 - 11:30", "11:30 - 12:30", "12:30 - 13:30", "13:30 - 14:30",
    "14:30 - 15:30", "15:30 - 16:30", "16:30 - 17:30", "17:30 - 19:00",
]

OUT_DIR = os.path.join(os.path.dirname(__file__), "demo_availability")


def make_file(name: str, pattern: dict, seed: int):
    """pattern: {day: 'status per slot as a list'} or a generator function."""
    rng = random.Random(seed)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Availability"
    ws["B1"] = "GKIT's Timetable"
    for i, day in enumerate(DAYS):
        ws.cell(row=3, column=3 + i, value=day).font = Font(bold=True)
    for r, label in enumerate(TIME_SLOTS):
        row = 4 + r
        ws.cell(row=row, column=2, value=label)
        for i, day in enumerate(DAYS):
            if day in pattern:
                status = pattern[day][r]
            else:
                # random plausible pattern: unavailable early/late, mostly available midday, some classes
                if r < 2 or r >= 10:
                    status = "Unavailable" if rng.random() < 0.6 else "Available"
                else:
                    status = rng.choices(["Available", "Class", "Unavailable"], weights=[75, 15, 10])[0]
            ws.cell(row=row, column=3 + i, value=status)
    os.makedirs(OUT_DIR, exist_ok=True)
    wb.save(os.path.join(OUT_DIR, f"{name}.xlsx"))


if __name__ == "__main__":
    make_file("Yasin", {}, seed=1)
    make_file("Katlego", {}, seed=2)
    make_file("Oratile", {}, seed=3)
    make_file("Vivian", {}, seed=4)
    make_file("Bhekumuzi", {}, seed=5)
    print(f"Synthetic availability files written to {OUT_DIR}")
