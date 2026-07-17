import os

import streamlit.components.v1 as components

_component_func = components.declare_component(
    "timetable_grid",
    path=os.path.join(os.path.dirname(__file__), "frontend", "dist"),
)


def timetable_grid(days, stations, slot_labels, cells, employee_colors, key=None):
    """Renders a day x station timetable grid.

    cells: dict keyed "{day}|{slot_index}|{station}" -> employee name (filled),
    None (required but unfilled), or "-" (station not required that slot).
    employee_colors: dict[employee_name, "#rrggbb"].
    """
    return _component_func(
        days=days,
        stations=stations,
        slot_labels=slot_labels,
        cells=cells,
        employee_colors=employee_colors,
        key=key,
        default=None,
    )
