"""asyncio API: verdicts of every action, over HTTP or a held USB link."""
import asyncio
import io
import json
import urllib.error

import pytest

from awaro import aio
from awaro.errors import AuthError, FirmwareTooOld, Refused, UsageError
from fakebox import FakeLns
from fakeport import EVENT, MAC, Console, Ports, wait_for


def api_for(box, kind="http"):
    from awaro.transport import build_target, encode_pairs

    async def request(method, path, query=None, body=None, timeout=None):
        target = build_target(path, query)
        body_text = encode_pairs(body) if body is not None else None
        box.usb = kind == "usb"
        return box.handle(method, target, body_text)

    return aio.AwaroApi(request, kind)


def run(coro):
    return asyncio.run(coro)


def test_add_otaa_verdicts_and_checks():
    box = FakeLns()
    api = api_for(box)
    res = run(api.add_otaa("aabbccddeeff0011", "00112233445566778899aabbccddeeff",
                           name="cellar", decoder="LHT65N"))
    assert res.ok and res.code == 1 and aio.find_device(res.state, "AABBCCDDEEFF0011")
    sent = box.log[-1][2]
    assert sent["appkey"] == "00112233445566778899AABBCCDDEEFF" and sent["devclass"] == "a"
    res = run(api.add_otaa("AABBCCDDEEFF0011", "00" * 16))
    assert res.ok and res.code == 0                         # replaced: session restarts
    with pytest.raises(UsageError, match="AppKey"):
        run(api.add_otaa("AABBCCDDEEFF0011", "0011"))
    with pytest.raises(UsageError, match="name too long"):
        run(api.add_otaa("AABBCCDDEEFF0011", "00" * 16, name="é" * 5))


def test_delete_and_set_decoder_with_and_without_3_7_0_verdicts():
    for v37 in (True, False):
        box = FakeLns(v37=v37)
        api = api_for(box)
        run(api.add_otaa("AABBCCDDEEFF0011", "00" * 16, name="cellar"))
        res = run(api.set_decoder("aabbccddeeff0011", "LHT65N"))
        assert res.ok and (res.code == 1 if v37 else res.code is None)
        res = run(api.set_decoder("AABBCCDDEEFF0011", "NoSuchDecoder"))
        assert not res.ok
        res = run(api.delete_sensor("AABBCCDDEEFF0011"))
        assert res.ok and not res.state["devices"]
        res = run(api.delete_sensor("AABBCCDDEEFF0011"))
        assert res.ok is (not v37)        # 3.7.0: "sensor not found"; before: absent = done


def test_downlink_verdicts():
    box = FakeLns()
    api = api_for(box)
    res = run(api.downlink("cellar", 2, "0100"))
    assert not res.ok and res.code == -2 and "not joined" in res.reason
    run(api.add_otaa("AABBCCDDEEFF0011", "00" * 16, name="cellar"))
    box.devices[0]["status"] = "joined"
    res = run(api.downlink("AABBCCDDEEFF0011", 2, "01 00", confirmed=True))
    assert res.ok and res.code == 0 and box.log[-1][2]["conf"] == "1"
    for bad in (("x", 2), ("0", 2), ("00" * 52, 2), ("00", 0), ("00", 224), ("00", "a")):
        with pytest.raises(UsageError):
            run(api.downlink("cellar", bad[1], bad[0]))


def test_hooks_and_codec_test():
    box = FakeLns()
    api = api_for(box)
    url = "http://192.0.2.20:8123/api/webhook/0123456789abcdef"
    res = run(api.hook_add("webhook", url, name="Home Assistant", password="tok"))
    assert res.ok and res.code == 1
    for _ in range(4):
        run(api.hook_add("mqtt", "mqtt://192.0.2.%d:1883" % (30 + _)))
    res = run(api.hook_add("webhook", url + "x"))
    assert not res.ok and res.code == -1 and "no free slot" in res.reason
    res = run(api.hook_del(0, url=url))
    assert res.ok and all(h["url"] != url for h in res.state["hooks"])
    assert run(api.hook_del(0, url=url)).reason == "already absent"
    assert run(api.codec_test("LHT65N", "00D73C00", 2)) == {"temp": {"v": 21.5, "u": "°C"}}
    assert run(api.codec_test("LHT65N", "00" * 65, 2)) is None          # 64 bytes at most
    with pytest.raises(UsageError):
        run(api.hook_add("webhook", "http://192.0.2.20/" + "a" * 120))


def test_refused_status_and_auth():
    async def request(method, path, query=None, body=None, timeout=None):
        return (401, "") if path == "/status" else (403, {"err": "route not allowed over USB"})

    api = aio.AwaroApi(request)
    with pytest.raises(AuthError):
        run(api.status())
    with pytest.raises(Refused, match="403 on /lns/export: route not allowed"):
        run(api.call("GET", "/lns/export"))


def test_http_api_through_the_executor():
    box = FakeLns()

    class Resp(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout=None):
        if req.get_header("Authorization") != "Basic dTpw":     # u:p
            raise urllib.error.HTTPError(req.full_url, 401, "auth", {}, io.BytesIO(b""))
        path = req.full_url.split("192.0.2.10", 1)[1]
        status, obj = box.handle(req.get_method(), path, (req.data or b"").decode() or None)
        return Resp(json.dumps(obj).encode())

    async def go():
        bad = aio.AwaroApi.http("192.0.2.10", opener=opener)
        with pytest.raises(AuthError):
            await bad.status()
        api = aio.AwaroApi.http("http://192.0.2.10/", auth="u:p", opener=opener)
        results = await asyncio.gather(*(api.lns(pn=1) for _ in range(5)))
        assert all(r["mode"] == "local" for r in results)
        assert (await api.status())["sys"]["usbapi"] == 1
        await api.identify()

    run(go())


def test_async_usb_link_delivers_events_and_answers_in_the_loop():
    ports = Ports()
    box = FakeLns()
    console = Console(box)
    ports.plug("/dev/ttyACM0", console)

    async def go():
        loop = asyncio.get_running_loop()
        seen, states = [], []

        def on_event(obj):
            assert asyncio.get_running_loop() is loop       # handed to the loop
            seen.append(obj)

        link = aio.AsyncUsbLink("/dev/ttyACM0", serial_number=MAC, on_event=on_event,
                                on_state=lambda *a: states.append(a),
                                opener=ports.opener, finder=ports.finder,
                                retry_interval=0.05)
        assert await link.start(wait=2)
        api = aio.AwaroApi.usb(link)
        assert (await api.status())["sys"]["fw"] == "3.7.0"
        console.push("@LNS " + json.dumps(EVENT) + "\n")
        for _ in range(200):
            if any(e.get("deveui") == EVENT["deveui"] for e in seen):
                break
            await asyncio.sleep(0.01)
        assert any(e.get("deveui") == EVENT["deveui"] for e in seen)
        assert (await link.probe())["usbapi"] is True
        await link.stop()
        assert states[0] == (True, None, None)

    run(go())


def test_async_usb_link_old_firmware():
    ports = Ports()
    box = FakeLns(fw="3.6.10")
    ports.plug("/dev/ttyACM0", Console(box, api=False))

    async def go():
        link = aio.AsyncUsbLink("/dev/ttyACM0", opener=ports.opener, retry_interval=0.05)
        assert await link.start(wait=2)
        with pytest.raises(FirmwareTooOld):
            await aio.AwaroApi.usb(link).status()
        assert (await link.info())["fw"] == "3.6.10"
        await link.stop()

    run(go())
    assert wait_for(lambda: True)
