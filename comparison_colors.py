"""Named colors shared by the comparison launcher and dashboard."""

import re


COMPARISON_COLORS = {
    "Red": "#9f1d20",
    "Blue": "#244d9b",
    "Tan": "#b08a58",
    "Green": "#2f7d3b",
    "Orange": "#c76b20",
    "Purple": "#6f3b88",
    "Teal": "#177d7b",
    "Pink": "#bd5577",
}
DEFAULT_COLORS = (COMPARISON_COLORS["Red"], COMPARISON_COLORS["Blue"])


def valid_hex_color(value: str) -> bool:
    return bool(re.fullmatch(r"#[0-9a-fA-F]{6}", value))
