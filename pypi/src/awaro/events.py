"""Sensor events of a box, whatever way they arrive, in one shape.

A box reports what its sensors send in three forms:

- the `@LNS` line of the USB event stream: decoded values WITH their unit and
  Home Assistant device class (``fields: {name: {"v", "u", "c"}}``);
- the JSON body of a `webhook` integration: decoded values WITHOUT unit
  (``decoded: {name: value}``), the unit is learned once with ``codec_test``;
- the `packets[]` of ``GET /lns/api``: the decoded values as text
  (``"temp=21.5 °C  hum=30 %"``), cut at 128 characters, and no SNR.

Each becomes an :class:`Uplink`. The identity of a sensor follows the
firmware rule (``main/lns/lns_ident.h``, firmware 3.7.0): its DevEUI, or for an
ABP sensor (DevEUI all zero) its DevAddr. Pure logic, no I/O.
"""
import json
import math
import re
from dataclasses import dataclass, field
from typing import Dict, Optional

LNS_MARKER = "@LNS "
ABP_DEVEUI = "0" * 16

_HEX16 = re.compile(r"^[0-9A-Fa-f]{16}$")
_HEX8 = re.compile(r"^[0-9A-Fa-f]{8}$")
_NUMBER = re.compile(r"^[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?$")


def sensor_ident(deveui: Optional[str], addr: Optional[str]) -> Optional[str]:
    """Stable identity of a sensor: the DevEUI (16 upper-case hex), or for an
    ABP sensor, whose DevEUI is all zero, its DevAddr (8 upper-case hex).
    None when neither is usable."""
    eui = (deveui or "").strip()
    if _HEX16.match(eui) and eui != ABP_DEVEUI:
        return eui.upper()
    dev_addr = (addr or "").strip()
    if _HEX8.match(dev_addr):
        return dev_addr.upper()
    return None


def ha_device_class(name: Optional[str], unit: Optional[str]) -> Optional[str]:
    """Home Assistant device class of a decoded field, the way the firmware
    derives it from the unit (lns_codec_ha_class() in main/lns/lns_codec.c):
    "%" is a battery level when the field name starts with "bat"."""
    if not unit:
        return None
    low = unit.lower()
    if name and name[:3].lower() == "bat" and unit == "%":
        return "battery"
    if unit == "°C" or low == "c":
        return "temperature"
    if unit == "%":
        return "humidity"
    if low in ("v", "mv"):
        return "voltage"
    if low in ("hpa", "pa"):
        return "pressure"
    if low == "lx":
        return "illuminance"
    if low == "dbm":
        return "signal_strength"
    if low in ("a", "ma"):
        return "current"
    if low == "w":
        return "power"
    if low == "kwh":
        return "energy"
    if low == "ppm":
        return "carbon_dioxide"
    return None


@dataclass
class Field:
    """One decoded value. `value` is None when the box sent null (NaN)."""
    value: Optional[float]
    unit: str = ""
    device_class: Optional[str] = None


@dataclass
class Uplink:
    """A frame of a sensor (`type` "up") or its join ("join")."""
    type: str
    ident: str
    deveui: str = ""
    addr: str = ""
    name: str = ""
    group: Optional[int] = None
    decoder: str = ""
    fport: Optional[int] = None
    fcnt: Optional[int] = None
    data: str = ""                 # payload, hex (the first 32 bytes for a packet)
    rssi: Optional[float] = None
    snr: Optional[float] = None
    sf: Optional[int] = None
    ts: Optional[int] = None       # box clock, epoch seconds (small before NTP)
    replay: bool = False
    fields: Dict[str, Field] = field(default_factory=dict)
    units_known: bool = True       # False: webhook values, units still to learn
    source: str = ""               # "usb", "webhook" or "poll"


def _num(value):
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return None if isinstance(value, float) and not math.isfinite(value) else value
    return None


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value):
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def parse_lns_line(line: str) -> Optional[dict]:
    """The JSON object of an `@LNS` line (the marker may sit anywhere in the
    line: the first line after the prompt is glued to it), or None."""
    i = line.find(LNS_MARKER)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(line[i + len(LNS_MARKER):].lstrip())
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _common(obj, source):
    ident = sensor_ident(obj.get("deveui"), obj.get("addr"))
    if ident is None:
        return None
    return Uplink(type=str(obj.get("type") or "up"), ident=ident,
                  deveui=str(obj.get("deveui") or "").upper(),
                  addr=str(obj.get("addr") or "").upper(),
                  name=str(obj.get("name") or ""), group=_int(obj.get("group")),
                  decoder=str(obj.get("decoder") or ""),
                  fport=_int(obj.get("fport")), fcnt=_int(obj.get("fcnt")),
                  data=str(obj.get("data") or ""), rssi=_float(obj.get("rssi")),
                  snr=_float(obj.get("snr")), sf=_int(obj.get("sf")),
                  ts=_int(obj.get("ts")), replay=bool(obj.get("replay")),
                  source=source)


def uplink_from_stream(obj: dict) -> Optional[Uplink]:
    """An `@LNS` event (USB stream). None when it carries no usable identity."""
    if not isinstance(obj, dict) or obj.get("type") not in ("up", "join"):
        return None
    up = _common(obj, "usb")
    if up is None:
        return None
    fields = obj.get("fields")
    if isinstance(fields, dict):
        for name, f in fields.items():
            if not isinstance(f, dict) or not str(name):
                continue
            unit = str(f.get("u") or "")
            cls = f.get("c") or ha_device_class(name, unit)
            up.fields[str(name)] = Field(_num(f.get("v")), unit, cls or None)
    return up


def _flatten(prefix, value, out):
    if isinstance(value, dict):
        for k, v in value.items():
            _flatten("%s_%s" % (prefix, k) if prefix else str(k), v, out)
    elif prefix and (value is None or isinstance(value, (bool, int, float))):
        out[prefix] = _num(value) if value is not None else None


def uplink_from_webhook(obj: dict, units: Optional[Dict[str, str]] = None) -> Optional[Uplink]:
    """The body a `webhook` integration of the box posts. `units` maps a field
    name to its unit when already known (the webhook does not carry it).
    Types "up" and "join"; "test" (the Test button) gives None."""
    if not isinstance(obj, dict) or obj.get("type") not in ("up", "join"):
        return None
    up = _common(obj, "webhook")
    if up is None:
        return None
    flat = {}
    decoded = obj.get("decoded")
    if isinstance(decoded, dict):
        _flatten("", decoded, flat)        # nested renderings: "a_b"; text and lists skipped
    units = units or {}
    up.units_known = all(name in units for name in flat)
    for name, value in flat.items():
        unit = units.get(name, "")
        up.fields[name] = Field(value, unit, ha_device_class(name, unit))
    return up


def parse_dec_text(text: Optional[str]) -> Dict[str, Field]:
    """Decoded values of a `packets[]` or history entry: "name=value unit"
    items separated by two spaces. Warnings ("⚠ ...", "commandes MAC ...")
    give nothing."""
    out = {}
    for item in (text or "").split("  "):
        name, sep, rest = item.strip().partition("=")
        if not sep or not re.match(r"^[A-Za-z0-9_]+$", name):
            continue
        value, _, unit = rest.strip().partition(" ")
        if not _NUMBER.match(value):
            if value.lower() not in ("nan", "inf", "-inf", "null"):
                continue
            number = None
        else:
            number = float(value)
            if number.is_integer() and "." not in value and "e" not in value.lower():
                number = int(number)
        unit = unit.strip()
        out[name] = Field(number, unit, ha_device_class(name, unit))
    return out


def uplink_from_packet(pkt: dict, device: Optional[dict]) -> Optional[Uplink]:
    """A `packets[]` entry of ``GET /lns/api`` (types "up", "conf", "join"),
    matched to its sensor of ``devices[]`` by the DevAddr. None when the
    packet is of another type or its sensor is not declared."""
    if not isinstance(pkt, dict) or not isinstance(device, dict):
        return None
    kind = pkt.get("type")
    if kind not in ("up", "conf", "join"):
        return None
    if device.get("type") == "abp":
        ident = sensor_ident(None, device.get("id"))
        deveui = ABP_DEVEUI
    else:
        ident = sensor_ident(device.get("id"), device.get("addr"))
        deveui = str(device.get("id") or "").upper()
    if ident is None:
        return None
    up = Uplink(type="join" if kind == "join" else "up", ident=ident, deveui=deveui,
                addr=str(pkt.get("addr") or device.get("addr") or "").upper(),
                name=str(device.get("name") or pkt.get("label") or ""),
                group=_int(pkt.get("group")), decoder=str(device.get("decoder") or ""),
                fport=_int(pkt.get("fport")), fcnt=_int(pkt.get("fcnt")),
                data=str(pkt.get("hex") or ""), rssi=_float(pkt.get("rssi")),
                sf=_int(pkt.get("sf")), ts=_int(pkt.get("ts")), source="poll")
    if up.type == "up":
        up.fields = parse_dec_text(pkt.get("dec"))
    return up


def device_ident(device: dict) -> Optional[str]:
    """Identity of an entry of ``devices[]`` (``GET /lns/api``)."""
    if not isinstance(device, dict):
        return None
    if device.get("type") == "abp":
        return sensor_ident(None, device.get("id"))
    return sensor_ident(device.get("id"), None)
