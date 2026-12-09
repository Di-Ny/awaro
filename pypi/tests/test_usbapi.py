"""Serial framing against a mock that speaks the USB API contract."""
import pytest

from awaro import transport, usbapi
from awaro.errors import FirmwareTooOld, TransportError, UsageError
from fakebox import FakeLns, FakeSerial, SocketBox


# ---- pure framing ---------------------------------------------------------

def test_build_request_examples_of_the_contract():
    assert usbapi.build_request("1", "GET", "/status") == "api 1 GET /status"
    assert usbapi.build_request("4", "post", "/resp", "wifi_ssid=MyWifi&wifi_pswd=x") == \
        "api 4 POST /resp wifi_ssid=MyWifi&wifi_pswd=x"


@pytest.mark.parametrize("rid,method,target,body", [
    ("toolong12", "GET", "/status", None),      # id over 8 characters
    ("a-b", "GET", "/status", None),            # id outside [A-Za-z0-9]
    ("1", "PUT", "/status", None),
    ("1", "GET", "/status x", None),            # space in the path
    ("1", "GET", "status", None),
    ("1", "GET", "/resp", "a=1"),               # body needs POST
    ("1", "POST", "/resp", "a b"),
])
def test_build_request_refuses(rid, method, target, body):
    with pytest.raises(ValueError):
        usbapi.build_request(rid, method, target, body)


def test_build_request_line_limit_is_1023_without_cr():
    head = "api 1 GET /lns/api?spec="
    ok = head + "a" * (1023 - len(head))
    assert usbapi.build_request("1", "GET", ok[len("api 1 GET "):]) == ok
    assert len(usbapi.encode_line(ok)) == 1024
    with pytest.raises(usbapi.LineTooLong, match=r"1024 characters, 1023 at most; "
                                                 r"shorten spec \(1000 characters"):
        usbapi.build_request("1", "GET", ok[len("api 1 GET "):] + "a")


@pytest.mark.parametrize("char", ['"', "\\", "#", "'", " ", "é"])
def test_build_request_refuses_raw_unsafe_characters(char):
    with pytest.raises(ValueError):
        usbapi.build_request("1", "GET", "/lns/api?name=a%sb" % char)


def test_values_encode_quotes_backslash_hash():
    assert transport.encode_value('a"b\\c#d\'e f+g') == "a%22b%5Cc%23d%27e+f%2Bg"
    assert usbapi.wire_safe('/lns/api?id=cellar probe&x="1"') == \
        "/lns/api?id=cellar%20probe&x=%221%22"
    assert usbapi.wire_safe("/a?b=%C3%A9") == "/a?b=%C3%A9"           # kept as is


def test_answer_with_unknown_id_belongs_to_the_request_in_flight():
    class Box:
        def __init__(self):
            self.out = b""

        def write(self, data):
            self.out += b'@API - 400 {"err":"bad id"}\n'

        def read(self, n):
            data, self.out = self.out, b""
            return data
    assert usbapi.exchange(Box(), "api 1 GET /status", "1", 1) == (400, '{"err":"bad id"}')


def test_empty_body_with_trailing_space():
    assert usbapi.parse_answer("@API 5 200 ", "5") == (200, "")
    status, body = _transport(FakeSerial(FakeLns())).request("POST", "/identify")
    assert (status, body) == (200, "")


def test_parse_answer_marker_anywhere_and_exact_id():
    line = usbapi.clean("\x1b[0;32mawaro> \x1b[0m@API 7 200 {\"a\":1}\r")
    assert usbapi.parse_answer(line, "7") == (200, '{"a":1}')
    assert usbapi.parse_answer("@API 12 200 {}", "1") is None       # id 12 is not id 1
    assert usbapi.parse_answer("api 7 GET /status", "7") is None     # the echo
    assert usbapi.parse_answer("@API 7 200", "7") == (200, "")        # empty body
    assert usbapi.parse_answer("@API 7 abc {}", "7") is None


def test_line_splitter_chunks_crlf_and_colours():
    sp = usbapi.LineSplitter()
    assert sp.feed(b"\x1b[0;33mW (12) x: hel") == []
    assert sp.feed(b"lo\x1b[0m\r\n@API 1 2") == ["W (12) x: hello"]
    assert sp.feed(b"00 {}\r\n") == ["@API 1 200 {}"]


def test_decode_body_tolerates_trailing_noise():
    assert usbapi.decode_body('{"ok":true}awaro> ') == {"ok": True}
    assert usbapi.decode_body("<html>x</html>") == "<html>x</html>"
    assert usbapi.decode_body("") == ""


def test_no_decision_on_version_numbers():
    import inspect
    from awaro import cli
    for mod in (usbapi, transport, cli):
        src = inspect.getsource(mod)
        assert "has_usbapi" not in src and "version_tuple" not in src


# ---- exchange on a noisy console ------------------------------------------

def test_exchange_through_echo_prompt_logs_and_lns_lines():
    ser = FakeSerial(FakeLns(), chunk=5)
    noise = []
    status, body = usbapi.exchange(ser, "api ab12 GET /status", "ab12", 2, noise=noise.append)
    assert status == 200 and usbapi.decode_body(body)["sys"]["fw"] == "3.7.0"
    assert "api ab12 GET /status" in noise                    # the echo was skipped
    assert any(n.startswith("@LNS ") for n in noise)
    assert not any("\x1b" in n for n in noise)                # colours removed


def test_exchange_long_answer_in_small_chunks():
    box = FakeLns()
    box.packets = [dict(box.packets[0], fcnt=i) for i in range(200)]   # ~40 KB line
    ser = FakeSerial(box, chunk=97)
    status, body = usbapi.exchange(ser, "api 9 GET /lns/api?pn=200", "9", 5)
    assert status == 200 and len(body) > 30000
    assert len(usbapi.decode_body(body)["packets"]) == 200


def test_exchange_old_firmware_unrecognized():
    ser = FakeSerial(FakeLns(fw="3.6.10"), api=False)
    assert usbapi.exchange(ser, "api 1 GET /status", "1", 2) == (None, "unrecognized")


def test_exchange_timeout_on_silent_port():
    ser = FakeSerial(FakeLns(), silent=True)
    assert usbapi.exchange(ser, "api 1 GET /status", "1", 0.2) == (None, "timeout")


def test_probe_new_old_and_nothing():
    assert usbapi.probe(FakeSerial(FakeLns()))["usbapi"] is True
    old = usbapi.probe(FakeSerial(FakeLns(fw="3.6.10"), api=False))
    assert old["usbapi"] is False and old["info"]["fw"] == "3.6.10"
    assert usbapi.probe(FakeSerial(FakeLns(), silent=True), timeout=0.2) is None


# ---- SerialTransport ------------------------------------------------------

def _transport(ser, timeout=2.0):
    return transport.SerialTransport("COM99", opener=lambda port, baud: ser, timeout=timeout)


def test_transport_get_with_encoded_query():
    box = FakeLns()
    ser = FakeSerial(box)
    t = _transport(ser)
    status, d = t.request("GET", "/lns/api", [("action", "codec_test"), ("model", "LHT65N"),
                                              ("data", "00D73C00"), ("fport", 2)])
    assert status == 200 and d["test"]["fields"]["temp"]["v"] == 21.5
    assert ser.lines[0] == ""                                  # CR sent at open
    assert ser.lines[1].startswith("api ") and " GET /lns/api?action=codec_test" in ser.lines[1]


def test_transport_post_body_and_spaces_encoded():
    box = FakeLns()
    ser = FakeSerial(box)
    status, _ = _transport(ser).request("POST", "/resp", body=[("wifi_ssid", "My Wifi+5G"),
                                                                ("gw_wifi_mode", "station")])
    assert status == 200
    assert ser.lines[-1].endswith(" POST /resp wifi_ssid=My+Wifi%2B5G&gw_wifi_mode=station")
    assert box.resp[-1]["wifi_ssid"] == "My Wifi+5G"


def test_transport_retries_when_busy():
    ser = FakeSerial(FakeLns(), busy=2)
    status, d = _transport(ser).request("GET", "/status")
    assert status == 200
    assert sum(1 for line in ser.lines if line.startswith("api ")) == 3
    ids = {line.split()[1] for line in ser.lines if line.startswith("api ")}
    assert len(ids) == 3                                       # a fresh id per try


@pytest.mark.parametrize("method,path,query,status,err", [
    ("GET", "/lns/export", None, 403, "route not allowed over USB"),
    ("GET", "/lns/api", [("action", "history"), ("id", "x"), ("fmt", "csv")], 403,
     "fmt=csv is not line-safe, use fmt=json"),
    ("GET", "/fw", [("action", "cfg"), ("url", "http://x/fw")], 403,
     "url not allowed over USB"),
    ("GET", "/resp", None, 405, "method not allowed"),
    ("GET", "/nope", None, 404, "unknown route"),
])
def test_transport_returns_usb_layer_status(method, path, query, status, err):
    got, d = _transport(FakeSerial(FakeLns())).request(method, path, query)
    assert (got, d["err"]) == (status, err)


def test_transport_refuses_too_long_before_sending():
    ser = FakeSerial(FakeLns())
    t = _transport(ser)
    with pytest.raises(UsageError, match=r"shorten spec \(1100 characters once encoded\)"):
        t.request("GET", "/lns/api", [("action", "codec_test"), ("spec", "x" * 1100)])
    assert ser.lines == []                                   # nothing sent, port not opened


def test_too_long_hint_never_shows_values():
    hint = usbapi.too_long_hint("/lns/api?appkey=%s&name=n" % ("A" * 32), "wifi_pswd=" + "p" * 60)
    assert hint.startswith("wifi_pswd (60") and "AAAA" not in hint and "ppp" not in hint


def test_port_coming_back_under_another_name(monkeypatch):
    class P:
        def __init__(self, device, vid=0x303A, pid=0x1001):
            self.device, self.serial_number = device, "020000A1B2C3"
            self.vid, self.pid, self.product = vid, pid, "USB JTAG/serial debug unit"
    ports = [P("COM22")]
    monkeypatch.setattr(transport, "_comports", lambda: ports)
    box = FakeLns()

    def opener(port, baud):
        if port not in [p.device for p in ports]:
            raise OSError("could not open port %r: FileNotFoundError" % port)
        return FakeSerial(box)
    t = transport.SerialTransport("COM22", opener=opener, timeout=2)
    assert t.request("GET", "/status")[0] == 200 and t.usb_serial == "020000A1B2C3"
    t.reset()                                                # the box restarts...
    ports[:] = [P("COM23")]                                  # ...and comes back as COM23
    assert t.request("GET", "/status")[0] == 200 and t.target == "COM23"
    t.reset()                       # a CH340 with the same serial is never taken
    ports[:] = [P("COM30", 0x1A86, 0x7523)]
    with pytest.raises(TransportError, match="cannot open COM23"):
        t.request("GET", "/status")


def test_transport_old_firmware_names_minimum_version():
    with pytest.raises(FirmwareTooOld, match=r"firmware 3\.6\.10.*3\.7\.0 or newer"):
        _transport(FakeSerial(FakeLns(fw="3.6.10"), api=False)).request("GET", "/status")


def test_transport_silent_port():
    with pytest.raises(TransportError, match="no answer on COM99"):
        _transport(FakeSerial(FakeLns(), silent=True), timeout=0.3).request("GET", "/status")


def test_transport_line_too_long_is_a_usage_error():
    with pytest.raises(UsageError, match="too long"):
        _transport(FakeSerial(FakeLns())).request("GET", "/lns/api", {"spec": "x" * 1100})


def test_transport_port_busy(monkeypatch):
    monkeypatch.setattr(transport.os, "name", "nt")

    def opener(port, baud):
        raise OSError("could not open port 'COM99': PermissionError(13, 'Access is denied.')")
    t = transport.SerialTransport("COM99", opener=opener)
    with pytest.raises(TransportError, match="in use by another program"):
        t.request("GET", "/status")


def test_transport_permission_denied_on_linux(monkeypatch):
    monkeypatch.setattr(transport.os, "name", "posix")

    def opener(port, baud):
        raise OSError("[Errno 13] could not open port /dev/ttyACM0: Permission denied")
    with pytest.raises(TransportError, match="dialout group"):
        transport.SerialTransport("/dev/ttyACM0", opener=opener).request("GET", "/status")


def test_probe_port_reports_old_firmware():
    res = transport.probe_port("COM99", opener=lambda p, b: FakeSerial(FakeLns(fw="3.6.10"),
                                                                       api=False))
    assert res["awaro"] and not res["usbapi"] and res["fw"] == "3.6.10"


def test_make_transport_picks_serial_for_ports():
    assert transport.make_transport("COM7").kind == "usb"
    assert transport.make_transport("/dev/ttyACM0").kind == "usb"
    assert transport.make_transport(None, port="/dev/cu.usbmodem1").kind == "usb"
    assert transport.make_transport("awaro-A1B2C3.local").kind == "http"
    assert transport.make_transport("http://192.168.1.50/").target == "192.168.1.50"
    with pytest.raises(UsageError):
        transport.make_transport(None)
    with pytest.raises(UsageError):
        transport.make_transport("192.168.1.50", port="COM7")


# ---- real pyserial path: socket:// URL ------------------------------------

def test_open_serial_and_request_over_socket_url():
    box = FakeLns()
    srv = SocketBox(FakeSerial(box, chunk=4096))
    try:
        t = transport.SerialTransport("socket://127.0.0.1:%d" % srv.port, timeout=3)
        status, d = t.request("GET", "/lns/api", {"pn": 5})
        assert status == 200 and d["mode"] == "local"
        status, d = t.request("GET", "/status")
        assert d["sys"]["usbapi"] == 1
        t.close()
    finally:
        srv.close()


class _RecPort:
    def __init__(self):
        self.dtr = self.rts = True
        self.dsrdtr = False
        self.exclusive = None
        self.opened = False

    def open(self):
        self.opened = True


@pytest.mark.parametrize("osname,port", [("posix", "/dev/ttyACM0"), ("nt", "COM7")])
def test_open_serial_locks_linux_ports(monkeypatch, osname, port):
    import serial
    rec = _RecPort()
    monkeypatch.setattr(serial, "serial_for_url", lambda p, do_not_open: rec)
    monkeypatch.setattr(transport.os, "name", osname)
    assert transport.open_serial(port) is rec and rec.opened
    assert (rec.dtr, rec.rts, rec.dsrdtr) == (False, False, False)
    assert rec.exclusive is (True if osname == "posix" else None)


def test_port_locked_by_another_program_is_reported_busy():
    def opener(port, baud):
        raise OSError(11, "Could not exclusively lock port /dev/ttyACM0: "
                          "[Errno 11] Resource temporarily unavailable")
    with pytest.raises(TransportError, match="in use by another program"):
        transport.SerialTransport("/dev/ttyACM0", opener=opener).request("GET", "/status")


def test_reads_what_is_waiting_instead_of_fixed_blocks():
    class Port(FakeSerial):
        asked = []

        @property
        def in_waiting(self):
            return len(self.out)

        def read(self, n=1):
            Port.asked.append(n)
            return super().read(n)
    ser = Port(FakeLns(), chunk=1 << 20)
    status, _ = usbapi.exchange(ser, "api 7 GET /status", "7", 2)
    assert status == 200 and 4096 not in Port.asked and max(Port.asked) > 1


@pytest.mark.parametrize("text", [
    "could not open port 'COM15': PermissionError(13, 'Accès refusé.', None, 5)",
    "could not open port 'COM15': PermissionError(13, 'Zugriff verweigert', None, 5)",
    "could not open port 'COM15': PermissionError(13, 'Access is denied.', None, 5)",
])
def test_windows_port_in_use_whatever_the_language(monkeypatch, text):
    monkeypatch.setattr(transport.os, "name", "nt")

    def opener(port, baud):
        raise OSError(text)
    with pytest.raises(TransportError) as e:
        transport.SerialTransport("COM15", opener=opener).request("GET", "/status")
    assert "in use by another program" in str(e.value) and "dialout" not in str(e.value)
