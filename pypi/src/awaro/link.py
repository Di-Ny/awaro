"""Long-lived USB link to one box: it HOLDS the serial port, receives the
`@LNS` event stream continuously and, on the same connection, sends USB API
requests (firmware 3.7.0+) and gets their answers.

One reader thread owns every read of the port and cuts the stream into lines:
an `@API <id>` line goes to the request in flight, an `@LNS` line to the event
callback, the rest (echo, prompt, logs) is noise. Requests are sent one at a
time (the box serves one line at a time and has no flow control). When the
port disappears (box rebooting, cable pulled) the link closes it, fails the
request in flight, and keeps trying to open it again, by its name or, when the
system renamed it (/dev/ttyACM1, another COM number), by the USB serial number
of the box (its MAC address).

Callbacks run in the reader thread: keep them short, or hand the work over
(see `awaro.aio.AsyncUsbLink` for asyncio).

    link = UsbLink("/dev/serial/by-id/usb-Espressif_...-if00",
                   on_event=print)
    link.start()
    link.wait_connected(5)
    status, body = link.request("GET", "/status")
    link.stop()
"""
import json
import os
import re
import threading
import time

from . import usbapi
from .errors import FirmwareTooOld, TransportError, UsageError
from .events import LNS_MARKER
from .redact import redact
from .transport import (BAUD, _comports, _port_error, build_target, encode_pairs,
                        is_esp32_native, open_serial)

# Linux name of the native USB port of an ESP32-S3, in /dev/serial/by-id.
BY_ID_RE = re.compile(r"usb-Espressif_USB_JTAG_serial_debug_unit_([0-9A-Fa-f:]{12,17})-if\d+$")


def normalize_mac(text):
    """12 upper-case hex digits of a MAC address or USB serial number
    ("AA:BB:CC:DD:EE:FF", "aabbccddeeff"), or None when it is not one."""
    hexes = re.sub(r"[^0-9A-Fa-f]", "", text or "")
    return hexes.upper() if len(hexes) == 12 else None


def port_kind_error(error):
    """Kind of failure to open a port: "busy" (held by another program),
    "permission", "missing" (no such port) or "io"."""
    low = str(error).lower()
    if "lock" in low or "busy" in low or (os.name == "nt" and "access" in low):
        return "busy"
    if "permission" in low or "denied" in low:
        return "permission"
    if ("no such file" in low or "not found" in low or "cannot find" in low
            or "filenotfound" in low or isinstance(error, FileNotFoundError)):
        return "missing"
    return "io"


def port_info(device):
    """The pyserial ListPortInfo of a device path (its real path is compared,
    so a /dev/serial/by-id link matches /dev/ttyACM0), or None."""
    try:
        real = os.path.realpath(device)
    except (OSError, ValueError):
        real = device
    for p in _comports():
        if p.device in (device, real):
            return p
        try:
            if os.path.realpath(p.device) == real:
                return p
        except (OSError, ValueError):
            pass
    return None


def port_is_esp32_native(device):
    """True when `device` is the native USB port of an ESP32 (VID 303A, PID
    1001): from what the system reports, or from its /dev/serial/by-id name
    (in a container the by-id path can be the device node itself). Only such
    a port is written to without the user naming it: USB-serial chips also
    drive Zigbee and Z-Wave sticks."""
    p = port_info(device)
    if p is not None and p.vid is not None:
        return is_esp32_native(p)
    return bool(BY_ID_RE.search(str(device)))


def port_serial_number(device):
    """USB serial number of a port (an ESP32-S3: its MAC address), or None."""
    p = port_info(device)
    if p is not None and getattr(p, "serial_number", None):
        return p.serial_number
    m = BY_ID_RE.search(str(device))
    return m.group(1) if m else None


def find_port(serial_number, exclude=None):
    """The ESP32 native port carrying this USB serial number (compared as a
    MAC address), other than `exclude`, or None."""
    want = normalize_mac(serial_number) or serial_number
    if not want:
        return None
    for p in _comports():
        sn = getattr(p, "serial_number", None)
        if not sn or p.device == exclude or not is_esp32_native(p):
            continue
        if (normalize_mac(sn) or sn) == want:
            return p.device
    return None


class _Pending:
    __slots__ = ("kind", "rid", "event", "result")

    def __init__(self, kind, rid=None):
        self.kind = kind          # "api" or "info"
        self.rid = rid
        self.event = threading.Event()
        self.result = None

    def resolve(self, result):
        if not self.event.is_set():
            self.result = result
            self.event.set()


class UsbLink:
    """A box held on its USB serial port (see the module docstring).

    on_event(dict): every `@LNS` event (parsed JSON), from the reader thread.
    on_state(connected, error_kind, message): the port opened (True) or was
    lost / could not be opened (False, "busy" | "permission" | "missing" |
    "io"). Called on each change, not on each retry.
    """

    def __init__(self, port, serial_number=None, on_event=None, on_state=None,
                 opener=None, finder=None, retry_interval=2.0, debug=None,
                 baud=BAUD):
        self.port = port
        self.serial_number = serial_number
        self.on_event = on_event
        self.on_state = on_state
        self.opener = opener or open_serial
        self.finder = finder or find_port
        self.retry_interval = retry_interval
        self.debug = debug
        self.baud = baud
        self.connected = False
        self.error_kind = None
        self.error = None
        self.usbapi = None          # True / False once a request told
        self.opened = 0             # how many times the port was opened
        self._ser = None
        self._splitter = usbapi.LineSplitter()
        self._lock = threading.Lock()        # _ser and _pending
        self._req_lock = threading.Lock()    # one request at a time
        self._pending = None
        self._stop = threading.Event()
        self._connected_evt = threading.Event()
        self._thread = None

    # ---- lifecycle -------------------------------------------------------
    def start(self):
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="awaro-usb %s" % self.port,
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout=5.0):
        """Close the port and stop the reader thread."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        self._drop(None, notify=False)

    def wait_connected(self, timeout):
        return self._connected_evt.wait(timeout)

    # ---- reader thread ---------------------------------------------------
    def _trace(self, text):
        if self.debug:
            try:
                self.debug(redact(text))
            except Exception:
                pass

    def _set_state(self, connected, kind=None, message=None):
        changed = (connected != self.connected) or (not connected and kind != self.error_kind)
        self.connected = connected
        self.error_kind = kind
        self.error = message
        if connected:
            self._connected_evt.set()
        else:
            self._connected_evt.clear()
        if changed and self.on_state is not None:
            try:
                self.on_state(connected, kind, message)
            except Exception as e:      # a callback never kills the link
                self._trace("on_state failed: %s" % e)

    def _open(self):
        try:
            ser = self.opener(self.port, self.baud)
        except Exception as e:
            moved = self.finder(self.serial_number, exclude=self.port) \
                if self.serial_number else None
            if moved is None:
                self._set_state(False, port_kind_error(e), str(_port_error(self.port, e)))
                return False
            self._trace("port %s came back as %s" % (self.port, moved))
            try:
                ser = self.opener(moved, self.baud)
            except Exception as e2:
                self._set_state(False, port_kind_error(e2), str(_port_error(moved, e2)))
                return False
            self.port = moved
        try:
            ser.write(b"\r")              # end a half-typed line left on the console
        except Exception as e:
            try:
                ser.close()
            except Exception:
                pass
            self._set_state(False, "io", "serial link lost on %s (%s)" % (self.port, e))
            return False
        with self._lock:
            self._ser = ser
            self._splitter = usbapi.LineSplitter()
        self.opened += 1
        self._set_state(True)
        return True

    def _drop(self, error, notify=True):
        """Close the port (idempotent); fail the request in flight."""
        with self._lock:
            ser, self._ser = self._ser, None
            pending, self._pending = self._pending, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        if pending is not None:
            pending.resolve((None, "lost"))
        if notify and ser is not None:
            self._set_state(False, "io", "serial link lost on %s (%s)" % (self.port, error))
        elif not notify:
            self.connected = False
            self._connected_evt.clear()

    def _run(self):
        while not self._stop.is_set():
            ser = self._ser
            if ser is None:
                if not self._open():
                    self._stop.wait(self.retry_interval)
                continue
            try:
                chunk = ser.read(usbapi._waiting(ser))
            except Exception as e:
                if not self._stop.is_set():
                    self._drop(e)
                    self._stop.wait(min(self.retry_interval, 0.5))
                continue
            if not chunk:
                continue
            for line in self._splitter.feed(chunk):
                self._dispatch(line)

    def _dispatch(self, line):
        p = self._pending
        if p is not None:
            if p.kind == "api":
                ans = usbapi.parse_answer(line, p.rid) or \
                    usbapi.parse_answer(line, usbapi.UNKNOWN_ID)
                if ans is not None:
                    p.resolve(ans)
                    return
                if usbapi.UNRECOGNIZED in line and LNS_MARKER not in line:
                    p.resolve((None, "unrecognized"))
                    return
            elif p.kind == "info" and LNS_MARKER not in line:
                info = usbapi.parse_info_json(line)
                if info is not None:
                    p.resolve(info)
                    return
        i = line.find(LNS_MARKER)
        if i >= 0:
            try:
                obj, _ = json.JSONDecoder().raw_decode(line[i + len(LNS_MARKER):].lstrip())
            except ValueError:
                self._trace("  | (invalid @LNS line skipped)")
                return
            if isinstance(obj, dict) and self.on_event is not None:
                try:
                    self.on_event(obj)
                except Exception as e:
                    self._trace("on_event failed: %s" % e)
            return
        if line.strip():
            self._trace("  | " + line)

    # ---- requests --------------------------------------------------------
    def _exchange(self, kind, raw, rid, timeout):
        p = _Pending(kind, rid)
        with self._lock:
            ser = self._ser
            if ser is None:
                raise TransportError("the box on %s is not connected%s"
                                     % (self.port, ": %s" % self.error if self.error else ""))
            self._pending = p
        try:
            ser.write(raw)
            flush = getattr(ser, "flush", None)
            if flush:
                flush()
        except Exception as e:
            with self._lock:
                if self._pending is p:
                    self._pending = None
            self._drop(e)
            raise TransportError("serial link lost on %s (%s)" % (self.port, e))
        done = p.event.wait(timeout)
        with self._lock:
            if self._pending is p:
                self._pending = None
        if not done:
            return None, "timeout"
        return p.result

    def request(self, method, path, query=None, body=None, timeout=6.0, retries=3):
        """Send one USB API request; returns (status, json_or_text).

        Raises UsageError (request breaks the USB API rules), FirmwareTooOld
        (the console does not know `api`: firmware before 3.7.0),
        TransportError (not connected, link lost, no answer)."""
        target = build_target(path, query)
        body_text = encode_pairs(body) if body is not None else None
        try:
            usbapi.build_request("0" * 6, method, target, body_text)
        except ValueError as e:
            raise UsageError(str(e))
        status = text = None
        with self._req_lock:
            for attempt in range(retries + 1):
                rid = usbapi.new_id()
                line = usbapi.build_request(rid, method, target, body_text)
                self._trace("> " + line)
                status, text = self._exchange("api", usbapi.encode_line(line), rid, timeout)
                if status == 429 and attempt < retries:
                    time.sleep(0.3 * (attempt + 1))
                    continue
                if status is None and text == "unrecognized" and attempt < 1:
                    continue        # stray input glued to our line: once more
                break
        if status is None:
            if text == "unrecognized":
                self.usbapi = False
                raise FirmwareTooOld("the box on %s has no USB API (firmware %s or newer "
                                     "needed): its USB stream is still readable"
                                     % (self.port, usbapi.MIN_FIRMWARE))
            if text == "lost":
                raise TransportError("serial link lost on %s during the request: the box "
                                     "may be rebooting" % self.port)
            raise TransportError("no answer from the box on %s within %.0f s"
                                 % (self.port, timeout))
        self.usbapi = True
        self._trace("< %d (%d characters)" % (status, len(text)))
        return status, usbapi.decode_body(text)

    def info(self, timeout=usbapi.DISCOVERY_TIMEOUT):
        """The console's `info json` (firmware 3.5.0+, with or without the USB
        API): {"name", "mac", "host", "mode", "ssid", "rssi", "ip", "fw",
        "hw", "uptime", ...}, or None."""
        with self._req_lock:
            result = self._exchange("info", b"info json\r", None, timeout)
        return result if isinstance(result, dict) else None

    def probe(self, timeout=usbapi.DISCOVERY_TIMEOUT):
        """Discovery sequence of the USB API specification on the held link.
        {"usbapi": True, "status": {...}}, {"usbapi": False, "info": {...}}
        (an Awaro without the USB API: stream only), or None."""
        try:
            status, body = self.request("GET", "/status", timeout=timeout, retries=1)
            sysd = body.get("sys") if isinstance(body, dict) else None
            if status == 200 and isinstance(sysd, dict) and "fw" in sysd and "hw" in sysd:
                return {"usbapi": True, "status": body}
        except FirmwareTooOld:
            pass
        except TransportError:
            if not self.connected:
                raise
        info = self.info(timeout)
        if info is not None:
            return {"usbapi": False, "info": info}
        return None


def inspect_port(port, timeout=usbapi.DISCOVERY_TIMEOUT, opener=None):
    """Open a port for a few seconds and tell what answers there:

    {"awaro": False} or {"awaro": False, "error": "...", "error_kind": "busy"}
    {"awaro": True, "usbapi": True, "status": {...}, "config": {...},
     "lns": {...}, "mac": "AABBCCDDEEFF"}        (firmware 3.7.0+)
    {"awaro": True, "usbapi": False, "info": {...}, "mac": ...}  (stream only)

    It writes to the port: call it only on an ESP32 native port
    (port_is_esp32_native) or one the user named as a box."""
    try:
        ser = (opener or open_serial)(port, BAUD)
    except Exception as e:
        return {"awaro": False, "error": str(_port_error(port, e)),
                "error_kind": port_kind_error(e)}
    res = {"awaro": False}
    try:
        found = usbapi.probe(ser, timeout)
        if found and found["usbapi"]:
            res.update(awaro=True, usbapi=True, status=found["status"])
            for key, target in (("config", "/config.json"), ("lns", "/lns/api?pn=1")):
                rid = usbapi.new_id()
                status, text = usbapi.exchange(
                    ser, usbapi.build_request(rid, "GET", target), rid, max(timeout, 4.0))
                body = usbapi.decode_body(text) if status == 200 else None
                res[key] = body if isinstance(body, dict) else {}
            res["mac"] = normalize_mac(res["config"].get("wifi_mac"))
        elif found:
            info = found["info"]
            res.update(awaro=True, usbapi=False, info=info, mac=normalize_mac(info.get("mac")))
    except Exception as e:
        res["error"] = "serial error (%s)" % e
    finally:
        try:
            ser.close()
        except Exception:
            pass
    return res
