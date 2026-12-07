"""Verdict fields -> exit codes, through the real CLI and a fake box."""
import json

import pytest

from awaro import cli, verdicts
from fakebox import FakeLns, FakeTransport

KEY = "00112233445566778899AABBCCDDEEFF"


@pytest.mark.parametrize("field,code,ok,words", [
    ("addrc", 1, True, "added"),
    ("addrc", 0, True, "join again"),
    ("addrc", -1, False, "table is full"),
    ("addrc", -2, False, "error"),
    ("hkrc", 1, True, "added"),
    ("hkrc", 0, True, "replaced"),
    ("hkrc", -1, False, "5 integrations"),
    ("hkrc", -2, False, "without token"),
    ("dlrc", 0, True, "accepted"),
    ("dlrc", -1, False, "invalid input"),
    ("dlrc", -2, False, "not joined"),
    ("dlrc", -3, False, "51 bytes"),
    ("histrc", 1, True, "done"),
    ("histrc", 0, False, "not found"),
    ("histrc", -1, False, "invalid"),
    ("histrc", -2, False, "memory"),
])
def test_verdict_table(field, code, ok, words):
    got_ok, got_code, reason = verdicts.verdict({field: code}, field)
    assert (got_ok, got_code) == (ok, code) and words in reason


def test_missing_and_unknown_verdicts_fail():
    assert verdicts.verdict({"devices": []}, "addrc")[0] is False
    assert "899" in verdicts.verdict({}, "dlrc")[2]
    assert verdicts.verdict({"dlrc": 7}, "dlrc")[:2] == (False, 7)


def test_any_failure():
    assert verdicts.any_failure({"addrc": 1, "mode": "local"}) is None
    assert verdicts.any_failure({"hkrc": -1})[0] == "hkrc"
    assert verdicts.any_failure("text") is None


@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    b.transport = t
    return b


def run(*argv):
    return cli.main(list(argv))


def test_add_ok_then_replaced(box, capsys):
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
               "--name", "cellar", "--decoder", "lht65n") == 0
    out = capsys.readouterr().out
    assert "added: cellar AABBCCDDEEFF0011" in out and "decoder LHT65N" in out
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY) == 0
    assert "replaced" in capsys.readouterr().out


def test_add_refused_exit_1_with_reason(box, capsys, monkeypatch):
    monkeypatch.setattr(box, "lns", lambda q: box.state({"addrc": -1}))
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY) == 1
    assert "invalid field, or the sensor table is full" in capsys.readouterr().err


def test_add_without_verdict_fails(box, capsys, monkeypatch):
    monkeypatch.setattr(box, "lns", lambda q: box.state(None))
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY) == 1
    assert "no verdict" in capsys.readouterr().err


def test_firmware_before_3_6_5_without_verdict_checks_the_list(box, capsys, monkeypatch):
    real = box.lns

    def old_firmware(q):
        d = real(q)
        d.pop("addrc", None)
        d.pop("hkrc", None)
        return d
    monkeypatch.setattr(box, "lns", old_firmware)
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY) == 0
    assert run("lns", "box", "hook", "add", "webhook", "https://example.com/in") == 0
    assert capsys.readouterr().out.count("checked in the list") == 2


def test_json_prints_raw_answer_even_on_failure(box, capsys, monkeypatch):
    monkeypatch.setattr(box, "lns", lambda q: box.state({"addrc": -2}))
    assert run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
               "--json") == 1
    out = capsys.readouterr().out
    assert json.loads(out)["addrc"] == -2


def test_downlink_not_joined_exit_1(box, capsys):
    run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "v1")
    capsys.readouterr()
    assert run("lns", "box", "downlink", "v1", "03FF", "--fport", "5") == 1
    assert "not joined" in capsys.readouterr().err
    box.devices[0]["status"] = "joined"
    assert run("lns", "box", "dl", "v1", "03FF") == 0


def test_hook_add_refused_and_full(box, capsys):
    assert run("lns", "box", "hook", "add", "tbgw", "tb.example.com:1883") == 2   # no token
    for i in range(5):
        assert run("lns", "box", "hook", "add", "webhook", "https://h%d.example.com/x" % i) == 0
    assert run("lns", "box", "hook", "add", "webhook", "https://h9.example.com/x") == 1
    assert "no free slot" in capsys.readouterr().err


def test_set_history_not_enough_memory(box, capsys):
    run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "s")
    assert run("lns", "box", "set-history", "s", "on") == 0
    assert run("lns", "box", "set-history", "s", "1000") == 1
    assert "not enough memory" in capsys.readouterr().err


def test_codec_test_error_translated(box, capsys):
    assert run("lns", "box", "test", "Nope", "00D73C00") == 1
    assert "decode error: unknown decoder" in capsys.readouterr().err
    assert run("lns", "box", "test", "LHT65N", "00D73C00") == 0
    assert "temp" in capsys.readouterr().out


def test_set_decoder_unknown_name_refused_before_sending(box, capsys):
    run("lns", "box", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "s")
    sent = len(box.transport.calls)
    assert run("lns", "box", "set-decoder", "s", "LHT65") == 2
    assert "close: LHT65N" in capsys.readouterr().err
    assert len(box.transport.calls) == sent + 1            # only the state read
    assert run("lns", "box", "decoder", "s", "s31-lb") == 0
    assert box.devices[0]["decoder"] == "S31-LB"


def test_table_set_refused_is_detected(box, capsys):
    assert run("lns", "box", "table", "set", "MyProbe", "temp:i16@0/10#°C", "hum:u8@2") == 0
    assert box.codecs[0]["spec"] == "temp:i16@0/10#°C hum:u8@2"
    assert run("lns", "box", "table", "set", "Bad", "garbage") == 1
    assert "csetrc -3): invalid decode table, or no name" in capsys.readouterr().err
    box.v37 = False                     # no verdict: the list decides
    assert run("lns", "box", "table", "set", "Bad", "garbage") == 1
    assert "table refused" in capsys.readouterr().err


def test_hook_test_failing_exit_1(box, capsys):
    run("lns", "box", "hook", "add", "webhook", "https://fail.example.com/x", "--name", "w")
    assert run("lns", "box", "hook", "test", "w", "--wait", "0") == 1
    assert "connect refused" in capsys.readouterr().err


def test_history_unknown_sensor(box, capsys):
    assert run("lns", "box", "history", "ghost") == 1
    assert "unknown sensor" in capsys.readouterr().err


def test_mode_and_usb_checked(box, capsys):
    assert run("lns", "box", "mode", "forward") == 0 and box.mode == "forward"
    assert run("lns", "box", "usb", "off") == 0 and box.usb_stream is False
    with pytest.raises(SystemExit) as e:                    # argparse choices
        run("lns", "box", "mode", "nonsense")
    assert e.value.code == 2 and box.mode == "forward"
