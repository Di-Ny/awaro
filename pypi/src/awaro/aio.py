"""asyncio access to a box, for applications that must not block their event
loop (Home Assistant and the like).

- `AsyncUsbLink`: a `UsbLink` (the port held, the event stream read in its own
  thread) whose events and state changes are handed to the event loop, and
  whose requests are awaited.
- `AwaroApi`: the HTTP API of the box (status, LoRaWAN server, sensors,
  decoders, downlinks, integrations) with the verdict of every action checked,
  over the network (`AwaroApi.http`) or over a USB link (`AwaroApi.usb`).

Blocking work (serial and HTTP I/O) runs in the loop's default executor; one
request at a time reaches the box, as it requires.
"""
import asyncio
import functools
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from . import usbapi, verdicts
from .errors import AuthError, Refused, TransportError, UsageError
from .link import UsbLink
from .transport import HttpTransport, build_target, encode_value

LNS_QUERY_MAX = 899
# Encoded-length limits of /lns/api parameters (longer values are cut by the
# box without telling: refused here instead).
LIMITS = {"name": 23, "decoder": 23, "hname": 23, "hgroups": 31, "hurl": 127,
          "htopic": 47, "huser": 39, "hpass": 63, "id": 19}

Requester = Callable[..., Awaitable[Tuple[int, Any]]]


class AsyncUsbLink:
    """A `UsbLink` driven from asyncio. `on_event(dict)` and
    `on_state(connected, error_kind, message)` are called in the event loop."""

    def __init__(self, port, serial_number=None, on_event=None, on_state=None,
                 loop=None, **kwargs):
        self._loop = loop
        self._on_event = on_event
        self._on_state = on_state
        self.link = UsbLink(port, serial_number=serial_number,
                            on_event=self._event_in_thread,
                            on_state=self._state_in_thread, **kwargs)

    @property
    def loop(self):
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        return self._loop

    def _event_in_thread(self, obj):
        if self._on_event is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._on_event, obj)

    def _state_in_thread(self, connected, kind, message):
        if self._on_state is not None and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self._on_state, connected, kind, message)

    @property
    def connected(self):
        return self.link.connected

    @property
    def port(self):
        return self.link.port

    async def _run(self, func, *args, **kwargs):
        return await self.loop.run_in_executor(None, functools.partial(func, *args, **kwargs))

    async def start(self, wait=None):
        """Start holding the port. With `wait` (seconds), return once the port
        is open or the delay is over; returns whether it is connected."""
        _ = self.loop                   # bind the loop before the thread starts
        self.link.start()
        if wait:
            return await self._run(self.link.wait_connected, wait)
        return self.link.connected

    async def stop(self):
        await self._run(self.link.stop)

    async def request(self, method, path, query=None, body=None, timeout=None):
        return await self._run(self.link.request, method, path, query, body,
                               timeout=timeout or 6.0)

    async def probe(self, timeout=usbapi.DISCOVERY_TIMEOUT):
        return await self._run(self.link.probe, timeout)

    async def info(self, timeout=usbapi.DISCOVERY_TIMEOUT):
        return await self._run(self.link.info, timeout)


class _AsyncHttp:
    """HttpTransport in the executor, one request at a time."""

    def __init__(self, host, auth=None, timeout=8.0, opener=None):
        self.transport = HttpTransport(host, auth=auth, timeout=timeout, opener=opener)
        self._lock = asyncio.Lock()

    async def __call__(self, method, path, query=None, body=None, timeout=None):
        loop = asyncio.get_running_loop()
        async with self._lock:
            return await loop.run_in_executor(None, functools.partial(
                self.transport.request, method, path, query, body, timeout=timeout))


@dataclass
class Result:
    """Outcome of an action: `ok`, the verdict `code` (None when the firmware
    gives none), a `reason` in words, and the state of the LoRaWAN server the
    box answered with."""
    ok: bool
    code: Optional[int] = None
    reason: str = ""
    state: Dict[str, Any] = field(default_factory=dict)


def _hex(value, digits, label):
    v = re.sub(r"[\s:-]", "", value or "")
    if not re.fullmatch(r"[0-9A-Fa-f]{%d}" % digits, v):
        raise UsageError("%s must be %d hexadecimal digits" % (label, digits))
    return v.upper()


def _check_len(key, value, label=None):
    n = len(encode_value(value))
    if n > LIMITS[key]:
        raise UsageError("%s too long: %d characters once URL-encoded, %d at most"
                         % (label or key, n, LIMITS[key]))


def find_device(state, ident):
    """The entry of `devices[]` whose id (DevEUI or DevAddr) is `ident`."""
    for d in (state or {}).get("devices") or []:
        if str(d.get("id", "")).upper() == str(ident).upper():
            return d
    return None


class AwaroApi:
    """The HTTP API of one box, over any transport. `request` is an async
    callable (method, path, query=None, body=None, timeout=None) ->
    (status, body)."""

    def __init__(self, request: Requester, kind: str = "?"):
        self._request = request
        self.kind = kind

    @classmethod
    def http(cls, host, auth=None, timeout=8.0, opener=None):
        """Over the network. `auth` is "user:password" when the box has a web
        password (AuthError on 401)."""
        return cls(_AsyncHttp(host, auth=auth, timeout=timeout, opener=opener), "http")

    @classmethod
    def usb(cls, link: AsyncUsbLink):
        """Over a USB link (firmware 3.7.0+; FirmwareTooOld otherwise)."""
        return cls(link.request, "usb")

    # ---- raw ---------------------------------------------------------------
    async def call(self, method, path, query=None, body=None, timeout=None, allow=(200,)):
        status, data = await self._request(method, path, query, body, timeout=timeout)
        if status == 401:
            raise AuthError("the box asks for its web password", answer=data, status=status)
        if status not in allow:
            err, _ = usbapi.error_of(data)
            raise Refused("the box answered %d on %s%s" % (
                status, path.split("?", 1)[0], ": %s" % err if err else ""),
                answer=data, status=status)
        return data

    async def status(self) -> dict:
        d = await self.call("GET", "/status")
        if not isinstance(d, dict) or not isinstance(d.get("sys"), dict):
            raise Refused("unexpected answer from /status (not an Awaro?)", answer=d)
        return d

    async def config(self) -> dict:
        d = await self.call("GET", "/config.json")
        return d if isinstance(d, dict) else {}

    async def lns(self, pn=None, query=None, timeout=None) -> dict:
        """State of the LoRaWAN server (``GET /lns/api``), with an action
        when `query` holds one."""
        q = dict(query or {})
        if pn:
            q["pn"] = int(pn)
        target = build_target("/lns/api", q)
        qs = target.split("?", 1)[1] if "?" in target else ""
        if len(qs) > LNS_QUERY_MAX:
            raise UsageError("request too long for the box: %d characters once "
                             "URL-encoded, %d at most" % (len(qs), LNS_QUERY_MAX))
        d = await self.call("GET", "/lns/api", q or None, timeout=timeout)
        if not isinstance(d, dict):
            raise Refused("unexpected answer from /lns/api (not JSON)", answer=d)
        return d

    async def _action(self, query, field_name=None, action=None, check=None):
        """Run an action; read its verdict, or when the firmware gives none,
        `check(state)` on the returned lists."""
        state = await self.lns(pn=1, query=query)
        if action is not None:
            got = verdicts.action_verdict(state, action)
            if got is not None:
                return Result(got[0], got[1], got[2], state)
        if field_name is not None and field_name in state:
            ok, code, reason = verdicts.verdict(state, field_name)
            return Result(ok, code, reason, state)
        if check is not None:
            ok = bool(check(state))
            return Result(ok, None, "done" if ok else "the change is not visible on the box",
                          state)
        return Result(False, None, verdicts.NO_VERDICT, state)

    # ---- sensors -----------------------------------------------------------
    async def add_otaa(self, deveui, appkey, joineui="", name="", decoder="",
                       devclass="a", group="A") -> Result:
        """Declare an OTAA sensor. The AppKey goes to the box and nowhere
        else: it is never logged nor kept here."""
        deveui = _hex(deveui, 16, "DevEUI")
        joineui = _hex(joineui, 16, "JoinEUI") if (joineui or "").strip() else ""
        appkey = _hex(appkey, 32, "AppKey")
        if name:
            _check_len("name", name, "name")
        if decoder:
            _check_len("decoder", decoder, "decoder")
        devclass = "c" if str(devclass).lower().startswith("c") else "a"
        query = {"action": "add_otaa", "deveui": deveui, "joineui": joineui,
                 "appkey": appkey, "name": name or "", "group": group or "A",
                 "decoder": decoder or "", "devclass": devclass}
        return await self._action(query, "addrc", check=lambda s: find_device(s, deveui))

    async def delete_sensor(self, ident) -> Result:
        ident = str(ident).upper()
        _check_len("id", ident)
        return await self._action({"action": "del", "id": ident}, action="del",
                                  check=lambda s: find_device(s, ident) is None)

    async def set_decoder(self, ident, decoder) -> Result:
        ident = str(ident).upper()
        _check_len("id", ident)
        if decoder:
            _check_len("decoder", decoder, "decoder")

        def check(state):
            d = find_device(state, ident)
            return d is not None and (d.get("decoder") or "").lower() == (decoder or "").lower()

        return await self._action({"action": "set_decoder", "id": ident,
                                   "decoder": decoder or ""}, action="set_decoder",
                                  check=check)

    async def downlink(self, ident, fport, data, confirmed=False) -> Result:
        """Queue a downlink: class A sensors receive it after their next
        uplink. `data` is hex, 51 bytes at most; `fport` 1 to 223."""
        payload = re.sub(r"\s", "", data or "")
        if not re.fullmatch(r"([0-9A-Fa-f]{2})*", payload) or not payload:
            raise UsageError("the payload must be an even number of hexadecimal digits")
        if len(payload) > 102:
            raise UsageError("payload too long: 51 bytes at most")
        try:
            fport = int(fport)
        except (TypeError, ValueError):
            raise UsageError("FPort must be a number from 1 to 223")
        if not 1 <= fport <= 223:
            raise UsageError("FPort must be a number from 1 to 223")
        return await self._action({"action": "downlink", "id": str(ident),
                                   "fport": fport, "data": payload.upper(),
                                   "conf": 1 if confirmed else 0}, "dlrc")

    async def codec_test(self, model, data, fport=2) -> Optional[dict]:
        """Decode a payload with a decoder of the box, nothing stored:
        {name: {"v": value, "u": unit}} or None. 64 bytes at most."""
        payload = re.sub(r"\s", "", data or "")
        if not payload or len(payload) > 128:
            return None
        state = await self.lns(pn=1, query={"action": "codec_test", "model": model,
                                           "data": payload, "fport": int(fport or 2)})
        test = state.get("test")
        if isinstance(test, dict) and isinstance(test.get("fields"), dict):
            return test["fields"]
        return None

    # ---- integrations ------------------------------------------------------
    async def hook_add(self, htype, url, name="", groups="", topic="", user="",
                       password="") -> Result:
        _check_len("hurl", url, "URL")
        for key, value in (("hname", name), ("hgroups", groups), ("htopic", topic),
                           ("huser", user), ("hpass", password)):
            if value:
                _check_len(key, value)
        query = {"action": "hook_add", "htype": htype, "hname": name or "",
                 "hgroups": groups or "", "hurl": url, "htopic": topic or "",
                 "huser": user or "", "hpass": password or ""}

        def check(state):
            return any(h.get("type") == htype and h.get("url") == url
                       for h in state.get("hooks") or [])

        return await self._action(query, "hkrc", check=check)

    async def hook_del(self, idx, url=None) -> Result:
        """Remove integration `idx`. With `url`, the integration at that index
        must have that URL (indexes move when another one is removed): checked
        before, and its absence after."""
        if url is not None:
            state = await self.lns(pn=1)
            hooks = state.get("hooks") or []
            match = [h for h in hooks if h.get("url") == url]
            if not match:
                return Result(True, None, "already absent", state)
            idx = match[0].get("idx", hooks.index(match[0]))
        return await self._action(
            {"action": "hook_del", "idx": int(idx)},
            check=lambda s: url is None or all(h.get("url") != url
                                               for h in s.get("hooks") or []))

    async def hook_test(self, idx) -> dict:
        return await self.lns(pn=1, query={"action": "hook_test", "idx": int(idx)})

    async def usb_stream(self, on=True) -> dict:
        return await self.lns(pn=1, query={"action": "usb", "v": "on" if on else "off"})

    # ---- box -----------------------------------------------------------------
    async def identify(self):
        await self.call("POST", "/identify")

    async def reboot(self):
        """Restart the box (it answers first). Over USB the port then goes
        away and comes back."""
        await self.call("POST", "/reboot")


__all__ = ["AsyncUsbLink", "AwaroApi", "Result", "find_device", "TransportError"]
