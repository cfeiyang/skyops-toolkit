"""本地实操场景的 JSON 编解码。"""

from dataclasses import asdict, fields, is_dataclass, replace
import json

from skyops_sim.simulations.uhp200_lab.model import MODCODS, UhpLabState


BOUNDS = {
    "rx_freq_mhz": (950.0, 2150.0), "tx_freq_mhz": (950.0, 2150.0),
    "symbol_rate_msps": (0.3, 64.0), "tx_symbol_rate_msps": (0.3, 64.0),
    "tx_level_dbm": (-46.0, -1.0), "pointing_err_deg": (0.0, 3.0),
    "rain_fade_db": (0.0, 30.0), "gt_dbk": (0.0, 30.0),
    "sat_eirp_dbw": (20.0, 70.0), "doppler_khz": (-250.0, 250.0),
    "ab_if_shift_mhz": (-1200.0, 1200.0), "ba_if_shift_mhz": (-1200.0, 1200.0),
    "beacon_freq_mhz": (950.0, 2150.0), "spec_center_mhz": (950.0, 2150.0),
    "spec_span_mhz": (1.0, 1200.0),
}

CHOICES = {
    "sat_mode": ("off", "cw", "carrier"), "band": ("ka", "ku"),
    "active_uhp_site": ("A", "B"), "stage": (1, 2, 3, 4), "rolloff": (0.05, 0.20),
    "manual_modcod": tuple(spec.name for spec in MODCODS),
}


def encode_scene(state: UhpLabState) -> bytes:
    return (json.dumps({"version": 1, "state": asdict(state)}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _read_record(default, data):
    if not isinstance(data, dict):
        raise ValueError("场景参数应为对象。")
    values = {}
    for field in fields(default):
        name = field.name
        if name not in data:
            continue
        value = data[name]
        original = getattr(default, name)
        if is_dataclass(original):
            values[name] = _read_record(original, value)
            continue
        if isinstance(original, float):
            valid = type(value) in (int, float)
        else:
            valid = type(value) is type(original)
        if valid and name in BOUNDS:
            low, high = BOUNDS[name]
            valid = low <= value <= high
        if valid and name in CHOICES:
            valid = value in CHOICES[name]
        if valid and isinstance(original, str):
            valid = 0 < len(value) <= 80
        if not valid:
            raise ValueError(f"场景参数 {name} 的值无效。")
        values[name] = value
    return replace(default, **values)


def decode_scene(text: str) -> UhpLabState:
    document = json.loads(text)
    if not isinstance(document, dict) or type(document.get("version")) is not int or document["version"] != 1:
        raise ValueError("场景文件版本不受支持。")
    return _read_record(UhpLabState(), document.get("state"))
