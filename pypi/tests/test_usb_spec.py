"""The CLI against the final USB API specification (firmware 3.7.0,
doc/USB_API.md): error codes, answer size, actions answered 500/503 after
they ran, characters that must travel encoded."""
import json

import pytest

from awaro import cli, transport, usbapi
from awaro.errors import Refused
from fakebox import FakeLns, FakeSerial, FakeTransport

KEY = "00112233445566778899AABBCCDDEEFF"


@pytest.fixture
def usb(monkeypatch):
    """A box on a fake serial port; returns (box, console)."""
    box = FakeLns()
    ser = FakeSerial(box, chunk=61)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    return box, ser


def run(*argv):
    return cli.main(list(argv))


def actions(box, name):
    return [q for m, path, q, b in box.log if isinstance(q, dict) and q.get("action") == name]


# ---- an action answered 500 or 503 may have run: read again, never replay --

@pytest.mark.parametrize("failure", [
    (503, {"err": "answer too large", "max": 32768}),
    (503, {"err": "not enough memory"}),
    (500, {"err": "answer cut"}),
])
def test_add_answered_503_after_running_is_checked_not_replayed(usb, capsys, failure):
    box, _ = usb
    box.fail_next = failure
    assert run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
               "--name", "p1") == 0
    c = capsys.readouterr()
    assert "reading the box again shows the change applied" in c.err
    assert "added (checked by reading the box again)" in c.out
    assert len(actions(box, "add_otaa")) == 1                     # never replayed


def test_action_not_run_is_reported_as_repeatable(usb, capsys):
    box, _ = usb
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "p")
    capsys.readouterr()
    box.fail_before = (503, {"err": "not enough memory"})
    assert run("lns", "COM7", "set-class", "p", "c") == 1
    err = capsys.readouterr().err
    assert "not enough memory" in err and "not applied, the command can be repeated" in err
    assert box.devices[0]["cls"] == "A"


@pytest.mark.parametrize("argv,check", [
    (["lns", "COM7", "rm", "p", "--yes"], lambda b: b.devices == []),
    (["lns", "COM7", "set-decoder", "p", "S31-LB"], lambda b: b.devices[0]["decoder"] == "S31-LB"),
    (["lns", "COM7", "mode", "forward"], lambda b: b.mode == "forward"),
    (["lns", "COM7", "hook", "add", "webhook", "https://e.example/x"], lambda b: len(b.hooks) == 1),
    (["lns", "COM7", "table", "set", "T1", "a:u8@0"], lambda b: b.codecs[0]["model"] == "T1"),
])
def test_changes_answered_500_are_checked(usb, capsys, argv, check):
    box, _ = usb
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "p")
    box.fail_next = (500, {"err": "answer cut"})
    assert run(*argv) == 0
    assert check(box)
    assert "change applied" in capsys.readouterr().err


def test_downlink_answered_503_is_seen_pending_or_not(usb, capsys):
    box, _ = usb
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "v")
    box.devices[0]["status"] = "joined"
    box.fail_next = (503, {"err": "answer too large", "max": 32768})
    box.devices[0]["pending"] = True             # what the box shows once queued
    assert run("lns", "COM7", "downlink", "v", "03FF") == 0
    assert len(actions(box, "downlink")) == 1


def test_action_without_trace_is_not_guessed(usb, capsys):
    box, _ = usb
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "p")
    run("lns", "COM7", "hook", "add", "webhook", "https://e.example/x")
    capsys.readouterr()
    box.fail_next = (503, {"err": "answer too large", "max": 32768})
    assert run("lns", "COM7", "hook", "test", "0", "--wait", "0") == 1
    err = capsys.readouterr().err
    assert "may have been applied" in err and "do not repeat it blindly" in err
    assert len(actions(box, "hook_test")) == 1


def test_wifi_answered_503_is_not_repeated(usb, capsys):
    box, _ = usb
    box.fail_next = (503, {"err": "answer too large", "max": 32768})
    assert run("wifi", "COM7", "--ssid", "Office", "--password", "officepw1", "--yes") == 1
    assert "look in 30 s with awaro wifi COM7" in capsys.readouterr().err
    assert len(box.resp) == 1


# ---- answer size --------------------------------------------------------------

@pytest.fixture
def small_usb(monkeypatch):
    """A board without PSRAM: answers up to 32 KB (here 4 KB to stay small)."""
    box = FakeLns()
    ser = FakeSerial(box, chunk=512, answer_max=4096)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    return box


def test_history_too_large_shows_the_newest_frames(small_usb, capsys):
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "h")
    run("lns", "COM7", "set-history", "h", "on")
    capsys.readouterr()
    assert run("lns", "COM7", "history", "h", "--json") == 0
    c = capsys.readouterr()
    assert "too large for the USB link of this box (4096 bytes at most)" in c.err
    assert len(json.loads(c.out)["entries"]) == (4096 - 512) // 400


def test_history_with_explicit_n_too_large_says_what_to_ask(small_usb, capsys):
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "h")
    run("lns", "COM7", "set-history", "h", "on")
    capsys.readouterr()
    assert run("lns", "COM7", "history", "h", "--n", "40") == 1
    assert "ask fewer frames, e.g. --n 8" in capsys.readouterr().err


def test_packets_too_large(small_usb, capsys):
    small_usb.packets = [dict(small_usb.packets[0], fcnt=i) for i in range(100)]
    assert run("lns", "COM7", "packets", "--n", "100") == 1
    err = capsys.readouterr().err
    assert "too large for the USB link" in err and "--n 50" in err


# ---- codes and messages -------------------------------------------------------

def test_messages_for_usb_codes(usb, capsys):
    assert run("api", "COM7", "GET", "/resp") == 1
    assert "405" in capsys.readouterr().err
    assert run("api", "COM7", "GET", "/lns/api?action=history&id=x&fmt=csv") == 1
    assert "fmt=csv is not line-safe, use fmt=json" in capsys.readouterr().err
    assert run("api", "COM7", "GET", "/fw?action=cfg&url=http://x/fw") == 1
    assert "url not allowed over USB" in capsys.readouterr().err


def test_status_message_414_and_unknown_id():
    t = FakeTransport(FakeLns(), kind="usb", target="COM7")
    msg = cli._status_message(t, 414, "/lns/api", {"err": "line too long", "max": 1023})
    assert msg == "request line too long for the USB API (1023 characters at most)"
    msg = cli._status_message(t, 400, "/status", {"err": "bad id"})
    assert "400" in msg and "bad id" in msg


def test_too_long_request_refused_before_sending(usb, capsys):
    box, ser = usb
    url = "https://" + "h" * 110 + ".io/"
    assert run("lns", "COM7", "hook", "add", "webhook", url, "--name", "n" * 23,
               "--header", "X-Api-Key: " + "k" * 50) == 0        # fits
    assert run("api", "COM7", "GET", "/lns/api?action=codec_set&model=M&spec=" +
               "t:u8@0" * 170, "--yes") == 2
    assert "shorten spec" in capsys.readouterr().err
    assert not any("codec_set" in line for line in ser.lines)


def test_quotes_and_backslash_arrive_intact(usb):
    box, ser = usb
    assert run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
               "--name", 'a"b\\c#d') == 0
    assert box.devices[0]["name"] == 'a"b\\c#d'
    sent = [line for line in ser.lines if "add_otaa" in line][0]
    assert '"' not in sent and "\\" not in sent and "#" not in sent


def test_raw_api_path_is_made_wire_safe(usb, capsys):
    box, ser = usb
    run("lns", "COM7", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
        "--name", "cellar probe")
    run("lns", "COM7", "set-history", "cellar probe", "on")
    capsys.readouterr()
    assert run("api", "COM7", "GET", "/lns/api?action=history&id=cellar probe&n=2") == 0
    assert json.loads(capsys.readouterr().out)["name"] == "cellar probe"
    assert any("id=cellar%20probe" in line for line in ser.lines)


def test_busy_is_retried(monkeypatch, capsys):
    ser = FakeSerial(FakeLns(), busy=3)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert run("status", "COM7", "--json") == 0


def test_maybe_applied_codes():
    assert usbapi.MAYBE_APPLIED == (500, 503)
    e = Refused("x", answer={"err": "answer too large", "max": 9}, status=503)
    assert cli._too_large(e) == 9
    assert cli._too_large(Refused("x", answer={"err": "not enough memory"}, status=503)) is None
