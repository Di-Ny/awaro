"""Wire framing of the Awaro USB API (firmware 3.7.0 and later).

Specification: doc/USB_API.md of the firmware 3.7.0. Kept in this one module on
purpose: when the specification changes, only this file should change.

Request, host to box, one line ended by CR::

    api <id> <METHOD> <path>[?<query>] [<body>]

The line is at most 1023 characters (1024 with its CR); a longer one is
answered 414. Fields are separated by one space; only the characters of
`RAW_CHARS` travel raw, everything else is percent-encoded (the console
splits on spaces and interprets `"` and `\\`).

Answer, box to host, one line ended by LF::

    @API <id> <status> <body>

An empty body gives `@API <id> <status> ` (trailing space). When the box
cannot read the id of a request, the answer carries the id `-`: it belongs to
the request in flight (one request at a time). Around the answer the console
is noisy: echo of the request, prompt, log lines with colour codes, `@LNS`
event lines. The host looks for the marker `@API <id> ` anywhere in a line.

Firmware older than 3.7.0 answers `api` with the console's
"Unrecognized command" and never prints an `@API` line.
"""
import json
import re
import secrets
import string
import time

MARKER = "@API"
LINE_MAX = 1023            # request line, terminator excluded (line + CR <= 1024)
UNKNOWN_ID = "-"           # id of an answer to a line whose id was unreadable
DISCOVERY_ID = "0"
DISCOVERY_TIMEOUT = 2.0    # seconds, from the specification
UNRECOGNIZED = "Unrecognized command"
METHODS = ("GET", "POST")
# For messages only: whether a box has the USB API is decided by its answers
# (@API, sys.usbapi), never by comparing version numbers.
MIN_FIRMWARE = "3.7.0"

# Largest answer the box can send, by board (bytes). Beyond:
# 503 {"err":"answer too large","max":<bytes>}.
ANSWER_MAX = {"usb-jtag+psram": 512 * 1024, "uart+psram": 64 * 1024, "no-psram": 32 * 1024}

# 500, and a 503 for these reasons, may come AFTER the route ran: read the
# state again before repeating an action.
MAYBE_APPLIED = (500, 503)

STATUS_TEXT = {
    400: "bad request line",
    403: "not allowed over USB",
    404: "unknown route",
    405: "method not allowed on this route",
    414: "request line too long",
    429: "busy: a request is already running",
    500: "answer cut by the box's web server",
    503: "not enough memory, answer too large, or no answer within 15 s",
}

# Characters sent raw: unreserved, the sub-delimiters the console leaves alone,
# and the structure of a query (? & = %) plus '+' (a space inside a value).
RAW_CHARS = frozenset(string.ascii_letters + string.digits + "_.-~:/@!$()*,;" + "?&=%+")

_ID_RE = re.compile(r"^[A-Za-z0-9]{1,8}$")
# CSI sequences (colours, cursor moves, linenoise probes) and 2-byte escapes.
_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[@-Z\\-_])")
_ANSWER_RE = re.compile(r"(\d{3})(?: (.*))?$", re.S)


def new_id():
    """A fresh request id: 6 hex characters, so a late answer to an older
    request (or to another program) never matches."""
    return secrets.token_hex(3)


def wire_safe(text):
    """Percent-encode every character that may not travel raw (UTF-8 bytes).
    Already encoded sequences (%XX) are kept as they are."""
    return "".join(c if c in RAW_CHARS else "".join("%%%02X" % b for b in c.encode("utf-8"))
                   for c in text)


def _bad_chars(text):
    return sorted({c for c in text if c not in RAW_CHARS})


def too_long_hint(target, body=None):
    """Which values to shorten: the longest ones, by name (never by value)."""
    query = target.split("?", 1)[1] if "?" in target else ""
    sizes = []
    for chunk in (query.split("&") if query else []) + (body.split("&") if body else []):
        key, _, value = chunk.partition("=")
        if value:
            sizes.append((len(value), key))
    sizes.sort(reverse=True)
    return ", ".join("%s (%d characters once encoded)" % (k, n) for n, k in sizes[:3])


class LineTooLong(ValueError):
    def __init__(self, length, hint):
        super().__init__("request too long for the USB API: %d characters, %d at most%s"
                         % (length, LINE_MAX, "; shorten " + hint if hint else ""))
        self.length = length


def build_request(req_id, method, target, body=None):
    """The request line, without its terminator. `target` is the path with its
    already encoded query; `body` the already encoded form body. Raises
    ValueError (LineTooLong for a line over LINE_MAX) when the line would
    break the specification."""
    if not _ID_RE.match(req_id or ""):
        raise ValueError("request id must be 1 to 8 letters or digits")
    method = (method or "").upper()
    if method not in METHODS:
        raise ValueError("method must be GET or POST over USB")
    if not target.startswith("/"):
        raise ValueError("path must start with /")
    bad = _bad_chars(target) + _bad_chars(body or "")
    if bad:
        raise ValueError("characters that must be percent-encoded: %s"
                         % " ".join(repr(c) for c in sorted(set(bad))))
    parts = ["api", req_id, method, target]
    if body:
        if method != "POST":
            raise ValueError("a body needs POST")
        parts.append(body)
    line = " ".join(parts)
    if len(line) > LINE_MAX:
        raise LineTooLong(len(line), too_long_hint(target, body))
    return line


def encode_line(line):
    return (line + "\r").encode("ascii")


def clean(text):
    """Remove colour codes and carriage returns from one console line."""
    return _ANSI_RE.sub("", text).replace("\r", "")


class LineSplitter:
    """Cuts the byte stream into decoded, cleaned lines (LF-terminated).
    Answers reach 512 KB on Awaro Pro and LT; a runaway line is dropped."""

    def __init__(self, max_line=4 * 1024 * 1024):
        self.buf = b""
        self.max_line = max_line

    def feed(self, data):
        self.buf += data
        lines = []
        while b"\n" in self.buf:
            raw, self.buf = self.buf.split(b"\n", 1)
            lines.append(clean(raw.decode("utf-8", errors="replace")))
        if len(self.buf) > self.max_line:
            self.buf = b""
        return lines


def parse_answer(line, req_id):
    """(status, body_text) when `line` carries the answer to `req_id`, else
    None. The marker may sit anywhere in the line."""
    marker = "%s %s " % (MARKER, req_id)
    i = line.find(marker)
    if i < 0:
        return None
    m = _ANSWER_RE.match(line[i + len(marker):].rstrip())
    if not m:
        return None
    return int(m.group(1)), m.group(2) or ""


def decode_body(text):
    """JSON when the body is JSON (trailing noise tolerated), else the text."""
    text = (text or "").strip()
    if not text:
        return ""
    try:
        obj, _ = json.JSONDecoder().raw_decode(text)
        return obj
    except ValueError:
        return text


def error_of(body):
    """(err, max) of a USB-layer error body {"err":..., "max":...}."""
    if isinstance(body, dict):
        return body.get("err"), body.get("max")
    return None, None


def parse_info_json(line):
    """The dict printed by the console command `info json` (firmware 3.5.0
    and later), when `line` holds it; else None."""
    i = line.find("{")
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(line[i:])
    except ValueError:
        return None
    if isinstance(obj, dict) and "fw" in obj and "hw" in obj:
        return obj
    return None


def _waiting(ser):
    """How many bytes to ask for: what already arrived (pyserial in_waiting),
    so that read() returns at once instead of waiting for its timeout to fill a
    fixed-size block (0.2 s lost per request on the bench). At least 1: then
    read() waits for the next byte, up to its timeout."""
    try:
        return max(1, min(int(ser.in_waiting), 1 << 20))
    except (AttributeError, TypeError, ValueError, OSError):
        return 4096


def _read_lines(ser, splitter, deadline, clock):
    """Yield cleaned lines until `deadline`."""
    while clock() < deadline:
        chunk = ser.read(_waiting(ser))
        if not chunk:
            continue
        for line in splitter.feed(chunk):
            yield line


def exchange(ser, line, req_id, timeout, noise=None, clock=time.monotonic):
    """Write one request line and wait for its answer.

    Returns (status, body_text) on an answer (its id, or "-" when the box
    could not read the id), (None, "unrecognized") when the console rejected
    `api` (firmware before 3.7.0), or (None, "timeout").
    `noise(line)` is called for every other line (echo, prompt, logs).
    `ser` only needs write() and read(n) returning what arrived (possibly
    b"" after its own short timeout)."""
    ser.write(encode_line(line))
    flush = getattr(ser, "flush", None)
    if flush:
        flush()
    splitter = LineSplitter()
    for text in _read_lines(ser, splitter, clock() + timeout, clock):
        ans = parse_answer(text, req_id) or parse_answer(text, UNKNOWN_ID)
        if ans is not None:
            return ans
        if UNRECOGNIZED in text:
            return None, "unrecognized"
        if noise is not None and text.strip():
            noise(text)
    return None, "timeout"


def info_json(ser, timeout=DISCOVERY_TIMEOUT, noise=None, clock=time.monotonic):
    """Send `info json` and return its dict, or None."""
    ser.write(b"info json\r")
    splitter = LineSplitter()
    for text in _read_lines(ser, splitter, clock() + timeout, clock):
        info = parse_info_json(text)
        if info is not None:
            return info
        if noise is not None and text.strip():
            noise(text)
    return None


def probe(ser, timeout=DISCOVERY_TIMEOUT, noise=None, clock=time.monotonic):
    """Discovery sequence of the specification on an open port.

    Returns {"usbapi": True, "status": <GET /status>} for firmware 3.7.0+,
    {"usbapi": False, "info": <info json>} for an older Awaro (stream only),
    or None when nothing Awaro-like answered."""
    ser.write(b"\r")
    status, body = exchange(ser, "api %s GET /status" % DISCOVERY_ID,
                            DISCOVERY_ID, timeout, noise=noise, clock=clock)
    if status == 200:
        d = decode_body(body)
        sysd = d.get("sys") if isinstance(d, dict) else None
        if isinstance(sysd, dict) and "fw" in sysd and "hw" in sysd:
            return {"usbapi": True, "status": d}
    info = info_json(ser, timeout, noise=noise, clock=clock)
    if info is not None:
        return {"usbapi": False, "info": info}
    return None
