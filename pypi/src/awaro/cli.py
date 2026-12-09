"""awaro: companion CLI of the Awaro LoRaWAN gateway (https://awaro.fr).

Every command that talks to a box takes its address (IP or host name), a
serial port (COM7, /dev/ttyACM0, or --port: the USB API, firmware 3.7.0+), or
mqtt://[user@]broker[:port] for a box held on USB by a lorawan2mqtt bridge.
AWARO_TARGET sets the default box, AWARO_AUTH its web password (user:pass),
AWARO_MQTT_PASS (or AWARO_MQTT_PASS_FILE) the broker password.

    awaro find                      boxes on the network and on USB ports
    awaro status [box]              health report
    awaro config [box]              settings (no passwords)
    awaro wifi [box] [...]          show, scan or change the Wi-Fi (reboots)
    awaro server [box] [--host ...] external LoRaWAN network server (restarts)
    awaro identify [box]            blink the LED of this box
    awaro reboot [box]              restart the box
    awaro lns [box] <command>       LoRaWAN server: sensors, decoders, packets,
                                    downlinks, integrations (awaro lns --help)
    awaro qr "<LW:D0:...>"          decode a sensor QR code (TS018)
    awaro backup [box]              save the configuration to a file (network)
    awaro restore [box] <file>      push a backup back (network)
    awaro update [box]              check or install firmware
    awaro api [box] GET <path>      raw request to any route of the API
    awaro log --port <serial>       live decoded frames
    awaro bridge --port <serial>    USB -> MQTT + Home Assistant discovery
                                    (implementation: lorawan2mqtt.usb_bridge)

--json prints the raw JSON answer of the box. Destructive commands ask for
confirmation, or need --yes when there is no terminal.
Exit codes: 0 ok, 1 refused by the box, 2 usage, 3 box unreachable,
4 web password needed, 5 firmware too old.
"""
import argparse
import concurrent.futures
import csv
import datetime
import difflib
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request

from . import __version__
from . import qr as qrcode
from . import usbapi, verdicts
from .errors import (AwaroError, FirmwareTooOld, Refused, TransportError,
                     UsageError)
from .redact import mask_url, redact, redact_obj
from .transport import (BAUD, build_target, candidate_ports, encode_value,
                        make_transport, open_serial, probe_port, stable_name,
                        stderr_debug)

PREFIX = "@LNS "
LNS_QUERY_MAX = 899       # longer /lns/api query strings are ignored by the box
ABP_DEVEUI = "0" * 16

# Encoded-length limits of /lns/api parameters (the box reads the URL-encoded
# value into a fixed buffer and cuts a longer one without telling).
LIMITS = {"name": 23, "decoder": 23, "model": 23, "hname": 23, "hgroups": 31,
          "hurl": 127, "htopic": 47, "huser": 39, "hpass": 63, "id": 23,
          "spec": 703}

# test.err texts of the firmware (French), in English.
CODEC_ERRORS = {"décodeur inconnu": "unknown decoder",
                "payload hex invalide": "invalid hex payload",
                "spec invalide": "invalid decode table",
                "spec trop longue": "decode table too long (511 characters max)",
                "mémoire insuffisante": "not enough memory on the box"}


# ============================================================== helpers ====

def _utf8_console():
    """Never crash on a character the console cannot show. Into a pipe or a
    file (a script, an agent) always write UTF-8, whatever the system code
    page (cp1252 on Windows)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.isatty():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _box_options(p, json_opt=True):
    p.add_argument("--port", help="serial port of the box (COM7, /dev/ttyACM0): "
                                  "USB API, firmware 3.7.0+")
    p.add_argument("-a", "--auth", metavar="USER:PASS",
                   help="web password of the box, if one is set (or AWARO_AUTH)")
    p.add_argument("--timeout", type=float,
                   help="seconds to wait for an answer (default 8, USB 6)")
    p.add_argument("--baud", type=int, default=BAUD, help=argparse.SUPPRESS)
    p.add_argument("--debug", action="store_true",
                   help="trace requests and serial lines on stderr (secrets masked)")
    if json_opt:
        p.add_argument("--json", action="store_true",
                       help="print the raw JSON answer of the box")
    p.add_argument("-y", "--yes", action="store_true",
                   help="confirm a destructive action without asking "
                        "(required when there is no terminal)")
    p.add_argument("--show-secrets", action="store_true",
                   help="also print the Matter pairing code, integration user names "
                        "and full integration URLs (keys and passwords never)")


TARGET_HELP = ("the box: IP address, host name (awaro-XXXXXX.local), serial port "
               "(COM7, /dev/ttyACM0), or mqtt://[user@]broker[:port] for a box held by "
               "a lorawan2mqtt bridge. Default: AWARO_TARGET")


def _transport(args):
    target = getattr(args, "target", None)
    if not target and not args.port:
        target = os.environ.get("AWARO_TARGET")
    return make_transport(target, port=args.port,
                          auth=args.auth or os.environ.get("AWARO_AUTH"),
                          timeout=args.timeout, baud=args.baud,
                          debug=stderr_debug if args.debug else None)


def _show(args):
    return bool(getattr(args, "show_secrets", False))


def _url(args, url):
    """An integration URL for a readable output: path and credentials hidden
    (a token often sits there) unless --show-secrets."""
    return url if _show(args) else mask_url(url)


def emit(args, data):
    """--json: print the answer (secrets masked) and return True."""
    if getattr(args, "json", False):
        print(json.dumps(redact_obj(data, _show(args)), ensure_ascii=False, indent=2))
        return True
    return False


def _status_message(t, status, path, data):
    route = path.split("?", 1)[0]
    err, mx = usbapi.error_of(data)
    if isinstance(data, dict) and data.get("by_bridge"):
        return "%s refused by the bridge (%d): %s" % (route, status, err)
    if t.kind in ("usb", "bridge"):
        if status == 403:
            why = err or "route not allowed over USB"
            if route in ("/export", "/import", "/lns/export", "/lns/import"):
                why += " (keys never leave the box on the serial line)"
            return "%s refused over USB: %s. Use the box's IP address" % (route, why)
        if status == 503 and err == "answer too large":
            return ("the answer of %s is too large for the USB link of this box "
                    "(%s bytes at most)" % (route, mx))
        if status == 414:
            return "request line too long for the USB API (%s characters at most)" % (
                mx or usbapi.LINE_MAX)
    detail = ""
    if err:
        detail = ": %s" % err
    elif isinstance(data, str) and data.strip():
        detail = ": %s" % data.strip()[:120]
    text = usbapi.STATUS_TEXT.get(status, "") if t.kind in ("usb", "bridge") else ""
    return "the box answered %d on %s%s%s" % (status, route,
                                              " (%s)" % text if text else "", detail)


def call(t, method, path, query=None, body=None, timeout=None, allow=(200,), **kw):
    status, data = t.request(method, path, query, body, timeout=timeout, **kw)
    if status not in allow:
        raise Refused(_status_message(t, status, path, data), answer=data, status=status)
    return data


def _too_large(e):
    """Largest answer (bytes) when `e` is a 503 'answer too large', else None."""
    err, mx = usbapi.error_of(e.answer)
    if e.status == 503 and err == "answer too large":
        return mx or 0
    return None


def _maybe_applied(e, check):
    """Message for a change answered 500 or 503: it may have run anyway (the
    box answers after the route ran). Never replayed blindly."""
    return Refused("%s. The change may have been applied all the same: do not repeat it "
                   "blindly, check first (%s)" % (e, check), answer=e.answer, status=e.status)


def lns_action(t, query, applied=None):
    """Run a /lns/api action; returns (answer, reread).

    A 500 or a 503 may come after the action ran: the state is then read
    again, never the action replayed. `applied(state)` tells whether the
    change is visible; reread is True when the answer comes from that second
    reading (it then has no verdict field)."""
    try:
        return lns_call(t, query), False
    except Refused as e:
        if e.status not in usbapi.MAYBE_APPLIED:
            raise
        first = e
    try:
        state = lns_call(t)
    except AwaroError:
        raise _maybe_applied(first, "awaro lns %s" % t.target)
    if applied is None:
        raise _maybe_applied(first, "this action leaves no trace in the state")
    if applied(state):
        print("note: %s, but reading the box again shows the change applied." % first,
              file=sys.stderr)
        return state, True
    raise Refused("%s. Read again: the change is not applied, the command can be "
                  "repeated." % first, answer=state, status=first.status)


def lns_call(t, query=None, timeout=None):
    target = build_target("/lns/api", query)
    qs = target.split("?", 1)[1] if "?" in target else ""
    if len(qs) > LNS_QUERY_MAX:
        raise UsageError("request too long for the box: %d characters once "
                         "URL-encoded, %d at most" % (len(qs), LNS_QUERY_MAX))
    d = call(t, "GET", "/lns/api", query, timeout=timeout)
    if not isinstance(d, dict):
        raise Refused("unexpected answer from /lns/api (not JSON)", answer=d)
    return d


def _check_len(label, value, key):
    n = len(encode_value(value))
    if n > LIMITS[key]:
        raise UsageError("%s too long: %d characters once URL-encoded, %d at most "
                         "(spaces and accents count for more)" % (label, n, LIMITS[key]))


def _hex(value, digits, label, secret=False):
    v = (value or "").strip().replace(":", "").replace("-", "").replace(" ", "")
    if len(v) != digits or not re.fullmatch(r"[0-9A-Fa-f]+", v):
        shown = "%d characters" % len(v) if secret else repr(value)
        raise UsageError("%s must be %d hex digits (got %s)" % (label, digits, shown))
    return v.upper()


def _secret(value, label):
    """A secret option: '-' reads it from stdin (keeps it out of the shell
    history and of the process list)."""
    if value == "-":
        # A BOM is not part of the secret: Windows tools (gopass, PowerShell,
        # Notepad) may put one in front of what they pipe or save.
        value = sys.stdin.readline().lstrip("﻿").strip()
        if not value:
            raise UsageError("%s: nothing read from stdin" % label)
    return value


def _stdin_is_terminal():
    """True only for a real terminal. On Windows the NUL device also passes
    isatty(): ask the console itself."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return False
        if os.name == "nt":
            import ctypes
            import msvcrt
            mode = ctypes.c_uint32()
            handle = msvcrt.get_osfhandle(sys.stdin.fileno())
            return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, ValueError, OSError):
        return False
    return True


def confirm(args, what):
    if getattr(args, "yes", False):
        return
    if not _stdin_is_terminal():
        raise UsageError("%s\nThis is destructive: add --yes to confirm (no terminal "
                         "to ask)." % what)
    sys.stderr.write("%s\nContinue? [y/N] " % what)
    sys.stderr.flush()
    if sys.stdin.readline().strip().lower() not in ("y", "yes", "o", "oui"):
        raise Refused("cancelled")


def _ago(now, ts):
    if not ts:
        return "never"
    s = max(0, int((now or time.time()) - ts))
    for unit, size in (("d", 86400), ("h", 3600), ("min", 60)):
        if s >= size:
            return "%d %s ago" % (s // size, unit)
    return "%d s ago" % s


def _group_letter(g):
    try:
        return chr(64 + int(g)) if 1 <= int(g) <= 26 else str(g)
    except (TypeError, ValueError):
        return "?"


def _group(value):
    v = (value or "A").strip().upper()
    if re.fullmatch(r"[A-Z]", v):
        return v
    if v.isdigit() and 1 <= int(v) <= 26:
        return chr(64 + int(v))
    raise UsageError("group must be a letter A to Z, got %r" % value)


def _find_device(state, key):
    """Sensor by DevEUI, DevAddr (id or session address) or name."""
    devs = state.get("devices") or []
    k = (key or "").strip()
    for x in devs:
        if str(x.get("id", "")).upper() == k.upper() or \
                (x.get("addr") and str(x["addr"]).upper() == k.upper()):
            return x
    named = [x for x in devs if x.get("name") == k] or \
        [x for x in devs if str(x.get("name", "")).lower() == k.lower()]
    if len(named) == 1:
        return named[0]
    if len(named) > 1:
        raise UsageError("several sensors are named %r: use the DevEUI or DevAddr" % key)
    raise Refused("unknown sensor %r (list them: awaro lns sensors)" % key)


def _canonical_decoder(state, name):
    """Decoder name as the box spells it; '' for none. Unknown -> error."""
    if (name or "").strip().lower() in ("", "none", "-"):
        return ""
    known = list(state.get("builtins") or []) + \
        [c.get("model") for c in state.get("codecs") or [] if c.get("model")]
    for k in known:
        if k.lower() == name.strip().lower():
            return k
    low = {k.lower(): k for k in known}
    close = [low[c] for c in difflib.get_close_matches(name.lower(), list(low), n=4,
                                                       cutoff=0.5)]
    raise UsageError("unknown decoder %r on this box%s (list: awaro lns decoders)"
                     % (name, "; close: " + ", ".join(close) if close else ""))


def _check_verdict(d, field):
    ok, code, reason = verdicts.verdict(d, field)
    if not ok:
        raise Refused("refused by the box (%s %s): %s" % (field, code, reason)
                      if code is not None else reason, answer=d)
    return code, reason


def _confirm_action(d, action, applied, failure, reread=False):
    """The verdict of `action` when the box gives one (firmware 3.7.0),
    otherwise the returned list (`applied`) decides."""
    v = None if reread else verdicts.action_verdict(d, action)
    if v is not None:
        ok, code, reason = v
        if not ok:
            raise Refused("refused by the box (%s %s): %s"
                          % (verdicts.ACTION_VERDICTS[action][0], code, reason), answer=d)
        return
    if not applied(d):
        raise Refused(failure, answer=d)


def _wait(t, path, query, until, seconds, on_tick=None, interval=4.0):
    """Poll a GET route until until(answer) is true. Survives the reboot of the
    box (the link is reopened). Returns the last answer, or None."""
    deadline = time.monotonic() + seconds
    last = None
    while time.monotonic() < deadline:
        time.sleep(interval)
        try:
            last = call(t, "GET", path, query, timeout=6)
        except TransportError:
            t.reset()
            if on_tick:
                on_tick(None)
            continue
        except Refused:
            continue
        if until(last):
            return last
        if on_tick:
            on_tick(last)
    return None


# ================================================================= find ====

def _local_net():
    """Local /24 prefix, via the interface that routes to the Internet."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    finally:
        s.close()
    return ip.rsplit(".", 1)[0]


def _probe(ip, timeout=1.0):
    try:
        with urllib.request.urlopen("http://%s/status" % ip, timeout=timeout) as r:
            d = json.load(r)
        sysd = d.get("sys") or {}
        if "fw" in sysd and "hw" in sysd:
            return ip, d
    except urllib.error.HTTPError as e:
        # A box with a web password answers 401 with an empty Basic realm.
        if e.code == 401 and (e.headers.get("WWW-Authenticate") or "").strip() == \
                'Basic realm=""':
            return ip, {"auth_required": True}
    except Exception:
        pass
    return ip, None


def cmd_find(args):
    boxes = []
    if not args.no_net:
        net = args.net or _local_net()
        if not args.json:
            print("Scanning %s.0/24 for Awaro gateways..." % net)
        with concurrent.futures.ThreadPoolExecutor(max_workers=64) as ex:
            hits = [h for h in ex.map(_probe, ["%s.%d" % (net, i) for i in range(1, 255)])
                    if h[1]]
        for ip, d in sorted(hits, key=lambda x: int(x[0].rsplit(".", 1)[1])):
            if d.get("auth_required"):
                boxes.append({"transport": "http", "target": ip, "auth_required": True,
                              "fw": None, "hw": None, "usbapi": None})
                continue
            s, lns = d.get("sys") or {}, d.get("lns") or {}
            boxes.append({"transport": "http", "target": ip, "fw": s.get("fw"),
                          "hw": s.get("hw"), "product": s.get("product"),
                          "uptime": s.get("uptime"), "sensors": lns.get("devices"),
                          "usbapi": bool(s.get("usbapi"))})
    if not args.no_usb:
        debug = stderr_debug if args.debug else None
        chosen = set(args.port or [])
        listed = set()
        for p, kind, safe in candidate_ports():
            listed.add(p.device)
            item = {"transport": "usb", "target": p.device, "chip": kind,
                    "description": p.description}
            stable = stable_name(p.device)
            if stable:
                item["stable"] = stable
            if safe or args.probe_all or p.device in chosen:
                item.update(probe=True, **probe_port(p.device, debug=debug))
            else:
                item.update(probe=False, awaro=None, usbapi=None,
                            reason="not probed: a %s chip also drives Zigbee and Z-Wave "
                                   "dongles; check it with --port %s" % (kind, p.device))
            boxes.append(item)
        for port in sorted(chosen - listed):           # asked by name
            item = {"transport": "usb", "target": port, "chip": "?", "description": "",
                    "probe": True}
            item.update(probe_port(port, debug=debug))
            boxes.append(item)
    if args.json:
        print(json.dumps(boxes, ensure_ascii=False, indent=2))
        return 0
    net_boxes = [b for b in boxes if b["transport"] == "http"]
    usb_boxes = [b for b in boxes if b["transport"] == "usb"]
    if not args.no_net:
        if not net_boxes:
            print("  none found on the network.")
        for b in net_boxes:
            if b.get("auth_required"):
                print("  %-15s web password set, probably an Awaro: awaro status %s "
                      "-a user:password" % (b["target"], b["target"]))
                continue
            print("  %-15s %-10s fw %-8s hw %-10s up %sh  %s sensor(s)"
                  % (b["target"], b.get("product") or "Awaro", b["fw"], b["hw"],
                     round((b.get("uptime") or 0) / 3600, 1), b.get("sensors") or 0))
    if not args.no_usb:
        print("USB ports:" if usb_boxes else "USB ports: none that could be an Awaro.")
        for b in usb_boxes:
            if not b.get("probe"):
                state = b["reason"]
            elif b.get("error"):
                state = "not checked: %s" % b["error"]
            elif not b.get("awaro"):
                state = "no Awaro answer"
            elif b.get("usbapi"):
                state = "Awaro, fw %s, USB API ready" % b.get("fw")
            else:
                state = "Awaro, fw %s, stream only (USB API needs %s+)" % (
                    b.get("fw"), usbapi.MIN_FIRMWARE)
            print("  %-14s %-13s %s" % (b["target"], b["chip"], state))
            if b.get("stable"):
                print("  %-14s stable name: %s" % ("", b["stable"]))
    print("Next: awaro status <ip>   or   awaro status --port <port>")
    return 0


# =============================================================== status ====

def cmd_status(args):
    t = _transport(args)
    d = call(t, "GET", "/status")
    if emit(args, d):
        return 0
    s, lns, net, ns = (d.get(k) or {} for k in ("sys", "lns", "net", "ns"))
    up = s.get("uptime") or 0
    print("%s @ %s" % (s.get("product") or "Awaro gateway", t.target))
    print("  firmware   : %s  (hardware %s)" % (s.get("fw"), s.get("hw")))
    print("  uptime     : %dd %02dh %02dm" % (up // 86400, up % 86400 // 3600,
                                              up % 3600 // 60))
    wnet = {1: "main network", 2: "backup network"}.get(net.get("wnet"), "")
    print("  Wi-Fi      : %s  (%s%s, RSSI %s dBm)" % (
        net.get("ip") or "no IP", net.get("ssid") or "-",
        ", " + wnet if wnet else "", net.get("rssi")))
    print("  LoRaWAN    : %s mode, %s sensor(s) declared"
          % ("local server" if lns.get("mode") == "local" else "forward",
             lns.get("devices")))
    if ns.get("host"):
        print("  NS uplink  : %s:%s  (%s)" % (ns.get("host"), ns.get("port"),
                                              "ready" if ns.get("ready") else "not ready"))
    if "temp" in s:
        print("  temperature: %s °C (max %s)" % (s.get("temp"), s.get("tempmax")))
    print("  memory     : %s B free heap" % s.get("heap"))
    print("  USB API    : %s" % ("yes" if s.get("usbapi") else "no (firmware %s+)"
                                 % usbapi.MIN_FIRMWARE))
    if s.get("auth"):
        print("  web password: set")
    return 0


def cmd_config(args):
    t = _transport(args)
    d = call(t, "GET", "/config.json")
    if emit(args, d):
        return 0
    shown = redact_obj(d, _show(args)) if isinstance(d, dict) else {}
    for k in sorted(shown):
        print("  %-16s %s" % (k, shown[k]))
    return 0


# ================================================================= wifi ====

def _wifi_show(args, t):
    cfg = call(t, "GET", "/config.json")
    st = call(t, "GET", "/status")
    if emit(args, {"config": cfg, "status": st}):
        return 0
    net = st.get("net") or {}
    print("Wi-Fi of %s" % t.target)
    print("  mode at startup : %s" % ("access point" if cfg.get("gw_wifi_mode") == "soft_ap"
                                      else "station (joins a network)"))
    print("  main network    : %s  (password %s)" % (
        cfg.get("wifi_ssid") or "-", "stored" if cfg.get("wifi_pswd_set") else "none"))
    print("  backup network  : %s  (password %s)" % (
        cfg.get("wifi_ssid2") or "-", "stored" if cfg.get("wifi_pswd2_set") else "none"))
    print("  now             : %s, IP %s, RSSI %s dBm" % (
        net.get("ssid") or "not connected", net.get("ip") or "-", net.get("rssi")))
    return 0


def _wifi_pair(args, cfg, ssid_key, pswd_key, ssid, password, open_net, label):
    """Form fields for one network. Never sends an empty password without the
    SSID (that erases the stored password: API reference, section 6)."""
    stored = cfg.get(ssid_key) or ""
    if ssid is None:
        if not stored:
            raise UsageError("%s: no network stored on the box, give its SSID" % label)
        ssid = stored
    if not ssid:
        raise UsageError("%s: empty SSID" % label)
    fields = [(ssid_key, ssid)]
    if password is not None:
        pw = _secret(password, "%s password" % label)
        if not pw:
            raise UsageError("%s: empty password, use --open for a network "
                             "without password" % label)
        if str(cfg.get("wifi_eap_en")) != "1" and not 8 <= len(pw.encode()) <= 63:
            raise UsageError("%s: a WPA password has 8 to 63 characters" % label)
        fields.append((pswd_key, pw))
        how = "new password"
    elif open_net:
        fields += [(pswd_key, ""), (pswd_key + "_clear", "1")]
        how = "open network, no password"
    elif ssid == stored:
        how = "stored password kept"      # key left out: unchanged
    else:
        raise UsageError("%s: new network %r, give its password (--password, or "
                         "'-' to read it from stdin), or --open for an open network"
                         % (label, ssid))
    return fields, "%s %r (%s)" % (label, ssid, how)


def cmd_wifi(args):
    t = _transport(args)
    if args.scan:
        d = call(t, "GET", "/wifi_scan", timeout=max(args.timeout or 0, 10))
        if emit(args, d):
            return 0
        for n in sorted(d or [], key=lambda x: -(x.get("rssi") or -999)):
            print("  %-32s %4s dBm  %s" % (n.get("ssid"), n.get("rssi"),
                                          "secured" if n.get("sec") else "open"))
        return 0
    main_change = args.ssid is not None or args.password is not None or args.open
    backup_change = (args.backup_ssid is not None or args.backup_password is not None
                     or args.backup_open)
    if not (main_change or backup_change or args.forget or args.no_backup or args.mode):
        return _wifi_show(args, t)
    if args.forget and main_change:
        raise UsageError("--forget removes the main network: no --ssid/--password with it")
    if args.no_backup and backup_change:
        raise UsageError("--no-backup removes the backup network: no --backup-* with it")
    if args.open and args.password is not None or \
            args.backup_open and args.backup_password is not None:
        raise UsageError("--open and a password do not go together")
    cfg = call(t, "GET", "/config.json")
    body, what = [], []
    if args.forget:
        body += [("wifi_ssid", ""), ("cfg_loaded", "1")]
        what.append("forget the main network: the box starts as an access point "
                    "(firmware 3.6.9+)")
    elif main_change:
        f, w = _wifi_pair(args, cfg, "wifi_ssid", "wifi_pswd", args.ssid,
                          args.password, args.open, "main network")
        body += f
        what.append(w)
    if args.no_backup:
        body += [("wifi_ssid2", ""), ("wifi_pswd2", ""), ("wifi_pswd2_clear", "1")]
        what.append("remove the backup network")
    elif backup_change:
        f, w = _wifi_pair(args, cfg, "wifi_ssid2", "wifi_pswd2", args.backup_ssid,
                          args.backup_password, args.backup_open, "backup network")
        body += f
        what.append(w)
    mode = args.mode or ("station" if main_change else None)
    if mode:
        body.append(("gw_wifi_mode", "soft_ap" if mode == "ap" else "station"))
        what.append("mode at startup: %s" % ("access point" if mode == "ap" else "station"))
    confirm(args, "Wi-Fi change on %s, then the box reboots:\n  - %s"
            % (t.target, "\n  - ".join(what)))
    _restarting_call(t, "POST", "/resp", body, "the settings may be saved and the box "
                     "restarting: look in 30 s with awaro wifi %s" % t.target,
                     timeout=max(args.timeout or 0, 10))
    result = {"saved": True, "target": t.target, "changes": what}
    say = (lambda text: None) if args.json else print
    say("saved on %s: %s.\nThe box reboots (about 20 s)." % (t.target, "; ".join(what)))
    joins = mode != "ap" and not args.forget and \
        (main_change or cfg.get("gw_wifi_mode") != "soft_ap")
    if args.wait and t.kind == "usb" and joins:
        say("waiting for its Wi-Fi (up to %d s)..." % args.wait)
        d = _wait(t, "/status", None,
                  lambda s: (s.get("sys") or {}).get("uptime", 9999) < args.wait + 60
                  and bool((s.get("net") or {}).get("ip"))
                  and (s.get("net") or {}).get("wnet", 1) != 0,
                  args.wait, interval=3)
        if d is None:
            result.update(saved=True, connected=False)
            emit(args, result)
            raise Refused("no Wi-Fi connection after %d s: check the network name and "
                          "password (awaro wifi --port %s)" % (args.wait, t.target))
        net = d.get("net") or {}
        result.update(connected=True, ip=net.get("ip"), ssid=net.get("ssid"))
        say("connected to %s, IP %s (http://%s/)" % (net.get("ssid"), net.get("ip"),
                                                    net.get("ip")))
    elif args.wait and not joins:
        say("(access point mode: join the box's Wi-Fi, then http://192.168.4.1/)")
    elif args.wait:
        say("(--wait follows the box over USB only: on the network its address may "
            "change; find it again with awaro find)")
    emit(args, result)
    return 0


def _restarting_call(t, method, path, body, check, timeout=None, query=None):
    """A call after which the box restarts. A 500/503, or no answer, may come
    after the route ran: never repeated, the user is told how to check."""
    try:
        return call(t, method, path, query, body, timeout=timeout)
    except Refused as e:
        if e.status in usbapi.MAYBE_APPLIED:
            raise _maybe_applied(e, check)
        raise
    except TransportError as e:
        raise TransportError("%s. The request may have been applied: %s" % (e, check))


def _host_port(value, label):
    """'host' or 'host:port' -> (host, port); port 1700 by default."""
    text = (value or "").strip()
    host, port = text, "1700"
    m = re.fullmatch(r"(.+):(\d+)", text)
    if m:
        host, port = m.group(1), m.group(2)
    if not host or re.search(r"[\s/]", host):
        raise UsageError("%s: give a host name or IP, optionally :port (got %r)"
                         % (label, value))
    if not 1 <= int(port) <= 65535:
        raise UsageError("%s: port must be 1 to 65535" % label)
    if len(encode_value(host)) > 191:
        raise UsageError("%s: host name too long" % label)
    return host, port


def cmd_server(args):
    """External LoRaWAN network server (UDP packet forwarder): ns_host and
    ns_port through POST /resp, which restarts the box."""
    t = _transport(args)
    if args.host is None and args.host2 is None and not args.no_host2:
        cfg = call(t, "GET", "/config.json")
        st = call(t, "GET", "/status")
        keys = ("ns_host", "ns_port", "ns_host_2", "ns_port_2")
        if emit(args, {"config": {k: cfg.get(k) for k in keys}, "status": st.get("ns")}):
            return 0
        ns = st.get("ns") or {}
        print("External network server of %s (LoRaWAN mode: awaro lns %s)"
              % (t.target, t.target))
        print("  server 1: %s:%s  (%s)" % (cfg.get("ns_host") or "-", cfg.get("ns_port") or "-",
                                           "answers" if ns.get("ready") else "no answer"))
        if cfg.get("ns_host_2"):
            print("  server 2: %s:%s  (%s)" % (cfg["ns_host_2"], cfg.get("ns_port_2") or "-",
                                               "answers" if ns.get("ns2") else "no answer"))
        return 0
    if args.host2 is not None and args.no_host2:
        raise UsageError("--host2 and --no-host2 do not go together")
    body, what = [], []
    if args.host is not None:
        host, port = _host_port(args.host, "--host")
        body += [("ns_host", host), ("ns_port", port)]
        what.append("server 1: %s:%s" % (host, port))
    if args.host2 is not None:
        host, port = _host_port(args.host2, "--host2")
        body += [("ns_host_2", host), ("ns_port_2", port)]
        what.append("server 2: %s:%s" % (host, port))
    if args.no_host2:
        # Empty optional fields are erased only with cfg_loaded=1; the fields
        # left out of the body stay as they are.
        body += [("ns_host_2", ""), ("ns_port_2", ""), ("cfg_loaded", "1")]
        what.append("no server 2")
    confirm(args, "External server change on %s, then the box restarts:\n  - %s"
            % (t.target, "\n  - ".join(what)))
    _restarting_call(t, "POST", "/resp", body, "the settings may be saved and the box "
                     "restarting: look in 30 s with awaro server %s" % t.target,
                     timeout=max(args.timeout or 0, 10))
    if not emit(args, {"saved": True, "target": t.target, "changes": what}):
        print("saved on %s: %s.\nThe box restarts (about 20 s)." % (t.target, "; ".join(what)))
    return 0


def cmd_identify(args):
    t = _transport(args)
    d = call(t, "POST", "/identify")
    if emit(args, d):
        return 0
    print("the LED of %s blinks for about 6 s." % t.target)
    return 0


def cmd_reboot(args):
    t = _transport(args)
    confirm(args, "Reboot %s (it answers nothing for about 20 s)." % t.target)
    before = time.monotonic()
    d = _restarting_call(t, "POST", "/reboot", None, "the box may be restarting: "
                         "awaro status %s in 30 s" % t.target)
    if not args.wait:
        if not emit(args, d):
            print("rebooting.")
        return 0
    say = (lambda text: None) if args.json else print
    say("rebooting, waiting for the box (up to %d s)..." % args.wait)
    # Back once /status answers with an uptime shorter than the time elapsed.
    # Over USB the port disappears and may come back under another name: the
    # transport finds it again by its USB serial number.
    st = _wait(t, "/status", None, lambda s: (s.get("sys") or {}).get("uptime", 1e9)
               <= time.monotonic() - before + 2, args.wait, interval=2)
    if st is None:
        raise TransportError("the box did not come back within %d s" % args.wait)
    if not emit(args, st):
        print("back after %.0f s: firmware %s, uptime %s s%s" % (
            time.monotonic() - before, (st.get("sys") or {}).get("fw"),
            (st.get("sys") or {}).get("uptime"),
            ", on %s" % t.target if t.kind == "usb" else ""))
    return 0


# ================================================================== lns ====

def lns_status(args):
    t = _transport(args)
    d = lns_call(t)
    if emit(args, d):
        return 0
    print("LoRaWAN server @ %s: %s mode, plan %s%s" % (
        t.target, "local" if d.get("mode") == "local" else "forward",
        d.get("plan", "?"), " sub-band %s" % d["subband"] if d.get("subband") else ""))
    if "adr" in d:
        print("  ADR engine : %s" % ("on" if d.get("adr") else "OFF"))
    print("  USB stream : %s" % ("on" if d.get("usb") else "off"))
    devs = d.get("devices") or []
    print("  sensors    : %d of %s" % (len(devs), d.get("max", "?")))
    for x in devs:
        print("    %-23s %-16s %-6s %s" % (x.get("name") or "-", x.get("id"),
                                         x.get("status"), x.get("decoder") or "-"))
    hooks = d.get("hooks") or []
    print("  integrations: %d" % len(hooks))
    for h in hooks:
        print("    #%s %-8s %-16s %s" % (h.get("idx"), h.get("type"), h.get("name"),
                                         _url(args, h.get("url"))))
    if isinstance(d.get("matter"), dict):
        print("  Matter     : %s" % matter_summary(d["matter"]))
    tables = [c.get("model") for c in d.get("codecs") or []]
    print("  decode tables: %s   built-in decoders: %d"
          % (", ".join(tables) if tables else "none", len(d.get("builtins") or [])))
    return 0


def lns_sensors(args):
    t = _transport(args)
    d = lns_call(t)
    if emit(args, d):
        return 0
    devs = d.get("devices") or []
    print("%d sensor(s) on %s (max %s)" % (len(devs), t.target, d.get("max", "?")))
    if devs:
        print("  %-23s %-16s %-4s %-3s %-14s %-3s %-6s %6s %-12s %s"
              % ("NAME", "ID", "TYPE", "GRP", "DECODER", "CLS", "STATUS", "FCNT",
                 "LAST", "HISTORY"))
    for x in devs:
        hist = "%s/%s" % (x.get("histn", 0), x.get("hist")) if x.get("hist") else "off"
        print("  %-23s %-16s %-4s %-3s %-14s %-3s %-6s %6s %-12s %s%s"
              % (x.get("name") or "-", x.get("id"), x.get("type"),
                 _group_letter(x.get("group")), x.get("decoder") or "-", x.get("cls"),
                 x.get("status"), x.get("fcnt"), _ago(d.get("now"), x.get("last")),
                 hist, "  downlink pending" if x.get("pending") else ""))
    return 0


def _add_common(args, state):
    q = []
    if args.name is not None:
        _check_len("name", args.name, "name")
        q.append(("name", args.name))
    q.append(("group", _group(args.group)))
    decoder = None
    if args.decoder:
        decoder = _canonical_decoder(state, args.decoder)
        if decoder:
            _check_len("decoder", decoder, "decoder")
            q.append(("decoder", decoder))
    q.append(("devclass", args.cls))
    return q, decoder


def _verdict_or_list(d, field, found, reread=False):
    """Verdict of an add. Without one (firmware before 3.6.5, or an answer
    read again after a 500/503), the returned list decides."""
    if reread and found:
        return None, "added (checked by reading the box again)"
    if field not in d and found:
        return None, "added (checked in the list: this firmware gives no verdict)"
    return _check_verdict(d, field)


def _device_with_id(state, dev_id):
    return next((x for x in state.get("devices") or []
                 if str(x.get("id", "")).upper() == dev_id), None)


def _finish_add(args, t, answer, dev_id, decoder, extra_lines=()):
    d, reread = answer
    emitted = emit(args, d)
    dev = _device_with_id(d, dev_id)
    code, reason = _verdict_or_list(d, "addrc", dev is not None, reread)
    if dev is None:
        raise Refused("the box answered addrc %s but the sensor is not in its list"
                      % code, answer=d)
    if decoder and str(dev.get("decoder", "")).lower() != decoder.lower():
        raise Refused("sensor added but decoder %r not applied" % decoder, answer=d)
    if emitted:
        return 0
    for line in extra_lines:
        print(line)
    print("%s: %s %s (%s, group %s, decoder %s, class %s)" % (
        reason, dev.get("name") or "-", dev_id, dev.get("type", "?").upper(),
        _group_letter(dev.get("group")), dev.get("decoder") or "none", dev.get("cls")))
    if dev.get("type") == "otaa":
        print("next: power the sensor (or press its button); its status goes "
              "never -> joined -> active: awaro lns %s sensors" % t.target)
    return 0


def lns_add(args):
    deveui, joineui, lines = args.deveui, args.joineui, []
    if args.qr:
        try:
            info = qrcode.parse(args.qr)
        except qrcode.QRError as e:
            raise UsageError("QR code: %s" % e)
        c = info["checksum"]
        if c["present"] and not c["valid"]:
            raise Refused("QR code checksum mismatch (QR says %s, computed %s): the "
                          "text is damaged or mistyped" % (c["value"], c["computed"]))
        for given, found, label in ((deveui, info["deveui"], "DevEUI"),
                                    (joineui, info.get("joineui"), "JoinEUI")):
            if given and found and _hex(given, 16, label) != found:
                raise UsageError("%s %s differs from the QR code (%s)" % (label, given, found))
        deveui = info["deveui"]
        if info.get("format") == "deveui":
            lines.append("QR code: DevEUI %s only (JoinEUI and AppKey are not in it: take "
                         "them from the label or the card)%s" % (
                             deveui, "" if joineui else "; no --joineui given: the box "
                             "accepts any JoinEUI for this sensor"))
        else:
            joineui = info["joineui"]
            lines.append("QR code: DevEUI %s, JoinEUI %s, profile %s, checksum %s" % (
                deveui, joineui, info["profile_id"],
                ("OK" if c["valid"] else "?") if c["present"] else "absent"))
    if not deveui:
        raise UsageError("give --deveui (16 hex digits) or --qr \"LW:D0:...\"")
    deveui = _hex(deveui, 16, "DevEUI")
    joineui = _hex(joineui, 16, "JoinEUI") if joineui else ""
    if not args.appkey:
        raise UsageError("--appkey is required (32 hex digits, on the label or the card "
                         "in the sensor box; never in the QR code). '-' reads it from stdin"
                         + (" (the QR code gave the DevEUI only: JoinEUI and AppKey are "
                            "still needed)" if args.qr and deveui and "LW:" not in
                            args.qr.upper() else ""))
    appkey = _hex(_secret(args.appkey, "AppKey"), 32, "AppKey", secret=True)
    t = _transport(args)
    state = lns_call(t) if args.decoder else {}
    common, decoder = _add_common(args, state)
    q = [("action", "add_otaa"), ("deveui", deveui), ("joineui", joineui),
         ("appkey", appkey)] + common
    # After a 500/503 the sensor counts as added when it is listed; a sensor
    # replaced with the same DevEUI cannot be told apart from the old one.
    return _finish_add(args, t, lns_action(t, q, lambda s: _device_with_id(s, deveui)),
                       deveui, decoder, lines)


def lns_add_abp(args):
    devaddr = _hex(args.devaddr, 8, "DevAddr")
    nwk = _hex(_secret(args.nwkskey, "NwkSKey"), 32, "NwkSKey", secret=True)
    app = _hex(_secret(args.appskey, "AppSKey"), 32, "AppSKey", secret=True)
    t = _transport(args)
    state = lns_call(t) if args.decoder else {}
    common, decoder = _add_common(args, state)
    q = [("action", "add_abp"), ("devaddr", devaddr), ("nwkskey", nwk),
         ("appskey", app)] + common
    return _finish_add(args, t, lns_action(t, q, lambda s: _device_with_id(s, devaddr)),
                       devaddr, decoder)


def lns_rm(args):
    t = _transport(args)
    dev = _find_device(lns_call(t), args.sensor)
    confirm(args, "Remove sensor %s (%s) from %s: its keys and session are deleted."
            % (dev.get("name") or "-", dev["id"], t.target))
    gone = lambda s: _device_with_id(s, str(dev["id"]).upper()) is None  # noqa: E731
    d, reread = lns_action(t, [("action", "del"), ("id", dev["id"])], gone)
    emitted = emit(args, d)
    _confirm_action(d, "del", gone, "the sensor is still listed after del", reread)
    if not emitted:
        print("removed %s (%s)." % (dev.get("name") or "-", dev["id"]))
    return 0


def lns_clear(args):
    t = _transport(args)
    n = len(lns_call(t).get("devices") or [])
    confirm(args, "Delete EVERY sensor of %s (%d declared), keys and sessions included."
            % (t.target, n))
    d, _ = lns_action(t, [("action", "clear")], lambda s: not s.get("devices"))
    emitted = emit(args, d)
    if d.get("devices"):
        raise Refused("%d sensor(s) still listed after clear" % len(d["devices"]), answer=d)
    if not emitted:
        print("all %d sensor(s) deleted." % n)
    return 0


def _device_field_is(dev_id, field, value):
    """Predicate: the sensor's `field` equals `value` (case ignored)."""
    def check(state):
        now = _device_with_id(state, str(dev_id).upper()) or {}
        return str(now.get(field, "")).lower() == str(value).lower()
    return check


def lns_set_decoder(args):
    t = _transport(args)
    state = lns_call(t)
    dev = _find_device(state, args.sensor)
    decoder = _canonical_decoder(state, args.decoder)
    _check_len("decoder", decoder, "decoder")
    done = _device_field_is(dev["id"], "decoder", decoder)
    d, reread = lns_action(t, [("action", "set_decoder"), ("id", dev["id"]),
                               ("decoder", decoder)], done)
    emitted = emit(args, d)
    _confirm_action(d, "set_decoder", done,
                    "decoder not applied (the box ignores unknown names)", reread)
    if not emitted:
        print("%s: decoder %s" % (dev.get("name") or dev["id"], decoder or "none"))
    return 0


def lns_set_class(args):
    t = _transport(args)
    dev = _find_device(lns_call(t), args.sensor)
    done = _device_field_is(dev["id"], "cls", args.cls)
    d, reread = lns_action(t, [("action", "set_class"), ("id", dev["id"]),
                               ("v", args.cls)], done)
    emitted = emit(args, d)
    _confirm_action(d, "set_class", done, "class not applied", reread)
    if not emitted:
        print("%s: class %s%s" % (dev.get("name") or dev["id"], args.cls.upper(),
                                  " (downlinks leave at once)" if args.cls == "c" else ""))
    return 0


HIST_DEPTHS = {"off": 0, "0": 0, "on": 100, "100": 100, "1000": 1000}


def lns_set_history(args):
    t = _transport(args)
    dev = _find_device(lns_call(t), args.sensor)
    depth = HIST_DEPTHS[args.depth]
    d, reread = lns_action(t, [("action", "set_hist"), ("id", dev["id"]), ("v", depth)],
                           _device_field_is(dev["id"], "hist", depth))
    emitted = emit(args, d)
    if not reread:
        _check_verdict(d, "histrc")
    if not emitted:
        print("%s: history %s" % (dev.get("name") or dev["id"],
                                  "%d frames (lost at reboot)" % depth if depth else "off"))
    return 0


HIST_CSV = ["ts_utc", "type", "fcnt", "fport", "rssi_dbm", "snr_db", "sf", "len",
            "payload_hex", "decoded"]
HIST_ENTRY_BYTES = 400    # upper estimate of one history entry in JSON


def lns_history(args):
    t = _transport(args)
    _check_len("sensor", args.sensor, "id")
    # Always JSON: fmt=csv is multi-line, refused over USB; CSV is made here.
    q = [("action", "history"), ("id", args.sensor), ("fmt", "json")]
    if args.n:
        q.append(("n", args.n))
    try:
        d = call(t, "GET", "/lns/api", q, allow=(200, 404))
    except Refused as e:
        mx = _too_large(e)
        if mx is None:
            raise
        fit = max(1, (mx - 512) // HIST_ENTRY_BYTES)
        if args.n:
            raise Refused("%s: ask fewer frames, e.g. --n %d" % (e, fit), answer=e.answer,
                          status=e.status)
        print("note: the whole history is too large for the USB link of this box (%d "
              "bytes at most): showing the newest %d frames (choose with --n)" % (mx, fit),
              file=sys.stderr)
        d = call(t, "GET", "/lns/api", q + [("n", fit)], allow=(200, 404))
    if isinstance(d, dict) and "entries" not in d:
        raise Refused("unknown sensor %r (list them: awaro lns sensors)" % args.sensor,
                      answer=d)
    if emit(args, d):
        return 0
    entries = d.get("entries") or []
    if args.csv:
        w = csv.writer(sys.stdout, lineterminator="\n")
        w.writerow(HIST_CSV)
        for e in entries:
            w.writerow([e.get("ts"), e.get("type"), e.get("fcnt"), e.get("fport"),
                        e.get("rssi"), e.get("snr"), e.get("sf"), e.get("len"),
                        e.get("hex"), e.get("dec")])
        return 0
    if not d.get("depth"):
        print("history is off for %s: awaro lns set-history %s on" % (args.sensor,
                                                                     args.sensor))
        return 0
    print("%s (%s): %d frame(s) shown, %s stored since boot, depth %s"
          % (d.get("name"), d.get("addr"), len(entries), d.get("total"), d.get("depth")))
    for e in entries:
        print("  %s  %-7s fcnt %-6s port %-3s RSSI %-5s SF%-2s %s"
              % (e.get("ts"), e.get("type"), e.get("fcnt"), e.get("fport"),
                 e.get("rssi"), e.get("sf"), e.get("dec") or e.get("hex") or ""))
    return 0


def lns_packets(args):
    t = _transport(args)
    try:
        d = lns_call(t, [("pn", args.n)])
    except Refused as e:
        if _too_large(e) is None:
            raise
        raise Refused("%s: ask fewer packets, e.g. --n %d" % (e, max(1, args.n // 2)),
                      answer=e.answer, status=e.status)
    if emit(args, d):
        return 0
    pk = d.get("packets") or []
    if args.sensor:
        key = args.sensor.lower()
        pk = [p for p in pk if key in (str(p.get("label", "")).lower(),
                                       str(p.get("addr", "")).lower())]
    print("%d packet(s), newest first (log holds %s)" % (len(pk), d.get("pkmax", "?")))
    for p in pk:
        ts = datetime.datetime.fromtimestamp(p["ts"]).strftime("%m-%d %H:%M:%S") \
            if (p.get("ts") or 0) > 1e9 else str(p.get("ts", ""))
        flags = " ".join(f for f in ("ack", "late", "withdrawn") if p.get(f))
        rssi = p.get("rssi")
        print("  %s %-9s %-16s %-8s fcnt %-6s port %-3s RSSI %-5s SF%-2s %s%s"
              % (ts, p.get("type"), p.get("label") or "-", p.get("addr") or "",
                 p.get("fcnt"), p.get("fport"),
                 round(rssi) if isinstance(rssi, (int, float)) else rssi,
                 p.get("sf"), p.get("dec") or p.get("hex") or "",
                 "  [%s]" % flags if flags else ""))
    return 0


def lns_downlink(args):
    data = _hex_payload(args.payload, 51)
    if not 1 <= args.fport <= 223:
        raise UsageError("FPort must be 1 to 223")
    _check_len("sensor", args.sensor, "id")
    t = _transport(args)

    def pending(state):     # the downlink waits for the next uplink
        try:
            return bool(_find_device(state, args.sensor).get("pending"))
        except AwaroError:
            return False
    d, reread = lns_action(t, [("action", "downlink"), ("id", args.sensor),
                               ("fport", args.fport), ("data", data),
                               ("conf", 1 if args.confirmed else 0)], pending)
    emitted = emit(args, d)
    if not reread:
        _check_verdict(d, "dlrc")
    if not emitted:
        print("downlink queued for %s on FPort %d%s: class A sensors get it after their "
              "next uplink; proof of delivery = an uplink with ack (awaro lns packets)"
              % (args.sensor, args.fport, ", confirmed" if args.confirmed else ""))
    return 0


def _hex_payload(value, max_bytes):
    v = (value or "").replace(" ", "")
    if not v or len(v) % 2 or not re.fullmatch(r"[0-9A-Fa-f]+", v):
        raise UsageError("payload must be hex, an even number of digits (got %r)" % value)
    if len(v) // 2 > max_bytes:
        raise UsageError("payload too long: %d bytes, %d at most" % (len(v) // 2, max_bytes))
    return v.upper()


def lns_decoders(args):
    t = _transport(args)
    d = lns_call(t)
    if emit(args, d):
        return 0
    builtins = d.get("builtins") or []
    vendors = d.get("bvendors") or []
    print("Decoders on %s: %d built-in, %d decode table(s)"
          % (t.target, len(builtins), len(d.get("codecs") or [])))
    groups = {}
    for i, b in enumerate(builtins):
        groups.setdefault(vendors[i] if i < len(vendors) else "Other", []).append(b)
    for vendor, names in groups.items():
        print("  %-10s %s" % (vendor, ", ".join(names)))
    tables = d.get("codecs") or []
    if tables:
        print("  decode tables (yours):")
        for c in tables:
            print("    %-23s %s" % (c.get("model"), c.get("spec", "")))
    else:
        print("  decode tables: none (awaro lns table set <name> <spec>), or request a "
              "decoder: https://github.com/lorawan2mqtt/lorawan2mqtt/issues/new?"
              "template=decoder-request.yml")
    return 0


def lns_test(args):
    if args.spec:
        if len(args.args) != 1:
            raise UsageError("usage: awaro lns test --spec \"<table>\" <hexpayload>")
        q = [("action", "codec_test"), ("spec", args.spec)]
        payload = args.args[0]
    else:
        if len(args.args) != 2:
            raise UsageError("usage: awaro lns test <decoder> <hexpayload>")
        _check_len("decoder", args.args[0], "model")
        q = [("action", "codec_test"), ("model", args.args[0])]
        payload = args.args[1]
    q += [("data", _hex_payload(payload, 64)), ("fport", args.fport)]
    t = _transport(args)
    d = lns_call(t, q)
    emitted = emit(args, d)
    res = d.get("test")
    if not isinstance(res, dict):
        raise Refused(verdicts.NO_VERDICT, answer=d)
    if res.get("err") or res.get("errc"):
        errc, err = res.get("errc"), res.get("err") or ""
        text = verdicts.TEST_ERRC.get(errc) or CODEC_ERRORS.get(err, err or errc)
        raise Refused("decode error: %s%s" % (text, " (%s)" % errc if errc else ""),
                      answer=d)
    fields = res.get("fields") or {}
    if emitted:
        return 0
    if not fields:
        print("no field decoded (wrong decoder or FPort for this payload?)")
    for k, fv in fields.items():
        print("  %-20s = %s %s" % (k, fv.get("v"), fv.get("u") or ""))
    return 0


def lns_table_set(args):
    spec = " ".join(args.spec).strip()
    _check_len("table name", args.model, "model")
    if len(spec.encode()) > 511:
        raise UsageError("decode table too long: %d bytes, 511 at most" % len(spec.encode()))
    _check_len("decode table", spec, "spec")
    t = _transport(args)
    state = lns_call(t)
    if args.model.lower() in [b.lower() for b in state.get("builtins") or []]:
        raise UsageError("%r is a built-in decoder: choose another table name" % args.model)
    saved = lambda s: any(c.get("model") == args.model and c.get("spec") == spec  # noqa: E731
                          for c in s.get("codecs") or [])
    d, reread = lns_action(t, [("action", "codec_set"), ("model", args.model),
                               ("spec", spec)], saved)
    emitted = emit(args, d)
    _confirm_action(d, "codec_set", saved, "table refused: invalid spec, or 8 tables "
                    "already (check it with awaro lns test --spec ...)", reread)
    if not emitted:
        print("decode table %s saved; assign it: awaro lns set-decoder <sensor> %s"
              % (args.model, args.model))
    return 0


def lns_table_rm(args):
    t = _transport(args)
    state = lns_call(t)
    if not any(c.get("model") == args.model for c in state.get("codecs") or []):
        raise Refused("no decode table named %r" % args.model)
    users = [x.get("name") or x.get("id") for x in state.get("devices") or []
             if x.get("decoder") == args.model]
    confirm(args, "Remove decode table %s%s." % (
        args.model, " (used by: %s)" % ", ".join(users) if users else ""))
    gone = lambda s: not any(c.get("model") == args.model  # noqa: E731
                             for c in s.get("codecs") or [])
    d, reread = lns_action(t, [("action", "codec_rm"), ("model", args.model)], gone)
    emitted = emit(args, d)
    _confirm_action(d, "codec_rm", gone, "the table is still listed", reread)
    if not emitted:
        print("decode table %s removed." % args.model)
    return 0


def _hook_state(h):
    return {0: "never used", 1: "OK", 2: "failing"}.get(h.get("state"), h.get("state"))


def lns_hooks(args):
    t = _transport(args)
    d = lns_call(t)
    if emit(args, d):
        return 0
    hooks = d.get("hooks") or []
    print("%d integration(s) on %s (5 at most)" % (len(hooks), t.target))
    for h in hooks:
        cred = "+".join(x for x, k in (("user", "has_user"), ("password", "has_pass"))
                        if h.get(k))
        print("  #%s %-8s %-16s %s%s  groups %s  %s%s" % (
            h.get("idx"), h.get("type"), h.get("name"), _url(args, h.get("url")),
            "  topic %s" % h["topic"] if h.get("topic") else "",
            h.get("groups") or "all", _hook_state(h),
            ": %s" % h["smsg"] if h.get("smsg") else "")
            + ("  (%s set)" % cred if cred else "")
            + ("" if "conn" not in h else
               "  connected" if h["conn"] else "  NOT connected"))
    return 0


HOOK_SCHEMES = {"webhook": ("http://", "https://"),
                "mqtt": ("mqtt://", "mqtts://", "ws://", "wss://"),
                "ha": ("mqtt://", "mqtts://", "ws://", "wss://")}


def hook_groups(value):
    """Group filter of an integration, as the firmware reads it: letters
    separated by commas ("A,C"). Accepts "AC", "A,C", "a c" or numbers
    "1,3". Glued letters ("AC") would mean NO filter to firmware 3.6.x, so
    the comma form is always sent. "" = every group."""
    text = (value or "").strip()
    if not text:
        return ""
    letters = []
    for token in re.split(r"[\s,;]+", text):
        if not token:
            continue
        if token.isdigit() and 1 <= int(token) <= 26:
            found = [chr(64 + int(token))]
        elif re.fullmatch(r"[A-Za-z]+", token):
            found = list(token.upper())
        else:
            raise UsageError("--groups: %r is not a group (letters A-Z or numbers 1-26, "
                             "e.g. A,C or 1,3)" % token)
        for g in found:
            if g not in letters:
                letters.append(g)
    out = ",".join(letters)
    if len(out) > LIMITS["hgroups"]:
        raise UsageError("--groups: %d groups, 16 at most (leave it out for all groups)"
                         % len(letters))
    return out


def lns_hook_add(args):
    htype, url = args.type, args.url
    if htype in HOOK_SCHEMES and not url.lower().startswith(HOOK_SCHEMES[htype]):
        raise UsageError("%s URL must start with %s" % (htype, " or ".join(HOOK_SCHEMES[htype])))
    groups = hook_groups(args.groups)
    q = [("action", "hook_add"), ("htype", htype),
         ("hname", args.name or htype), ("hgroups", groups),
         ("hurl", url), ("htopic", args.topic or "")]
    user = pw = ""
    if htype == "tbgw":
        if not args.token:
            raise UsageError("tbgw needs --token: the access token of the ThingsBoard "
                             "gateway device ('-' reads it from stdin)")
        if args.user or args.password or args.header:
            raise UsageError("tbgw takes --token only")
        user = _secret(args.token, "token")
    elif htype == "webhook":
        if args.token and args.header:
            raise UsageError("webhook: --token or --header, not both")
        if args.user or args.password:
            raise UsageError("webhook: use --token (Bearer) or --header 'Name: value'")
        if args.token:
            pw = _secret(args.token, "token")
        elif args.header:
            pw = _secret(args.header, "header")
            if ":" not in pw:
                raise UsageError("--header must be written 'Name: value'")
    else:
        if args.token or args.header:
            raise UsageError("%s: broker credentials are --user and --password" % htype)
        user = args.user or ""
        pw = _secret(args.password, "password") if args.password else ""
    q += [("huser", user), ("hpass", pw)]
    for key, label in (("hname", "name"), ("hgroups", "groups"), ("hurl", "URL"),
                       ("htopic", "topic"), ("huser", "user/token"),
                       ("hpass", "password/token")):
        _check_len(label, dict(q)[key], key)
    t = _transport(args)

    def listed(state):
        return next((x for x in state.get("hooks") or []
                     if x.get("type") == htype and x.get("url") == url), None)
    d, reread = lns_action(t, q, listed)
    emitted = emit(args, d)
    h = listed(d)
    code, reason = _verdict_or_list(d, "hkrc", h is not None, reread)
    if h is None:
        raise Refused("hkrc %s but the integration is not in the list" % code, answer=d)
    if (h.get("groups") or "") != groups:
        raise Refused("the box stored the group filter %r instead of %r: check it with "
                      "awaro lns hooks" % (h.get("groups") or "", groups), answer=d)
    if not emitted:
        print("integration %s: #%s %s %s %s" % (reason, h.get("idx"), htype,
                                                h.get("name"), _url(args, url)))
    if htype != "webhook" and args.wait > 0:
        h, connected = _wait_connected(t, h, args.wait)
        if connected is False:
            raise Refused("integration #%s added, but not connected to its broker after "
                          "%g s%s. It stays declared: check its URL and credentials "
                          "(awaro lns hooks), or remove it (awaro lns hook rm %s)"
                          % (h.get("idx"), args.wait,
                             ": %s" % h["smsg"] if h.get("smsg") else "", h.get("idx")))
        if not emitted:
            print("  %s" % ("connected to its broker" if connected else
                            "status: %s%s (this firmware does not report the connection)"
                            % (_hook_state(h), ": %s" % h["smsg"] if h.get("smsg") else "")))
    if not emitted:
        print("check it: awaro lns %s hook test %s" % (t.target, h.get("idx")))
    return 0


def _hook_again(state, h):
    return next((x for x in state.get("hooks") or []
                 if x.get("type") == h.get("type") and x.get("url") == h.get("url")), h)


def _wait_connected(t, h, seconds):
    """(hook, connected). Firmware 3.7.0 reports hooks[].conn for MQTT-based
    integrations: poll it until connected. Older firmware has no such flag:
    wait a little, then hand back the status (connected = None)."""
    if "conn" not in h:
        time.sleep(min(seconds, 5))
        return _hook_again(lns_call(t), h), None
    end = time.monotonic() + seconds
    while not h.get("conn") and time.monotonic() < end:
        time.sleep(1)
        h = _hook_again(lns_call(t), h)
    return h, bool(h.get("conn"))


def _find_hook(state, key):
    hooks = state.get("hooks") or []
    k = str(key).lstrip("#")
    for h in hooks:
        if str(h.get("idx")) == k:
            return h
    named = [h for h in hooks if str(h.get("name", "")).lower() == k.lower()]
    if len(named) == 1:
        return named[0]
    if named:
        raise UsageError("several integrations are named %r: use the number" % key)
    raise Refused("unknown integration %r (list them: awaro lns hooks)" % key)


def lns_hook_rm(args):
    t = _transport(args)
    h = _find_hook(lns_call(t), args.hook)
    confirm(args, "Remove integration #%s %s (%s %s)." % (h.get("idx"), h.get("name"),
                                                         h.get("type"),
                                                         _url(args, h.get("url"))))
    gone = lambda s: not any(x.get("type") == h.get("type") and  # noqa: E731
                             x.get("url") == h.get("url") for x in s.get("hooks") or [])
    d, _ = lns_action(t, [("action", "hook_del"), ("idx", h.get("idx"))], gone)
    emitted = emit(args, d)
    if not gone(d):
        raise Refused("the integration is still listed", answer=d)
    if not emitted:
        print("integration #%s %s removed." % (h.get("idx"), h.get("name")))
    return 0


def lns_hook_test(args):
    t = _transport(args)
    h = _find_hook(lns_call(t), args.hook)
    before = (h.get("state"), h.get("smsg"))
    d, _ = lns_action(t, [("action", "hook_test"), ("idx", h.get("idx"))])
    now = next((x for x in d.get("hooks") or [] if x.get("idx") == h.get("idx")), h)
    end = time.monotonic() + args.wait
    while (now.get("state"), now.get("smsg")) == before and time.monotonic() < end:
        time.sleep(1)
        d = lns_call(t)
        now = next((x for x in d.get("hooks") or [] if x.get("idx") == h.get("idx")), now)
    emitted = emit(args, d)
    if now.get("state") == 2:
        raise Refused("integration #%s failing: %s" % (h.get("idx"), now.get("smsg") or "?"),
                      answer=d)
    if not emitted:
        print("test message sent through #%s %s: %s%s" % (
            h.get("idx"), h.get("name"), _hook_state(now),
            ": %s" % now["smsg"] if now.get("smsg") else ""))
    return 0


def lns_hook_clear(args):
    t = _transport(args)
    n = len(lns_call(t).get("hooks") or [])
    confirm(args, "Remove EVERY integration of %s (%d)." % (t.target, n))
    d, _ = lns_action(t, [("action", "hook_clear")], lambda s: not s.get("hooks"))
    emitted = emit(args, d)
    if d.get("hooks"):
        raise Refused("integrations still listed after hook_clear", answer=d)
    if not emitted:
        print("all %d integration(s) removed." % n)
    return 0


def lns_mode(args):
    t = _transport(args)
    d, _ = lns_action(t, [("action", "mode"), ("v", args.mode)],
                      lambda s: s.get("mode") == args.mode)
    emitted = emit(args, d)
    if d.get("mode") != args.mode:
        raise Refused("mode is still %s" % d.get("mode"), answer=d)
    if not emitted:
        print("LoRaWAN mode: %s" % ("local server" if args.mode == "local"
                                    else "forward to an external server"))
    return 0


def lns_usb(args):
    t = _transport(args)
    d, _ = lns_action(t, [("action", "usb"), ("v", args.state)],
                      lambda s: bool(s.get("usb")) == (args.state == "on"))
    emitted = emit(args, d)
    if bool(d.get("usb")) != (args.state == "on"):
        raise Refused("USB stream not changed", answer=d)
    if not emitted:
        print("USB stream: %s" % args.state)
    return 0


def matter_summary(m):
    """One line on the Matter bridge (an option in development since 3.7.0)."""
    parts = []
    if "enabled" in m:
        parts.append("on" if m.get("enabled") else "off")
    parts.append("running" if m.get("up") else "not running")
    if m.get("up"):
        parts.append("%s of %s sensor(s) exposed" % (m.get("eps", "?"), m.get("epmax", "?")))
        parts.append("%s controller(s) paired" % m.get("fabrics", 0))
    elif m.get("epmax"):
        parts.append("%s sensors at most" % m["epmax"])
    if m.get("restart"):
        parts.append("RESTART PENDING: the choice applies at the next restart")
    return "%s (in development)" % ", ".join(parts)


def lns_matter(args):
    """Matter bridge: an option in development, off by default since firmware
    3.7.0. Saved at once, applied at the next restart; the box does not
    restart by itself."""
    t = _transport(args)
    if args.state is None:
        d = lns_call(t)
        if emit(args, d):
            return 0
        m = d.get("matter")
        if not isinstance(m, dict):
            print("no Matter bridge in the firmware of %s" % t.target)
        else:
            print("Matter bridge of %s: %s" % (t.target, matter_summary(m)))
            if "enabled" not in m:
                print("  this firmware (before 3.7.0) has no Matter option: the bridge "
                      "is always on")
        return 0
    on = args.state == "on"
    d, reread = lns_action(t, [("action", "matter"), ("v", args.state)],
                           lambda s: (s.get("matter") or {}).get("enabled") is on)
    emitted = emit(args, d)
    m = d.get("matter") if isinstance(d.get("matter"), dict) else None
    if "mtrc" not in d and not reread:
        if m is None:
            raise Refused("no Matter bridge in this firmware (no verdict either: a "
                          "firmware before 3.7.0)", answer=d)
        raise FirmwareTooOld("this firmware has no Matter option (3.7.0 or newer): its "
                             "bridge is always on", answer=d)
    if reread:
        reason = "saved (checked by reading the box again)"
    else:
        _, reason = _check_verdict(d, "mtrc")
    if not emitted:
        print("Matter bridge %s: %s" % (args.state, reason))
        if (m or {}).get("restart"):
            print("  the box does not restart by itself: restart it when you choose "
                  "(awaro reboot %s)" % t.target)
        if m:
            print("  now: %s" % matter_summary(m))
    return 0


def lns_relay(args):
    t = _transport(args)
    on = args.state == "on"
    d, _ = lns_action(t, [("action", "relay"), ("v", args.state)],
                      lambda s: bool(s.get("relay")) == on)
    emitted = emit(args, d)
    if bool(d.get("relay")) != on:
        raise Refused("relay of undeclared sensors not changed", answer=d)
    if not emitted:
        print("relay of undeclared sensors to the external server: %s%s" % (
            args.state, "" if on else " (local mode: no traffic to the external server)"))
    return 0


def lns_adr(args):
    t = _transport(args)
    if len(args.args) == 1 and args.args[0] in ("on", "off"):
        state = lns_call(t)
        if "adr" not in state:
            raise FirmwareTooOld("this firmware has no ADR engine switch (3.4.1+)")
        d, _ = lns_action(t, [("action", "adr_engine"), ("v", args.args[0])],
                          lambda s: bool(s.get("adr")) == (args.args[0] == "on"))
        emitted = emit(args, d)
        if bool(d.get("adr")) != (args.args[0] == "on"):
            raise Refused("ADR engine not changed", answer=d)
        if not emitted:
            print("ADR engine: %s (not stored: back to on at reboot)" % args.args[0])
        return 0
    if len(args.args) != 2:
        raise UsageError("usage: awaro lns adr on|off   or   awaro lns adr <sensor> <sf>")
    state = lns_call(t)
    dev = _find_device(state, args.args[0])
    sf = args.args[1].upper().lstrip("SF")
    top = 10 if state.get("plan") in ("us915", "au915") else 11
    if not sf.isdigit() or not 7 <= int(sf) <= top:
        raise UsageError("SF must be 7 to %d on plan %s" % (top, state.get("plan")))
    target = dev.get("addr") if dev.get("type") == "abp" else dev["id"]
    d, _ = lns_action(t, [("action", "adr"), ("id", target or dev["id"]), ("sf", sf)])
    if not emit(args, d):
        print("ADR command queued for %s -> SF%s (sent with its next uplinks, up to 4 "
              "tries; the sensor must be joined)" % (dev.get("name") or dev["id"], sf))
    return 0


def _opts_add(p):
    p.add_argument("--qr", help="QR code text (LW:D0:...): DevEUI and JoinEUI come from it")
    p.add_argument("--deveui", help="DevEUI, 16 hex")
    p.add_argument("--joineui", "--appeui", dest="joineui",
                   help="JoinEUI, 16 hex (empty: any JoinEUI)")
    p.add_argument("--appkey", help="AppKey, 32 hex; '-' reads it from stdin. Never "
                                    "printed")
    _opts_sensor_common(p)


def _opts_sensor_common(p):
    p.add_argument("--name", help="sensor name, 23 characters max")
    p.add_argument("--group", default="A", help="group letter A-Z (default A)")
    p.add_argument("--decoder", help="decoder name (awaro lns decoders)")
    p.add_argument("--class", dest="cls", choices=("a", "c"), default="a",
                   help="LoRaWAN class (default a)")


def _opts_abp(p):
    p.add_argument("--devaddr", required=True, help="DevAddr, 8 hex")
    p.add_argument("--nwkskey", required=True, help="NwkSKey, 32 hex ('-': stdin)")
    p.add_argument("--appskey", required=True, help="AppSKey, 32 hex ('-': stdin)")
    _opts_sensor_common(p)


def _pos(*names, **kw):
    def setup(p):
        for n in names:
            p.add_argument(n, **kw.get(n, {}))
    return setup


def _opts_hook_add(p):
    p.add_argument("type", choices=("webhook", "mqtt", "ha", "tbgw"))
    p.add_argument("url", help="webhook http(s)://...; mqtt/ha mqtt://host:1883, mqtts://, "
                               "ws://, wss://; tbgw host:1883 or mqtts://host:8883")
    p.add_argument("--name", help="integration name, 23 characters max")
    p.add_argument("--groups", help="sensor groups sent: A,C or AC or 1,3 (default: all)")
    p.add_argument("--topic", help="topic prefix (mqtt: lns, ha: awaro by default)")
    p.add_argument("--user", help="broker user (mqtt, ha)")
    p.add_argument("--password", help="broker password (mqtt, ha); '-': stdin")
    p.add_argument("--token", help="webhook Bearer token, or tbgw access token; '-': stdin")
    p.add_argument("--header", help="webhook: full header 'Name: value' instead of a token")
    p.add_argument("--wait", type=float, default=15,
                   help="mqtt, ha, tbgw: seconds to wait for the broker connection "
                        "(default 15, 0 = do not wait)")


def _opts_packets(p):
    p.add_argument("--n", "-n", type=int, default=20, help="how many (default 20, max pkmax)")
    p.add_argument("--sensor", help="only this sensor (name or DevAddr)")


def _opts_history(p):
    p.add_argument("sensor", help="name, DevEUI or DevAddr")
    p.add_argument("--n", "-n", type=int, help="how many frames (default: all)")
    p.add_argument("--csv", action="store_true", help="CSV output")


def _opts_downlink(p):
    p.add_argument("sensor", help="name, DevEUI or DevAddr")
    p.add_argument("payload", help="hex, 51 bytes max")
    p.add_argument("--fport", type=int, default=2, help="FPort 1-223 (default 2)")
    p.add_argument("--confirmed", action="store_true", help="confirmed downlink")


def _opts_test(p):
    p.add_argument("args", nargs="+", metavar="DECODER HEX | HEX",
                   help="decoder name and hex payload (or the payload with --spec)")
    p.add_argument("--spec", help="test a decode table not stored yet")
    p.add_argument("--fport", type=int, default=2, help="FPort (default 2)")


def _opts_hook_test(p):
    p.add_argument("hook", help="number (#idx) or name")
    p.add_argument("--wait", type=float, default=8, help="seconds to wait for the result")


# (name, aliases, help, options, handler)
LNS_OPS = [
    ("status", ["overview"], "overview of the LoRaWAN server (default)", None, lns_status),
    ("sensors", ["devices", "ls"], "list the sensors", None, lns_sensors),
    ("add", ["add-otaa"], "declare an OTAA sensor (--qr or --deveui, --appkey)",
     _opts_add, lns_add),
    ("add-abp", [], "declare an ABP sensor", _opts_abp, lns_add_abp),
    ("rm", ["remove", "del"], "remove a sensor", _pos("sensor"), lns_rm),
    ("clear", [], "remove EVERY sensor", None, lns_clear),
    ("set-decoder", ["decoder"], "set the decoder of a sensor ('none' = no decoder)",
     _pos("sensor", "decoder"), lns_set_decoder),
    ("set-class", ["class"], "set the LoRaWAN class of a sensor",
     _pos("sensor", "cls", cls={"choices": ("a", "c"), "metavar": "a|c"}), lns_set_class),
    ("set-history", [], "keep the last frames of a sensor (lost at reboot)",
     _pos("sensor", "depth", depth={"choices": tuple(HIST_DEPTHS),
                                    "metavar": "off|on|100|1000"}), lns_set_history),
    ("history", [], "read the stored frames of a sensor", _opts_history, lns_history),
    ("packets", ["pk"], "last packets heard (--n)", _opts_packets, lns_packets),
    ("downlink", ["dl"], "queue a downlink", _opts_downlink, lns_downlink),
    ("decoders", [], "built-in decoders and decode tables", None, lns_decoders),
    ("test", ["codec-test"], "decode a payload without storing anything", _opts_test,
     lns_test),
    ("table-set", [], "store a decode table (awaro lns table set <name> <spec...>)",
     _pos("model", "spec", spec={"nargs": "+"}), lns_table_set),
    ("table-rm", [], "remove a decode table", _pos("model"), lns_table_rm),
    ("hooks", ["integrations"], "list the integrations", None, lns_hooks),
    ("hook-add", [], "add an integration: webhook, mqtt, ha, tbgw", _opts_hook_add,
     lns_hook_add),
    ("hook-rm", [], "remove an integration", _pos("hook"), lns_hook_rm),
    ("hook-test", [], "send a test message through an integration", _opts_hook_test,
     lns_hook_test),
    ("hook-clear", [], "remove EVERY integration", None, lns_hook_clear),
    ("mode", [], "local LoRaWAN server, or forward to an external one (value required)",
     _pos("mode", mode={"choices": ("local", "forward")}), lns_mode),
    ("usb", [], "USB stream of decoded frames on or off",
     _pos("state", state={"choices": ("on", "off")}), lns_usb),
    ("matter", [], "Matter bridge (in development, off by default): show it, or "
                   "switch it on|off at the next restart",
     _pos("state", state={"nargs": "?", "choices": ("on", "off")}), lns_matter),
    ("relay", [], "local mode: also forward the frames of UNDECLARED sensors to the "
               "external LoRaWAN server (on), or keep everything local (off)",
     _pos("state", state={"choices": ("on", "off")}), lns_relay),
    ("adr", [], "ADR engine on|off, or move one sensor to an SF: adr <sensor> <sf>",
     _pos("args", args={"nargs": "+"}), lns_adr),
]

# Two-word spellings: `hook add` = hook-add, `table set` = table-set.
GROUPS = {
    "hook": {"add": "hook-add", "rm": "hook-rm", "remove": "hook-rm", "del": "hook-rm",
             "test": "hook-test", "clear": "hook-clear", "list": "hooks", "ls": "hooks"},
    "table": {"set": "table-set", "add": "table-set", "rm": "table-rm",
              "remove": "table-rm", "del": "table-rm", "list": "decoders", "ls": "decoders"},
}
GROUP_DEFAULT = {"hook": "hooks", "table": "decoders"}


def _lns_parsers():
    parsers = {}
    for name, aliases, help_, setup, handler in LNS_OPS:
        p = argparse.ArgumentParser(prog="awaro lns [box] %s" % name, description=help_)
        p.add_argument("--target", help=argparse.SUPPRESS)
        if setup:
            setup(p)
        _box_options(p)
        p.set_defaults(func=handler)
        for n in [name] + aliases:
            parsers[n] = p
    return parsers


def split_lns_argv(tokens, ops, value_opts):
    """Find the box and the command among `awaro lns` arguments.

    `awaro lns [box] <command> [args]`: the box is the first word that is not
    a command; `hook add` and `table set` are joined into hook-add, table-set.
    Returns (command or None, box or None, remaining tokens)."""
    bare, skip = [], False
    for i, tok in enumerate(tokens):
        if skip:
            skip = False
            continue
        if tok.startswith("-") and tok != "-":
            skip = "=" not in tok and tok in value_opts
            continue
        bare.append(i)
    words = set(ops) | set(GROUPS)
    op = target = None
    drop = set()
    pos = 0
    if bare and tokens[bare[0]] not in words:
        target = tokens[bare[0]]
        drop.add(bare[0])
        pos = 1
    if pos < len(bare):
        j = bare[pos]
        if tokens[j] in words:
            op = tokens[j]
            drop.add(j)
            if op in GROUPS:
                nxt = bare[pos + 1] if pos + 1 < len(bare) else None
                if nxt is not None and tokens[nxt] in GROUPS[op]:
                    drop.add(nxt)
                    op = GROUPS[op][tokens[nxt]]
                else:
                    op = GROUP_DEFAULT[op]
        else:
            raise UsageError("unknown lns command %r (awaro lns --help)" % tokens[j])
    return op, target, [tok for i, tok in enumerate(tokens) if i not in drop]


def lns_help():
    lines = ["usage: awaro lns [box] <command> [options]", "",
             "box: IP address, host name, or serial port (COM7, /dev/ttyACM0, --port)", "",
             "commands:"]
    for name, aliases, help_, _, _ in LNS_OPS:
        shown = name.replace("hook-", "hook ").replace("table-", "table ")
        lines.append("  %-14s %s" % (shown, help_))
    lines += ["", "awaro lns <command> --help shows its options. Every command takes "
              "--json, --port, -a, --timeout, --yes."]
    return "\n".join(lines)


def run_lns(tokens):
    if not tokens and not os.environ.get("AWARO_TARGET") or \
            tokens[:1] in (["-h"], ["--help"]):
        print(lns_help())
        return 0
    parsers = _lns_parsers()
    value_opts = {o for p in set(parsers.values()) for a in p._actions
                  if a.option_strings and a.nargs != 0 for o in a.option_strings}
    op, target, rest = split_lns_argv(tokens, parsers, value_opts)
    args = parsers[op or "status"].parse_args(rest)
    if target:
        if args.port:
            raise UsageError("unknown lns command %r (awaro lns --help)" % target)
        args.target = target
    return args.func(args)


# ================================================================== qr ====

def cmd_qr(args):
    try:
        info = qrcode.parse(args.text)
    except qrcode.QRError as e:
        raise UsageError("QR code: %s" % e)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print("\n".join(qrcode.describe(info)))
    c = info["checksum"]
    if c["present"] and not c["valid"]:
        raise Refused("QR code checksum mismatch")
    return 0


# ================================================================== api ====

DESTRUCTIVE_ACTIONS = {"clear", "hook_clear", "del", "hook_del", "codec_rm", "install"}


def cmd_api(args):
    words = args.words
    if len(words) == 3:
        args.target, method, path = words
    elif len(words) == 2:
        method, path = words
    else:
        raise UsageError("usage: awaro api [box] GET|POST <path>[?query] [--data body]")
    method = method.upper()
    if method not in ("GET", "POST"):
        raise UsageError("method must be GET or POST")
    if not path.startswith("/"):
        path = "/" + path
    # Spaces, quotes, '#', accents... travel percent-encoded (USB and HTTP).
    path = usbapi.wire_safe(path)
    if args.data is not None:
        args.data = usbapi.wire_safe(args.data)
    action = re.search(r"[?&]action=([^&]*)", path)
    t = _transport(args)
    if args.data is not None and method != "POST":
        raise UsageError("--data needs POST")
    if method == "POST" or (action and action.group(1) in DESTRUCTIVE_ACTIONS):
        confirm(args, "%s %s on %s may change or erase things." % (method, path.split("?")[0],
                                                                  t.target))
    status, data = t.request(method, path, None, args.data, timeout=args.timeout)
    if isinstance(data, (dict, list)):
        print(json.dumps(redact_obj(data, _show(args)), ensure_ascii=False, indent=2))
    elif data:
        print(redact(str(data)))
    if status != 200:
        e = Refused(_status_message(t, status, path, data), answer=data, status=status)
        if status in usbapi.MAYBE_APPLIED and (method == "POST" or action):
            raise _maybe_applied(e, "read the state with a GET before repeating")
        raise e
    bad = verdicts.any_failure(data)
    if bad:
        raise Refused("refused by the box (%s %s): %s" % bad)
    return 0


# ======================================================= backup/restore ====

def _network_only(t, what):
    if t.kind != "http":
        raise UsageError("%s needs the network: over USB, directly or through the "
                         "bridge, the box never sends keys out nor imports them. Use its "
                         "IP address." % what)


def cmd_backup(args):
    t = _transport(args)
    _network_only(t, "backup")
    cfg = call(t, "GET", "/export", {"secrets": 1} if args.secrets else None)
    lns = call(t, "GET", "/lns/export")
    out = args.out or "awaro-backup-%s-%s.json" % (
        re.sub(r"[^A-Za-z0-9]+", "-", t.target), datetime.date.today().isoformat())
    doc = {"backup": {"tool": "awaro %s" % __version__,
                      "date": datetime.datetime.now().isoformat(timespec="seconds"),
                      "source": t.target, "config_secrets": bool(args.secrets)},
           "config": cfg, "lns": lns}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    n_dev = len((lns or {}).get("devices") or [])
    n_hook = len((lns or {}).get("hooks") or [])
    if args.json:
        print(json.dumps({"file": out, "devices": n_dev, "hooks": n_hook,
                          "codecs": len((lns or {}).get("codecs") or []),
                          "config_secrets": bool(args.secrets)}))
        return 0
    print("Saved %s" % out)
    print("  config : %d field(s)%s" % (len(cfg or {}),
          " incl. secrets (Wi-Fi password, tokens)" if args.secrets else
          " (no Wi-Fi password/token: add --secrets for a full restore file)"))
    print("  LoRaWAN: %d sensor(s), %d integration(s), %d decode table(s)"
          % (n_dev, n_hook, len((lns or {}).get("codecs") or [])))
    print("  warning: this file holds the sensors' LoRaWAN keys, store it safely.")
    return 0


def cmd_restore(args):
    if len(args.words) == 2:
        args.target, path = args.words
    elif len(args.words) == 1:
        path = args.words[0]
    else:
        raise UsageError("usage: awaro restore [box] <file>")
    t = _transport(args)
    _network_only(t, "restore")          # before reading anything
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            doc = json.load(f)
    except OSError as e:
        raise UsageError("cannot read %s (%s)" % (path, e.strerror or e))
    except ValueError:
        raise UsageError("%s is not a JSON backup file (expected an `awaro backup` "
                         "file, or a gwconfig.json / lns export)" % path)
    if not isinstance(doc, dict):
        raise UsageError("%s is not a backup file" % path)
    cfg, lns = doc.get("config"), doc.get("lns")
    # Also accept a raw /export or /lns/export file saved from the web page.
    if cfg is None and lns is None:
        if "devices" in doc or "hooks" in doc:
            lns = doc
        elif "wifi_ssid" in doc or "ns_host" in doc:
            cfg = doc
        else:
            raise UsageError("unrecognized file (expected an `awaro backup` file or a "
                             "gwconfig.json / lns export)")
    parts = []
    if lns is not None and not args.config_only:
        parts.append("LoRaWAN server: %d sensor(s), %d integration(s) merged (same id "
                     "replaced)" % (len(lns.get("devices") or []), len(lns.get("hooks") or [])))
    if cfg is not None and not args.lns_only:
        parts.append("box settings (Wi-Fi, LoRaWAN network server): the box reboots")
    confirm(args, "Restore %s on %s:\n  - %s" % (path, t.target, "\n  - ".join(parts)))
    result = {}
    if lns is not None and not args.config_only:
        r = call(t, "POST", "/lns/import", body=json.dumps(lns).encode(), timeout=20,
                 content_type="application/json")
        result["lns"] = r
        if not args.json:
            print("LoRaWAN restore:", r if isinstance(r, dict) else "sent")
    if cfg is not None and not args.lns_only:
        r = call(t, "POST", "/import", body=json.dumps(cfg).encode(), timeout=20,
                 content_type="application/json")
        result["config"] = r if isinstance(r, dict) else "sent"
        if not args.json:
            print("Config restore :", result["config"])
            print("  (the box reboots to apply the configuration)")
    emit(args, result)
    return 0


# =============================================================== update ====

def cmd_update(args):
    t = _transport(args)
    if args.unblock:
        call(t, "GET", "/fw", {"action": "unblock"})
        print("anti-brick lock released.", file=sys.stderr)
    if args.auto:
        call(t, "GET", "/fw", [("action", "cfg"), ("auto", 1 if args.auto == "on" else 0)])
        print("automatic updates: %s" % args.auto, file=sys.stderr)
    before = call(t, "GET", "/fw")
    call(t, "GET", "/fw", {"action": "check"})
    fw = _wait(t, "/fw", None, lambda f: not f.get("chk") and
               f.get("checked") != before.get("checked"), 30, interval=2) or \
        call(t, "GET", "/fw")
    avail = fw.get("avail") or ""
    if not args.install:
        if emit(args, fw):
            return 0
        print("Box %s: firmware %s (hardware %s)" % (t.target, fw.get("cur"), fw.get("hw")))
        print("  channel  : %s" % fw.get("url"))
        print("  published: %s" % (", ".join(fw.get("list") or []) or "?"))
        if fw.get("err"):
            print("  check error: %s" % fw["err"])
        print("  -> %s" % ("update available: %s" % avail if avail else "up to date."))
        if avail:
            print("     install it: awaro update %s --install %s" % (t.target, avail))
        return 0
    target = avail if args.install == "latest" else args.install
    if not target:
        if not emit(args, fw):
            print("nothing to install: up to date.")
        return 0
    if target == fw.get("cur"):
        if not emit(args, fw):
            print("already running %s." % target)
        return 0
    confirm(args, "Install firmware %s on %s (now %s): the box reboots, downloads and "
                  "installs (1 to 3 min)." % (target, t.target, fw.get("cur")))
    r = _restarting_call(t, "GET", "/fw", None, "the box may be installing: follow it "
                         "with awaro update %s" % t.target, timeout=15,
                         query=[("action", "install"), ("v", target)])
    if not (isinstance(r, dict) and r.get("ok")):
        err = r.get("err") if isinstance(r, dict) else r
        raise Refused("install refused: %s%s" % (err, "  (try: awaro update %s --unblock)"
                                                 % t.target if "bloqu" in str(err) else ""),
                      answer=r)
    print("installing %s: the box reboots, downloads and installs (1-3 min)..." % target,
          file=sys.stderr)

    def tick(f):
        prog = (f or {}).get("prog")
        print("  ... %s" % ("rebooting" if f is None else "%s %s" % (
            f.get("ist") or "", "%s%%" % prog
            if isinstance(prog, (int, float)) and prog >= 0 else "")), file=sys.stderr)
        if f is not None and f.get("ist") == "FAILED":
            raise Refused("installation failed: %s" % (f.get("ierr") or "?"), answer=f)

    fw = _wait(t, "/fw", None, lambda f: f.get("cur") == target, 300, on_tick=tick,
               interval=8)
    if fw is None:
        raise TransportError("timeout: the box does not run %s after 5 min (anti-brick "
                             "lock? see awaro update %s)" % (target, t.target))
    if not emit(args, fw):
        print("done: the box runs %s." % target)
    return 0


# ================================================================== log ====

def _event_id(ev):
    """DevEUI, or DevAddr for an ABP sensor (DevEUI all zeros)."""
    deveui = str(ev.get("deveui") or "")
    if deveui and deveui.strip("0"):
        return deveui
    return str(ev.get("addr") or deveui)


def _fmt_fields(fields):
    return "  ".join("%s=%s%s" % (name, fv.get("v"), fv.get("u") or "")
                     for name, fv in (fields or {}).items())


def cmd_log(args):
    try:
        s = open_serial(args.port, args.baud, timeout=0.5)
    except ImportError:
        raise UsageError("pyserial missing (pip install pyserial)")
    except Exception as e:
        raise TransportError("cannot open %s (%s)" % (args.port, e))
    if not args.json:
        print("Listening on %s (Ctrl+C to stop): one line per LoRaWAN event..."
              % args.port, file=sys.stderr)
    splitter = usbapi.LineSplitter()
    count, end = 0, (time.monotonic() + args.duration) if args.duration else None
    try:
        while end is None or time.monotonic() < end:
            for line in splitter.feed(s.read(4096)):
                i = line.find(PREFIX)
                if i < 0:
                    if args.verbose and line.strip():
                        print("    | " + redact(line), file=sys.stderr)
                    continue
                try:
                    ev, _ = json.JSONDecoder().raw_decode(line[i + len(PREFIX):].strip())
                except ValueError:
                    continue
                if not isinstance(ev, dict):
                    continue
                count += 1
                if args.json:
                    print(json.dumps(ev, ensure_ascii=False), flush=True)
                else:
                    ts = datetime.datetime.now().strftime("%H:%M:%S")
                    head = "%s  %-4s %-16s" % (ts, ev.get("type", "?"),
                                               ev.get("name") or _event_id(ev))
                    if ev.get("type") == "up":
                        print("%s SF%-2s RSSI %s  %s" % (
                            head, ev.get("sf", "?"), ev.get("rssi", "?"),
                            _fmt_fields(ev.get("fields"))
                            or "raw " + (ev.get("data") or "")[:32]), flush=True)
                    else:
                        print(head, flush=True)
                if args.count and count >= args.count:
                    return 0
    except KeyboardInterrupt:
        print("\nbye.", file=sys.stderr)
    finally:
        s.close()
    return 0


# =============================================================== bridge ====

def cmd_bridge(argv):
    from lorawan2mqtt.usb_bridge import main as bridge_main
    sys.argv = ["awaro bridge"] + argv
    bridge_main()
    return 0


# ================================================================= main ====

def build_parser():
    ap = argparse.ArgumentParser(prog="awaro", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version="awaro %s" % __version__)
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("find", help="discover boxes on the network and USB ports")
    p.add_argument("--net", help="network prefix to scan, e.g. 192.168.1 (default: local /24)")
    p.add_argument("--no-net", action="store_true", help="skip the network sweep")
    p.add_argument("--no-usb", action="store_true", help="skip the USB ports")
    p.add_argument("--json", action="store_true", help="JSON list of the boxes found")
    p.add_argument("--port", action="append", metavar="PORT",
                   help="also check this serial port (repeatable)")
    p.add_argument("--probe-all", action="store_true",
                   help="WARNING: also write to CH340, CP210x and other candidate ports. "
                        "These chips drive Zigbee and Z-Wave dongles too, which the "
                        "probe text can disturb. By default only ESP32 native USB "
                        "ports (Awaro Pro, LT) are written to")
    p.add_argument("--debug", action="store_true", help="show the serial lines read")
    p.set_defaults(func=cmd_find)

    def box(name, func, help_, target=True, aliases=()):
        q = sub.add_parser(name, help=help_, aliases=list(aliases))
        if target:
            q.add_argument("target", nargs="?", help=TARGET_HELP)
        _box_options(q)
        q.set_defaults(func=func)
        return q

    box("status", cmd_status, "health report of one box")
    box("config", cmd_config, "settings of the box (no passwords)")
    p = box("wifi", cmd_wifi, "show, scan or change the Wi-Fi (the box reboots)")
    p.add_argument("--scan", action="store_true", help="list the networks the box sees")
    p.add_argument("--ssid", help="main network name")
    p.add_argument("--password", help="main network password; '-' reads it from stdin")
    p.add_argument("--open", action="store_true", help="the main network has no password")
    p.add_argument("--backup-ssid", help="backup network, used when the main one has no "
                                         "Internet")
    p.add_argument("--backup-password", help="backup network password; '-': stdin")
    p.add_argument("--backup-open", action="store_true", help="backup network without password")
    p.add_argument("--no-backup", action="store_true", help="remove the backup network")
    p.add_argument("--mode", choices=("station", "ap"),
                   help="at startup: join the network (station) or be an access point")
    p.add_argument("--forget", action="store_true",
                   help="remove the main network: the box starts as an access point")
    p.add_argument("--wait", type=int, nargs="?", const=90, default=0, metavar="SECONDS",
                   help="over USB: wait for the box to join the network and print its "
                        "IP (default 90 s)")
    p = box("server", cmd_server, "show or change the external LoRaWAN network server "
                                  "(the box restarts)", aliases=["ns"])
    p.add_argument("--host", metavar="HOST[:PORT]",
                   help="server 1 of the packet forwarder (UDP, port 1700 by default)")
    p.add_argument("--host2", metavar="HOST[:PORT]", help="second server")
    p.add_argument("--no-host2", action="store_true", help="remove the second server")
    box("identify", cmd_identify, "blink the LED of the box for about 6 s")
    p = box("reboot", cmd_reboot, "restart the box")
    p.add_argument("--wait", type=int, nargs="?", const=90, default=0, metavar="SECONDS",
                   help="wait until the box answers again (default 90 s)")

    sub.add_parser("lns", help="LoRaWAN server: sensors, decoders, packets, downlinks, "
                               "integrations (awaro lns --help)")
    p = sub.add_parser("qr", help="decode a LoRaWAN QR code (TS018)")
    p.add_argument("text", help="the QR code text, LW:D0:...")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_qr)

    p = box("api", cmd_api, "raw request to any route: awaro api [box] GET /status",
            target=False)
    p.add_argument("words", nargs="+", metavar="[box] METHOD PATH")
    p.add_argument("--data", help="POST body, already form-encoded (k=v&k2=v2)")

    p = box("backup", cmd_backup, "save the configuration and sensors to a JSON file "
                                  "(network only)")
    p.add_argument("-o", "--out", help="output file (default: awaro-backup-<box>-<date>.json)")
    p.add_argument("--secrets", action="store_true",
                   help="also include the Wi-Fi password and tokens in the config part")
    p = box("restore", cmd_restore, "push a backup file back to a box (network only)",
            target=False)
    p.add_argument("words", nargs="+", metavar="[box] FILE")
    p.add_argument("--lns-only", action="store_true",
                   help="restore only sensors, integrations and decode tables")
    p.add_argument("--config-only", action="store_true",
                   help="restore only the Wi-Fi and network server settings")
    p = box("update", cmd_update, "check or install firmware updates")
    p.add_argument("--install", metavar="VERSION",
                   help="install this version ('latest' = newest published)")
    p.add_argument("--unblock", action="store_true", help="release the anti-brick lock first")
    p.add_argument("--auto", choices=("on", "off"), help="automatic updates on or off")

    p = sub.add_parser("log", help="live decoded frames from the USB port")
    p.add_argument("--port", required=True)
    p.add_argument("--baud", type=int, default=BAUD)
    p.add_argument("--json", action="store_true", help="one JSON event per line")
    p.add_argument("--count", type=int, help="stop after this many events")
    p.add_argument("--duration", type=float, help="stop after this many seconds")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="also show the other serial lines (on stderr)")
    p.set_defaults(func=cmd_log)
    sub.add_parser("bridge", help="USB -> MQTT + Home Assistant discovery (see --help)")
    return ap


def _stdout_gone():
    """True when the reader of our output went away (`| head`, a closed
    pipe): BrokenPipeError on Linux, OSError EINVAL or EPIPE on Windows."""
    try:
        sys.stdout.flush()
        return False
    except (BrokenPipeError, OSError):
        return True


def _silence_stdout():
    """Point stdout at the null device, so the final flush at exit does not
    fail (an "Exception ignored" message and exit code 120 otherwise)."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, AttributeError, ValueError):
        pass


def main(argv=None):
    try:
        code = _main(argv)
    except (BrokenPipeError, OSError) as e:
        if not isinstance(e, BrokenPipeError) and not _stdout_gone():
            raise
        _silence_stdout()
        return 0
    if _stdout_gone():
        _silence_stdout()
    return code


def _main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    _utf8_console()
    # 0.0.2 compatibility: `awaro --port ...` (no subcommand) = bridge.
    if argv and argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version"):
        return cmd_bridge(argv)
    if argv and argv[0] == "bridge":
        return cmd_bridge(argv[1:])
    try:
        if argv and argv[0] == "lns":
            return run_lns(argv[1:])
        ap = build_parser()
        args = ap.parse_args(argv)
        if not getattr(args, "func", None):
            ap.print_help()
            return 0
        return args.func(args)
    except AwaroError as e:
        sys.stdout.flush()           # the JSON answer first, then the reason
        print("error: %s" % redact(str(e)), file=sys.stderr)
        return e.exit_code
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
