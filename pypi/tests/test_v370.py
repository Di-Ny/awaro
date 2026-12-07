"""Firmware 3.7.0: the USB API is recognised by its answers (never by the
version number), the new verdicts, test.errc and hooks[].conn."""
import json

import pytest

from awaro import cli, transport
from fakebox import FakeLns, FakeSerial, FakeTransport

KEY = "00112233445566778899AABBCCDDEEFF"


def run(*argv):
    return cli.main(list(argv))


# ---- the version number decides nothing ----------------------------------------

def test_test_image_numbered_below_370_has_the_usb_api(monkeypatch, capsys):
    ser = FakeSerial(FakeLns(fw="3.6.99.2"))
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert run("status", "COM7", "--json") == 0
    assert json.loads(capsys.readouterr().out)["sys"]["fw"] == "3.6.99.2"
    res = transport.probe_port("COM7", opener=lambda p, b: FakeSerial(FakeLns(fw="3.6.99.2")))
    assert res["usbapi"] is True and res["fw"] == "3.6.99.2"


def test_box_numbered_above_370_without_the_usb_api(monkeypatch, capsys):
    ser = FakeSerial(FakeLns(fw="3.7.5"), api=False)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert run("status", "COM7") == 5
    assert "has no USB API" in capsys.readouterr().err
    res = transport.probe_port("COM7", opener=lambda p, b: FakeSerial(FakeLns(fw="3.7.5"),
                                                                       api=False))
    assert res["awaro"] and res["usbapi"] is False


def test_network_find_trusts_sys_usbapi_only(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_local_net", lambda: "192.0.2")
    def probe(ip, timeout=1.0):
        if ip == "192.0.2.5":
            return ip, {"sys": {"fw": "3.6.99.2", "hw": "awaro_ltm", "usbapi": 1}}
        if ip == "192.0.2.6":
            return ip, {"sys": {"fw": "3.8.0", "hw": "v2"}}       # no sys.usbapi
        return ip, None
    monkeypatch.setattr(cli, "_probe", probe)
    assert run("find", "--no-usb", "--json") == 0
    found = {b["target"]: b["usbapi"] for b in json.loads(capsys.readouterr().out)}
    assert found == {"192.0.2.5": True, "192.0.2.6": False}


# ---- verdicts of 3.7.0 ----------------------------------------------------------

@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    b.transport = t
    run("lns", "h", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "s")
    return b


def test_set_decoder_unknown_answered_decrc(box, capsys, monkeypatch):
    # the CLI checks names first; force the call through to see the verdict
    monkeypatch.setattr(cli, "_canonical_decoder", lambda state, name: name)
    assert run("lns", "h", "set-decoder", "s", "Nope") == 1
    assert "(decrc -2): unknown decoder" in capsys.readouterr().err


def test_rm_answered_delrc(box, capsys, monkeypatch):
    real = box.lns
    monkeypatch.setattr(box, "lns", lambda q: dict(real(q), delrc=0)
                        if q.get("action") == "del" else real(q))
    assert run("lns", "h", "rm", "s", "--yes") == 1
    assert "(delrc 0): sensor not found" in capsys.readouterr().err


def test_table_full_answered_csetrc(box, capsys):
    for i in range(8):
        assert run("lns", "h", "table", "set", "T%d" % i, "a:u8@0") == 0
    assert run("lns", "h", "table", "set", "T9", "a:u8@0") == 1
    assert "(csetrc -1): 8 tables already" in capsys.readouterr().err
    assert run("lns", "h", "table", "set", "T0", "b:u8@1") == 0      # replaced
    assert run("lns", "h", "table", "rm", "T0", "--yes") == 0


def test_codec_test_errc(box, capsys):
    assert run("lns", "h", "test", "Nope", "00") == 1
    assert "decode error: unknown decoder (unknown_decoder)" in capsys.readouterr().err


# ---- hooks[].conn ------------------------------------------------------------------

def test_hook_add_reports_the_broker_connection(box, capsys, monkeypatch):
    slept = []
    monkeypatch.setattr(cli.time, "sleep", slept.append)
    assert run("lns", "h", "hook", "add", "ha", "mqtt://10.0.0.2:1883") == 0
    assert "connected to its broker" in capsys.readouterr().out
    assert slept == []                                  # no blind wait
    assert run("lns", "h", "hooks") == 0
    assert "  connected" in capsys.readouterr().out


def test_hook_add_not_connected_fails(box, capsys, monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert run("lns", "h", "hook", "add", "mqtt", "mqtt://fail.example:1883",
               "--wait", "2") == 1
    err = capsys.readouterr().err
    assert "not connected to its broker after 2 s" in err and "hook rm 0" in err
    assert len(box.hooks) == 1                          # stays declared, as said


def test_hook_add_on_older_firmware_waits_then_reports(box, capsys, monkeypatch):
    box.v37 = False
    slept = []
    monkeypatch.setattr(cli.time, "sleep", slept.append)
    assert run("lns", "h", "hook", "add", "ha", "mqtt://10.0.0.2:1883") == 0
    assert slept == [5]
    assert "does not report the connection" in capsys.readouterr().out


def test_webhook_does_not_wait(box, capsys, monkeypatch):
    slept = []
    monkeypatch.setattr(cli.time, "sleep", slept.append)
    assert run("lns", "h", "hook", "add", "webhook", "https://e.example/x") == 0
    assert slept == []


def test_mode_only_local_or_forward(box):
    with pytest.raises(SystemExit):
        run("lns", "h", "mode", "both")
    assert run("lns", "h", "mode", "forward") == 0 and box.mode == "forward"


def test_raw_api_exit_code_uses_the_new_verdicts(box, capsys):
    from awaro import verdicts
    assert verdicts.any_failure({"csetrc": -4}) == ("csetrc", -4, "decode table too long "
                                                    "(511 characters max)")
    assert verdicts.any_failure({"crmrc": 1}) is None
    assert verdicts.any_failure({"test": {"err": "x", "errc": "bad_payload"}})[0] == "test.errc"
    assert run("api", "h", "GET", "/lns/api?action=codec_set&model=cayenne&spec=a:u8@0") == 1
    assert "(csetrc -2): reserved name" in capsys.readouterr().err


def test_reboot_wait_until_back(monkeypatch, capsys):
    box = FakeLns()
    tr = FakeTransport(box, kind="usb", target="COM7")
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: tr)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert run("reboot", "COM7", "--yes", "--wait", "30") == 0
    out = capsys.readouterr().out
    assert "back after" in out and "firmware 3.7.0" in out and "on COM7" in out
