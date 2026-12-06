#!/usr/bin/python3
"""NUT status parsing and shutdown trigger policy."""

import math
import subprocess
from typing import Dict, Optional, Set


def read_ups(ups_name: str, ups_host: str = "127.0.0.1") -> Dict[str, str]:
    result = subprocess.run(
        ["upsc", "{}@{}".format(ups_name, ups_host)],
        check=True,
        capture_output=True,
        text=True,
        timeout=8,
    )
    values: Dict[str, str] = {}
    for line in result.stdout.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.strip()] = value.strip()
    return values


def status_tokens(data: Dict[str, str]) -> Set[str]:
    return set(data.get("ups.status", "").split())


def is_on_battery(data: Dict[str, str]) -> bool:
    return "OB" in status_tokens(data)


def is_online(data: Dict[str, str]) -> bool:
    flags = status_tokens(data)
    return "OL" in flags and "OB" not in flags


def is_forced_shutdown(data: Dict[str, str]) -> bool:
    return "FSD" in status_tokens(data)


def numeric_value(data: Dict[str, str], key: str) -> Optional[float]:
    try:
        value = float(data[key])
    except (KeyError, ValueError):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return value


def battery_charge(data: Dict[str, str]) -> Optional[float]:
    value = numeric_value(data, "battery.charge")
    if value is None or value > 100:
        return None
    return value


def battery_runtime_seconds(data: Dict[str, str]) -> Optional[int]:
    value = numeric_value(data, "battery.runtime")
    if value is None:
        return None
    return int(value)


def ups_load_percent(data: Dict[str, str]) -> Optional[float]:
    value = numeric_value(data, "ups.load")
    if value is None or value > 100:
        return None
    return value


def shutdown_threshold_met(
    data: Dict[str, str],
    runtime_threshold_seconds: int,
    load_threshold_percent: int,
) -> bool:
    if not is_on_battery(data):
        return False
    runtime = battery_runtime_seconds(data)
    load = ups_load_percent(data)
    if runtime is None or load is None:
        return False
    return runtime < runtime_threshold_seconds or load >= load_threshold_percent
