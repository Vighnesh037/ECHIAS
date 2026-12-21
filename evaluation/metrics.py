"""Timing summaries shared by the local evaluations."""
from statistics import quantiles


def percentiles(values):
    if not values:
        return None
    cuts = quantiles(values, n=100, method="inclusive") if len(values) > 1 else [values[0]] * 99
    return {f"p{p}": round(cuts[p - 1], 2) for p in (50, 95, 99)}
