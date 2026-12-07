"""One shape for sensor events: USB stream, webhook body, packets[] entry."""
import pytest

from awaro import events


def test_identity_rule_of_the_firmware():
    assert events.sensor_ident("aabbccddeeff0011", "01A30001") == "AABBCCDDEEFF0011"
    assert events.sensor_ident("0000000000000000", "01a30001") == "01A30001"   # ABP
    assert events.sensor_ident("", "01A30001") == "01A30001"
    assert events.sensor_ident("0000000000000000", "") is None
    assert events.sensor_ident("xyz", None) is None


@pytest.mark.parametrize("name,unit,cls", [
    ("temp", "°C", "temperature"), ("t", "C", "temperature"),
    ("hum", "%", "humidity"), ("bat", "%", "battery"), ("Battery", "%", "battery"),
    ("bat", "V", "voltage"), ("vbat", "mV", "voltage"), ("p", "hPa", "pressure"),
    ("p", "Pa", "pressure"), ("lux", "lx", "illuminance"), ("rssi", "dBm", "signal_strength"),
    ("i", "mA", "current"), ("w", "W", "power"), ("e", "kWh", "energy"),
    ("co2", "ppm", "carbon_dioxide"), ("d", "mm", None), ("x", "", None),
])
def test_device_class_mirrors_the_firmware(name, unit, cls):
    assert events.ha_device_class(name, unit) == cls


def test_stream_line_glued_to_the_prompt():
    line = ('\x1b[0;32mawaro> \x1b[0m@LNS {"type":"up","ts":1765000000,'
            '"deveui":"AABBCCDDEEFF0011","name":"cellar","group":1,"addr":"01A30001",'
            '"fport":2,"fcnt":42,"len":4,"data":"00D73C00","rssi":-87,"snr":9.5,"sf":7,'
            '"fields":{"temp":{"v":21.5,"u":"°C","c":"temperature"},"bat":{"v":95,"u":"%"},'
            '"x":{"v":null,"u":""}}}')
    obj = events.parse_lns_line(line)
    up = events.uplink_from_stream(obj)
    assert up.ident == "AABBCCDDEEFF0011" and up.fcnt == 42 and up.snr == 9.5
    assert up.fields["temp"] == events.Field(21.5, "°C", "temperature")
    assert up.fields["bat"].device_class == "battery"          # derived when absent
    assert up.fields["x"].value is None
    assert events.parse_lns_line("awaro> help") is None
    assert events.parse_lns_line("@LNS {broken") is None


def test_stream_abp_sensor_is_named_by_its_devaddr():
    up = events.uplink_from_stream({"type": "join", "deveui": "0000000000000000",
                                    "addr": "26011BDA", "fport": -1})
    assert up.ident == "26011BDA" and up.type == "join" and not up.fields
    assert events.uplink_from_stream({"type": "down", "deveui": "AABBCCDDEEFF0011"}) is None


def test_webhook_body_units_learned_separately():
    body = {"type": "up", "ts": 1786289142, "deveui": "AABBCCDDEEFF0011", "name": "probe",
            "group": 1, "decoder": "S31-LB", "addr": "01000001", "fport": 2, "fcnt": 4,
            "len": 11, "data": "0E4400000000800116022A", "rssi": -47, "snr": 9.2, "sf": 7,
            "decoded": {"bat": 3.652, "temp": 27.8, "hum": 55.4, "txt": "x",
                        "nested": {"a": 1, "b": [1, 2]}, "flag": True}}
    up = events.uplink_from_webhook(body)
    assert up.units_known is False and up.decoder == "S31-LB"
    assert set(up.fields) == {"bat", "temp", "hum", "nested_a", "flag"}
    assert up.fields["flag"].value == 1.0
    up = events.uplink_from_webhook(body, units={"bat": "V", "temp": "°C", "hum": "%",
                                                 "nested_a": "", "flag": ""})
    assert up.units_known and up.fields["temp"].device_class == "temperature"
    assert up.fields["bat"].device_class == "voltage"
    assert events.uplink_from_webhook({"type": "test", "deveui": "0" * 16}) is None


def test_dec_text_of_packets():
    f = events.parse_dec_text("temp=21.5 °C  hum=30 %  bat=3.652 V  door=1  n=nan")
    assert f["temp"] == events.Field(21.5, "°C", "temperature")
    assert f["hum"].value == 30 and isinstance(f["hum"].value, int)
    assert f["door"] == events.Field(1, "", None) and f["n"].value is None
    assert events.parse_dec_text("⚠ LHT65N : trame non reconnue (port 5, 7 o)") == {}
    assert events.parse_dec_text("commandes MAC (port 0, 3 o)") == {}
    assert events.parse_dec_text(None) == {}


def test_packet_matched_to_its_sensor():
    dev = {"type": "otaa", "id": "AABBCCDDEEFF0011", "name": "cellar", "decoder": "LHT65N",
           "addr": "01A30001"}
    pkt = {"ts": 1796594441, "type": "up", "label": "cellar", "addr": "01A30001",
           "group": 1, "fcnt": 42, "fport": 2, "hex": "00D73C00", "rssi": -87, "sf": 7,
           "ms": 12, "dec": "temp=21.5 °C"}
    up = events.uplink_from_packet(pkt, dev)
    assert up.ident == "AABBCCDDEEFF0011" and up.source == "poll" and up.snr is None
    assert up.fields["temp"].value == 21.5
    abp = {"type": "abp", "id": "26011BDA", "name": "old", "decoder": ""}
    assert events.uplink_from_packet(dict(pkt, addr="26011BDA"), abp).ident == "26011BDA"
    assert events.uplink_from_packet(dict(pkt, type="down"), dev) is None
    assert events.uplink_from_packet(pkt, None) is None
    assert events.device_ident(abp) == "26011BDA"
    assert events.device_ident(dev) == "AABBCCDDEEFF0011"
