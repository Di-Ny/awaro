"""Points raised while checking the CLI against the firmware: group filters,
secrets in the output, relay / external server / explicit mode, verdicts
announced for firmware 3.7.0."""
import json

import pytest

from awaro import cli, transport, verdicts
from awaro.redact import mask_url, redact, redact_obj
from fakebox import FakeLns, FakeSerial, FakeTransport

KEY = "00112233445566778899AABBCCDDEEFF"
TOKEN_URL = "https://api.datacake.co/integrations/api/0000fake-0000-0000/"


@pytest.fixture
def box(monkeypatch):
    b = FakeLns()
    t = FakeTransport(b)
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: t)
    b.transport = t
    return b


def run(*argv):
    return cli.main(list(argv))


# ---- group filter of an integration --------------------------------------------

@pytest.mark.parametrize("given,sent", [
    ("AC", "A,C"), ("A,C", "A,C"), ("a c", "A,C"), ("1,3", "A,C"), ("C;a", "C,A"),
    ("ACA", "A,C"), ("", ""), (None, ""), ("Z,26", "Z"),
])
def test_hook_groups_normalised(given, sent):
    assert cli.hook_groups(given) == sent


@pytest.mark.parametrize("bad", ["A1", "27", "0", "A-C", "ABCDEFGHIJKLMNOPQ"])
def test_hook_groups_refused(bad):
    with pytest.raises(cli.UsageError):
        cli.hook_groups(bad)


def test_hook_add_sends_the_comma_form_and_checks_it(box, capsys):
    assert run("lns", "h", "hook", "add", "webhook", "https://e.example/x",
               "--groups", "AC") == 0
    assert "hgroups=A,C" in box.transport.calls[-1][1]
    assert box.hooks[0]["groups"] == "A,C"


def test_hook_add_fails_when_the_box_keeps_another_filter(box, capsys, monkeypatch):
    box.v37 = False                     # 3.6.x stores the value as it comes
    real = box.lns

    def glued(q):                       # a box that would store "AC"
        if q.get("action") == "hook_add":
            q = dict(q, hgroups=q["hgroups"].replace(",", ""))
        return real(q)
    monkeypatch.setattr(box, "lns", glued)
    assert run("lns", "h", "hook", "add", "webhook", "https://e.example/x",
               "--groups", "A,C") == 1
    assert "stored the group filter 'AC' instead of 'A,C'" in capsys.readouterr().err


# ---- secrets in the output ------------------------------------------------------

def test_mask_url():
    assert mask_url(TOKEN_URL) == "https://api.datacake.co/***"
    assert mask_url("https://h.example/hook?token=abc") == "https://h.example/***"
    assert mask_url("mqtt://user:pw@192.0.2.10:1884") == "mqtt://***@192.0.2.10:1884"
    assert mask_url("mqtt://192.0.2.10:1884") == "mqtt://192.0.2.10:1884"
    assert mask_url("https://h.example/") == "https://h.example/"
    assert mask_url("tb.example.com:1883") == "tb.example.com:1883"


def test_redact_obj_hides_pairing_code_users_and_url_paths():
    state = {"matter": {"up": True, "code": "12345678901", "qr": "MT:Y.FAKE000000000000"},
             "hooks": [{"type": "mqtt", "user": "brokeruser", "url": "mqtt://10.0.0.2:1884"},
                       {"type": "webhook", "user": "", "url": TOKEN_URL}]}
    out = redact_obj(state)
    assert out["matter"] == {"up": True, "code": "***", "qr": "***"}
    assert out["hooks"][0]["user"] == "***" and out["hooks"][1]["user"] == ""
    assert out["hooks"][1]["url"] == "https://api.datacake.co/***"
    assert redact_obj(state, show_secrets=True) == state
    assert state["matter"]["code"] == "12345678901"                # original untouched
    nested = redact_obj({"result": state})                          # e.g. a CLI wrapper
    assert nested["result"]["matter"]["code"] == "***"


def test_redact_text_masks_hook_url_path():
    line = "> GET /lns/api?action=hook_add&htype=webhook&hurl=%s&hname=x" % TOKEN_URL
    out = redact(line)
    assert "0000fake" not in out and "hurl=https://api.datacake.co/***&hname=x" in out


def test_json_and_text_outputs_mask_unless_show_secrets(box, capsys):
    box.matter = {"up": True, "fabrics": 0, "eps": 1, "code": "12345678901",
                  "qr": "MT:Y.FAKE000000000000"}
    run("lns", "h", "hook", "add", "mqtt", "mqtt://10.0.0.2:1884", "--user", "brokeruser",
        "--password", "brokerpw")
    run("lns", "h", "hook", "add", "webhook", TOKEN_URL)
    capsys.readouterr()
    for argv in (["lns", "h", "--json"], ["lns", "h", "hooks", "--json"],
                 ["lns", "h", "hooks"], ["lns", "h"], ["api", "h", "GET", "/lns/api"]):
        assert run(*argv) == 0
        out = capsys.readouterr().out
        for secret in ("12345678901", "MT:Y.FAKE", "0000fake", '"brokeruser"', "brokerpw"):
            assert secret not in out, (argv, secret)
    assert run("lns", "h", "--json", "--show-secrets") == 0
    out = json.loads(capsys.readouterr().out)
    assert out["matter"]["code"] == "12345678901" and out["hooks"][1]["url"] == TOKEN_URL
    assert out["hooks"][0]["user"] == "brokeruser"


def test_hook_add_text_masks_the_url(box, capsys):
    assert run("lns", "h", "hook", "add", "webhook", TOKEN_URL) == 0
    out = capsys.readouterr().out
    assert "0000fake" not in out and "https://api.datacake.co/***" in out


def test_debug_trace_masks_hook_url(monkeypatch, capsys):
    ser = FakeSerial(FakeLns())
    monkeypatch.setattr(transport, "open_serial", lambda port, baud=115200, **k: ser)
    assert run("lns", "COM7", "hook", "add", "webhook", TOKEN_URL, "--token", "SECRET1",
               "--debug") == 0
    c = capsys.readouterr()
    assert "0000fake" not in c.out + c.err and "SECRET1" not in c.out + c.err


# ---- relay, external server, explicit mode --------------------------------------

def test_relay(box, capsys):
    assert run("lns", "h", "relay", "on") == 0 and box.relay is True
    out = capsys.readouterr().out
    assert "relay of undeclared sensors to the external server: on" in out
    assert run("lns", "h", "relay", "off", "--json") == 0
    assert json.loads(capsys.readouterr().out)["relay"] is False and box.relay is False


def test_mode_requires_an_explicit_value(box, capsys):
    with pytest.raises(SystemExit) as e:
        run("lns", "h", "mode")
    assert e.value.code == 2
    assert not [c for c in box.transport.calls if "action=mode" in c[1]]


def test_server_show(box, capsys):
    box.config.update(ns_host="eu1.cloud.thethings.network", ns_port="1700",
                      ns_host_2="", ns_port_2="")
    assert run("server", "h") == 0
    assert "server 1: eu1.cloud.thethings.network:1700" in capsys.readouterr().out


def test_server_change_needs_confirmation_and_sends_only_its_keys(box, capsys):
    assert run("server", "h", "--host", "eu1.cloud.thethings.network") == 2
    assert not box.resp and "--yes" in capsys.readouterr().err
    assert run("ns", "h", "--host", "lns.example.org:1701", "--host2", "backup.example.org",
               "--yes") == 0
    assert box.resp[-1] == {"ns_host": "lns.example.org", "ns_port": "1701",
                            "ns_host_2": "backup.example.org", "ns_port_2": "1700"}
    assert run("server", "h", "--no-host2", "--yes") == 0
    assert box.resp[-1] == {"ns_host_2": "", "ns_port_2": "", "cfg_loaded": "1"}


@pytest.mark.parametrize("value", ["", "a b", "h:0", "h:70000", "http://h/x"])
def test_server_bad_host(box, value):
    assert run("server", "h", "--host", value, "--yes") == 2
    assert not box.resp


# ---- verdicts announced for 3.7.0 ------------------------------------------------

def test_action_verdict_used_when_present_list_otherwise(box, capsys, monkeypatch):
    run("lns", "h", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey", KEY, "--name", "s")
    capsys.readouterr()
    monkeypatch.setattr(verdicts, "ACTION_VERDICTS",
                        {"set_class": ("xxrc", {1: (True, "done"), -1: (False, "bad id")})})
    real = box.lns
    monkeypatch.setattr(box, "lns", lambda q: dict(real(q), xxrc=-1)
                        if q.get("action") == "set_class" else real(q))
    assert run("lns", "h", "set-class", "s", "c") == 1        # the verdict wins
    assert "refused by the box (xxrc -1): bad id" in capsys.readouterr().err
    monkeypatch.setattr(box, "lns", real)                     # no verdict: the list decides
    assert run("lns", "h", "set-class", "s", "a") == 0


def test_verdict_names_are_those_of_the_firmware():
    # doc/USB_API.md of firmware 3.7.0, "API changes in 3.7.0"
    assert {a: f for a, (f, _) in verdicts.ACTION_VERDICTS.items()} == {
        "del": "delrc", "set_class": "clsrc", "set_decoder": "decrc",
        "codec_set": "csetrc", "codec_rm": "crmrc"}
    assert verdicts.action_verdict({"anything": 1}, "set_decoder") is None
    assert verdicts.action_verdict({"decrc": -2}, "set_decoder") == (False, -2,
                                                                      "unknown decoder")
    assert verdicts.action_verdict({"csetrc": 0}, "codec_set")[0] is True
    assert set(verdicts.TEST_ERRC) == {"nomem", "spec_too_long", "bad_payload",
                                       "bad_spec", "unknown_decoder"}


def test_codec_test_error_shows_errc_when_given(box, capsys, monkeypatch):
    real = box.lns
    monkeypatch.setattr(box, "lns", lambda q: dict(
        real(q), test={"err": "spec invalide", "errc": "bad_spec"})
        if q.get("action") == "codec_test" else real(q))
    assert run("lns", "h", "test", "--spec", "x", "00") == 1
    assert "decode error: invalid decode table (bad_spec)" in capsys.readouterr().err
