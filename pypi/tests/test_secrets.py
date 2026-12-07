"""Secrets (AppKey, session keys, passwords, tokens) never reach the output."""
import io
import json

import pytest

from awaro import cli, transport
from awaro.redact import redact, redact_obj
from fakebox import FakeLns, FakeSerial, FakeTransport

APPKEY = "00112233445566778899AABBCCDDEEFF"
NWK = "A1A2A3A4A5A6A7A8A9AAABACADAEAF00"
APPS = "B1B2B3B4B5B6B7B8B9BABBBCBDBEBF00"


def test_redact_query_form_json_and_header():
    text = ("> GET /lns/api?action=add_otaa&deveui=AABB&appkey=%s&name=x "
            "body wifi_ssid=Net&wifi_pswd=hunter22&wifi_pswd_clear=1 "
            '{"hpass":"tok","appskey":"%s","name":"n"} Authorization: Basic dXNlcjpw'
            % (APPKEY, APPS))
    out = redact(text)
    for secret in (APPKEY, APPS, "hunter22", "tok", "dXNlcjpw"):
        assert secret not in out
    assert "deveui=AABB" in out and "wifi_pswd_clear=1" in out and '"name":"n"' in out


def test_redact_keeps_empty_and_similar_keys():
    assert redact("wifi_pswd2=abc&wifi_pswd=") == "wifi_pswd2=***&wifi_pswd="
    assert redact("passport=1&hpass=x") == "passport=1&hpass=***"


def test_redact_obj_nested():
    d = {"config": {"wifi_pswd": "x", "wifi_pswd2": "", "ssid": "s"},
         "devices": [{"appkey": APPKEY, "id": "AA"}]}
    out = redact_obj(d)
    assert out["config"] == {"wifi_pswd": "***", "wifi_pswd2": "", "ssid": "s"}
    assert out["devices"][0] == {"appkey": "***", "id": "AA"}
    assert d["devices"][0]["appkey"] == APPKEY          # original untouched


@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    return b


def _all_output(capsys):
    c = capsys.readouterr()
    return c.out + c.err


def test_add_never_echoes_appkey(box, capsys):
    assert cli.main(["lns", "box", "add", "--deveui", "AABBCCDDEEFF0011",
                     "--appkey", APPKEY, "--json"]) == 0
    out = _all_output(capsys)
    assert APPKEY not in out and json.loads(out)["addrc"] == 1
    sent = box.log[-1][2]
    assert sent["appkey"] == APPKEY                     # it did reach the box


def test_bad_appkey_message_does_not_show_it(box, capsys):
    assert cli.main(["lns", "box", "add", "--deveui", "AABBCCDDEEFF0011",
                     "--appkey", APPKEY[:-1] + "Z"]) == 2
    err = capsys.readouterr().err
    assert "AppKey must be 32 hex digits (got 32 characters)" in err
    assert APPKEY[:-1] not in err


def test_abp_keys_from_stdin(box, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO(NWK + "\n"))
    assert cli.main(["lns", "box", "add-abp", "--devaddr", "01a30001", "--nwkskey", "-",
                     "--appskey", APPS, "--name", "abp1"]) == 0
    out = _all_output(capsys)
    assert NWK not in out and APPS not in out and "01A30001" in out
    assert box.log[-1][2]["nwkskey"] == NWK


def test_hook_token_and_password_not_echoed(box, capsys):
    assert cli.main(["lns", "box", "hook", "add", "tbgw", "mqtts://tb.example.com:8883",
                     "--token", "SECRETTOKEN123"]) == 0
    assert cli.main(["lns", "box", "hook", "add", "mqtt", "mqtt://10.0.0.2:1883",
                     "--user", "brokeruser", "--password", "brokerpw", "--json"]) == 0
    out = _all_output(capsys)
    assert "SECRETTOKEN123" not in out and "brokerpw" not in out


def test_wifi_password_not_echoed(box, capsys):
    assert cli.main(["wifi", "box", "--ssid", "Office", "--password", "officepw1",
                     "--yes"]) == 0
    out = _all_output(capsys)
    assert "officepw1" not in out and "Office" in out


def test_debug_trace_over_serial_masks_the_echoed_key(monkeypatch, capsys):
    ser = FakeSerial(FakeLns())
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert cli.main(["lns", "--port", "COM9", "add", "--deveui", "AABBCCDDEEFF0011",
                     "--appkey", APPKEY, "--debug"]) == 0
    out = _all_output(capsys)
    assert "appkey=***" in out                           # the trace and the echo, masked
    assert APPKEY not in out


def test_transport_error_message_masks_query(monkeypatch, capsys):
    class Boom:
        kind, target = "http", "box"

        def request(self, method, path, query=None, body=None, **k):
            raise transport.TransportError("failed on /lns/api?appkey=%s" % APPKEY)

        def reset(self):
            pass
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: Boom())
    assert cli.main(["lns", "box", "add", "--deveui", "AABBCCDDEEFF0011",
                     "--appkey", APPKEY]) == 3
    assert APPKEY not in _all_output(capsys)


def test_secret_from_stdin_drops_a_bom(box, capsys, monkeypatch):
    bom = bytes([0xEF, 0xBB, 0xBF]).decode("utf-8")
    monkeypatch.setattr("sys.stdin", io.StringIO(bom + APPKEY + "\r\n"))
    assert cli.main(["lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", "-"]) == 0
    assert box.log[-1][2]["appkey"] == APPKEY
