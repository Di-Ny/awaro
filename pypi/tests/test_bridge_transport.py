"""Third transport: a box held on USB by a lorawan2mqtt bridge, reached through
the MQTT broker (bridge/request/api -> bridge/response/api)."""
import json

import pytest

from awaro import cli, transport
from fakebox import FakeLns

KEY = "00112233445566778899AABBCCDDEEFF"


class Broker:
    def __init__(self):
        self.retained = {}
        self.subs = []                    # (client, topic)
        self.down = False

    def publish(self, topic, payload, retain):
        if retain:
            self.retained[topic] = payload
        for client, t in list(self.subs):
            if t == topic:
                client.deliver(topic, payload)


class Msg:
    def __init__(self, topic, payload):
        self.topic, self.payload = topic, payload.encode()


class Client:
    def __init__(self, broker):
        self.broker = broker
        self.on_message = None
        self.auth = None
        self.tls = False

    def username_pw_set(self, user, password):
        self.auth = (user, password)

    def tls_set(self):
        self.tls = True

    def connect(self, host, port, keepalive):
        if self.broker.down:
            raise OSError("connection refused")
        self.addr = (host, port)

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        self.broker.subs = [s for s in self.broker.subs if s[0] is not self]

    def subscribe(self, topic, qos=0):
        self.broker.subs.append((self, topic))
        if topic in self.broker.retained:
            self.deliver(topic, self.broker.retained[topic])

    def publish(self, topic, payload, qos=0, retain=False):
        self.broker.publish(topic, payload, retain)

    def deliver(self, topic, payload):
        if self.on_message:
            self.on_message(self, None, Msg(topic, payload))


class FakeBridge(Client):
    """lorawan2mqtt in front of a FakeLns: relay mode lns."""

    def __init__(self, broker, box, mode="lns", usbapi=True, silent=False):
        super().__init__(broker)
        self.box, self.silent, self.requests = box, silent, []
        box.usb = True
        broker.publish("lorawan2mqtt/bridge/status", "online", True)
        broker.publish("lorawan2mqtt/bridge/info", json.dumps(
            {"version": "0.0.3", "relay": mode, "box": {"usbapi": usbapi}}), True)
        self.on_message = self.handle
        self.subscribe("lorawan2mqtt/bridge/request/api")

    def handle(self, client, userdata, msg):
        req = json.loads(msg.payload)
        self.requests.append(req)
        if self.silent:
            return
        if req["method"] == "POST" and req["path"] in ("/reboot", "/resp"):
            out = {"transaction": req["transaction"], "status": "error", "code": 403,
                   "data": None, "error": "%s %s is a system route: start the bridge with "
                   "--relay all to relay it" % (req["method"], req["path"])}
        else:
            code, data = self.box.handle(req["method"], req["path"], req.get("body"))
            out = {"transaction": req["transaction"], "status": "ok" if code == 200
                   else "error", "code": code, "data": data}
        self.publish("lorawan2mqtt/bridge/response/api", json.dumps(out))


@pytest.fixture
def broker(monkeypatch):
    b = Broker()

    def make(target, port=None, auth=None, timeout=None, baud=None, debug=None):
        return transport.BridgeTransport(target, timeout=timeout or 2, debug=debug,
                                         client_factory=lambda: Client(b))
    monkeypatch.setattr(cli, "make_transport", make)
    monkeypatch.setenv("AWARO_MQTT_PASS", "brokerpw")
    return b


def run(*argv):
    return cli.main(list(argv))


def test_make_transport_routes_mqtt_targets():
    t = transport.make_transport("mqtt://user@192.0.2.10:1884")
    assert t.kind == "bridge" and t.target == "mqtt://192.0.2.10:1884"
    assert (t.host, t.port, t.user, t.base) == ("192.0.2.10", 1884, "user", "lorawan2mqtt")
    t = transport.make_transport("mqtts://broker.example/l2m")
    assert (t.port, t.tls, t.base) == (8883, True, "l2m")


def test_password_never_in_the_address():
    with pytest.raises(cli.UsageError, match="AWARO_MQTT_PASS"):
        transport.make_transport("mqtt://user:secret@192.0.2.10:1884")


def test_status_and_lns_through_the_bridge(broker, capsys):
    bridge = FakeBridge(broker, FakeLns())
    assert run("status", "mqtt://user@broker:1884") == 0
    assert "USB API    : yes" in capsys.readouterr().out
    assert run("lns", "mqtt://user@broker:1884", "add", "--deveui", "AABBCCDDEEFF0011",
               "--appkey", KEY, "--name", "zz-test-1", "--json") == 0
    out = capsys.readouterr().out
    assert json.loads(out)["addrc"] == 1 and KEY not in out
    assert run("lns", "mqtt://user@broker:1884", "rm", "zz-test-1", "--yes") == 0
    assert bridge.box.devices == []
    assert bridge.requests[0]["method"] == "GET" and bridge.requests[0]["path"] == "/status"


def test_broker_password_from_env_or_file(broker, tmp_path, monkeypatch):
    FakeBridge(broker, FakeLns())
    t = transport.BridgeTransport("mqtt://user@b", client_factory=lambda: Client(broker))
    t.request("GET", "/status")
    assert t.client.auth == ("user", "brokerpw")
    f = tmp_path / "pw"
    f.write_bytes(bytes([0xEF, 0xBB, 0xBF]) + b"frompath\n")
    monkeypatch.setenv("AWARO_MQTT_PASS_FILE", str(f))
    t = transport.BridgeTransport("mqtt://user@b", client_factory=lambda: Client(broker))
    t.request("GET", "/status")
    assert t.client.auth == ("user", "frompath")


def test_no_bridge_offline_bridge_unreachable_broker(broker, capsys):
    assert run("status", "mqtt://broker") == 3
    assert "no lorawan2mqtt bridge" in capsys.readouterr().err
    broker.retained["lorawan2mqtt/bridge/status"] = "offline"
    broker.retained["lorawan2mqtt/bridge/info"] = "{}"
    assert run("status", "mqtt://broker") == 3
    assert "offline" in capsys.readouterr().err
    broker.down = True
    assert run("status", "mqtt://broker") == 3
    assert "broker unreachable" in capsys.readouterr().err


def test_relay_off_and_box_without_usb_api(broker, capsys):
    FakeBridge(broker, FakeLns(), mode="off")
    assert run("status", "mqtt://broker") == 2
    assert "--relay off" in capsys.readouterr().err
    broker.retained["lorawan2mqtt/bridge/info"] = json.dumps(
        {"relay": "lns", "box": {"usbapi": False}})
    assert run("status", "mqtt://broker") == 5


def test_system_route_refused_by_the_bridge(broker, capsys):
    FakeBridge(broker, FakeLns())
    assert run("reboot", "mqtt://broker", "--yes") == 1
    err = capsys.readouterr().err
    assert "refused by the bridge (403)" in err and "--relay all" in err


def test_network_only_commands(broker, capsys):
    FakeBridge(broker, FakeLns())
    assert run("backup", "mqtt://broker") == 2
    assert "through the bridge" in capsys.readouterr().err


def test_silent_bridge_times_out(broker, capsys):
    FakeBridge(broker, FakeLns(), silent=True)
    assert run("status", "mqtt://broker", "--timeout", "0.2") == 3
    assert "no answer from the bridge" in capsys.readouterr().err


def test_too_long_request_refused_before_publishing(broker, capsys):
    bridge = FakeBridge(broker, FakeLns())
    assert run("api", "mqtt://broker", "GET", "/lns/api?spec=" + "a" * 1100) == 2
    assert bridge.requests == []


def test_debug_trace_masks_the_key(broker, capsys):
    FakeBridge(broker, FakeLns())
    assert run("lns", "mqtt://broker", "add", "--deveui", "AABBCCDDEEFF0011", "--appkey",
               KEY, "--debug") == 0
    c = capsys.readouterr()
    assert "appkey=***" in c.err and KEY not in c.out + c.err
