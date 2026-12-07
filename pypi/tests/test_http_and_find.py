"""HTTP transport against a local server, and discovery of USB ports."""
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from awaro import cli, transport
from awaro.errors import AuthError, TransportError
from fakebox import FakeLns, FakeSerial


class _Handler(BaseHTTPRequestHandler):
    box = None
    password = None          # "user:pass" when the box has a web password
    seen = []

    def log_message(self, *a):
        pass

    def _serve(self, method):
        if self.password:
            want = "Basic " + base64.b64encode(self.password.encode()).decode()
            if self.headers.get("Authorization") != want:
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm=""')
                self.end_headers()
                return
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n).decode() if n else None
        self.seen.append((method, self.path, body, self.headers.get("Content-Type")))
        status, obj = self.box.handle(method, self.path, body)
        data = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._serve("GET")

    def do_POST(self):
        self._serve("POST")


@pytest.fixture
def http_box():
    _Handler.box, _Handler.password, _Handler.seen = FakeLns(fw="3.6.10"), None, []
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield "127.0.0.1:%d" % srv.server_address[1], _Handler
    srv.shutdown()
    srv.server_close()


def test_http_get_and_post(http_box):
    host, h = http_box
    t = transport.HttpTransport(host)
    status, d = t.request("GET", "/lns/api", [("action", "codec_set"), ("model", "My T"),
                                              ("spec", "t:i16@0/10+2#°C")])
    assert status == 200 and d["codecs"] == [{"model": "My T", "spec": "t:i16@0/10+2#°C"}]
    assert "spec=t:i16@0/10%2B2%23%C2%B0C" in h.seen[-1][1]     # '+' and '#' encoded
    status, _ = t.request("POST", "/resp", body={"wifi_ssid": "A B"})
    assert status == 200 and h.seen[-1][2] == "wifi_ssid=A+B"
    assert h.seen[-1][3] == "application/x-www-form-urlencoded"


def test_http_password(http_box, capsys):
    host, h = http_box
    h.password = "admin:s3cret"
    with pytest.raises(AuthError, match="-a user:password"):
        transport.HttpTransport(host).request("GET", "/status")
    assert transport.HttpTransport(host, auth="admin:s3cret").request("GET", "/status")[0] == 200
    assert cli.main(["status", host]) == 4
    assert cli.main(["status", host, "-a", "admin:wrong"]) == 4
    assert "refused the web password" in capsys.readouterr().err
    assert cli.main(["status", host, "-a", "admin:s3cret"]) == 0


def test_http_error_status_returned(http_box):
    host, _ = http_box
    status, d = transport.HttpTransport(host).request("GET", "/nope")
    assert status == 404 and d == {"err": "not found"}


def test_http_unreachable():
    with pytest.raises(TransportError, match="unreachable"):
        transport.HttpTransport("127.0.0.1:9", timeout=1).request("GET", "/status")


def test_cli_over_http_history_csv(http_box, capsys):
    host, h = http_box
    key = "00112233445566778899AABBCCDDEEFF"
    assert cli.main(["lns", host, "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", key,
                     "--name", "s1"]) == 0
    assert cli.main(["lns", host, "set-history", "s1", "on"]) == 0
    capsys.readouterr()
    assert cli.main(["lns", host, "history", "s1", "--csv"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "ts_utc,type,fcnt,fport,rssi_dbm,snr_db,sf,len,payload_hex,decoded"
    assert out[1].startswith("2026-12-06T10:15:00Z,up,50,2,-80") and len(out) == 51


# ---- discovery ------------------------------------------------------------

class _Port:
    def __init__(self, device, vid, pid, product=None, serial=None):
        self.device, self.vid, self.pid, self.description = device, vid, pid, "x"
        self.product, self.serial_number = product, serial


def test_candidate_ports_only_esp32_native_is_safe(monkeypatch):
    from serial.tools import list_ports
    monkeypatch.setattr(list_ports, "comports", lambda: [
        _Port("COM22", 0x303A, 0x1001, "USB JTAG/serial debug unit"),
        _Port("COM23", 0x303A, 0x1001),                     # Windows: no product string
        _Port("COM24", 0x303A, 0x4001, "TinyUSB CDC"),
        _Port("COM3", 0x0403, 0x6001), _Port("COM5", 0x1A86, 0x7523),
        _Port("COM46", None, None), _Port("/dev/ttyUSB1", 0x10C4, 0xEA60, "Sonoff Zigbee")])
    got = [(p.device, kind, safe) for p, kind, safe in transport.candidate_ports()]
    assert got == [("COM22", "ESP32-S3 USB", True), ("COM23", "ESP32-S3 USB", True),
                   ("COM24", "Espressif USB", False), ("COM5", "CH340", False),
                   ("/dev/ttyUSB1", "CP210x", False)]


@pytest.fixture
def ports(monkeypatch):
    """COM22 = an Awaro LT (3.7.0), COM5 = a CH340 that could be a Zigbee
    dongle (here an old Awaro). Records which ports get written to."""
    consoles = {"COM22": FakeSerial(FakeLns()),
                "COM5": FakeSerial(FakeLns(fw="3.6.10"), api=False),
                "COM9": FakeSerial(FakeLns())}
    probed = []
    monkeypatch.setattr(cli, "candidate_ports", lambda: [
        (_Port("COM22", 0x303A, 0x1001), "ESP32-S3 USB", True),
        (_Port("COM5", 0x1A86, 0x7523), "CH340", False)])

    def probe(dev, **k):
        probed.append(dev)
        return transport.probe_port(dev, opener=lambda p, b: consoles[p])
    monkeypatch.setattr(cli, "probe_port", probe)
    return probed


def test_find_writes_only_to_esp32_native_ports(ports, capsys):
    assert cli.main(["find", "--no-net", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert ports == ["COM22"]                                 # COM5 never written to
    assert found[0] == {"transport": "usb", "target": "COM22", "chip": "ESP32-S3 USB",
                        "description": "x", "probe": True, "awaro": True, "usbapi": True,
                        "fw": "3.7.0", "hw": "awaro_ltm", "product": "Awaro LT"}
    assert found[1]["probe"] is False and found[1]["awaro"] is None
    assert "Zigbee and Z-Wave" in found[1]["reason"] and "--port COM5" in found[1]["reason"]
    assert cli.main(["find", "--no-net"]) == 0
    assert "not probed: a CH340 chip" in capsys.readouterr().out


def test_find_probes_a_port_named_explicitly(ports, capsys):
    assert cli.main(["find", "--no-net", "--json", "--port", "COM5", "--port", "COM9"]) == 0
    found = {b["target"]: b for b in json.loads(capsys.readouterr().out)}
    assert ports == ["COM22", "COM5", "COM9"]
    assert found["COM5"]["awaro"] and not found["COM5"]["usbapi"]
    assert found["COM5"]["fw"] == "3.6.10" and found["COM9"]["usbapi"]


def test_find_probe_all(ports, capsys):
    assert cli.main(["find", "--no-net", "--probe-all"]) == 0
    assert ports == ["COM22", "COM5"]
    assert "stream only (USB API needs 3.7.0+)" in capsys.readouterr().out


def test_stable_name_found_through_by_id_links(monkeypatch):
    links = {"/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_02:00:00:D4:E5:F6-if00":
             "/dev/ttyACM0", "/dev/serial/by-id/usb-ITead_Sonoff_Zigbee-if00": "/dev/ttyUSB0"}
    monkeypatch.setattr(transport.os, "listdir", lambda d: [k.rsplit("/", 1)[1] for k in links])
    monkeypatch.setattr(transport.os.path, "join", lambda a, b: a + "/" + b)
    monkeypatch.setattr(transport.os.path, "realpath", lambda p: links.get(p, p))
    assert transport.stable_name("/dev/ttyACM0").endswith("02:00:00:D4:E5:F6-if00")
    assert transport.stable_name("/dev/ttyACM1") is None


def test_stable_name_absent_elsewhere():
    assert transport.stable_name("COM7", by_id="Z:/no/such/dir") is None


def test_old_firmware_message_gives_the_known_ip():
    from awaro.errors import FirmwareTooOld
    t = transport.SerialTransport("COM9", opener=lambda p, b: FakeSerial(
        FakeLns(fw="3.6.10"), api=False), timeout=1)
    with pytest.raises(FirmwareTooOld, match=r"awaro update 192\.168\.1\.50 --install latest\), "
                                             r"use its IP address \(192\.168\.1\.50\)"):
        t.request("GET", "/status")
