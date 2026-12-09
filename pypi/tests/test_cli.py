"""Command surface: argument splitting, targets, Wi-Fi traps, confirmations,
and a full run over the serial transport."""
import json

import pytest

from awaro import cli, transport
from awaro.errors import UsageError
from fakebox import FakeLns, FakeSerial, FakeTransport

KEY = "00112233445566778899AABBCCDDEEFF"
QR = ("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:OAABBCCDDEEFF:"
      "SYYWWNNNNNN:DEXAMPLE.ORG%3A444:PFOOBAR:CF756")


def split(tokens):
    parsers = cli._lns_parsers()
    value_opts = {o for p in set(parsers.values()) for a in p._actions
                  if a.option_strings and a.nargs != 0 for o in a.option_strings}
    return cli.split_lns_argv(tokens, parsers, value_opts)


@pytest.mark.parametrize("tokens,expected", [
    (["192.168.1.50"], (None, "192.168.1.50", [])),
    (["192.168.1.50", "adr", "off"], ("adr", "192.168.1.50", ["off"])),
    (["192.168.1.50", "test", "Milesight", "0175"], ("test", "192.168.1.50",
                                                     ["Milesight", "0175"])),
    (["192.168.1.50", "downlink", "v1", "03FF", "--fport", "5"],
     ("downlink", "192.168.1.50", ["v1", "03FF", "--fport", "5"])),
    (["--port", "COM7", "sensors", "--json"], ("sensors", None, ["--port", "COM7", "--json"])),
    (["COM7", "hook", "add", "webhook", "https://x"],
     ("hook-add", "COM7", ["webhook", "https://x"])),
    (["hook", "test", "2"], ("hook-test", None, ["2"])),
    (["h", "hook"], ("hooks", "h", [])),
    (["h", "table", "set", "M", "a:u8@0"], ("table-set", "h", ["M", "a:u8@0"])),
    (["--appkey", "-", "h", "add", "--qr", "LW:D0:x"],
     ("add", "h", ["--appkey", "-", "--qr", "LW:D0:x"])),
])
def test_split_lns_argv(tokens, expected):
    assert split(tokens) == expected


def test_split_unknown_command():
    with pytest.raises(UsageError, match="unknown lns command 'frobnicate'"):
        split(["192.168.1.50", "frobnicate"])


@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    b.transport = t
    return b


def test_add_from_qr(box, capsys):
    assert cli.main(["lns", "h", "add", "--qr", QR, "--appkey", KEY, "--name",
                     "cellar probe"]) == 0
    out = capsys.readouterr().out
    assert "checksum OK" in out
    q = box.log[-1][2]
    assert (q["deveui"], q["joineui"], q["name"]) == ("AABBCCDDEEFF0011", "1122334455667788",
                                                      "cellar probe")
    assert "name=cellar+probe" in box.transport.calls[-1][1]


def test_add_qr_conflict_and_bad_checksum(box, capsys):
    assert cli.main(["lns", "h", "add", "--qr", QR, "--deveui", "AABBCCDDEEFF0012",
                     "--appkey", KEY]) == 2
    assert cli.main(["lns", "h", "add", "--qr", QR[:-1] + "7", "--appkey", KEY]) == 1
    assert "checksum mismatch" in capsys.readouterr().err
    assert not box.log                                   # nothing sent


def test_add_requires_appkey(box, capsys):
    assert cli.main(["lns", "h", "add", "--qr", QR]) == 2
    assert "never in the QR code" in capsys.readouterr().err


def test_name_too_long_once_encoded(box, capsys):
    name = "température cave nord"           # 21 characters, 26 once URL-encoded
    assert len(name) <= 23 and len(transport.encode_value(name)) > 23
    assert cli.main(["lns", "h", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
                     "--name", name]) == 2
    assert "26 characters once URL-encoded, 23 at most" in capsys.readouterr().err
    assert not box.log


def test_table_spec_limit(box, capsys):
    spec = " ".join("f%d:u8@%d" % (i, i) for i in range(60))
    assert len(spec) > 511
    assert cli.main(["lns", "h", "table", "set", "Big", spec]) == 2
    assert "511 at most" in capsys.readouterr().err


def test_lns_query_stays_under_899(box):
    url = "https://" + "h" * 100 + ".io/"
    assert cli.main(["lns", "h", "hook", "add", "webhook", url, "--name", "n" * 23,
                     "--header", "X-Api-Key: " + "k" * 50]) == 0
    assert len(box.transport.calls[-1][1].split("?", 1)[1]) <= 899


# ---- destructive commands --------------------------------------------------

def test_destructive_needs_yes_without_terminal(box, capsys):
    cli.main(["lns", "h", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY,
              "--name", "s"])
    capsys.readouterr()
    for argv in (["lns", "h", "rm", "s"], ["lns", "h", "clear"], ["lns", "h", "hook", "clear"],
                 ["reboot", "h"], ["wifi", "h", "--ssid", "HomeNet"],
                 ["lns", "h", "table", "rm", "x"]):
        code = cli.main(argv)
        err = capsys.readouterr().err
        assert code in (1, 2), argv
        if code == 2:
            assert "--yes" in err
    assert len(box.devices) == 1 and not box.resp


def test_rm_and_clear_with_yes(box):
    for n in ("a", "b"):
        cli.main(["lns", "h", "add", "--deveui", "AABBCCDDEEFF001%s" % n.upper(),
                  "--appkey", KEY, "--name", n])
    assert cli.main(["lns", "h", "rm", "a", "--yes"]) == 0
    assert [x["name"] for x in box.devices] == ["b"]
    assert cli.main(["lns", "h", "clear", "-y"]) == 0 and box.devices == []


# ---- Wi-Fi traps (API reference, section 6) --------------------------------

def wifi(box, *argv):
    code = cli.main(["wifi", "h", "--yes"] + list(argv))
    return code, (box.resp[-1] if box.resp else None)


def test_wifi_same_ssid_keeps_password_by_leaving_it_out(box):
    code, body = wifi(box, "--ssid", "HomeNet")
    assert code == 0 and body == {"wifi_ssid": "HomeNet", "gw_wifi_mode": "station"}


def test_wifi_password_alone_sends_the_stored_ssid(box):
    code, body = wifi(box, "--password", "newpass123")
    assert code == 0
    assert body["wifi_ssid"] == "HomeNet" and body["wifi_pswd"] == "newpass123"


def test_wifi_new_ssid_needs_password_or_open(box, capsys):
    code, body = wifi(box, "--ssid", "Other")
    assert code == 2 and body is None
    code, body = wifi(box, "--ssid", "Cafe", "--open")
    assert body == {"wifi_ssid": "Cafe", "wifi_pswd": "", "wifi_pswd_clear": "1",
                    "gw_wifi_mode": "station"}


def test_wifi_never_sends_empty_password_without_ssid(box):
    for argv in (["--ssid", "HomeNet"], ["--password", "abcdefgh"], ["--mode", "ap"],
                 ["--backup-ssid", "Spare", "--backup-password", "sparepw12"],
                 ["--no-backup"], ["--forget"], ["--ssid", "Cafe", "--open"]):
        wifi(box, *argv)
    for body in box.resp:
        for pw, ssid in (("wifi_pswd", "wifi_ssid"), ("wifi_pswd2", "wifi_ssid2")):
            if pw in body and body[pw] == "":
                assert ssid in body, body


def test_wifi_forget_and_mode(box):
    assert wifi(box, "--forget")[1] == {"wifi_ssid": "", "cfg_loaded": "1"}
    assert wifi(box, "--mode", "ap")[1] == {"gw_wifi_mode": "soft_ap"}


def test_wifi_short_password_refused(box):
    assert wifi(box, "--ssid", "Office", "--password", "short")[0] == 2


def test_backup_over_usb_is_refused(box, capsys):
    box.transport.kind = "usb"
    assert cli.main(["backup", "COM7"]) == 2
    assert "needs the network" in capsys.readouterr().err


# ---- full run over the serial transport ------------------------------------

@pytest.fixture
def serial_box(monkeypatch):
    b = FakeLns()
    ser = FakeSerial(b, chunk=31)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    return b


def test_usb_end_to_end_status_add_packets(serial_box, capsys):
    assert cli.main(["status", "--port", "COM7"]) == 0
    assert "USB API    : yes" in capsys.readouterr().out
    assert cli.main(["lns", "COM7", "add", "--qr", QR, "--appkey", KEY, "--name", "p1",
                     "--decoder", "lht65n", "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["addrc"] == 1 and d["devices"][0]["decoder"] == "LHT65N"
    assert cli.main(["lns", "--port", "COM7", "packets", "--n", "5"]) == 0
    assert "temp=21.5°C" in capsys.readouterr().out
    assert cli.main(["wifi", "COM7", "--ssid", "Office", "--password", "officepw1",
                     "--yes"]) == 0
    assert serial_box.resp[-1]["wifi_ssid"] == "Office"


def test_usb_wifi_setup_waits_for_ip(serial_box, capsys, monkeypatch):
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    assert cli.main(["wifi", "COM7", "--ssid", "Office", "--password", "officepw1",
                     "--yes", "--wait", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["connected"] and out["ip"] == "192.168.1.50"
    assert out["changes"][0] == "main network 'Office' (new password)"


def test_usb_old_firmware_exit_5(monkeypatch, capsys):
    ser = FakeSerial(FakeLns(fw="3.6.10"), api=False)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert cli.main(["status", "COM7"]) == 5
    assert "3.7.0 or newer" in capsys.readouterr().err


def test_usb_route_not_allowed(serial_box, capsys):
    assert cli.main(["api", "--port", "COM7", "GET", "/lns/export"]) == 1
    assert "not allowed over USB" in capsys.readouterr().err


def test_restore_over_usb_says_network_before_reading_the_file(box, capsys, tmp_path):
    box.transport.kind = "usb"
    assert cli.main(["restore", "COM7", str(tmp_path / "missing.json")]) == 2
    assert "needs the network" in capsys.readouterr().err


def test_restore_bad_files(box, capsys, tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("", encoding="utf-8")
    assert cli.main(["restore", "h", str(empty), "--yes"]) == 2
    assert "not a JSON backup file" in capsys.readouterr().err
    assert cli.main(["restore", "h", str(tmp_path / "nope.json"), "--yes"]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_python_dash_m_awaro():
    import os
    import pathlib
    import subprocess
    import sys
    from awaro import __version__
    env = dict(os.environ, PYTHONPATH=str(pathlib.Path(__file__).parent.parent / "src"))
    p = subprocess.run([sys.executable, "-m", "awaro", "--version"], capture_output=True,
                       text=True, env=env)
    assert p.returncode == 0 and p.stdout.strip() == "awaro %s" % __version__
    p = subprocess.run([sys.executable, "-m", "awaro", "qr", "nope"], capture_output=True,
                       text=True, env=env)
    assert p.returncode == 2 and "QR code" in p.stderr


@pytest.mark.parametrize("error", [BrokenPipeError(32, "Broken pipe"),
                                   OSError(22, "Invalid argument")])   # Windows
def test_reader_gone_ends_quietly(monkeypatch, capsys, error):
    class Gone:
        encoding = "utf-8"

        def write(self, text):
            raise error

        def flush(self):
            raise error

        def fileno(self):
            raise ValueError("no descriptor")

        def isatty(self):
            return False
    monkeypatch.setattr("sys.stdout", Gone())
    assert cli.main(["qr", "AABBCCDDEEFF0011"]) == 0
    assert "Traceback" not in capsys.readouterr().err


def test_other_os_errors_are_not_swallowed(monkeypatch):
    monkeypatch.setattr(cli, "_main", lambda argv=None: (_ for _ in ()).throw(
        OSError(22, "a real error")))
    with pytest.raises(OSError):
        cli.main([])


def test_python_dash_m_with_the_pipe_closed():
    import os
    import pathlib
    import subprocess
    import sys
    env = dict(os.environ, PYTHONPATH=str(pathlib.Path(__file__).parent.parent / "src"))
    p = subprocess.Popen([sys.executable, "-m", "awaro", "lns", "--help"], env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    p.stdout.close()
    err = p.stderr.read().decode(errors="replace")
    p.wait()
    assert p.returncode == 0 and "Exception ignored" not in err
