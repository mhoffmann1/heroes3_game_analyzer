"""Gold-only creature recruitment values shared by the dashboard and hero transfer."""

import json
import re
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def unit_gold_costs():
    """Load the Gold part of each creature's recruitment price."""
    with (Path(__file__).resolve().parent / "unit_stats.json").open(encoding="utf-8") as source:
        units = json.load(source)["units"]
    costs = {}
    for unit in units:
        match = re.search(r"\b([\d,]+)\s+Gold\b", unit["Cost"], re.IGNORECASE)
        if match is None:
            raise ValueError(f"No Gold recruitment cost for {unit['Name']}")
        costs[unit["Name"]] = int(match.group(1).replace(",", ""))
    return costs


def calculate_army_cost_gold(army, costs):
    """Sum a roster's Gold recruitment value; unknown units leave a gap."""
    total = 0
    for stack in army or []:
        if not isinstance(stack, dict):
            return None
        try:
            count = int(stack.get("count", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            return None
        if count < 0:
            return None
        if not count:
            continue
        unit_cost = costs.get(stack.get("name"))
        if unit_cost is None:
            return None
        total += count * unit_cost
    return total
