import json

import pytest

from awaro import qr
from awaro.cli import main

OFFICIAL = ("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:OAABBCCDDEEFF:"
            "SYYWWNNNNNN:DEXAMPLE.ORG%3A444:PFOOBAR:CF756")


def test_crc16_modbus_check_value():
    # Catalogued check value of CRC-16/MODBUS for "123456789".
    assert qr.crc16_modbus(b"123456789") == 0x4B37


def test_official_example_checksum_covers_text_before_C():
    covered = OFFICIAL[:OFFICIAL.rindex(":C")]
    assert covered.endswith(":PFOOBAR")
    assert qr.crc16_modbus(covered.encode()) == 0xF756


def test_official_example_fields():
    info = qr.parse(OFFICIAL)
    assert info["joineui"] == "1122334455667788"
    assert info["deveui"] == "AABBCCDDEEFF0011"
    assert info["profile_id"] == "AABB1122"
    assert (info["vendor_id"], info["model_id"]) == ("AABB", "1122")
    assert info["owner_token"] == "AABBCCDDEEFF"
    assert info["serial"] == "YYWWNNNNNN"
    assert info["profile_server"] == "EXAMPLE.ORG:444"      # %3A decoded
    assert info["proprietary"] == "FOOBAR"
    assert info["checksum"] == {"present": True, "value": "F756", "computed": "F756",
                                "valid": True}


def test_checksum_leading_zeros_may_be_omitted():
    base = "LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122"
    crc = qr.crc16_modbus(base.encode())
    assert crc < 0x1000            # this sample has a leading zero
    info = qr.parse("%s:C%X" % (base, crc))
    assert info["checksum"]["valid"]
    assert info["checksum"]["value"] == "%04X" % crc


def test_checksum_mismatch_is_reported_not_raised():
    info = qr.parse(OFFICIAL[:-4] + "F757")
    assert info["checksum"]["present"] and not info["checksum"]["valid"]
    assert info["checksum"]["computed"] == "F756"


def test_minimal_code_without_checksum_lowercase_and_spaces():
    info = qr.parse("  lw:d0:1122334455667788:aabbccddeeff0011:aabb1122\n")
    assert info["deveui"] == "AABBCCDDEEFF0011"
    assert info["checksum"] == {"present": False}
    assert "serial" not in info


def test_unknown_field_kept_as_extra():
    info = qr.parse("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:Xfuture")
    assert info["extra"] == {"X": "future"}


@pytest.mark.parametrize("text,msg", [
    ("not a qr", "expected LW:D0"),
    ("LW:D1:1122334455667788:AABBCCDDEEFF0011:AABB1122", "version"),
    ("LW:D0:1122334455667788:AABBCCDDEEFF00:AABB1122", "DevEUI must be 16"),
    ("LW:D0:1122334455667788:AABBCCDDEEFF0011", "truncated"),
    ("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:CF756:SX", "last one"),
    ("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:S1:S2", "twice"),
    ("LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:CZZ", "checksum must be"),
])
def test_invalid_codes(text, msg):
    with pytest.raises(qr.QRError, match=msg):
        qr.parse(text)


def test_cli_qr_json(capsys):
    assert main(["qr", OFFICIAL, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["deveui"] == "AABBCCDDEEFF0011" and out["checksum"]["valid"]


def test_cli_qr_text_says_checksum_ok(capsys):
    assert main(["qr", OFFICIAL]) == 0
    assert "checksum    : OK (F756)" in capsys.readouterr().out


def test_cli_qr_mismatch_exit_1(capsys):
    assert main(["qr", OFFICIAL[:-4] + "F757"]) == 1
    captured = capsys.readouterr()
    assert "MISMATCH" in captured.out and "checksum mismatch" in captured.err


def test_cli_qr_garbage_exit_2(capsys):
    assert main(["qr", "hello"]) == 2


def test_dragino_qr_holds_the_deveui_only():
    info = qr.parse(" a840410000001234 ")
    assert info == {"format": "deveui", "deveui": "A840410000001234",
                    "checksum": {"present": False}}
    assert "JoinEUI and AppKey" in "\n".join(qr.describe(info))
    with pytest.raises(qr.QRError):
        qr.parse("A84041000000123")                    # 15 digits: neither form


def test_cli_qr_deveui_only(capsys):
    assert main(["qr", "A840410000001234", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["format"] == "deveui"


def test_add_with_a_deveui_only_qr(monkeypatch, capsys):
    from awaro import cli
    from fakebox import FakeLns, FakeTransport
    box = FakeLns()
    monkeypatch.setattr(cli, "make_transport", lambda *a, **k: FakeTransport(box))
    assert main(["lns", "h", "add", "--qr", "A840410000001234"]) == 2
    assert "JoinEUI and AppKey are still needed" in capsys.readouterr().err
    assert main(["lns", "h", "add", "--qr", "A840410000001234", "--appkey",
                 "00112233445566778899AABBCCDDEEFF", "--name", "zz-dragino"]) == 0
    out = capsys.readouterr().out
    assert "DevEUI A840410000001234 only" in out and "accepts any JoinEUI" in out
    assert box.log[-1][2]["deveui"] == "A840410000001234"
    assert box.log[-1][2]["joineui"] == ""
