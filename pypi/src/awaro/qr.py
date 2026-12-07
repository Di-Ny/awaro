"""LoRaWAN device identification QR codes (LoRa Alliance TR005 / TS018).

    LW:D0:<JoinEUI>:<DevEUI>:<ProfileID>[:O<owner token>][:S<serial>]
         [:D<profile server>][:P<proprietary>][:C<checksum>]

The checksum is the CRC-16/MODBUS of the text before ":C", written in hex,
leading zeros may be omitted. The AppKey is never in this QR code.

Some vendors (Dragino) print a QR code holding the DevEUI alone: 16 hex
digits. It is accepted too; JoinEUI and AppKey then come from the label.
"""
import re
import urllib.parse

_HEX = re.compile(r"^[0-9A-Fa-f]+$")

# Optional fields: one-letter tag -> name in the result.
TAGS = {"O": "owner_token", "S": "serial", "D": "profile_server",
        "P": "proprietary"}


class QRError(ValueError):
    pass


def crc16_modbus(data):
    """CRC-16/MODBUS: polynomial 0x8005 reflected, init 0xFFFF, no final XOR."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc


def _hex_field(value, digits, name):
    if len(value) != digits or not _HEX.match(value):
        raise QRError("%s must be %d hex digits, got %r" % (name, digits, value))
    return value.upper()


def parse(text):
    """Decode a TS018 string. Returns a dict; raises QRError when the text is
    not a valid LoRaWAN QR code. A wrong checksum does not raise: read
    result["checksum"]["valid"]."""
    s = (text or "").strip()
    if re.fullmatch(r"[0-9A-Fa-f]{16}", s):
        return {"format": "deveui", "deveui": s.upper(), "checksum": {"present": False}}
    if not s.upper().startswith("LW:"):
        raise QRError("not a LoRaWAN QR code: expected LW:D0:... (TS018), or a DevEUI "
                      "alone (16 hex digits)")
    parts = s.split(":")
    if len(parts) < 5:
        raise QRError("truncated QR code: expected "
                      "LW:D0:<JoinEUI>:<DevEUI>:<ProfileID>")
    if parts[1].upper() != "D0":
        raise QRError("unsupported QR code version %r (only D0 is defined)" % parts[1])
    out = {
        "format": "ts018",
        "joineui": _hex_field(parts[2], 16, "JoinEUI"),
        "deveui": _hex_field(parts[3], 16, "DevEUI"),
        "profile_id": _hex_field(parts[4], 8, "ProfileID"),
    }
    out["vendor_id"], out["model_id"] = out["profile_id"][:4], out["profile_id"][4:]
    extra = {}
    checksum = {"present": False}
    ext = parts[5:]
    if ext and ext[-1] == "":          # tolerate one trailing colon
        ext = ext[:-1]
    for i, field in enumerate(ext):
        if not field:
            raise QRError("empty field after the ProfileID")
        tag, value = field[0].upper(), field[1:]
        if tag == "C":
            if i != len(ext) - 1:
                raise QRError("the checksum field (C) must be the last one")
            if not 1 <= len(value) <= 4 or not _HEX.match(value):
                raise QRError("checksum must be 1 to 4 hex digits, got %r" % value)
            covered = s[:s.rindex(":" + field)]
            computed = crc16_modbus(covered.encode("utf-8"))
            given = int(value, 16)
            checksum = {"present": True, "value": "%04X" % given,
                        "computed": "%04X" % computed, "valid": given == computed}
            continue
        name = TAGS.get(tag)
        if name is None:
            extra[tag] = value
            continue
        if name in out:
            raise QRError("field %s appears twice" % tag)
        out[name] = urllib.parse.unquote(value)
    if extra:
        out["extra"] = extra
    out["checksum"] = checksum
    return out


def describe(info):
    """Readable lines for a parsed QR code."""
    if info.get("format") == "deveui":
        return ["DevEUI      : %s" % info["deveui"],
                "this QR code holds the DevEUI only (Dragino and others): JoinEUI and "
                "AppKey are on the label or the card in the sensor box"]
    lines = [
        "DevEUI      : %s" % info["deveui"],
        "JoinEUI     : %s" % info["joineui"],
        "ProfileID   : %s (vendor %s, model %s)" % (info["profile_id"],
                                                   info["vendor_id"], info["model_id"]),
    ]
    for key, label in (("serial", "serial"), ("owner_token", "owner token"),
                       ("profile_server", "server (D)"),
                       ("proprietary", "proprietary")):
        if key in info:
            lines.append("%-12s: %s" % (label, info[key]))
    for tag, value in sorted((info.get("extra") or {}).items()):
        lines.append("field %-6s: %s" % (tag, value))
    c = info["checksum"]
    if not c["present"]:
        lines.append("checksum    : absent (not verified)")
    elif c["valid"]:
        lines.append("checksum    : OK (%s)" % c["value"])
    else:
        lines.append("checksum    : MISMATCH (QR says %s, computed %s): the text is "
                     "damaged or mistyped" % (c["value"], c["computed"]))
    lines.append("AppKey      : not in the QR code (label, or card in the sensor box)")
    return lines
