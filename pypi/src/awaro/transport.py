"""Transports to a box: the HTTP API on the network, or the same API carried
over the USB serial port (firmware 3.7.0+). Both expose one call:

    request(method, path, query=None, body=None) -> (status, json_or_text)

`query` and `body` are dicts (or lists of pairs) of plain values: the
transport URL-encodes them.
"""
import base64
import http.client
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import usbapi
from .errors import AuthError, FirmwareTooOld, TransportError, UsageError
from .redact import redact

BAUD = 115200

# USB bridges and native ports an Awaro may sit behind.
ESPRESSIF_VID = 0x303A
USB_JTAG_PID = 0x1001                      # ESP32-S3 USB-Serial-JTAG (Awaro Pro, LT)
UART_BRIDGES = {(0x1A86, 0x7523): "CH340", (0x1A86, 0x55D4): "CH9102",
                (0x10C4, 0xEA60): "CP210x"}


def is_esp32_native(p):
    """The port is the native USB port of an ESP32 (USB-Serial-JTAG): VID
    0x303A, PID 0x1001, and the product "USB JTAG/serial debug unit" when the
    system reports one (Windows often does not). Only such a port is written
    to without an explicit choice: CH340/CP210x chips also drive Zigbee and
    Z-Wave dongles, which text sent at random can disturb."""
    if p.vid != ESPRESSIF_VID or p.pid != USB_JTAG_PID:
        return False
    product = getattr(p, "product", None) or ""
    return not product or "jtag" in product.lower()


_SERIAL_RE = re.compile(r"(?i)^(com\d+|/dev/.+|(loop|socket|rfc2217|spy|alt|hwgrep)://.*)$")


def looks_like_serial(target):
    """COM7, /dev/ttyACM0, or a pyserial URL (loop://, socket://...)."""
    return bool(target) and bool(_SERIAL_RE.match(target))


# Left as is when encoding a value: harmless in a query, for the box's parser
# and for the USB console. Everything else is percent-encoded, a space
# becomes "+" (the box decodes it) and "+" becomes %2B. Short encodings
# matter: the box reads most values into fixed buffers sized for the ENCODED
# text, and truncates a longer value without telling.
SAFE_CHARS = ":/@!$()*,;~"


def encode_value(value):
    return urllib.parse.quote_plus("" if value is None else str(value), safe=SAFE_CHARS)


def encode_pairs(pairs):
    """URL-encode a dict or list of pairs (never holds a space)."""
    if pairs is None:
        return ""
    if isinstance(pairs, str):
        return pairs
    items = pairs.items() if isinstance(pairs, dict) else pairs
    return "&".join("%s=%s" % (encode_value(k), encode_value(v)) for k, v in items)


def build_target(path, query=None):
    q = encode_pairs(query)
    if not q:
        return path
    return path + ("&" if "?" in path else "?") + q


class Transport:
    kind = "?"
    target = ""

    def request(self, method, path, query=None, body=None, timeout=None):
        raise NotImplementedError

    def reset(self):
        """Forget the link (the box rebooted): the next request reopens it."""

    def close(self):
        pass

    def _trace(self, text):
        if self.debug:
            self.debug(redact(text))


# ----------------------------------------------------------------- HTTP ----

class HttpTransport(Transport):
    kind = "http"

    def __init__(self, host, auth=None, timeout=8.0, debug=None, opener=None):
        host = re.sub(r"(?i)^https?://", "", host or "").rstrip("/")
        self.target = host
        self.auth = auth
        self.timeout = timeout
        self.debug = debug
        self.opener = opener or urllib.request.urlopen

    def request(self, method, path, query=None, body=None, timeout=None,
                content_type="application/x-www-form-urlencoded"):
        target = build_target(path, query)
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else encode_pairs(body).encode()
        elif method.upper() == "POST":
            data = b""
        req = urllib.request.Request("http://%s%s" % (self.target, target),
                                     data=data, method=method.upper())
        if data is not None:
            req.add_header("Content-Type", content_type)
        if self.auth:
            req.add_header("Authorization", "Basic " +
                           base64.b64encode(self.auth.encode()).decode())
        self._trace("> %s %s" % (method.upper(), target))
        try:
            with self.opener(req, timeout=timeout or self.timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read() or b""
            if status == 401:
                raise AuthError(
                    "the box refused the web password given with -a" if self.auth
                    else "the box asks for its web password: retry with "
                         "-a user:password (or set AWARO_AUTH)")
        except (urllib.error.URLError, OSError, ValueError,
                http.client.HTTPException) as e:
            reason = getattr(e, "reason", e)
            raise TransportError("box unreachable at %s (%s)" % (self.target, reason))
        self._trace("< %d (%d bytes)" % (status, len(raw)))
        return status, usbapi.decode_body(raw.decode("utf-8", errors="replace"))


# --------------------------------------------------------------- serial ----

def open_serial(port, baud=BAUD, timeout=0.1):
    """Open a serial port WITHOUT resetting the box.

    DTR and RTS are de-asserted before open(). On POSIX the kernel raises
    both lines when the device opens and pyserial would then lower DTR first:
    for a moment DTR is low while RTS is high, which is the reset state of an
    ESP32 auto-reset circuit and of the ESP32-S3 USB-Serial-JTAG port. So
    there DTR is left alone during open (dsrdtr trick: on POSIX pyserial
    uses that flag only to skip the DTR update), RTS goes low first, then DTR.
    """
    import serial   # pyserial
    s = serial.serial_for_url(port, do_not_open=True)
    s.baudrate = baud
    s.timeout = timeout
    s.write_timeout = 2
    s.dtr = False
    s.rts = False
    posix_tty = os.name == "posix" and str(port).startswith("/dev/")
    if posix_tty:
        s.dsrdtr = True
        # A Linux tty can be opened by several programs at once, which then
        # steal each other's lines: take the lock (the bridge takes it too).
        s.exclusive = True
    s.open()
    if posix_tty:
        s.dsrdtr = False
        s.dtr = False
    return s


def _comports():
    try:
        from serial.tools import list_ports
        return list(list_ports.comports())
    except Exception:
        return []


def _port_serial(port):
    """USB serial number of a port (ESP32-S3: its MAC address), or None."""
    for p in _comports():
        if p.device == port and getattr(p, "serial_number", None):
            return p.serial_number
    return None


def stable_name(device, by_id="/dev/serial/by-id"):
    """The /dev/serial/by-id/... name of a port (Linux): it stays the same
    whatever the plug order, unlike /dev/ttyACM0. None elsewhere."""
    try:
        real = os.path.realpath(device)
        for entry in sorted(os.listdir(by_id)):
            path = os.path.join(by_id, entry)
            if os.path.realpath(path) == real:
                return path
    except OSError:
        pass
    return None


def _port_with_serial(serial_number, old):
    """Another ESP32 native port carrying this USB serial number, or None.
    Never another kind of port: this choice is made without the user."""
    if not serial_number:
        return None
    for p in _comports():
        if (p.device != old and getattr(p, "serial_number", None) == serial_number
                and is_esp32_native(p)):
            return p.device
    return None


def _port_error(port, e):
    text = str(e)
    low = text.lower()
    # Windows has no dialout group: a COM port already open elsewhere answers
    # "access denied", in the language of the system ("Accès refusé" on a
    # French Windows), as PermissionError(13, ..., 5). Judge by the error, not
    # the wording.
    windows_in_use = os.name == "nt" and any(
        w in low for w in ("permissionerror", "errno 13", "winerror 5", ", 5)",
                           "access", "denied"))
    if "lock" in low or "busy" in low or windows_in_use:
        # Linux: the lock of another awaro / lorawan2mqtt (flock).
        return TransportError(
            "%s is in use by another program (lorawan2mqtt service or add-on, awaro "
            "log/bridge, a serial monitor): go through the lorawan2mqtt bridge "
            "(mqtt://broker), or stop it first (%s)" % (port, text))
    if "permission" in low or "denied" in low:
        return TransportError(
            "%s: permission denied. On Linux, add your user to the dialout group "
            "(sudo usermod -aG dialout $USER, then log in again) (%s)" % (port, text))
    return TransportError("cannot open %s (%s): list the ports with `awaro find`"
                          % (port, text))


class SerialTransport(Transport):
    kind = "usb"

    def __init__(self, port, baud=BAUD, timeout=6.0, debug=None, opener=None,
                 retries=3):
        self.target = port
        self.baud = baud
        self.timeout = timeout
        self.debug = debug
        self.opener = opener or open_serial
        self.retries = retries
        self.ser = None
        self.checked = False      # an @API answer was seen on this link
        self.usb_serial = None    # USB serial number of the port, once open

    # ---- link ----------------------------------------------------------
    def _open(self):
        if self.ser is not None:
            return
        try:
            self.ser = self.opener(self.target, self.baud)
        except Exception as e:    # SerialException is an OSError subclass
            # After a restart the USB port comes back, possibly under another
            # name (/dev/ttyACM1, another COM number): same USB serial number.
            moved = _port_with_serial(self.usb_serial, self.target)
            if moved is None:
                raise _port_error(self.target, e)
            self._trace("port %s came back as %s" % (self.target, moved))
            self.target = moved
            try:
                self.ser = self.opener(self.target, self.baud)
            except Exception as e2:
                raise _port_error(self.target, e2)
        if self.usb_serial is None:
            self.usb_serial = _port_serial(self.target)
        # End any half-typed line left on the console, then drop what the
        # console printed so far (prompt, logs) so it is not taken for an answer.
        try:
            self.ser.write(b"\r")
            end = time.monotonic() + 0.25
            while time.monotonic() < end:
                if not self.ser.read(4096):
                    break
        except Exception as e:
            self.reset()
            raise TransportError("serial link lost on %s (%s)" % (self.target, e))

    def reset(self):
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = None
        self.checked = False
        self.__dict__.pop("_info", None)   # the firmware may have changed

    close = reset

    def _noise(self, line):
        self._trace("  | " + line)

    # ---- request -------------------------------------------------------
    def request(self, method, path, query=None, body=None, timeout=None, **_):
        target = build_target(path, query)
        body_text = encode_pairs(body) if body is not None else None
        try:   # checked before sending, with an id as long as the real ones
            usbapi.build_request("0" * len(usbapi.new_id()), method, target, body_text)
        except ValueError as e:
            raise UsageError(str(e))
        self._open()
        status = text = None
        for attempt in range(self.retries + 1):
            rid = usbapi.new_id()
            line = usbapi.build_request(rid, method, target, body_text)
            self._trace("> " + line)
            try:
                status, text = usbapi.exchange(self.ser, line, rid,
                                               timeout or self.timeout,
                                               noise=self._noise)
            except Exception as e:
                self.reset()
                raise TransportError("serial link lost on %s (%s): the box may be "
                                     "rebooting" % (self.target, e))
            if status == 429 and attempt < self.retries:
                time.sleep(0.3 * (attempt + 1))
                continue
            if status is None and text == "unrecognized" and attempt < 1:
                # Stray input glued to our line makes even a firmware with the
                # USB API answer "Unrecognized command": send it once more. A
                # firmware without the USB API rejects it again. The version
                # number decides nothing (test images are numbered 3.6.99.x).
                continue
            break
        if status is None:
            self._no_answer(text)
        self.checked = True
        self._trace("< %d (%d characters)" % (status, len(text)))
        return status, usbapi.decode_body(text)

    def _info_fw(self):
        """Firmware version from `info json` (asked once per link), or None."""
        if not hasattr(self, "_info"):
            try:
                self._info = usbapi.info_json(
                    self.ser, timeout=min(usbapi.DISCOVERY_TIMEOUT, self.timeout),
                    noise=self._noise)
            except Exception:
                self._info = None
        return (self._info or {}).get("fw")

    def _no_answer(self, why):
        """No @API answer. Only the console's own answer decides: "Unrecognized
        command" twice = no USB API, whatever the version number says."""
        fw = self._info_fw()
        info = getattr(self, "_info", None) or {}
        if why == "unrecognized":
            ip = info.get("ip") or ""
            raise FirmwareTooOld(
                "the box on %s has no USB API (its console does not know the `api` "
                "command%s): a firmware with the USB API is needed (%s or newer). "
                "Update it (awaro update %s --install latest), use its IP address%s, "
                "or read its stream with awaro log --port %s"
                % (self.target, ", firmware %s" % fw if fw else "", usbapi.MIN_FIRMWARE,
                   ip or "<ip>", " (%s)" % ip if ip else "", self.target))
        if fw:
            raise TransportError("no answer from the USB API of %s within %.0f s (box "
                                 "busy?); its console answers (firmware %s)"
                                 % (self.target, self.timeout, fw))
        raise TransportError(
            "no answer on %s: not an Awaro, still starting (the console starts a "
            "few seconds after power-up), or its console is off" % self.target)


# ------------------------------------------------------------- discovery ----

def candidate_ports():
    """Serial ports that may be an Awaro: [(port_info, kind, safe)].
    `safe`: an ESP32 native port, probed by default. The others (USB-UART
    bridges of the older boards, other Espressif ports) are only listed: the
    same chips drive Zigbee and Z-Wave dongles."""
    out = []
    for p in _comports():
        if is_esp32_native(p):
            out.append((p, "ESP32-S3 USB", True))
        elif p.vid == ESPRESSIF_VID:
            out.append((p, "Espressif USB", False))
        elif (p.vid, p.pid) in UART_BRIDGES:
            out.append((p, UART_BRIDGES[(p.vid, p.pid)], False))
    return out


def probe_port(port, timeout=usbapi.DISCOVERY_TIMEOUT, opener=None, debug=None):
    """Run the discovery sequence on one port. Returns a dict:
    {"awaro": bool, "usbapi": bool, "fw", "hw", "product", "error"}."""
    res = {"awaro": False, "usbapi": False}
    try:
        ser = (opener or open_serial)(port, BAUD)
    except Exception as e:
        res["error"] = str(_port_error(port, e))
        return res
    try:
        noise = (lambda line: debug(redact("  | " + line))) if debug else None
        found = usbapi.probe(ser, timeout, noise=noise)
    except Exception as e:
        res["error"] = "serial error (%s)" % e
        found = None
    finally:
        try:
            ser.close()
        except Exception:
            pass
    if found and found["usbapi"]:
        sysd = found["status"].get("sys") or {}
        res.update(awaro=True, usbapi=True, fw=sysd.get("fw"), hw=sysd.get("hw"),
                   product=sysd.get("product"))
    elif found:
        info = found["info"]
        res.update(awaro=True, usbapi=False,          # no @API answer: stream only
                   fw=info.get("fw"), hw=info.get("hw"), ip=info.get("ip"),
                   host=info.get("host"))
    return res


# ---------------------------------------------------------------- bridge ----

_BRIDGE_RE = re.compile(r"(?i)^(mqtts?)://(?:([^@/]+)@)?([^/@:]+)(?::(\d+))?(?:/([^/?#]+))?/?$")


def looks_like_bridge(target):
    return bool(target) and target.lower().startswith(("mqtt://", "mqtts://"))


class BridgeTransport(Transport):
    """The box held by a lorawan2mqtt bridge (USB), reached through the MQTT
    broker: requests on <base>/bridge/request/api, answers on
    <base>/bridge/response/api (lorawan2mqtt 0.0.3+, box firmware 3.7.0+).

    Target: mqtt://[user@]host[:port][/base] (mqtts:// for TLS). The password
    comes from AWARO_MQTT_PASS, or the file named by AWARO_MQTT_PASS_FILE,
    never from the command line."""
    kind = "bridge"

    def __init__(self, url, timeout=25.0, debug=None, client_factory=None):
        m = _BRIDGE_RE.match(url or "")
        if not m:
            raise UsageError("bridge address: mqtt://[user@]host[:port][/base], got %r"
                             % url)
        scheme, user, host, port, base = m.groups()
        if user and ":" in user:
            raise UsageError("do not put the broker password in the address: set "
                             "AWARO_MQTT_PASS (or AWARO_MQTT_PASS_FILE)")
        self.tls = scheme.lower() == "mqtts"
        self.host, self.port = host, int(port or (8883 if self.tls else 1883))
        self.base = base or "lorawan2mqtt"
        self.user = user or os.environ.get("AWARO_MQTT_USER") or None
        self.target = "%s://%s:%d%s" % (scheme.lower(), host, self.port,
                                        "/" + base if base else "")
        self.timeout = timeout
        self.debug = debug
        self.factory = client_factory
        self.client = None
        self.answers = {}
        self.retained = {}
        self.cond = threading.Condition()

    # ---- link ----------------------------------------------------------
    def _password(self):
        path = os.environ.get("AWARO_MQTT_PASS_FILE")
        if path:
            try:
                with open(path, encoding="utf-8-sig") as f:
                    return f.read().strip() or None
            except OSError as e:
                raise UsageError("AWARO_MQTT_PASS_FILE: cannot read %s (%s)"
                                 % (path, e.strerror or e))
        return os.environ.get("AWARO_MQTT_PASS") or None

    def _on_message(self, client, userdata, msg):
        topic = msg.topic
        try:
            payload = msg.payload.decode("utf-8")
        except UnicodeDecodeError:
            return
        with self.cond:
            if topic == "%s/bridge/response/api" % self.base:
                try:
                    answer = json.loads(payload)
                except ValueError:
                    return
                if isinstance(answer, dict) and answer.get("transaction"):
                    self.answers[answer["transaction"]] = answer
            else:
                self.retained[topic] = payload
            self.cond.notify_all()

    def _connect(self):
        if self.client is not None:
            return
        if self.factory is not None:
            c = self.factory()
        else:
            try:
                import paho.mqtt.client as mqtt
            except ImportError:
                raise UsageError("the bridge transport needs paho-mqtt (pip install "
                                 "paho-mqtt)")
            cid = "awaro-cli-" + secrets.token_hex(3)
            try:
                c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
            except AttributeError:                       # paho-mqtt 1.x
                c = mqtt.Client(client_id=cid)
        if self.user:
            c.username_pw_set(self.user, self._password())
        if self.tls:
            c.tls_set()
        c.on_message = self._on_message
        try:
            c.connect(self.host, self.port, 30)
        except (OSError, ValueError) as e:
            raise TransportError("broker unreachable at %s:%d (%s)" % (self.host, self.port, e))
        c.loop_start()
        for topic in ("response/api", "info", "status"):
            c.subscribe("%s/bridge/%s" % (self.base, topic), qos=1)
        self.client = c
        status_t, info_t = "%s/bridge/status" % self.base, "%s/bridge/info" % self.base
        with self.cond:                  # retained status and info arrive at once
            self.cond.wait_for(lambda: status_t in self.retained and info_t in self.retained,
                               timeout=3)
            status, info = self.retained.get(status_t), self.retained.get(info_t)
        if status is None and info is None:
            self.reset()
            raise TransportError("no lorawan2mqtt bridge behind %s (no %s): wrong broker, "
                                 "base topic, or credentials?" % (self.target, info_t))
        if status == "offline":
            self.reset()
            raise TransportError("the lorawan2mqtt bridge behind %s is offline" % self.target)
        try:
            info = json.loads(info or "{}")
        except ValueError:
            info = {}
        if info and "relay" not in info:
            self.reset()
            raise FirmwareTooOld("this lorawan2mqtt bridge relays no command: version "
                                 "0.0.3 or newer is needed")
        if info.get("relay") == "off":
            self.reset()
            raise UsageError("the bridge relays no command (lorawan2mqtt --relay off)")
        if (info.get("box") or {}).get("usbapi") is False:
            self.reset()
            raise FirmwareTooOld("the box behind the bridge has no USB API: a firmware "
                                 "with the USB API is needed (%s or newer)"
                                 % usbapi.MIN_FIRMWARE)

    def reset(self):
        if self.client is not None:
            try:
                self.client.loop_stop()
                self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.retained = {}

    close = reset

    # ---- request -------------------------------------------------------
    def request(self, method, path, query=None, body=None, timeout=None, **_):
        target = build_target(path, query)
        body_text = encode_pairs(body) if body is not None else None
        try:   # the bridge writes it as a USB API line: same limits
            usbapi.build_request("0" * 6, method, target, body_text)
        except ValueError as e:
            raise UsageError(str(e))
        self._connect()
        tid = secrets.token_hex(4)
        self._trace("> %s %s%s (via %s)" % (method.upper(), target,
                                           " " + body_text if body_text else "", self.target))
        self.client.publish("%s/bridge/request/api" % self.base, json.dumps(
            {"transaction": tid, "method": method.upper(), "path": target,
             "body": body_text}), qos=1)
        wait = timeout or self.timeout
        with self.cond:
            self.cond.wait_for(lambda: tid in self.answers, timeout=wait)
            answer = self.answers.pop(tid, None)
        if answer is None:
            raise TransportError("no answer from the bridge within %.0f s (is lorawan2mqtt "
                                 "running, with the relay on?)" % wait)
        code = int(answer.get("code") or 500)
        data = answer.get("data")
        if code != 200 and data in (None, "") and answer.get("error"):
            data = {"err": answer["error"], "by_bridge": True}   # not from the box
        self._trace("< %d" % code)
        if code == 501:
            raise FirmwareTooOld("through the bridge: %s" % (answer.get("error") or
                                                             "no USB API on the box"))
        return code, data


def make_transport(target, port=None, auth=None, timeout=None, baud=BAUD, debug=None):
    """Transport for a host, a serial port (--port, or a target that looks like
    one), or a box behind a lorawan2mqtt bridge (mqtt://...)."""
    if port and target and port != target:
        raise UsageError("give either a host or --port, not both")
    target = port or target
    if not target:
        raise UsageError("which box? give its IP address or host name, --port <serial "
                         "port> (list them: awaro find), or mqtt://broker for a box "
                         "held by a lorawan2mqtt bridge")
    if port or looks_like_serial(target):
        return SerialTransport(target, baud=baud, timeout=timeout or 6.0, debug=debug)
    if looks_like_bridge(target):
        return BridgeTransport(target, timeout=timeout or 25.0, debug=debug)
    return HttpTransport(target, auth=auth, timeout=timeout or 8.0, debug=debug)


def stderr_debug(text):
    print(text, file=sys.stderr)
