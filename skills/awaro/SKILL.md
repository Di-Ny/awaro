---
name: awaro
description: Install, configure and troubleshoot an Awaro LoRaWAN gateway (made by FURGO, built-in LoRaWAN network server) with the `awaro` command-line tool. Covers finding the box on the network or USB, its Wi-Fi, declaring LoRaWAN sensors from their label or QR code (DevEUI, JoinEUI, AppKey), choosing or writing a payload decoder, connecting it to Home Assistant (the Awaro integration, by USB or network, or MQTT discovery), Domoticz, ThingsBoard, an MQTT broker, Node-RED, a webhook, TTN or ChirpStack (Matter as an option in development), downlinks, backups, firmware updates, and a sensor that shows nothing. Use it whenever the user mentions Awaro, a box named awaro-XXXXXX, a FURGO gateway or the `awaro` CLI, or wants to add a LoRaWAN sensor (Dragino, Milesight, Elsys, SenseCAP…) to a gateway on their own network, even if they do not name the product.
license: MIT
compatibility: Needs a shell, Python 3.9+ with pip (awaro CLI 0.3.0+), and the local network of the box or a USB cable to it. USB control needs box firmware 3.7.0+ (sys.usbapi = 1).
metadata:
  author: FURGO
  version: "1.3"
  firmware: "3.6.x and 3.7.0"
  cli: "awaro 0.3.0, lorawan2mqtt 0.0.3"
---

# Awaro gateway

Awaro is a LoRaWAN gateway with its own network server: sensors are declared on the
box, the box decrypts and decodes their frames, then pushes readable values to Home
Assistant, MQTT, ThingsBoard or a webhook. You drive it with the `awaro` CLI (HTTP API
on the local network, the USB API of firmware 3.7.0, or through a lorawan2mqtt bridge
that holds the USB port).

The user owns real equipment: a wrong command can erase sensor keys, cut the box off
the network or move sensors to the wrong server. That is why this workflow reads
before it writes, asks before it changes, and checks after it acts.

## Reference files (read when needed)

- `references/ai.md`: the full guide for assistants. Section 0 rules, 2 route choice,
  3 first start and Wi-Fi, 4 LEDs and buttons, 5 web pages, 6 declaring a sensor,
  8 routes R1-R8 with exact steps and tests, 8 decoders and decode tables,
  9 downlinks, 10 backups, firmware, starting over, 11 troubleshooting, 12 discovery,
  13 CLI cheat sheet, 14 API in brief. Read the section you need before acting.
- `references/api-reference.md`: every HTTP route, parameter, verdict and limit, the USB
  API and the integration payloads. Read it for raw HTTP calls, a refused action, or a
  field you do not know.
- Newer copies online: <https://github.com/Di-Ny/awaro/blob/main/ai.md> (backup: <https://awaro.fr/ai.md>) and
  <https://github.com/Di-Ny/awaro/blob/main/docs/en/api-reference.md>. If they differ
  from the bundled files, follow the online ones.

## Workflow

### 1. Look around (read only)

```bash
pip install -U awaro          # ask first: it installs software
awaro --version               # 0.3.0+ for this skill; older: references/ai.md section 13
awaro find --json             # boxes on the local /24 and on this computer's USB ports
awaro status <box> --json     # sys.fw, sys.usbapi, sys.product, net, lns.mode
awaro lns <box> --json        # sensors, integrations (state, conn), decoders, last packets
```

- USB: the box may be plugged into this computer. `awaro find` writes only to ESP32
  native USB ports (Awaro Pro and LT); CH340 and CP210x ports are listed "not probed"
  because Zigbee and Z-Wave sticks use the same chips. Never pass `--probe-all` on such
  a machine. The USB API is there when `sys.usbapi` is 1 (exit code 5 otherwise): then
  use the network. How USB works: `references/api-reference.md` section 9.
- Is the lorawan2mqtt bridge already holding the port (`systemctl status lorawan2mqtt`,
  or the add-on)? Do not stop it: give the box as `mqtt://[user@]broker[:port]`
  (bridge 0.0.3+, box firmware 3.7.0+; the user puts the broker password in
  `AWARO_MQTT_PASS` or `AWARO_MQTT_PASS_FILE`). The retained topic
  `lorawan2mqtt/bridge/info` shows the bridge's relay mode and the box. Relay `lns`
  (default) passes the LoRaWAN server and reading; settings, reboot and firmware need
  `all`, a change to the user's bridge setup: ask first. Or use the network.
- Home Assistant: `homeassistant.local:8123`, broker on TCP 1883. On the HA machine:
  `SUPERVISOR_TOKEN` or the `ha` command (Home Assistant OS), a `homeassistant`
  container (Container), `/config/configuration.yaml`. `custom_components/awaro` there
  means the Awaro integration is installed: if it holds the box's USB port, the port
  is busy for `awaro` (expected): use the network.
- Exit code 4 = web password: ask the user to set `AWARO_AUTH=user:pass` themselves.

### 2. Ask, then recommend one route

Tell the user what you found. Ask what they want to achieve and what they already have:
sensors (brand, model, keys at hand), destination of the data, Wi-Fi at the site,
sensors already on TTN or ChirpStack. Recommend one route from `references/ai.md`
section 2, in one sentence:

| Destination | Route |
|---|---|
| Home Assistant on the machine the box is plugged into | R2 Awaro integration (recommended): HACS custom repository `https://github.com/Di-Ny/awaro-homeassistant`, set up by the user in Home Assistant; only one program holds the USB port |
| Home Assistant, box on Wi-Fi | R1 `hook add ha` (proven), or R2 over the network (no broker) |
| ThingsBoard | R3 `hook add tbgw` |
| MQTT, Node-RED, Jeedom | R4 `hook add mqtt` |
| Domoticz, Node-RED or another tool, box on USB | R8 lorawan2mqtt bridge 0.0.3+ (early preview) |
| Web service | R5 `hook add webhook` |
| TTN, ChirpStack | R7 `server --host` + `mode forward` |
| Apple Home, Google Home | R6 Matter: an option in development, off by default from 3.7.0 (`lns matter on`, then a restart); 14 sensors at most. Offer R1 first |

### 3. Propose a plan, get an OK

Numbered steps, each with the exact command, what it changes, and how you will check
it. Secrets appear as `-` (stdin), never in clear. Wait for an explicit OK. Ask again
before any step the user did not clearly approve.

### 4. Apply one step at a time and verify

The CLI checks the box's verdicts: exit `0` ok, `1` refused (reason on stderr), `2`
usage, `3` unreachable, `4` web password, `5` firmware too old. After each step, read
the returned state, then check the real result where the user wants it.

Typical sequence for a new box and a sensor (details in `references/ai.md`):

```bash
# Built-in server only (section 7, "Mode")
awaro lns <box> mode local
awaro lns <box> relay off

# Sensor from its label: read the printed DEV EUI / APP EUI / APP KEY. --qr takes a
# LW:D0: code, or a Dragino QR (DevEUI alone: then give --joineui from the label).
# The AppKey comes from a file the user filled.
awaro qr "LW:D0:..."                                   # check DevEUI, JoinEUI, checksum
awaro lns <box> test LHT65N <hex> --fport 2            # optional: try the decoder
awaro lns <box> add --qr "LW:D0:..." --appkey - --name cellar --decoder LHT65N < appkey.txt

# Home Assistant over MQTT discovery: waits for the broker connection, fails without it
awaro lns <box> hook add ha mqtt://<HA-LAN-IP>:1883 --name "Home Assistant" --user <login> --password - < mqtt.txt
awaro lns <box> hook test <idx>

# Wake the sensor (its manual), then watch never -> joined -> active
awaro lns <box> sensors
awaro lns <box> packets --sensor cellar
```

Then check the destination: the device in Home Assistant (Settings > Devices &
services > MQTT), the message on the broker, the device in ThingsBoard.

### 5. Summarise

What is configured, how to reach the box (`http://awaro-XXXXXX.local` or its IP), how
the user can check it works, and what you could not verify.

## Safety rules

- **Secrets**: AppKey, NwkSKey, AppSKey, Wi-Fi and broker passwords, ThingsBoard and
  webhook tokens, backup files, the Matter pairing code. Pass them on stdin (`-`),
  preferably from a file the user writes and you do not read; delete that file after
  use with the user's OK. Never echo, log or store them; mask them in plans and
  summaries. The CLI masks them in every output: never add `--show-secrets` unless
  the user asks for it.
- **Ask first, every time**, and only do what the user asked for: deleting a sensor,
  an integration or a decode table (`rm`, `clear`, `hook rm`, `hook clear`,
  `table rm`), Wi-Fi changes (`wifi`), mode, relay or external server changes
  (`mode`, `relay`, `server`), `reboot`, `restore`, firmware `update --install`,
  downlinks (they act on real devices), stopping the bridge or another program that
  holds the USB port. Offer `awaro backup <box>`
  before anything that erases, and say what will be lost. Pass `--yes` only after
  that OK.
- USB needs `sys.usbapi` = 1, `awaro` 0.3.0+ and the bridge 0.0.3+: older tools restart
  the box each time they open its port on Linux. Otherwise use the network.
- Do not change the computer's network connection (joining `awaro-XXXXXX`) or install
  or reconfigure software on the user's machines without OK.
- One sensor is declared on one server only: remove it from TTN/ChirpStack before
  declaring it on the box.
- When the box answers something this skill and its references do not describe, stop
  and ask. Do not try undocumented requests or console commands.

## Pitfalls that cost time

- A broker address of `127.0.0.1` or `localhost` given to the box points at the box
  itself: use the broker's LAN IP.
- `hook add` waits for the broker connection (`--wait`, 15 s by default). On firmware
  3.6.x it only waits a little: run `hook test` about 20 s after adding.
- Groups: write them `A,C` (every firmware understands it).
- `relay` is about forwarding undeclared sensors to the external LoRaWAN server, not
  about supervision.
- Re-adding a sensor with the same DevEUI resets its session: it must join again.
- Limits count the URL-encoded value and longer values are cut silently: names 23.
- Over USB, `wifi`, `reboot` and `update --install` restart the box. On an Awaro LT the
  port stays (silence, then `sys.uptime` from 0); elsewhere it may come back under
  another name: the CLI finds it again by its USB serial number. `backup` and `restore` need the network.
- ABP sensors: from 3.7.0 they are named by their DevAddr in MQTT topics, Home
  Assistant, ThingsBoard and Matter (before: one shared `0000000000000000`).
- Integration status texts (`smsg`) and decoder test errors are in French:
  `references/ai.md` section 11 and `references/api-reference.md` sections 5 and 10
  translate them.
