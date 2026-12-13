"""Reviewed historical SparkLend supply income, excluding transfers and incentives."""

import json
from calendar import monthrange
from datetime import date
from pathlib import Path


def monthly(cutoff):
    day = date.fromisoformat(cutoff)
    if day.day != monthrange(day.year, day.month)[1]:
        return None
    data = json.loads(Path(__file__).with_suffix(".json").read_bytes())
    return data.get(cutoff[:7])
