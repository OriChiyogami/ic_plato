"""Conventional terminal names, for presentation only."""
from __future__ import annotations

import re


def signal_role(name: str) -> str:
    name = name.strip().upper()
    if name == "0":
        return "ground"
    parts = re.findall(r"[A-Z]+\d*", name)
    if any(re.fullmatch(r"[AD]?(?:VSS|GND|VEE)\d*", part) for part in parts):
        return "ground"
    if any(re.fullmatch(r"[AD]?(?:VDD|VCC|VBAT)\d*", part) for part in parts):
        return "power"
    if any(re.fullmatch(r"(?:CLK|CLOCK|CK)[PNB]?\d*", part) for part in parts):
        return "clock"
    if any(re.fullmatch(r"(?:EN|ENABLE|OE|CE|RST|RESET)[NB]?\d*", part) for part in parts):
        return "control"
    if re.search(r"(?:\[\d+(?::\d+)?\]|<\d+(?::\d+)?>)$", name) or re.fullmatch(
            r"(?:DATA|BIT|DIN|DOUT|ADDR|D|Q|SEL)_?\d+", name):
        return "bus"
    if parts and re.fullmatch(r"(?:I|IN|VIN|INPUT)[PN]?\d*", parts[0]):
        return "input"
    if parts and re.fullmatch(r"(?:O|OUT|VOUT|OUTPUT)[PN]?\d*", parts[0]):
        return "output"
    return "signal"
