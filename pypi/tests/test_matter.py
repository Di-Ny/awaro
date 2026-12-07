"""lns matter: the Matter bridge option of firmware 3.7.0 (in development, off
by default, applied at the next restart), over the three transports."""
import json

import pytest

from awaro import cli, transport
from fakebox import FakeLns, FakeSerial, FakeTransport

RUNNING = {"up": True, "enabled": True, "restart": False, "epmax": 14, "fabrics": 1,
           "eps": 3, "qr": "MT:Y.FAKE000000000000", "code": "12345678901"}
STOPPED = {"up": False, "enabled": False, "restart": False, "epmax": 14}


@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    b.transport = t
    return b


def run(*argv):
    return cli.main(list(argv))


def test_show_running_bridge_hides_the_pairing_code(box, capsys):
    box.matter = dict(RUNNING)
    assert run("lns", "h", "matter") == 0
    out = capsys.readouterr().out
    assert "on, running, 3 of 14 sensor(s) exposed, 1 controller(s) paired (in development)" \
        in out
    assert "12345678901" not in out and "MT:" not in out
    assert run("lns", "h", "matter", "--json") == 0
    m = json.loads(capsys.readouterr().out)["matter"]
    assert m["code"] == "***" and m["qr"] == "***" and m["epmax"] == 14


def test_overview_shows_matter(box, capsys):
    box.matter = dict(STOPPED)
    assert run("lns", "h") == 0
    assert "Matter     : off, not running, 14 sensors at most (in development)" in \
        capsys.readouterr().out


def test_switch_on_applies_at_next_restart_without_restarting(box, capsys):
    box.matter = dict(STOPPED)
    assert run("lns", "h", "matter", "on") == 0
    out = capsys.readouterr().out
    assert "Matter bridge on: saved: applies at the next restart of the box" in out
    assert "does not restart by itself" in out and "RESTART PENDING" in out
    assert not [c for c in box.transport.calls if "/reboot" in c[1]]
    assert run("lns", "h", "matter", "on") == 0            # mtrc 0: already so
    assert "already so" in capsys.readouterr().out
    assert run("lns", "h", "matter", "off") == 0 and box.matter["restart"] is False


def test_firmware_without_bridge(box, capsys):
    assert run("lns", "h", "matter") == 0
    assert "no Matter bridge in the firmware" in capsys.readouterr().out
    assert run("lns", "h", "matter", "on") == 1
    assert "(mtrc -2): this firmware has no Matter bridge" in capsys.readouterr().err


def test_firmware_before_370(box, capsys):
    box.v37 = False
    box.matter = {"up": True, "fabrics": 0, "eps": 1, "qr": "x", "code": "y"}
    assert run("lns", "h", "matter") == 0
    assert "has no Matter option: the bridge is always on" in capsys.readouterr().out
    assert run("lns", "h", "matter", "off") == 5
    assert "3.7.0 or newer" in capsys.readouterr().err
    box.matter = None
    assert run("lns", "h", "matter", "on") == 1


def test_bad_value_refused_by_argparse(box):
    with pytest.raises(SystemExit):
        run("lns", "h", "matter", "maybe")


def test_over_usb(monkeypatch, capsys):
    b = FakeLns()
    b.matter = dict(STOPPED)
    ser = FakeSerial(b)
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert run("lns", "COM7", "matter", "on") == 0
    assert b.matter["enabled"] is True
    assert any("action=matter&v=on" in line for line in ser.lines)


def test_through_the_bridge(monkeypatch, capsys):
    from test_bridge_transport import Broker, Client, FakeBridge
    broker = Broker()
    b = FakeLns()
    b.matter = dict(STOPPED)
    FakeBridge(broker, b)
    monkeypatch.setattr(cli, "make_transport", lambda target, **k: transport.BridgeTransport(
        target, timeout=2, client_factory=lambda: Client(broker)))
    assert run("lns", "mqtt://broker", "matter", "on") == 0
    assert b.matter["enabled"] is True
