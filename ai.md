# Awaro LoRaWAN gateway — reference for AI assistants

Firmware 3.6.x and 3.7.x (read `sys.fw`). USB control: firmware 3.7.0+, `awaro` CLI 0.3.0+, lorawan2mqtt bridge 0.0.3+. Awaro integration for Home Assistant: 0.1.0+. Updated 2026-12-08.
Docs for people: https://awaro.fr/docs/ — Full API reference: https://github.com/Di-Ny/awaro/blob/main/docs/en/api-reference.md — Support: https://furgo.fr/contact/

For AI assistants that guide a user who does the clicks (**guided mode**) and agents that act on the user's computer with the `awaro` tool (**agent mode**).

## 0. Rules for AI assistants

1. First ask what the user wants to achieve and what they already have. Then recommend ONE route (section 2) in one sentence.
2. Read the state before changing anything: `sys.fw`, `sys.usbapi`, product, Wi-Fi, LoRaWAN mode, sensors, integrations. Guided: the user reads the page (section 5) or pastes the prompt of the box's AI button (3.7.0+). Agent: `awaro status <box> --json`, `awaro lns <box> --json`.
   The box may be plugged by USB into the user's computer. Agent: `awaro find --json` also probes the USB ports (ESP32 native ports only, section 12); a box answering there with `sys.usbapi` = 1 can be driven over USB. Guided: ask whether the box is plugged by USB into a computer, and which one (the Home Assistant machine?). How USB works: [API reference, section 9](https://github.com/Di-Ny/awaro/blob/main/docs/en/api-reference.md#9-usb-serial).
3. Guided: one step at a time: what to click or type, what the user should see; wait. With a screenshot, say exactly what to click next.
4. Before any change, list every change (agent: the exact commands), secrets masked, and wait for an explicit OK.
5. Never, unless the user asked for exactly that: delete a sensor, an integration or a decode table; clear a list; change or forget the Wi-Fi; switch the LoRaWAN mode or the external server; reboot; update or reinstall the firmware; restore a backup; factory reset; send a downlink. Before erasing, offer a backup (section 10) and say what will be lost.
6. Secrets: Wi-Fi passwords, AppKey, NwkSKey, AppSKey, broker passwords, ThingsBoard and webhook tokens, backup files, the Matter pairing code. Guided: never ask for them in the chat; the user types them into the box page or their other software. Agent: ask only when needed, pass them on stdin (`-`), ideally from a file the user fills and you do not read; never print, log or store them. Never use `--show-secrets` unless the user asks for it.
7. Verify each result (exit code, verdict, returned list, integration `state` and `conn`), then the first value at the destination. Say plainly what you could not verify.
8. Check versions before a feature (section 14). USB control needs `sys.usbapi` = 1 (firmware 3.7.0+) **and** `awaro` 0.3.0+ / lorawan2mqtt 0.0.3+: older tools restart the box each time they open its port on Linux. Otherwise use the network routes.
9. If what you see does not match this reference, stop and ask. Never try undocumented requests or console commands.
10. Without OK, do not switch the computer to the box's `awaro-XXXXXX` Wi-Fi, and do not install or change anything on this computer or the user's other machines. Discovery is fine (section 12).
11. Reply in the user's language, plain words. Explain terms once: DevEUI = sensor identifier, AppKey = sensor secret key, uplink = message from a sensor, downlink = command to it.

## 1. The product

- **Awaro**: 8-channel LoRaWAN gateway (ESP32-S3, Semtech SX1302) with a built-in LoRaWAN network server, by FURGO. No account, app or subscription: set up in a browser.
- `sys.product`: **Awaro Pro** (IP67 outdoor, 12 V supply; `sys.hw` `awaro_v3…`), **Awaro LT** (sold as Awaro Lowtech; indoor, USB-C; `awaro_lt…`). Older boxes: `Awaro`, `v1…`/`v2…`, lower limits.
- **4G: Awaro Pro only** ("Awaro Pro with 4G"). The 4G key is supplied, inside the box, powered by its USB-A port; the box is delivered already connected to the key's Wi-Fi (name and password printed on the key). The SIM card is not supplied. The Awaro LT never has 4G (it can join the Wi-Fi of a 4G router).
- EU868 in Europe; the built-in server also does US915, AU915. Wi-Fi 2.4 GHz, WPA2 or 802.1X (PEAP, EAP-TTLS); no 5 GHz, no WPA3-only.
- **Built-in server** (mode `local`): OTAA/ABP, class A (battery) and C (mains actuators), up to 128 declared sensors on Pro and LT (`max`). Decodes payloads itself and sends readable values to up to 5 integrations (MQTT, MQTT Auto Discovery for Home Assistant/Domoticz/openHAB, webhook, ThingsBoard) and to USB.
- **Gateway mode** (`forward`): to TTN, ChirpStack, any Semtech UDP server. **Hybrid**: declared sensors local, others forwarded.
- On its own: restarts if stuck; updates itself, keeping its settings; tunes each sensor's data rate; replays frames of sensors with history after an outage; reopens its access point at installation if no network gives an address.
- **One sensor, one server**: the box OR TTN/ChirpStack, never both.

## 2. Choosing the route

Ask, a few at a time: where should the measurements go? Wi-Fi where the box will live, only USB to a computer, or 4G? Is the box plugged by USB into a computer, and which one (the Home Assistant machine?)? Which sensors, keys at hand (label, card, QR)? Already on TTN or ChirpStack?

| The user wants | Route | Needs |
|---|---|---|
| Home Assistant on the machine the box is plugged into (USB) | **R2** Awaro integration for Home Assistant (recommended) | HACS custom repository; managing sensors over USB: firmware 3.7.0+ |
| Home Assistant, box on Wi-Fi | **R1** MQTT Auto Discovery (proven; a broker already runs), or **R2** over the network (no broker to install) | R1: broker (Mosquitto app), HA MQTT integration; R2: HACS custom repository |
| Domoticz, openHAB | **R1** + their MQTT discovery client | broker |
| Jeedom | **R4** + a Jeedom MQTT plugin (no tested recipe: say so) | broker |
| ThingsBoard, FurgoSuperviseur | **R3** | gateway device + access token |
| MQTT broker, Node-RED, scripts | **R4** | broker |
| Domoticz, Node-RED or another tool, box on USB to its machine | **R8** lorawan2mqtt bridge (early preview) | bridge 0.0.3+, broker |
| Web service (n8n, TagoIO, own API) | **R5** webhook | URL, token |
| TTN, ChirpStack, gateways sharing sensors | **R7** external server or hybrid | account, Gateway ID |
| Own program on the computer the box is plugged into | `awaro log --port <port> --json` | 3.4.0+, CLI 0.3.0+ |
| Not sure, smart home | **R1** | |
| Apple Home, Google Home (Matter) | **R6**, an option in development: offer R1 first | a box with the Matter bridge |

R1 to R6 and R8 need mode `local` (section 7). 4G site (Awaro Pro with 4G, or a Wi-Fi 4G router): built-in only, history `100` on each sensor, an Internet integration (R3/R4/R5), Stats 3600 s.

## 3. First start

1. Screw the antenna on before powering. LT: USB-C 5 V; Pro: its 12 V supply.
2. With no Wi-Fi saved, the box opens an open network `awaro-XXXXXX` (XXXXXX = 6 characters on the label), one device at a time. Join it, open **http://192.168.4.1** (type `http://`).
3. Connectivity: Main Wi-Fi → **Scan** → network → password → **Test this network** (shows the future IP).
4. LoRaWAN network server: **Built-in LoRaWAN server** on, **External server** off (unless R7).
5. **Apply & reboot**, reconnect to the home Wi-Fi; the page follows the box. Then **http://awaro-XXXXXX.local** or the IP from the router. No web password by default (padlock to set one).

Agent: box on USB with `sys.usbapi` = 1: `awaro wifi <port> --ssid "<name>" --password - --yes --wait < pw.txt` (prints the IP; the CLI finds the port again after the restart). Otherwise, with OK to join `awaro-XXXXXX`: `curl -s --data-urlencode "wifi_ssid=<name>" --data-urlencode "wifi_pswd=$(tr -d '\r\n' < pw.txt)" http://192.168.4.1/wifi_test` (the user writes the password in `pw.txt`; answer `ok`+`ip`, or `reason`: `notfound` = name or 5 GHz, `bad_pwd`, `need_pwd`, `open_pwd`, `dhcp`, `timeout`, `eap_reject`, `eap_fail`, `busy`), then `awaro wifi 192.168.4.1 --ssid "<name>" --password - --yes < pw.txt`, delete the file, rejoin the home network, `awaro find`.
A box in service retries its lost Wi-Fi forever; at installation it reopens its access point after 5 min without an address.

## 4. LEDs and buttons

Buttons act **on release**; while holding, LEDs show what will happen. Since 3.6.10. Main button (the only one on the LT, `BTN User` on the Pro):

| Hold | While holding | On release |
|---|---|---|
| 0.5–3 s | one LED on | reboot |
| 3–6 s | Wi-Fi LED blinks fast | reboot on the access point (one start; back to Wi-Fi after 10 min without using the page) |
| 6–10 s | LEDs chase faster | nothing: release here to cancel |
| 10–30 s | all LEDs solid | **factory reset**: erases the whole configuration |
| > 30 s | normal | ignored |

`BTN2` (Pro): 0.5–3 s = reboot on the access point; ≥ 3 s = remote diagnosis for FURGO support on/off (only when support asks).

| LED | Meaning |
|---|---|
| Blue | blinks at each exchange with the external server |
| Green | lights at each sensor message |
| WiFi | solid = connected; blinking = access point open; off = not connected |
| Network | solid = external server joined; slow blink = built-in server only |
| Radio | solid = OK; off = radio problem (page still reachable) |

LT, left to right: Radio, WiFi, built-in server, sensor messages, Network. Update: LEDs fill like a progress bar, then the box restarts. `/status` `leds.*`: 0 off, 1 blinking, 2 on.

## 5. The two web pages

French labels in brackets. From 3.7.0, both pages have an **AI** button (✦ IA) at the bottom right: it copies a guided or agent prompt with the box's live state (no secrets).
- **`http://<box>/`**: Simple / Advanced setup, padlock, waves icon (Identify), Status bar; Connectivity (Main Wi-Fi, Backup Wi-Fi, Scan, **Test this network** (Tester ce réseau), At startup); **LoRaWAN network server**: **Built-in LoRaWAN server** (Serveur LoRaWAN intégré), **External server** (Serveur externe), NS Host, NS Port, Test connection, **Gateway ID** (ID Passerelle), **Manage — sensors & integrations →**; Advanced: System settings (plan, sub-band, Stats), Firmware update; Configuration backup & restore; **Apply & reboot** (Appliquer et redémarrer). The two server buttons apply at once; the rest needs Apply & reboot. Firmware and IP: line **Current state** (État courant) of the System section, `fw 3.6.10 (awaro_lt) · 192.168.1.50 · <Wi-Fi> · up …` (switch to Advanced setup if it is hidden).
- **`http://<box>/lns`** (refreshes every 5 s): Export / Import; **Add a sensor** (Ajouter un capteur); **Declared sensors** (Capteurs déclarés: Status, Decoder, Cl., History editable in the row; click the DevEUI to edit; `x` deletes); **Recent packets** (Derniers paquets: Decoded, Deliv. green = delivered, red = failed); **Integrations** (Type HTTP, MQTT, FurgoSuperviseur, ThingsBoard, Auto Discovery MQTT; rows with Status, edit, **test**, `x`; **Pairing / QR** on Matter boxes, once the Matter option is on); **Decoders**; **Queue a downlink**.

## 6. Declaring a sensor

1. **Keys**: DevEUI (16 hex), JoinEUI or AppEUI (16 hex, may stay empty = any), AppKey (32 hex, secret), on the label or a card in the package. **Read the text printed on the label** (a photo), not the QR code: on a Dragino label (checked on an LHT65N) the QR code holds the DevEUI only, and DEV EUI, APP EUI (= JoinEUI) and APP KEY are printed in clear next to it. A QR text starting with `LW:D0:` is a LoRaWAN QR code (TS018): `LW:D0:<JoinEUI>:<DevEUI>:<ProfileID>[:…]`, decoded and checked by `awaro qr "<text>"` (and `add --qr`); `--qr` also takes a Dragino QR text (the DevEUI alone), the JoinEUI and AppKey then coming from the label. **The AppKey is never in a QR code**: if it is not printed, ask the seller; never guess. A photo that shows the AppKey is a secret (rule 6): guided, the user may hide it and type it into the page; agent, use it, never repeat it.
2. Same band as the box; US915/AU915: same sub-band (shown on `/lns`; sensor sub-band N = ChirpStack `us915_<N-1>`). Remove the sensor from TTN/ChirpStack first.
3. Decoder: section 8.
4. Guided: `/lns` → Add a sensor → DevEUI, AppKey (typed by the user), JoinEUI empty, Name (23 max), Group `A`, Decoder, Class C only for a mains actuator → **Add OTAA**: a row with status `never`. Agent: `awaro lns <box> add --qr "LW:D0:…" --appkey - --name cellar --decoder LHT65N < appkey.txt` (or `--deveui … [--joineui …]`); exit 0 = added with its decoder.
5. Data going over the Internet: History `100` in the row, or `awaro lns <box> set-history cellar on` (boxes with extended memory; emptied at reboot).
6. Wake it as its manual says, first next to the box. Dragino LB/LS: hold ACT > 3 s (green LED blinks fast 5 times, solid 5 s once joined). LHT65N: ACT 5 s, same LEDs, readings on FPort 2 every 20 min ([manual](https://wiki.dragino.com/docs/LoRaWAN-End-Node/temperature-humidity-sensors/lht65n/)). On many Dragino, ACT 1–3 s sends one uplink at once.
7. Watch (page, `awaro lns <box> sensors`, `packets --sensor cellar`): `never` → `joined` (box answered) → `active` (first uplink); packets `join`, then `up` with `dec`. Then test the route.
8. ABP: `awaro lns <box> add-abp --devaddr <8 hex> --nwkskey - --appskey - --name …` (two lines on stdin). From 3.7.0 an ABP sensor is named by its DevAddr in MQTT topics, Home Assistant, ThingsBoard and Matter; before, all ABP sensors shared `0000000000000000`.

New keys, or the same DevEUI added again, reset the session: the sensor must rejoin. Decoder, class and history change without a rejoin.

## 7. Routes

**Mode**: built-in only = Built-in on, External off = `awaro lns <box> mode local` + `awaro lns <box> relay off`. Hybrid = both on = `mode local`, `relay on`, external server set (R7). External only = `mode forward`. (`relay` = forwarding of undeclared sensors to the external server.)

**R1 Home Assistant, MQTT Auto Discovery**
- Needs: a broker, on Home Assistant OS the **Mosquitto broker** app, formerly add-on (Settings > Apps > Install app; [docs](https://github.com/home-assistant/apps/blob/master/mosquitto/DOCS.md)); the **MQTT** integration ([docs](https://www.home-assistant.io/integrations/mqtt/)); a login for the box (a HA user, Settings > People, allowed to log in, not named `homeassistant` or `addons`; or a Mosquitto login); the HA machine's IP (Settings > System > Network).
- Guided: `/lns` → Integrations → **Auto Discovery MQTT** → Name → Groups empty → Server `<HA IP>:1883` → User, Pass (typed by the user) → **Add** → wait 20 s → **test** → Status green.
- Agent: `awaro lns <box> hook add ha mqtt://<HA-IP>:1883 --name "Home Assistant" --user <login> --password - < mqtt.txt`: it waits for the broker connection (15 s, `--wait`) and fails if it does not come; then `awaro lns <box> hook test <idx>`.
- Test: HA > Settings > Devices & services > MQTT: device **Awaro gwXXXXXX** (the box) once connected; each sensor appears under its name at its first uplink (one entity per decoded value + rssi, snr, sf). Or `mosquitto_sub -h <broker> -u <login> -P <pw> -t 'awaro/#' -v`.
- Notes: entities are `sensor` (door, leak = 0/1); no replay; a sensor deleted on the box stays in HA (delete it there); keep HA's discovery prefix `homeassistant`. Domoticz: hardware **MQTT Auto Discovery Client Gateway** on the same broker.

**R2 Home Assistant: the Awaro integration** (recommended when Home Assistant runs on the machine the box is plugged into; a serious alternative to R1 over the network)
- What: an integration for Home Assistant 2026.2+, installable through HACS as a custom repository: HACS > menu (three dots) > **Custom repositories** > `https://github.com/Di-Ny/awaro-homeassistant`, type **Integration** > download **Awaro** > restart Home Assistant. No broker, no bridge. Bench-tested on Home Assistant Container with an Awaro LT.
- USB (Awaro Pro, LT: ESP32 native port; older boards: network): plug the box into the Home Assistant machine with a data cable; Settings > Devices & services: card **awaro-XXXXXX (USB)** → **Add** (or Add integration > Awaro > **USB cable**). The integration then holds the port. **Only one program can hold it**: a running lorawan2mqtt bridge must be stopped first (with OK: `sudo systemctl disable --now lorawan2mqtt`, or stop its app), and the devices it created in the MQTT integration deleted (duplicates). Firmware 3.6.x over USB: measurements only (manage the sensors on the box page: Wi-Fi, or its access point from a phone); 3.7.0+: sensors managed from Home Assistant too. Home Assistant Container: mount `/dev` and allow USB serial ports (`c 166:* rmw`), as its README says.
- Network: box on Wi-Fi; card **awaro-XXXXXX (address)** → **Add** (or Add integration > Awaro > **Network**), then its web password if set. It creates on the box an integration named **Home Assistant** (HTTP webhook, one of the 5 slots) through which the box pushes each message; it goes away with the Awaro entry: never delete it on the box. Box unable to reach Home Assistant: the integration reads the recent messages every 30 s and a repair says why (section 11).
- In Home Assistant: one device per sensor, one entity per decoded value, diagnostics RSSI, SNR, SF, last seen; Awaro > **Configure** > **Add a LoRaWAN sensor** (DevEUI, JoinEUI, AppKey typed by the user, name, decoder, class; the AppKey goes to the box only), change a decoder, remove a sensor; action `awaro.send_downlink` (answers with the box's verdict); box buttons Identify, Restart.
- Agent: the setup is done in Home Assistant's interface by the user; installing HACS or the integration is a change on their machine (rule 10). Without HACS, with OK: copy `custom_components/awaro` of that repository into Home Assistant's configuration folder, then restart Home Assistant. Check from the box: over the network `awaro lns <box> hooks` shows **Home Assistant** with `state` 1. Over USB the port is busy for `awaro` (expected): use the network, or Home Assistant.
- Never together with R1 or R8 for the same box (duplicates).

**R3 ThingsBoard**
- Needs: Entities > Devices > **+ Add device** > Add new device > name > tick **Is gateway** > Add; then **Copy access token**.
- Guided: Integrations → **ThingsBoard** → Server `host:1883`, `mqtts://host:8883` (TLS, ThingsBoard Cloud) or `wss://host/path` → **Access token** → Add → 20 s → test. **FurgoSuperviseur** (FURGO's hosted ThingsBoard, by subscription): server pre-filled, token from the subscription; the user does it in the page.
- Agent: `awaro lns <box> hook add tbgw mqtts://<tb-host>:8883 --token - < token.txt` (waits for the connection).
- Test: `state` 1, `conn` true; gateway device Active; each sensor becomes a device named by its DevEUI (DevAddr for ABP; profile "Awaro Sensor", name in `friendlyName`) at its first uplink, telemetry = decoded values + `rssi`, `snr`, `sf`, `fport`, `fcnt`, `data`. Downlink: RPC `downlink` `{"fport":2,"data":"01AF","confirmed":false}`. TLS: public authorities only.

**R4 MQTT, Node-RED, Jeedom**
- Agent: `awaro lns <box> hook add mqtt mqtt://<broker>:1883 --user <login> --password - < mqtt.txt` (`--topic`, default `lns`; `mqtts://`, `ws://`, `wss://` too; `--groups A,C` to filter).
- QoS 1, not retained, on `lns/<DevEUI>/up` (DevAddr for ABP from 3.7.0): `{"type":"up","ts":…,"deveui":…,"name":…,"group":1,"decoder":…,"addr":…,"fport":2,"fcnt":4,"data":"<hex>","rssi":…,"snr":…,"sf":7,"decoded":{…}}`; `"replay":true` on late frames: time = `ts`. Node-RED: **mqtt in** on `lns/+/up`, parsed JSON, values in `msg.payload.decoded`.
- Test: `mosquitto_sub -h <broker> -t 'lns/#' -v`, then `hook test`: a `"type":"test"` message.

**R5 Webhook**: `awaro lns <box> hook add webhook https://<host>/<path> --token -` (Bearer) or `--header -` (`Name: value`). One JSON POST per uplink or join (R4 body), timeout 6 s, one retry, success below 400; public TLS only. Test: `hook test` → `"type":"test"`, Status `HTTP <code>`.

**R7 TTN, ChirpStack**
- Guided: External server on, Built-in off (both = hybrid) → NS Host `eu1.cloud.thethings.network` (TTN Europe) or your ChirpStack → NS Port `1700` → **Test connection** ("Server reached — PULL_ACK received") → copy **Gateway ID** → Apply & reboot. TTN: Gateways > Register gateway > Gateway EUI = Gateway ID, plan "Europe 863-870 MHz (SF9 for RX2 - recommended)", "Require authenticated connection" unticked. ChirpStack: Gateways > Add gateway. Sensors go on TTN/ChirpStack.
- Agent: `awaro config <box> --json` (`gw_id`); `awaro api <box> GET "/ns_test?host=<host>&port=1700"` → `"ack":true`; `awaro lns <box> mode forward`; `awaro server <box> --host <host>:1700 --yes` (restarts).
- Test: `awaro server <box>` says the server answers (`ns.ready` true in `/status`); gateway connected on the server.

**R6 Matter (option in development)**: only boxes whose `GET /lns/api` has a `matter` object; otherwise not possible. From 3.7.0 the bridge is **off by default** (a box paired before 3.7.0 keeps it on): turning it on is a change (rule 5), saved now and applied at the next restart: `/lns` → Integrations → tick **Matter (in development)** (Matter (en développement)), then restart; or `awaro lns <box> matter on` and, with OK, `awaro reboot <box> --yes`. Pairing (guided): `/lns` → Integrations → **Pairing / QR** → controller app (Apple Home, Google Home, Home Assistant…), phone on the box's Wi-Fi → Add accessory → scan the QR or type the code shown (never in the chat); not CSA-certified: "Add anyway". At most **14 sensors** are exposed (`matter.epmax`): temperature, humidity, pressure, illuminance, CO2, battery. Test: `matter.enabled`, `matter.up`, `matter.fabrics` ≥ 1, `matter.eps`; the CLI masks the pairing code. An agent cannot pair.

**R8 USB to MQTT: the lorawan2mqtt bridge (early preview)**: for Domoticz, Node-RED and other tools on the machine the box is plugged into. For Home Assistant prefer R2.
- How: firmware 3.4.0+ streams decoded frames on USB (`@LNS` lines, on by default in local mode); the lorawan2mqtt bridge (0.0.3+, or `awaro bridge`) turns them into MQTT discovery entities (devices by "Awaro (lorawan2mqtt)", topic `lorawan2mqtt/<DevEUI or DevAddr>/state`). Checked on a bench from the box to the broker, not yet up to the entities: say so.
- Where: a systemd service on the machine the box is plugged into (https://github.com/lorawan2mqtt/lorawan2mqtt/tree/main/service). Home Assistant OS: an app (formerly add-on; add the repository https://github.com/lorawan2mqtt/lorawan2mqtt to the app store); it has not run on Home Assistant OS yet: say so.
- Versions: bridge older than 0.0.3, or `awaro` older than 0.3.0, restart the box each time they open its port on Linux: never use them on USB.
- Port: `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00` (stable). One program at a time: the running bridge locks it. Do not stop it: with firmware 3.7.0+ talk to the box **through the bridge** (`awaro … mqtt://[user@]broker[:port]`, section 12).
- Sensors are declared on the box: by the page (Wi-Fi, or its access point from a phone), through the bridge, or over USB with the bridge stopped (`sys.usbapi` = 1).
- Broker password: file (`--mqtt-pass-file`) or `LORAWAN2MQTT_MQTT_PASS`, never `--mqtt-pass` (visible in the process list). Each step with OK. Never R8 with R1 or R2 for the same sensors (duplicates).

## 8. Decoders

- Built-in, 3.6.10 (live list `builtins[]`, any case): `Milesight`, `Elsys`, `SenseCAP`, `Browan` (whole ranges), `cayenne`, `Vicki` (MClimate), `VentilO` (Watteco), `FurgoNode`, `Hautense`; Dragino `AQS01-L`, `AQS02-L`, `CO2-LE`, `CPL03-LB`, `CS01-LB`, `D2x-LB`, `DDS20-LB`, `DDS45-LB`, `DDS75-LB`, `DS03A-LB`, `LDDS20`, `LDDS45`, `LDDS75`, `LDS02`, `LDS12-LB`, `LHT52`, `LHT65`, `LHT65N`, `LMS01-LB`, `LSE01`, `LT-22222-L`, `LTC2-LB`, `LWL02`, `LWL04`, `MDS200-LB`, `PS-LB`, `S31-LB`, `SE01-LB`, `SN50V3-LB-MOD0`…`MOD8`, `SPH01-LB`, `SVC01-LS2`, `T68DL`, `TrackerD`, `TS01-LB`, `WL03A-LB`.
- Try a payload, nothing stored: `awaro lns <box> test LHT65N <hex> --fport 2`. FPort 0 = network commands, no readings.
- No decoder: the sensor works, raw `data` is delivered. Write a **decode table** from the vendor's payload document: tokens `field:type@offset[/div][+add|-add][#unit]` separated by spaces; types `u8 i8 u16 i16 u24 i24 u32 i32 f32` big-endian, suffix `l` = little-endian (`u16l`); offset in bytes from 0; `/10` divides, `/0.5` doubles; `+add` after division (3.6.4+); `#unit` (7 max) sets the HA device class (`°C`, `%`, `V`, `hPa`, `lx`, `ppm`, `W`, `kWh`); `@2` = next fields for FPort 2 only, `@*` = any port. Names: letters, digits, `_`, 19 max. Max 8 tables, 511 characters, 24 fields. Example: `@2 temp:i16@0/10#°C hum:u8@2/2#% bat:u16@3/1000#V`.
  Loop: `awaro lns <box> test --spec "<table>" <hex> --fport 2` until the values match the vendor's example; then, with OK, `table set MyProbe <table>` and `set-decoder <sensor> MyProbe`. Page: Decoders → + New decoder (visual editor).
- Bit flags or header-dependent formats: decode downstream from `data` (Node-RED, HA template), or request a decoder: https://github.com/lorawan2mqtt/lorawan2mqtt/issues/new?template=decoder-request.yml

## 9. Downlinks

`awaro lns <box> downlink <sensor> <hex> --fport <N> [--confirmed]`, FPort and bytes from the sensor's manual (CLI default FPort 2), 51 bytes max. Class A: sent after the sensor's next uplink; class C: at once. One waiting per sensor (a new one replaces it). Delivered when an uplink shows `ack` in `packets`. MQTT: publish, **not retained**, `{"fport":2,"data":"030001"}` on `<prefix>/<name|DevEUI|DevAddr>/dl`. ThingsBoard: RPC `downlink`.

## 10. Backups, firmware, starting over

- **Backup**: page Export (`/lns`) + Download config, or `awaro backup <box> -o <file>` (network only: keys never leave over USB; `--secrets` adds Wi-Fi passwords and tokens). It holds the sensors' keys: keep it like a password, never print it.
- **Restore**: `awaro restore <box> <file> --yes` (network only) merges sensors, tables, integrations; the settings part reboots. Before 3.7.0, a backup of more than about 25 sensors cannot be imported in one piece.
- **Firmware**: automatic by default, settings kept, a failed version rolls back. `awaro update <box>` checks; with OK `--install latest --yes` (1–3 min; done when `sys.fw` shows it); blocked: `--unblock`. Last resort, USB from Chrome or Edge: https://furgo.fr/firmware/fg_lorawan_gw/flash/ (keeps settings unless the user ticks the option; close any program using the port).
- **Starting over**: no API resets the box. Ask what "everything" covers. Backup first, list what will be lost, a yes for each: `awaro lns <box> clear` (all sensors: declare again, they rejoin), `hook clear`, `table rm <name>`, `awaro wifi <box> --forget` (3.6.9+, restarts on its access point). Full reset: main button 10–30 s. Devices in HA or ThingsBoard stay there.

## 11. Troubleshooting

| Symptom | Check → fix |
|---|---|
| No `awaro-XXXXXX` Wi-Fi | power, LEDs → main button 3–6 s |
| 192.168.4.1 or `.local` fails | joined to `awaro-XXXXXX`? `http://`? another device on it? `.local`: IP from the router, `awaro find` |
| Wi-Fi fails, box lost after a change | Test this network `reason` (section 3); access point back after 5 min at installation, or button 3–6 s |
| Web password forgotten | factory reset then restore, or FURGO support |
| Sensor `never`, no line at all (Recent packets: Device filter on all, it hides `join-fail`) | mode `local`? `plan`/`subband`/`planok`; others heard (`fwd` lines, `rx_age`)? DevEUI exact (unknown ones are ignored silently), JoinEUI empty; battery; wake it next to the box |
| `join-fail` repeated | AppKey (the one inside the sensor) → retype it, rejoin |
| A few `join-fail`, then `join` | sensor counter reset: nothing to do |
| `joined`, `rx` 0, joins repeat | answer not received; `rx2` true = weak link → wait a few tries, move closer, antennas; declared elsewhere? |
| A `fwd` line each time it sends | session with another server, or keys changed → remove from TTN/ChirpStack, force a join |
| `up` without values, `⚠` in Decoded | decoder missing or wrong; FPort (Dragino readings 2, status 5) → set it, `awaro lns test` |
| Decoded, nothing at destination | integration `state`/`smsg`/`conn`, Groups, topic, same broker as HA; test 20 s after adding |
| Far sensor drops | `fcnt` gaps, `rssi` ≤ −115, high `sf` → antenna, placement, history `100` |
| "Install blocked" | Unblock, reboot |
| Box seems stuck | restarts itself within 30 min; button 1 s; replug |
| No USB port | data cable (many only charge), no hub, replug, wait 20 s |
| USB port busy | the Awaro integration of Home Assistant, the bridge (service or app), `awaro log`, a serial monitor holds it → bridge: go through it (`mqtt://…`, section 12); otherwise use the network, or stop that program (with OK) |
| Home Assistant repair "USB port held by another program" | the bridge holds it → with OK, `sudo systemctl disable --now lorawan2mqtt` or stop its app |
| Home Assistant repair "measurements read every 30 s" | the box cannot push to Home Assistant → HA Settings > System > Network > Local network = `http://<HA IP>:8123` (plain http, an IP), reload the integration; `no_slot`: the box has 5 integrations already, remove one (with OK) |
| 4G key stuck (Awaro Pro with 4G) | the box's button does not restart the key (it stays powered) → unplug the box's power supply, then plug it back |
| Matter shows fewer sensors than declared | the Matter bridge exposes 14 sensors at most (`matter.epmax`) |
| Box restarts each time a program opens USB (Linux) | `awaro` older than 0.3.0 or bridge older than 0.0.3 → upgrade, or use the network |

`smsg` texts are French: `MQTT non connecté (broker ?)` not connected yet; `broker injoignable (TCP)` address, port, firewall; `authentification refusée (token ?)` login or token; `connexion refusée par le broker`; `HTTP <code>`; `heap interne insuffisant`, `client MQTT KO (heap ?)` out of memory (older boxes: one MQTT integration only); `· N à rejouer` N frames to replay.

## 12. For agents: look around first

- Start with `awaro find --json` (0.3.0+): the local network and the USB ports of this computer. A box found on USB answering with `sys.usbapi` = 1 can be driven over USB.
- Network: `awaro find --no-usb --json` (with 0.2.x plain `awaro find`) scans the local /24; an Awaro answers `GET /status` with `sys.fw`, `sys.hw`. mDNS `awaro-XXXXXX.local`, `_http._tcp` port 80. `401` = web password: the user sets `AWARO_AUTH=user:pass` (or `-a`).
- USB (CLI 0.3.0+): `awaro find --no-net --json` writes only to ESP32 native USB ports (Awaro Pro and LT, **303A:1001**); CH340, CP210x and others are listed "not probed" (Zigbee and Z-Wave sticks use these chips): never use `--probe-all` on a machine with such a stick; name one port with `--port` only if the user confirms it is the box. Linux `/dev/ttyACM0`, stable `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00`; macOS `/dev/cu.usbmodem*`; Windows "USB Serial Device (COMx)". Older Awaro: CH340/CP210x, `/dev/ttyUSB0`. The USB serial number is the MAC address, ending with XXXXXX.
- A port answering with the USB API has `sys.usbapi` = 1; exit code 5 = firmware without it (read its stream only, or use the network). Never open a port another program holds.
- **Through the bridge**: when a lorawan2mqtt bridge (0.0.3+) holds the port, give the box as `mqtt://[user@]broker[:port]` (password in `AWARO_MQTT_PASS` or the file named by `AWARO_MQTT_PASS_FILE`, set by the user): the command goes through the broker, the bridge keeps the port and the frames. It needs firmware 3.7.0+ on the box. The retained topic `lorawan2mqtt/bridge/info` gives the bridge version, its relay mode and the box (`usbapi`, firmware, sensors). Relay `lns` (default): the LoRaWAN server and reading; `all`: also settings, reboot, firmware; `off`: nothing (bridge answer `403`). Changing the relay mode changes the user's bridge setup: ask first.
- Home Assistant: `homeassistant.local:8123` (Home Assistant OS default) or port 8123 on the /24; broker: TCP 1883. Never guess logins.
- On the HA machine itself? `SUPERVISOR_TOKEN` set or the `ha` command (Home Assistant OS, Supervised), `/config/configuration.yaml`, a `homeassistant` Docker container (Container), `systemctl status lorawan2mqtt` (bridge service already running?), `custom_components/awaro` in the configuration folder (Awaro integration installed; on the box, an integration named **Home Assistant** of type HTTP). The box reaches the broker over the network: give it the LAN IP, never `127.0.0.1`.

## 13. The `awaro` CLI

`pip install -U awaro` (Python 3.9+), then `awaro --version`, and `pip show lorawan2mqtt` for the bridge. **0.3.0+** is needed for everything below and for any USB use. With 0.2.x (no `--json`, no exit codes by kind): `awaro find` (network scan; it lists USB ports without opening them), `status <box>`, `backup <box>`, `restore <box> <file>`, `update <box>`, `lns <box>` (overview) over the network, the HTTP API (section 14) for the rest; never its `log` or `bridge` (on Linux each opening restarts the box). `<box>` = IP, host name, serial port (USB: `sys.usbapi` = 1) or `mqtt://[user@]broker[:port]` (through a bridge, section 12). `AWARO_TARGET` default box, `AWARO_AUTH=user:pass`, `AWARO_MQTT_PASS` or `AWARO_MQTT_PASS_FILE` the broker password. `--json` raw answer, secrets masked; `--yes` confirms a destructive command without a terminal; `-` reads a secret from stdin. Exit codes: `0` ok, `1` refused (reason on stderr), `2` usage, `3` unreachable, `4` web password needed, `5` firmware too old.

```
awaro find [--no-net] [--no-usb] [--port P] [--json]     awaro status|config|identify <box>
awaro reboot <box> --yes [--wait]      awaro server <box> [--host H[:1700]] [--host2 H] [--no-host2] [--yes]
awaro wifi <box> [--scan] [--ssid S --password -|--open] [--backup-ssid S --backup-password -] [--no-backup] [--mode station|ap] [--forget] [--wait]
awaro qr "<LW:D0:...>" | <DevEUI>         # TS018 code, or a Dragino QR (the DevEUI alone)
awaro lns <box> [sensors | packets --n 50 --sensor S | decoders | hooks]
awaro lns <box> add --qr Q|--deveui D [--joineui J] --appkey - [--name N] [--group A] [--decoder D] [--class a|c]
awaro lns <box> add-abp --devaddr A --nwkskey - --appskey - [...]
awaro lns <box> rm S --yes | clear --yes
awaro lns <box> set-decoder S D|none | set-class S a|c | set-history S off|on|1000 | history S [--n N] [--csv]
awaro lns <box> downlink S <hex> --fport N [--confirmed]
awaro lns <box> test D <hex> [--fport N] | test --spec "<table>" <hex> | table set N <table> | table rm N --yes
awaro lns <box> hook add ha|mqtt|webhook|tbgw <url> [--name] [--groups A,C] [--topic] [--user U --password - | --token - | --header -] [--wait S]
awaro lns <box> hook test I | hook rm I --yes | hook clear --yes
awaro lns <box> mode local|forward | relay on|off | usb on|off | adr on|off
awaro lns <box> matter [on|off]            # Matter, in development: applied at the next restart
awaro backup <box> [--secrets] [-o F]      awaro restore <box> F --yes [--lns-only|--config-only]
awaro update <box> [--install V|latest] [--unblock] [--auto on|off]
awaro api <box> GET|POST <path> [--data k=v&k2=v2]
awaro log --port P [--json] [--count N]    awaro bridge --port P --mqtt-host H [--mqtt-user U --mqtt-pass-file F] [--relay lns|all|off]
```

## 14. API in brief

- **HTTP**, port 80; Basic auth once a web password is set. `GET /status`, `GET /config.json` (no passwords), `GET /wifi_scan`, `POST /resp` (settings, reboots), `POST /identify`, `POST /reboot`, `GET /ns_test?host=&port=`, `GET /fw[?action=check|install&v=|unblock|cfg&auto=0|1]`, `GET /export[?secrets=1]`, `POST /import`, `GET /lns/export` (keys!), `POST /lns/import`.
- **`GET /lns/api?action=…`** changes the state (never let a link previewer follow it; one request at a time): `add_otaa` (`deveui`, `joineui`, `appkey`, `name`, `group`, `decoder`, `devclass`), `add_abp` (`devaddr`, `nwkskey`, `appskey`, …), `del&id=`, `clear`, `set_decoder&id=&decoder=`, `set_class&id=&v=a|c`, `set_hist&id=&v=0|100|1000`, `history&id=&fmt=json|csv`, `downlink&id=&fport=&data=&conf=0|1`, `codec_test&model=|spec=&data=&fport=`, `codec_set&model=&spec=`, `codec_rm&model=`, `hook_add&htype=&hname=&hgroups=&hurl=&htopic=&huser=&hpass=` (tbgw token in `huser`, webhook token in `hpass`), `hook_test&idx=`, `hook_del&idx=`, `hook_clear`, `mode&v=local|forward`, `relay&v=0|1`, `usb&v=on|off`, `adr_engine&v=on|off`, `matter&v=on|off` (3.7.0, Matter builds, applied at the next restart; verdict `mtrc` 1 saved, 0 already so).
- Answer = full state (`mode`, `max`, `relay`, `plan`, `subband`, `devices[]`, `hooks[]` with `state` 0 unused / 1 OK / 2 failing, `smsg` and from 3.7.0 `conn`, `builtins[]`, `codecs[]`, `packets[]` of type `join`, `join-fail`, `up`, `conf`, `down`, `fwd`, `matter` with `up`, `fabrics`, `eps` and from 3.7.0 `enabled`, `restart`, `epmax` = 14) + verdict: `addrc` 1 added, 0 replaced, −1 refused; `hkrc` 1, 0, −1 no free slot, −2 refused; `dlrc` 0 queued, −1 bad input, −2 sensor unknown or not joined, −3 too long; `histrc` 1 done; `test.fields` or `test.err`. From 3.7.0 also `delrc`, `clsrc`, `decrc`, `csetrc`, `crmrc` (1 = done) and `test.errc`; before, check the returned lists.
- 3.6.x traps, fixed in 3.7.0: `mode` with any value other than `local` switches to forward (3.7.0: only `local`/`forward` act); `hgroups=AC` means no filter (3.7.0: = `A,C`; always send `A,C`).
- With curl, read secrets from the file the user filled instead of typing them: `curl -G http://<box>/lns/api --data-urlencode action=add_otaa --data-urlencode deveui=<…> --data-urlencode "appkey=$(tr -d '\r\n' < appkey.txt)" --data-urlencode name=<…>` (the file is read, never shown).
- URL-encode values. Limits count the **encoded** value, a longer one is cut without error: name 23, `id` 19 for `del` and `set_*`, `hurl` 129, `huser` 39, `hpass` 63. A query string over 899 characters after `?` is ignored.
- `POST /resp`: an absent key is unchanged. Since 3.6.6: `wifi_pswd` empty + same `wifi_ssid` keeps the password, + another SSID = open network; `wifi_pswd_clear=1` erases it; `wifi_ssid2=` empty removes the backup network; `wifi_ssid=&cfg_loaded=1` forgets the main one (3.6.9+).
- **USB API** (`sys.usbapi` = 1, firmware 3.7.0+): send `api <id> GET /lns/api?pn=5` + CR, read the line containing `@API <id> <status> <json>`; one request at a time, line ≤ 1023 characters. Send raw only `A-Za-z0-9_.-~:/@!$()*,;?&=%+`, percent-encode the rest. Status 200, 400, 403 (not over USB), 404, 405, 414, 429 busy, 500, 503; after 500 or 503 read the state before repeating. Not over USB: exports, imports, `/auth_set`, `/wifi_test`, `/ns_test`, pages (keys go in, never out). No web password over USB. Open the port with DTR and RTS low (the CLI does). After `/resp`, `/reboot` or an install the box restarts: on an Awaro LT the port stays (same name; silence, then the start-up lines; `sys.uptime` starts again from 0); on other boards it may disappear and come back renamed.
- **USB stream** (3.4.0+): `@LNS {"type":"up"|"join","ts","deveui","name","group","addr","fport","fcnt","len","data","rssi","snr","sf","fields":{"temp":{"v":21.5,"u":"°C","c":"temperature"}}}`. Find `@LNS ` anywhere in a line; skip other lines.
- **Versions**: 3.4.0 USB `fields`; 3.5.7 immediate downlinks, `ack`; 3.5.10 RX2 answers to far sensors; 3.6.4 long tables, `+add`; 3.6.5 `addrc`, `hkrc`; 3.6.6 Wi-Fi password rules; 3.6.9 forget the main network; 3.6.10 button timings; 3.7.0 USB API, more verdicts, `conn`, ABP identity by DevAddr, full backup import, AI button in the pages, Matter off by default (option in development, `lns_matter` in the configuration backup).
