"""Long-lived USB link: events and requests on one held port, against a
simulated console (echo, prompt glued to the next line, log and @LNS lines,
long answers), with reboots, replugs and a port held by another program."""
import json
import threading
import time

import pytest

from awaro import link as linkmod
from awaro.errors import FirmwareTooOld, TransportError, UsageError
from fakebox import FakeLns
from fakeport import EVENT, INFO, MAC, Console, Ports, wait_for


@pytest.fixture
def bench():
    ports = Ports()
    box = FakeLns()
    box.config["wifi_mac"] = MAC
    console = Console(box)
    ports.plug("/dev/ttyACM0", console)
    events, states = [], []
    lk = linkmod.UsbLink("/dev/ttyACM0", serial_number=MAC, on_event=events.append,
                         on_state=lambda *a: states.append(a), opener=ports.opener,
                         finder=ports.finder, retry_interval=0.05)
    lk.start()
    assert lk.wait_connected(2)
    yield ports, box, console, lk, events, states
    lk.stop()


def test_events_arrive_with_the_prompt_glued_and_noise_around(bench):
    ports, box, console, lk, events, _ = bench
    console.push("\x1b[0;32mI (100) lns: rx\x1b[0m\r\n")
    console.push("\x1b[0;32mawaro> \x1b[0m@LNS " + json.dumps(EVENT) + "\r\n")
    console.push("@LNS {not json\r\n")                          # skipped
    console.push("@LNS " + json.dumps(dict(EVENT, fcnt=43)) + "\r\n")
    assert wait_for(lambda: len(events) == 2)
    assert events[0]["fields"]["temp"]["v"] == 21.5 and events[1]["fcnt"] == 43


def test_request_answers_and_events_keep_flowing_meanwhile(bench):
    _, box, console, lk, events, _ = bench
    status, body = lk.request("GET", "/status")
    assert status == 200 and body["sys"]["usbapi"] == 1 and lk.usbapi is True
    # the noisy console printed an @LNS line between the echo and the answer
    assert wait_for(lambda: any(e.get("addr") == "01A30001" for e in events))
    assert any(line.startswith("api ") for line in console.lines)


def test_long_answer_in_small_chunks(bench):
    _, box, console, lk, _, _ = bench
    box.devices = [{"type": "otaa", "id": "AABBCCDDEE%06X" % i, "name": "s%03d" % i,
                    "group": 1, "decoder": "LHT65N", "cls": "A", "status": "active",
                    "fcnt": i, "rx": i, "last": 0, "pending": False, "hist": 0,
                    "histn": 0, "pad": "x" * 2000} for i in range(128)]
    console.chunk = 4096
    status, body = lk.request("GET", "/lns/api", {"pn": 1}, timeout=10)
    assert status == 200 and len(body["devices"]) == 128
    assert len(json.dumps(body)) > 256 * 1024


def test_one_request_at_a_time_from_several_threads(bench):
    _, box, console, lk, _, _ = bench
    results, errors = [], []

    def worker(n):
        try:
            for _ in range(5):
                status, body = lk.request("GET", "/lns/api", {"pn": 1})
                results.append((status, body["mode"]))
        except Exception as e:      # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors and len(results) == 20
    assert all(r == (200, "local") for r in results)


def test_busy_answer_is_retried(bench):
    _, _, console, lk, _, _ = bench
    console.busy = 2
    assert lk.request("GET", "/status")[0] == 200


def test_firmware_without_usb_api_still_streams(bench):
    ports, box, _, lk, events, _ = bench
    old = Console(box, api=False)
    box.fw = "3.6.10"
    ports.plug("/dev/ttyACM0", old)            # same name, box rebooted on old firmware
    assert wait_for(lambda: lk.opened >= 2)
    assert wait_for(lambda: lk.connected)
    with pytest.raises(FirmwareTooOld):
        lk.request("GET", "/status", timeout=1)
    assert lk.usbapi is False
    found = lk.probe(timeout=1)
    assert found == {"usbapi": False, "info": json.loads(INFO % (MAC, "3.6.10"))}
    old.push("@LNS " + json.dumps(EVENT) + "\n")
    assert wait_for(lambda: len(events) >= 1)


def test_probe_with_usb_api(bench):
    _, _, _, lk, _, _ = bench
    found = lk.probe()
    assert found["usbapi"] is True and found["status"]["sys"]["fw"] == "3.7.0"


def test_reboot_fails_the_request_in_flight_then_reconnects(bench):
    ports, box, console, lk, _, states = bench
    console.silent = True                       # the box stops answering...

    def unplug_soon():
        time.sleep(0.2)
        ports.unplug("/dev/ttyACM0")            # ...and its port goes away

    threading.Thread(target=unplug_soon).start()
    started = time.monotonic()
    with pytest.raises(TransportError, match="lost"):
        lk.request("GET", "/status", timeout=5)
    assert time.monotonic() - started < 2       # not the full timeout
    assert wait_for(lambda: not lk.connected)
    with pytest.raises(TransportError, match="not connected"):
        lk.request("GET", "/status", timeout=1)
    ports.plug("/dev/ttyACM0", Console(box))    # back, same name
    assert wait_for(lambda: lk.connected)
    assert lk.request("GET", "/status")[0] == 200
    assert states[0][0] is True and states[1][:2] == (False, "io") and states[-1][0] is True
    assert all(s[1] in ("io", "missing") for s in states[1:-1])


def test_replug_under_another_name_found_by_serial_number(bench):
    ports, box, _, lk, events, _ = bench
    ports.unplug("/dev/ttyACM0")
    assert wait_for(lambda: not lk.connected)
    new = Console(box)
    ports.plug("/dev/ttyACM1", new)
    assert wait_for(lambda: lk.connected)
    assert lk.port == "/dev/ttyACM1"
    new.push("@LNS " + json.dumps(EVENT) + "\n")
    assert wait_for(lambda: len(events) == 1)


def test_port_held_by_another_program():
    ports = Ports()
    box = FakeLns()
    ports.plug("/dev/ttyACM0", Console(box))
    ports.held.add("/dev/ttyACM0")
    states = []
    lk = linkmod.UsbLink("/dev/ttyACM0", serial_number=MAC, opener=ports.opener,
                         finder=lambda *a, **k: None, retry_interval=0.05,
                         on_state=lambda *a: states.append(a))
    lk.start()
    try:
        assert not lk.wait_connected(0.3)
        assert lk.error_kind == "busy" and "in use by another program" in lk.error
        assert states == [(False, "busy", lk.error)]          # once, not per retry
        ports.held.clear()                                    # the bridge is stopped
        assert lk.wait_connected(2)
        assert states[-1] == (True, None, None)
    finally:
        lk.stop()


def test_callback_failure_does_not_kill_the_link(bench):
    _, _, console, lk, _, _ = bench
    lk.on_event = lambda e: 1 / 0
    console.push("@LNS " + json.dumps(EVENT) + "\n")
    time.sleep(0.1)
    assert lk.request("GET", "/status")[0] == 200


def test_request_checked_before_sending(bench):
    _, _, console, lk, _, _ = bench
    sent = len(console.lines)
    with pytest.raises(UsageError):
        lk.request("GET", "/lns/api", {"spec": "a" * 1100})
    assert len(console.lines) == sent


def test_stop_closes_the_port(bench):
    ports, _, _, lk, _, _ = bench
    lk.stop()
    assert not lk.connected
    opens = len(ports.opens)
    time.sleep(0.2)
    assert len(ports.opens) == opens            # no reopening after stop


# ---- real pyserial: a socket, and a Linux pseudo-terminal ------------------------

def test_real_pyserial_over_a_socket():
    from fakebox import SocketBox

    box = FakeLns()
    console = Console(box)
    server = SocketBox(console)
    events = []
    lk = linkmod.UsbLink("socket://127.0.0.1:%d" % server.port, on_event=events.append,
                         retry_interval=0.05)
    try:
        lk.start()
        assert lk.wait_connected(2)
        assert lk.request("GET", "/status")[0] == 200
        console.push("@LNS " + json.dumps(EVENT) + "\n")
        assert lk.request("GET", "/lns/api", {"pn": 1})[1]["mode"] == "local"
        assert wait_for(lambda: any(e.get("deveui") == EVENT["deveui"] for e in events))
    finally:
        lk.stop()
        server.close()


@pytest.mark.skipif(not hasattr(__import__("os"), "openpty"), reason="POSIX only")
def test_linux_port_is_locked_and_lines_flow_both_ways(monkeypatch):
    """On a real tty: open_serial() locks the port (a second program is told
    "busy"), and the link reads events and answers through the kernel."""
    import os
    import select

    import serial.serialposix

    from awaro import transport

    # a pseudo-terminal has no modem lines: DTR and RTS cannot be set on it
    monkeypatch.setattr(serial.serialposix.Serial, "_update_dtr_state", lambda self: None)
    monkeypatch.setattr(serial.serialposix.Serial, "_update_rts_state", lambda self: None)
    master, slave = os.openpty()
    path = os.ttyname(slave)
    box = FakeLns()
    console = Console(box, noisy=True)
    stop = threading.Event()

    def pump():                      # the box side of the tty
        while not stop.is_set():
            r, _, _ = select.select([master], [], [], 0.02)
            if r:
                try:
                    console.write(os.read(master, 4096).replace(b"\n", b"\r"))
                except OSError:
                    return
            data = console.read(65536)
            if data:
                os.write(master, data)

    t = threading.Thread(target=pump, daemon=True)
    t.start()
    events = []
    lk = linkmod.UsbLink(path, on_event=events.append, retry_interval=0.05)
    try:
        lk.start()
        assert lk.wait_connected(2)
        assert lk.request("GET", "/status", timeout=3)[1]["sys"]["usbapi"] == 1
        with pytest.raises(Exception) as err:
            transport.open_serial(path)
        assert linkmod.port_kind_error(err.value) == "busy"
        console.push("awaro> @LNS " + json.dumps(EVENT) + "\r\n")
        assert wait_for(lambda: any(e.get("fcnt") == 42 for e in events))
    finally:
        lk.stop()
        stop.set()
        t.join(1)
        os.close(master)
        os.close(slave)


# ---- one-shot inspection, port helpers ----------------------------------------

def test_inspect_port_usb_api():
    ports = Ports()
    box = FakeLns()
    box.config["wifi_mac"] = MAC
    ports.plug("/dev/ttyACM0", Console(box))
    res = linkmod.inspect_port("/dev/ttyACM0", opener=ports.opener)
    assert res["awaro"] and res["usbapi"] and res["mac"] == "AABBCCDDEEFF"
    assert res["lns"]["usb"] is True and res["status"]["sys"]["product"] == "Awaro LT"


def test_inspect_port_stream_only_and_not_awaro_and_busy():
    ports = Ports()
    box = FakeLns(fw="3.6.10")
    ports.plug("/dev/ttyACM0", Console(box, api=False))
    res = linkmod.inspect_port("/dev/ttyACM0", timeout=0.5, opener=ports.opener)
    assert res["awaro"] and not res["usbapi"] and res["mac"] == "AABBCCDDEEFF"
    assert res["info"]["fw"] == "3.6.10"
    ports.plug("/dev/ttyACM1", Console(box, silent=True))
    assert linkmod.inspect_port("/dev/ttyACM1", timeout=0.3,
                                opener=ports.opener) == {"awaro": False}
    ports.held.add("/dev/ttyACM0")
    res = linkmod.inspect_port("/dev/ttyACM0", opener=ports.opener)
    assert res["awaro"] is False and res["error_kind"] == "busy"


class PortInfo:
    def __init__(self, device, vid, pid, serial_number=None, product=None):
        self.device, self.vid, self.pid = device, vid, pid
        self.serial_number, self.product = serial_number, product


def test_port_helpers(monkeypatch):
    infos = [PortInfo("/dev/ttyACM0", 0x303A, 0x1001, MAC, "USB JTAG/serial debug unit"),
             PortInfo("/dev/ttyUSB0", 0x1A86, 0x7523, "1234"),
             PortInfo("/dev/ttyACM1", 0x303A, 0x1001, "11:22:33:44:55:66")]
    monkeypatch.setattr(linkmod, "_comports", lambda: infos)
    assert linkmod.normalize_mac("aa:bb:cc:dd:ee:ff") == "AABBCCDDEEFF"
    assert linkmod.normalize_mac("not a mac") is None
    assert linkmod.port_is_esp32_native("/dev/ttyACM0")
    assert not linkmod.port_is_esp32_native("/dev/ttyUSB0")       # CH340: never
    by_id = "/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_%s-if00" % MAC
    assert linkmod.port_is_esp32_native(by_id)                    # node in a container
    assert not linkmod.port_is_esp32_native("/dev/ttyS3")
    assert linkmod.port_serial_number(by_id) == MAC
    assert linkmod.find_port("AABBCCDDEEFF") == "/dev/ttyACM0"
    assert linkmod.find_port(MAC, exclude="/dev/ttyACM0") is None
    assert linkmod.find_port("1234") is None                      # not an ESP32 port
    assert linkmod.port_kind_error(OSError("Could not exclusively lock port")) == "busy"
    assert linkmod.port_kind_error(OSError("[Errno 13] Permission denied")) == "permission"
    assert linkmod.port_kind_error(FileNotFoundError("x")) == "missing"
