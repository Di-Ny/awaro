# Awaro API reference

Everything a program, a script or an AI agent can do with an Awaro gateway: find it,
read its state, declare a sensor with its keys, pick a decoder, plug an integration,
send a downlink, back up, update.

- Checked against firmware **3.6.10** and **3.7.0**. Features that need a minimum
  version say so: read `sys.fw` in `/status` first.
- Four channels: the **HTTP API** on the local network (read and write), the **USB
  API** that carries the same HTTP API over the USB cable (firmware 3.7.0 and later,
  also through a lorawan2mqtt bridge that holds the port),
  the **USB serial stream** of decoded frames (read), and the **integrations** (MQTT,
  Home Assistant, webhook, ThingsBoard, Matter) through which the box pushes data out
  and accepts downlinks.
- Shortcut: `pip install awaro` gives the `awaro` command-line tool. Version 0.3.0
  wraps this whole reference, over the network, over the USB API or through a bridge
  (`mqtt://` address): `awaro find`,
  `status`, `config`, `wifi`, `server` (external LoRaWAN server), `identify`,
  `reboot`, `qr` (decode a sensor QR code), `lns` (sensors, decoders, decode tables,
  packets, history, downlinks, integrations, mode, relay, Matter), `backup`, `restore`,
  `update`, `api` (raw request to any route), `log` and `bridge` (USB stream). It
  checks every verdict, ends with an exit code by kind of failure (`0` ok, `1` refused
  by the box, `2` usage, `3` unreachable, `4` web password needed, `5` firmware too
  old), prints the raw answer with `--json`, masks secrets in every output, and reads
  one from stdin when given `-`. Destructive commands ask for confirmation, or need
  `--yes` when there is no terminal. Over USB use `awaro` 0.3.0 or later and the
  lorawan2mqtt bridge 0.0.3 or later: on Linux, older versions restart the box each
  time they open its port.
- A shorter guide written for AI assistants, with the safety rules and the
  installation routes, is at [`ai.md`](../../ai.md) (online: <https://github.com/Di-Ny/awaro/blob/main/ai.md>, backup: <https://awaro.fr/ai.md>).

License: [MIT](../../LICENSE.md).

## Contents

1. [Rules for agents](#1-rules-for-agents)
2. [Find the box and authenticate](#2-find-the-box-and-authenticate)
3. [Recipe: install a sensor from its label or QR code](#3-recipe-install-a-sensor-from-its-label-or-qr-code)
4. [HTTP: read the state](#4-http-read-the-state)
5. [HTTP: the LoRaWAN server (`/lns/api`)](#5-http-the-lorawan-server-lnsapi)
6. [HTTP: box configuration](#6-http-box-configuration)
7. [HTTP: backup and restore](#7-http-backup-and-restore)
8. [HTTP: firmware update](#8-http-firmware-update)
9. [USB serial: stream, USB API, bridge, Home Assistant integration, console](#9-usb-serial)
10. [Integrations: what the box sends](#10-integrations-what-the-box-sends)
11. [Downlinks from MQTT and ThingsBoard](#11-downlinks-from-mqtt-and-thingsboard)
12. [Decoders](#12-decoders)
13. [Limits](#13-limits)

---

## 1. Rules for agents

1. **Check every answer.** Each `/lns/api` action returns the full state of the LoRaWAN
   server. Read the verdict field (`addrc`, `hkrc`, `dlrc`, `histrc`; from 3.7.0 also
   `delrc`, `clsrc`, `decrc`, `csetrc`, `crmrc`, `mtrc`) and look for your change in
   the returned lists before the next call.
2. **URL-encode** names, decoder names, URLs and credentials. The box decodes `%XX`
   and `+`. Length limits apply to the **URL-encoded** value: a longer value is
   silently cut, not refused (section 5). Spaces and accents count for more.
3. **Keep requests short.** When the query string of a `/lns/api` request (everything
   after `?`) is longer than 899 characters, the action is ignored without any error:
   you get the plain state back.
4. **One request at a time.** The web server handles one request at a time, and four
   connections at most.
5. **Expect `401`** when the owner has set a password, and silence while the box
   reboots. After a reboot, `sys.uptime` in `/status` starts again from 0.
6. **Ask before destructive actions**: `clear`, `hook_clear`, `del`, `POST /import`,
   `POST /resp`, `POST /reboot`, firmware `install`. Run them only on an explicit request.
7. **Treat keys as secrets.** `AppKey`, `NwkSKey`, `AppSKey`, Wi-Fi passwords and the
   files from `/lns/export` and `/export?secrets=1` must not be logged, echoed or
   stored where others can read them.
8. Actions that change the state use `GET`. Never let a crawler, a link previewer or a
   prefetching browser follow these URLs.

## 2. Find the box and authenticate

- **mDNS**: `awaro-XXXXXX.local`, where `XXXXXX` is the last 6 hex digits of the Wi-Fi
  MAC address, as printed on the label.
- **Scan**: `GET http://<ip>/status` on the local subnet. A JSON answer with `sys.fw`
  and `sys.hw` is an Awaro. This is what `awaro find` does.
- **Access point**: a box with no Wi-Fi network configured creates its own open
  network and answers on `http://192.168.4.1`.
- **USB**: Awaro Pro and Awaro LT use the native USB port of the ESP32-S3, VID:PID
  `303A:1001`. On Linux they show up as `/dev/ttyACM0`, with the stable name
  `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00`; on macOS as
  `/dev/cu.usbmodem*`, on Windows as "USB Serial Device (COMx)". Older boards use a
  CH340 or CP210x bridge and show up as `/dev/ttyUSB0` on Linux. The USB serial number
  is the MAC address: it ends with the `XXXXXX` of the box name. A box answering the
  USB API has `sys.usbapi` = `1` (section 9). `awaro find` writes only to ESP32 native
  USB ports: the CH340 and CP210x chips also drive Zigbee and Z-Wave sticks.
- Web pages for humans: `http://<ip>/` (configuration) and `http://<ip>/lns`
  (LoRaWAN server).

**Authentication.** Access is open until the owner sets a password (padlock button, or
`POST /auth_set`). After that, every route requires HTTP Basic:
`Authorization: Basic base64(user:password)`. A wrong or missing header gives `401`.
The connection is plain HTTP: use it on a trusted local network.

## 3. Recipe: install a sensor from its label or QR code

Goal: the user shows a sensor label, a photo of it, or the text of its QR code, and the
sensor ends up declared on the box with the right decoder.

**Step 1. Get three identifiers.**

| Identifier | Format | Where it comes from |
|---|---|---|
| `DevEUI` | 16 hex | label (printed), QR code |
| `JoinEUI` (formerly `AppEUI`) | 16 hex | label (printed, often `APP EUI`), TS018 QR code. May be left empty: the box then accepts any JoinEUI for this sensor. |
| `AppKey` | 32 hex | label or card in the sensor's box. **Never in the standard QR code.** |

A LoRaWAN QR code ([LoRa Alliance TS018](https://resources.lora-alliance.org/home/ts018-1-0-0-lorawan-device-identification-qr-codes-for-automated-onboarding))
is a text string:

```
LW:D0:<JoinEUI>:<DevEUI>:<ProfileID>[:O<owner token>][:S<serial>][:D<profile server>][:P<proprietary>][:C<checksum>]
```

Example: `LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:SYYWWNNNNNN`.
`ProfileID` is 8 hex: 4 for the manufacturer (assigned by the LoRa Alliance), 4 for the
model. Fields after it are optional and start with a letter. If the `AppKey` is not on
the label, ask the user for it: do not guess it.

Many labels carry another kind of QR code. On a Dragino label (checked on an LHT65N)
the QR code holds the DevEUI only, and `DEV EUI`, `APP EUI` (the JoinEUI) and `APP KEY`
are printed in clear next to it. Read the printed text (a photo of the label) rather
than the QR code. A QR text that starts with `LW:D0:` gives the DevEUI and JoinEUI;
`awaro qr` and `awaro lns ... add --qr` (CLI 0.3.0) also accept a Dragino QR text
holding the DevEUI alone, the JoinEUI and AppKey then coming from the label. A photo
that shows the `AppKey` is a secret, like the key itself.

**Step 2. Choose the decoder.** Read the list of built-in decoders in `builtins[]`
(`GET /lns/api`) and match the model name printed on the sensor. Section 12 gives the
list. No match: declare the sensor without a decoder (raw payload is still published),
or write a decode table (section 12).

**Step 3. Declare the sensor.**

```bash
curl "http://192.168.1.50/lns/api?action=add_otaa\
&deveui=AABBCCDDEEFF0011&joineui=1122334455667788\
&appkey=00112233445566778899AABBCCDDEEFF\
&name=cellar-probe&group=A&decoder=LHT65N"
```

The same with the CLI (the QR code gives the DevEUI and JoinEUI, the AppKey is read
from stdin and never printed):

```bash
awaro lns 192.168.1.50 add --qr "LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122" \
  --appkey - --name cellar-probe --decoder LHT65N
```

**Step 4. Check.** In the answer: `addrc` is `1` (added) or `0` (replaced), and the
sensor is in `devices[]` with `status: "never"`.

**Step 5. Wait for the join.** Ask the user to power the sensor or press its button.
Poll `GET /lns/api` every few seconds: `status` becomes `joined`, then `active` at the
first uplink, and `fcnt` increases. The decoded values of the last frames are in
`packets[].dec`.

**Step 6. Test the decoder without waiting**, if you have a payload:
`GET /lns/api?action=codec_test&model=LHT65N&data=<hex>&fport=2`. Nothing is stored.

## 4. HTTP: read the state

### `GET /status`: health, light enough for polling

```json
{"leds":{"wifi":2,"net":2,"radio":2},
 "lns":{"mode":"local","devices":3,"relay":false,"rx_age":26},
 "net":{"ip":"192.168.1.50","ssid":"MyWifi","rssi":-52,"wnet":1},
 "ns":{"host":"","port":"1700","ready":false,"ack_age":-1,"ns2":false,"ack2_age":-1},
 "gps":{"enabled":false,"fix":false},
 "sys":{"fw":"3.6.10","hw":"awaro_lt","product":"Awaro LT","uptime":7200,
        "heap":123456,"auth":false,"led":1},
 "data":{"boot":18234,"life":5234567,"day":790000}}
```

| Field | Meaning |
|---|---|
| `leds.*` | `0` off, `1` blinking, `2` on |
| `lns.mode` | `local`: the box is the LoRaWAN server. `forward`: it forwards radio packets to an external server. |
| `lns.rx_age` | seconds since the last radio frame, `-1` if none since boot |
| `net.wnet` | `1` main Wi-Fi network, `2` backup network, `0` not connected as a station |
| `ns.*` | link to the external LoRaWAN server, when one is configured |
| `sys.fw`, `sys.hw`, `sys.product` | firmware version, hardware tag, product name (`Awaro Pro`, `Awaro LT`) |
| `sys.uptime` | seconds since boot |
| `sys.auth` | `true` when a web password is set |
| `sys.usbapi` | `1` when the box offers the USB API (section 9, firmware 3.7.0 and later) |
| `lns.relay` | in `local` mode, `true` when the frames of undeclared sensors are forwarded to the external server (hybrid mode) |
| `sys.temp`, `sys.tempmax` | box temperature in °C, when a sensor is available |
| `data.boot`, `data.life`, `data.day` | bytes exchanged over IP since boot, since first start, and projected per day |

Other fields exist (`heap*`, `psram*`, `flash*`, traffic split by destination). Ignore
the fields you do not know.

### `GET /lns/api`: full state of the LoRaWAN server

Optional parameter `pn=<N>`: number of recent packets to return (default 20, maximum
`pkmax`).

Top-level fields:

| Field | Meaning |
|---|---|
| `mode` | `local` or `forward` |
| `now` | box clock, epoch seconds |
| `max` | maximum number of sensors on this box |
| `usb` | USB stream on or off (section 9) |
| `relay` | in `local` mode: `true` = frames of undeclared sensors go to the external server (hybrid), `false` = nothing is sent to an external server |
| `adr` | automatic data-rate engine on or off |
| `psfree` | free extended memory (PSRAM) in bytes, `0` on boxes without it |
| `pkmax` | size of the packet log |
| `plan`, `subband` | frequency plan (`eu868`, `us915`, `au915`) and sub-band |
| `planok` | `false` when the built-in server does not handle this plan (CN470): use `forward` mode |
| `devices[]` | declared sensors |
| `hooks[]` | integrations |
| `builtins[]`, `bvendors[]` | built-in decoders and, in parallel, their brand |
| `codecs[]` | user decode tables: `{model, spec}` |
| `packets[]` | recent packets, newest first |
| `matter` | Matter bridge status, on boxes that have it |
| `addrc`, `hkrc`, `dlrc`, `histrc`, `test` | verdict of the action just run (section 5) |

`devices[]`:

| Field | Meaning |
|---|---|
| `type` | `otaa` or `abp` |
| `id` | DevEUI (16 hex) for OTAA, DevAddr (8 hex) for ABP |
| `name`, `group`, `decoder` | name, group number (1 to 26, A = 1), decoder name |
| `cls` | `A` or `C` |
| `status` | `never` (declared, never seen), `joined`, `active` |
| `addr`, `fcnt`, `rx`, `last` | DevAddr, uplink counter, frames received, epoch of the last frame |
| `pending` | a downlink is waiting |
| `rx2` | `true`: distant sensor, downlinks go out in the second receive window |
| `hist`, `histn` | history depth (0, 100, 1000) and frames stored |

`hooks[]`: `idx`, `type`, `name`, `groups`, `url`, `topic`, `has_user`, `has_pass`,
`state` (`0` never used, `1` OK, `2` failing), `smsg` (status message, in French: see
section 10). Also:

- `user`: the broker user name, so that an edit form can show it. Empty for `tbgw`,
  where this field holds the ThingsBoard access token.
- `model`: for `tbgw`, the ThingsBoard device profile given to the sensors (empty =
  `Awaro Sensor`); a leftover field for the other types.
- `slot`: the storage slot of the integration, the bit number used by `okm` and
  `failm` in `packets[]`.

Passwords and tokens are never returned.

`packets[]`: `ts`, `type` (`join`, `join-fail`, `up`, `conf`, `down`, `fwd`), `label`
(sensor name), `addr`, `group`, `fcnt`, `fport`, `hex` (first 32 bytes), `rssi`, `sf`,
`ms` (millisecond part of `ts`), `dec` (decoded values as text). Optional flags: `ack`
(this frame acknowledges a confirmed frame), `late` (downlink sent in the window of the
uplink that triggered it), `withdrawn` (downlink replaced before transmission). Delivery
to the integrations: `okm` and `failm`, bit masks of the `slot`s that received the frame
or failed, and `sinkerr`, the last delivery error.

`matter` (boxes with the Matter bridge): `up` (running now), `fabrics` (controllers
paired), `eps` (sensors exposed), and the pairing data `qr` and `code`: treat them as
secrets, never show or log them. From 3.7.0 also `enabled` (the saved choice: the
bridge is an option, off by default), `restart` (`true` while the saved choice differs
from the running state) and `epmax` (largest number of sensors the bridge can expose:
14).

## 5. HTTP: the LoRaWAN server (`/lns/api`)

Every action is `GET /lns/api?action=<name>&...`. The change is immediate and stored.
The answer is the full state of section 4, plus a verdict field where noted.

### Sensors

| Action | Parameters | Verdict |
|---|---|---|
| `add_otaa` | `deveui` (16 hex), `joineui` (16 hex, or empty for any), `appkey` (32 hex), `name` (23 characters max), `group` (`A`..`Z`, or a number `1` to `26`; default `A`), `decoder` (optional), `devclass` (`a` or `c`, default `a`) | `addrc` |
| `add_abp` | `devaddr` (8 hex), `nwkskey` (32 hex), `appskey` (32 hex), then `name`, `group`, `decoder`, `devclass` | `addrc` |
| `set_decoder` | `id`, `decoder` (empty = none) | `decrc` (3.7.0); before: check `devices[].decoder` |
| `set_class` | `id`, `v=a\|c` | `clsrc` (3.7.0) |
| `set_hist` | `id`, `v=0\|100\|1000` (frames kept for this sensor) | `histrc` |
| `del` | `id` | `delrc` (3.7.0) |
| `clear` | none. **Deletes every sensor.** | none |

- `id` is the DevEUI (16 hex) or the DevAddr (8 hex). A sensor name is not accepted
  here (it is for `downlink` and `history`).
- **Lengths count the URL-encoded value, and a longer value is silently cut, not
  refused**: the box reads each parameter into a fixed buffer. `name` and `decoder`:
  23 characters once encoded (an accent or a space takes 3: `%C3%A9`, `%20`); `id`:
  19 for `del`, `set_decoder`, `set_class`, `set_hist` and `adr`, 23 for `downlink`
  and `history`. Check the returned list: a cut name or id shows there, or the sensor
  is not found.
- `group`: a letter (any case) or a number from 1 to 26; anything else becomes `A`.
- `addrc`: `1` added, `0` replaced (the session restarts: the sensor must join again),
  `-1` invalid field or table full, `-2` error. Since 3.6.5; older firmware gives no
  verdict: look for the sensor in `devices[]`.
- `histrc`: `1` done, `0` sensor not found, `-1` invalid id, `-2` not enough memory.
  History needs a box with extended memory and is lost at reboot.
- `add_otaa` and `add_abp` store the `decoder` name as given. `set_decoder` ignores an
  unknown name (from 3.7.0: `decrc` `-2`). Check the name against `builtins[]` and
  `codecs[]` first.
- Since 3.7.0, the actions without a verdict above have one (before, check the
  returned lists): `del` → `delrc` (`1` deleted, `0` sensor not found, `-1` bad id);
  `set_class` → `clsrc` (`1` done, `0` not found, `-1` bad id); `set_decoder` →
  `decrc` (`1` done, `0` not found, `-1` bad id, `-2` unknown decoder).
- Class C: downlinks are sent at once instead of waiting for the next uplink.

### Downlink

```
GET /lns/api?action=downlink&id=<name|DevEUI|DevAddr>&fport=<1-223>&data=<hex>&conf=0|1
```

- `data`: 51 bytes at most. `conf=1`: confirmed downlink.
- `dlrc`: `0` accepted, `-1` invalid input, `-2` sensor unknown or not joined yet,
  `-3` payload too long.
- Class A: the downlink leaves after the sensor's next uplink, so the delay is the
  sensor's reporting period. One downlink waits per sensor: a new one replaces it.
- Since 3.5.7, a request that arrives within about 1.9 s after an uplink of that sensor
  leaves at once, in the second receive window of that uplink. This is what lets a
  rule that reacts to an uplink answer it immediately. Such a downlink is always sent
  confirmed, and the box repeats it (two more tries) until the sensor acknowledges.
- The proof of delivery is an uplink with `ack: true` in `packets[]`.

### Integrations

```
GET /lns/api?action=hook_add&htype=webhook|mqtt|ha|tbgw
      &hname=<name>&hgroups=<letters, empty = all>
      &hurl=<URL>&htopic=<topic prefix>&huser=<user>&hpass=<password>
```

| `htype` | `hurl` | `htopic` | `huser` / `hpass` |
|---|---|---|---|
| `webhook` | `http(s)://...` | unused | `hpass`: a token sent as `Authorization: Bearer <token>`, or a full header written `Name: value` |
| `mqtt` | `mqtt://host:1883`, `mqtts://`, `ws://`, `wss://` | topic prefix, default `lns` | broker credentials, optional |
| `ha` (Home Assistant, Domoticz) | same as `mqtt` | state topic prefix, default `awaro` | broker credentials, optional |
| `tbgw` (ThingsBoard gateway) | `host:1883` or `mqtts://host:8883` | unused | `huser`: access token of the gateway device |

- `hkrc`: `1` added, `0` replaced, `-1` no free slot (5 integrations), `-2` refused
  (unknown type, empty URL, `tbgw` without token). Since 3.6.5; older firmware gives
  no verdict: look for the integration in `hooks[]`.
- An integration with the same type and URL is replaced. When replacing, an empty
  `huser` or `hpass` keeps the stored value.
- Limits, counted on the **URL-encoded** value, a longer value being silently cut:
  `hname` 23 characters, `hgroups` 31, `hurl` 129 (127 once decoded, scheme
  included: the box adds `http://` or `mqtt://` when it is missing), `htopic` 47,
  `huser` 39, `hpass` 63. A cut token or password shows only as an authentication
  failure in `smsg`.
- `hgroups` filters by sensor group: letters or numbers separated by commas or spaces,
  for example `A,C` (encoded `A%2CC`) or `1,3`. Empty = every group. Up to 3.6.x,
  letters written together (`AC`) are not understood and the integration receives
  every group. From 3.7.0, `AC` means A and C, the filter is stored and returned as
  `A,C`, and a non-empty value without any valid group is refused (`hkrc` `-2`).
  Sending `A,C` works on every version.
- Other actions: `hook_del&idx=<n>`, `hook_test&idx=<n>` (sends one test message),
  `hook_clear` (**removes every integration**).
- TLS (`https`, `mqtts`, `wss`) is checked against public certificate authorities. A
  self-signed certificate is refused.
- Health: `hooks[].state` and `hooks[].smsg`; from 3.7.0 also `hooks[].conn` (MQTT,
  Auto Discovery MQTT and ThingsBoard): `true` while connected to the broker. The
  connection takes about 20 s after `hook_add`.

### Decode tables

| Action | Parameters | Result |
|---|---|---|
| `codec_set` | `model` (23 characters max), `spec` (511 characters max, since 3.6.4) | `csetrc` (3.7.0): `1` added, `0` replaced, `-1` 8 tables already, `-2` name of a built-in decoder, `-3` invalid spec or no name, `-4` spec too long, `-5` out of memory. Before: check that the table is in `codecs[]` |
| `codec_rm` | `model` | `crmrc` (3.7.0): `1` removed, `0` not found |
| `codec_test` | `model` (built-in or table) or `spec` (a table not stored yet), `data` (hex, 64 bytes max), `fport` (default 2) | `test.fields`: `{name: {"v": value, "u": unit}}`, or `test.err` |

`codec_set` is refused when the name is that of a built-in decoder, when the spec is
invalid, or when 8 tables already exist. Unlike the other parameters, a `spec` longer
than 703 characters once URL-encoded is refused, not cut (`codec_test` then answers
`spec trop longue`). Grammar in section 12.

`test.err` is in French; from 3.7.0 a stable code `test.errc` comes with it:

| `test.err` | `test.errc` (3.7.0) | Meaning |
|---|---|---|
| `décodeur inconnu` | `unknown_decoder` | no built-in decoder or table with this `model` |
| `payload hex invalide` | `bad_payload` | `data` is not valid hex (or is empty) |
| `spec invalide` | `bad_spec` | the decode table does not parse |
| `spec trop longue` | `spec_too_long` | the decode table is over 511 characters (703 once encoded) |
| `mémoire insuffisante` | `nomem` | not enough memory on the box for the test |

### History of one sensor

```
GET /lns/api?action=history&id=<name|DevEUI|DevAddr>&fmt=json|csv&n=<max>
```

JSON: `{"name","addr","total","depth","entries":[{"ts":"2026-12-06T10:15:00Z",
"type":"up|up_conf|join|down","fcnt","fport","rssi","snr","sf","len","hex","dec"}]}`,
newest first. CSV header:
`ts_utc,type,fcnt,fport,rssi_dbm,snr_db,sf,len,payload_hex,decoded`.
Unknown sensor: `404` with the body `{"err":"device inconnu"}` (French for "unknown
device"). Not enough memory: `503` with `{"err":"no mem"}`.

### Other actions

| Action | Effect |
|---|---|
| `mode&v=local\|forward` | local LoRaWAN server, or forwarding to an external one. **Up to 3.6.x, any value other than `local`, an empty or missing one included, switches to `forward`.** From 3.7.0, only `local` and `forward` act; any other value changes nothing. Always send one of the two. |
| `relay&v=1\|0` | in `local` mode: forward the frames of undeclared sensors to the external server (`1`, hybrid mode, the default) or send nothing to it (`0`). `on` is accepted for `1`; anything else means `0`. |
| `usb&v=on\|off` | USB stream (section 9). Anything other than `on` turns it off. |
| `adr_engine&v=on\|off` | automatic data-rate engine (since 3.4.1). `1` is accepted for `on`; anything else turns it off. Back to its default at reboot. |
| `adr&id=<DevEUI\|DevAddr>&sf=<7-11>` | ask one sensor to move to this spreading factor (7 to 10 on US915 and AU915). The sensor must be joined. |
| `matter&v=on\|off` | firmware 3.7.0 with the Matter bridge: save the Matter option (in development), applied at the next restart (`POST /reboot`). Verdict `mtrc`: `1` saved, `0` already so, `-1` bad `v`, `-2` no Matter bridge in this firmware, `-3` not saved. |

## 6. HTTP: box configuration

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/config.json` | current settings. Wi-Fi passwords are never returned: `wifi_pswd_set` and `wifi_pswd2_set` tell whether one is stored. |
| `POST` | `/resp` | change settings (form-encoded body). **Always reboots.** |
| `POST` | `/reboot` | reboot |
| `POST` | `/identify` | blink the LED for about 6 s, to find one box among several |
| `GET` | `/led?v=0\|1\|2` | LED off, dim, bright. Without `v`: read. Answer `{"led":N}`. |
| `GET` | `/wifi_scan` | `[{"ssid","rssi","sec":0\|1}]`, 20 networks at most. Takes 1.5 to 3 s. |
| `POST` | `/wifi_test` | try Wi-Fi credentials without saving them. Only while the box is in access-point mode. Takes up to 25 s. |
| `GET` | `/ns_test?host=&port=` | test the link to an external LoRaWAN server: `{"dns","ip","ack","rtt_ms"}` |
| `POST` | `/auth_set` | set the web password: `user=<31 max>&pass=<4 to 31>`. Remove it: `clear=1`. Answer `{"ok":true,"auth":true\|false}`. |

### `POST /resp`

Body `application/x-www-form-urlencoded`. A key that is absent is left unchanged, so a
partial update is possible.

| Key | Value |
|---|---|
| `wifi_ssid`, `wifi_pswd` | main Wi-Fi network |
| `wifi_ssid2`, `wifi_pswd2` | backup Wi-Fi network, used when the main one has no Internet |
| `gw_wifi_mode` | `station` (joins your network) or `soft_ap` (creates its own) |
| `ns_host`, `ns_port` | external LoRaWAN server (UDP packet forwarder), default port `1700` |
| `ns_host_2`, `ns_port_2` | second external server |
| `gw_id` | gateway EUI |
| `freq_region` | `eu868`, `us915`, `au915`, `cn470` |
| `freq_radio0`, `freq_radio1` | radio centre frequencies in Hz |
| `ntp_server` | time server |
| `stat_itv` | statistics period in seconds, 30 to 3600 |
| `wifi_eap_en`, `wifi_eap_meth`, `wifi_eap_ph2`, `wifi_eap_id`, `wifi_eap_user`, `wifi_eap_ca` | WPA2-Enterprise: `1`, `peap\|ttls`, `mschapv2\|pap`, identity, user, CA certificate |

Traps:

- **Wi-Fi passwords** (rules since 3.6.6, the same for the main network and, with
  `wifi_ssid2` / `wifi_pswd2` / `wifi_pswd2_clear`, for the backup one):
  - `wifi_pswd` absent from the body: the stored password is kept.
  - `wifi_pswd=` empty with the **same** `wifi_ssid` as the stored one: the stored
    password is kept.
  - `wifi_pswd=` empty with **another** `wifi_ssid`, or without `wifi_ssid`: the
    password is erased, the network is treated as **open**.
  - `wifi_pswd_clear=1` with `wifi_pswd=` empty: the password is erased whatever the
    SSID (open network).
  - A non-empty `wifi_pswd` always replaces the stored one.
- **Removing a network.** `wifi_ssid2=` (empty) always removes the backup network.
  The main one is removed only with `wifi_ssid=&cfg_loaded=1` (since 3.6.9); the box
  then starts in access-point mode. Without `cfg_loaded=1`, an empty `wifi_ssid` is
  ignored.
- **`cfg_loaded=1`** also lets an empty value erase the optional keys sent with it:
  `ns_host_2`, `ns_port_2`, `ntp_server`, `stat_itv`, `wifi_eap_user`. Leave out the
  keys you do not want to touch.
- **Body size.** A body over 6143 bytes is cut without error.

`POST /wifi_test` takes the same Wi-Fi keys. Answer `{"ok":true,"ip","rssi"}` or
`{"ok":false,"reason":"..."}` with `reason` among `notfound`, `bad_pwd`, `need_pwd`,
`open_pwd`, `dhcp`, `timeout`, `eap_reject`, `eap_fail`, `busy`, `sta` (refused: the
box is not in access-point mode).

## 7. HTTP: backup and restore

| | Export | Import |
|---|---|---|
| Box settings | `GET /export` (no secrets), `GET /export?secrets=1` (with Wi-Fi passwords) | `POST /import`, body = the exported JSON. **Always reboots.** |
| LoRaWAN server | `GET /lns/export`: sensors **with their keys**, decode tables, integrations **with their credentials** | `POST /lns/import`. No reboot. Answer `{"ok":true,"devices":n,"codecs":n,"hooks":n}` |

- `/lns/import` merges: a sensor with the same DevEUI or DevAddr is replaced, a table
  with the same name too, an integration with the same type and URL too. A sensor
  whose `AppKey` is unchanged keeps its session.
- Body size. Up to 3.6.x both imports read 8191 bytes at most: split a larger
  LoRaWAN backup (about 25 sensors and more) into several files, each with the same
  top-level structure. From 3.7.0, `/lns/import` accepts any backup exported by the
  same box (512 bytes per sensor, 1280 per table, 1024 per integration, plus 1 KB:
  about 80 KB on Awaro Pro and LT), `/import` 8 KB; a larger body is refused with
  `413` and `{"err":"body too large","max":<bytes>,"len":<bytes>}`.
- Format of `/lns/export`:
  `{"schema":1,"kind":"awaro-lns","devices":[...],"codecs":[{"name","spec"}],"hooks":[...]}`.
  An OTAA sensor is `{"type":"otaa","deveui","joineui","appkey","name","group","decoder","class","hist"}`.
  This is also a way to declare many sensors in one call.
- `awaro backup` and `awaro restore` wrap these four calls.

## 8. HTTP: firmware update

All calls are `GET /fw`.

| Call | Result |
|---|---|
| `/fw` | `{"cur","hw","auto","avail","err","busy","prog","chk","ist","ierr","checked","list":[...]}` |
| `/fw?action=check` | starts a check and returns at once (since 3.4.0). Poll `/fw` until `chk` is back to `0`; `avail` then holds the newest version and `list` the installable ones. |
| `/fw?action=install&v=<version>` | `{"ok":true,"reboot":true}`: the box reboots, downloads and installs (1 to 3 minutes) |
| `/fw?action=unblock` | clears the block set after repeated failures on one version |
| `/fw?action=cfg&auto=0\|1` | `1`: install new versions automatically. `0`: wait for a manual install. |

- Follow an installation with `ist`: `DOWNLOADING`, `DOWNLOADED`, `UPDATING`,
  `UPDATED`, `FAILED`. On failure, `ierr` gives the cause (`download`, `signature`,
  `hw_mismatch`, `version_blocked`...).
- Confirm with `sys.fw` in `/status`. `install` also answers `reboot:true` when the
  requested version is already running: only `sys.fw` and `ist` tell what happened.
- During the installation, only `/fw` answers.
- Images are signed: the box refuses an image whose signature does not match.

## 9. USB serial

The USB port carries a text console. It gives a program on the host computer the
decoded frames of every sensor without any network setup (the `@LNS` stream) and, from
firmware 3.7.0, the whole HTTP API (the USB API): the box then works as a USB dongle,
with no Wi-Fi needed.

**Link.** 115200 baud, 8N1, no flow control. Awaro Pro and Awaro LT use the native USB
port of the processor, so the baud rate does not matter there; on Linux the port is
`/dev/ttyACM0` (or the stable `/dev/serial/by-id/usb-Espressif_*`), older boards with a
USB bridge are `/dev/ttyUSB0` (section 2). Lines end with `\r\n`.
**Open the port with DTR and RTS de-asserted**, otherwise the box resets (in Python
with pyserial: set `rts = False` and `dtr = False` before `open()`). On Linux and
macOS, lower RTS before DTR: DTR low while RTS is still high is the reset state of
the ESP32, and on a bench an Awaro LT restarted at each opening with the former order
(`awaro` before 0.3.0, lorawan2mqtt bridge before 0.0.3). Only one program can hold
the port: the bridge, the Awaro integration for Home Assistant and `awaro` 0.3.0 lock
it, so stop the program that holds it (or close `awaro log`, a serial monitor) before
another program opens it, or use the network.

### The `@LNS` stream

One line per frame, on by default, in `local` mode only. Turn it on or off with
`GET /lns/api?action=usb&v=on|off`.

```
@LNS {"type":"up","ts":1765000000,"deveui":"AABBCCDDEEFF0011","name":"cellar-probe","group":1,"addr":"01A30001","fport":2,"fcnt":42,"len":4,"data":"00D73C00","rssi":-87,"snr":9.5,"sf":7,"fields":{"temp":{"v":21.5,"u":"°C","c":"temperature"},"hum":{"v":30,"u":"%","c":"humidity"}}}
@LNS {"type":"join","ts":1765000000,"deveui":"AABBCCDDEEFF0011","name":"cellar-probe","group":1,"addr":"01A30001","fport":-1,"fcnt":0,"len":0,"data":"","rssi":-87,"snr":9.5,"sf":7}
```

| Field | Meaning |
|---|---|
| `type` | `up` (uplink) or `join` (join accepted) |
| `ts` | epoch seconds. Before the clock is set, a small number counted from boot. |
| `deveui` | 16 hex. `0000000000000000` for an ABP sensor: use `addr` to tell them apart. |
| `name`, `group` | sensor name, group number (A = 1) |
| `addr` | DevAddr, 8 hex |
| `fport`, `fcnt`, `len` | port (`-1` if none), uplink counter, payload length |
| `data` | decrypted payload, hex |
| `rssi`, `snr`, `sf` | radio measurements of this frame |
| `fields` | decoded values, present when the sensor has a decoder (since 3.4.0) |
| `fields.<name>.v` | number |
| `fields.<name>.u` | unit, may be empty |
| `fields.<name>.c` | Home Assistant device class, when known |

How to read it:

- Search for `@LNS ` anywhere in the line, not only at its start: the first line after
  the prompt is glued to it.
- Other lines (logs, prompt, colours) are noise: skip them.
- Skip a line whose JSON does not parse.
- The stream carries uplinks and joins only: no downlink, no acknowledgement.

`pip install lorawan2mqtt` (0.0.3 or later) provides a bridge from this stream to MQTT
and Home Assistant discovery (`python -m lorawan2mqtt.usb_bridge --port <port>`, early
preview; broker password through `LORAWAN2MQTT_MQTT_PASS` or `--mqtt-pass-file`, not on
the command line), and `awaro log --port <port>` prints the frames in readable form.
Next to Home Assistant, the bridge runs as a systemd service (Home Assistant Container or
Core) or as an add-on (Home Assistant OS, preview): see the lorawan2mqtt repository.
For Home Assistant itself, the Awaro integration (below) reads the box without a broker
or a bridge; the bridge remains the way for Domoticz, Node-RED and other tools.

### The USB API (firmware 3.7.0 and later)

The HTTP API of this reference, carried over the serial line: each request is replayed
against the box's own web server, so the routes, parameters, verdicts and answers are
the same. It works whatever the Wi-Fi state (station, access point, no network).
Whoever holds the USB cable controls the box: the web password, when one is set, does
not apply here.

**Request**, host to box, one line:

```
api <id> <METHOD> <path>[?<query>] [<body>]
```

- `id`: 1 to 8 characters `[A-Za-z0-9]` chosen by the host, repeated in the answer.
- `METHOD`: `GET` or `POST`, upper case.
- `path?query`: exactly what follows `http://<ip>` in the HTTP API.
- `body`: `POST` only, form-encoded (`k=v&k2=v2`).
- Fields separated by one space; no field contains a space. Terminator CR, LF or CRLF.
- The line plus its CR: 1024 characters at most (`414` beyond).
- Characters sent as they are: `A-Z a-z 0-9 _ . - ~ : / @ ! $ ( ) * , ;` and
  `? & = % +`. Everything else is percent-encoded, in particular `"` (`%22`), `\`
  (`%5C`), `#` (`%23`), `'` (`%27`) and any non-ASCII byte; a space inside a value is
  `+` (or `%20`), a literal `+` is `%2B`. The console would otherwise split the line or
  interpret the quote.
- Parameter limits are those of the HTTP API (counted on the encoded value, a longer
  value is cut without error; `/lns/api` query string under 900 characters).

```
api 1 GET /status
api 2 GET /lns/api?pn=50
api 3 GET /lns/api?action=add_otaa&deveui=AABBCCDDEEFF0011&joineui=1122334455667788&appkey=00112233445566778899AABBCCDDEEFF&name=cellar-probe&decoder=LHT65N
api 4 POST /resp wifi_ssid=MyWifi&wifi_pswd=secret&gw_wifi_mode=station
api 5 POST /identify
```

**Answer**, box to host, exactly one line ended by LF:

```
@API <id> <status> <body>
```

- `body`: what the HTTP route returns (JSON for the API routes), on one line (a raw CR
  or LF of the body becomes a space). An error of the USB layer itself is
  `{"err":"<short reason>"}`, with `"max":<n>` for `414` and for an answer too large.
  An empty body gives `@API <id> <status> ` (a space after the status).
- The line can be long (tens of kilobytes for a full `/lns/api` state): read until LF.
  Largest answer: 512 KB on Awaro Pro and LT, 64 KB on older boards with extended
  memory, 32 KB without. A history of 1000 frames (about 300 KB) fits on Pro and LT;
  elsewhere ask fewer entries with `n=`.
- The answer is never split by other output, but the echo of the request and the
  prompt come around it: search the marker `@API <id> ` anywhere in the stream.
- One request at a time: send the next one after the previous `@API` line. What
  arrives meanwhile is buffered by the box (4 KB on the USB console of Awaro Pro and
  LT, 2 KB on the UART console of older boards) and the rest is lost, with no flow
  control: several requests sent at once can lose the end of a line and the next one.

| Status | Meaning |
|---|---|
| `200`… | the status of the HTTP route; read the verdict fields as over HTTP |
| `400` | bad request line: missing field, bad id or method, body with `GET`, path not starting with `/`, raw space |
| `403` | route or action not allowed over USB |
| `404` | unknown route |
| `405` | known route, other method |
| `414` | line too long |
| `429` | busy: another request is being served; retry (3 retries are fine) |
| `500` | the answer was cut by the web server |
| `503` | not enough memory, answer too large, or no answer from the web server within 15 s |

After a `500`, or a `503` for memory or size, the action may have run: read the state
again (`GET`) before repeating it.

`POST /resp`, `POST /reboot` and `GET /fw?action=install&v=` restart the box after
answering (the `@API` line is sent first). On an Awaro LT a software restart keeps the
USB port: the host keeps the same port open under the same name, the box goes silent,
then its start-up lines and the `@LNS` stream come back. To know that it restarted,
read `sys.uptime` (`GET /status`): it starts again from 0. On other boards, assume
that the port may disappear and come back, possibly under another name
(`/dev/ttyACM1`, another `COM` number): then look for the box again. A power cut or a
pulled cable always closes the port.

Routes allowed over USB: `GET /status` (`sys.usbapi` is `1`), `GET /lns/api` with every
action except `matter_qr` (an image) and `history` with `fmt=csv` (use `fmt=json`, the
default), `GET /config.json`, `GET /fw` with `check`, `install`, `unblock` and
`cfg&auto=` (not `cfg` with `url=`), `GET /wifi_scan`, `GET /led`, `POST /resp`,
`POST /reboot`, `POST /identify`. **Not** over USB (answer `403`): `/export`,
`/import`, `/lns/export`, `/lns/import`, `/auth_set`, `/wifi_test`, `/ns_test`, the web
pages and the region presets (`/eu868`, `/us915`, `/au915`, `/cn470`). Keys go in over
USB, they never come out: back up over the network.

**Discovery.** Open each candidate port with DTR and RTS de-asserted, send `\r` then
`api 0 GET /status\r`. A line containing `@API 0 200 {` with `sys.fw` and `sys.hw`
within 2 s is an Awaro with the USB API. No `@API` line: the firmware is older than
3.7.0 (it answers `api` with the console's "Unrecognized command" text); fall back to
`info json` and the `@LNS` stream.

The `@LNS` lines keep flowing between answers. From 3.7.0 they never carry invalid
JSON: a decoded value that is NaN or infinite comes out as `null`.

`awaro <command> <port>` (CLI 0.3.0) uses the USB API, waits for a restart by
`sys.uptime`, and finds the port again by its USB serial number if it comes back under
another name: `awaro status /dev/ttyACM0`,
`awaro wifi COM7 --ssid MyWifi --password - --wait`, `awaro lns /dev/ttyACM0 add ...`.

### Through a lorawan2mqtt bridge (bridge 0.0.3 and later, firmware 3.7.0 and later)

When a lorawan2mqtt bridge holds the USB port (service or Home Assistant add-on), it
relays requests published on the broker to the USB API, while it keeps reading the
frames: no need to stop it.

| Topic | Retained | Content |
|---|---|---|
| `lorawan2mqtt/bridge/request/api` | no | `{"transaction":"t1","method":"GET","path":"/lns/api","query":{...}}` (`query` and `body` may be objects) |
| `lorawan2mqtt/bridge/response/api` | no | `{"transaction":"t1","status":"ok","code":200,"data":{...}}`, `data` being the box's answer |
| `lorawan2mqtt/bridge/info` | yes | bridge version, relay mode, the box: `usbapi`, firmware, sensors |

- The bridge's relay mode (`--relay`, `L2M_RELAY` for the service, `relay` for the
  add-on) decides what goes through: `lns` (default) the LoRaWAN server (`GET
  /lns/api`, every action except turning the USB stream off) and reading (`/status`,
  `/config.json`, `/fw` without action); `all` also the settings (`POST /resp`),
  reboot and firmware update; `off` nothing.
- Errors of the bridge itself: `400` bad request, `403` route not relayed, `429` too
  many requests waiting, `501` box without the USB API, `503` port lost, `504` no answer.
- Whoever can publish on the broker acts on the box: keep the broker protected by a
  password.
- CLI 0.3.0: give the box as `mqtt://[user@]broker[:port]`, with the broker password in
  `AWARO_MQTT_PASS` or the file named by `AWARO_MQTT_PASS_FILE`:
  `AWARO_MQTT_PASS=... awaro lns mqtt://user@127.0.0.1:1883 sensors`.

### The Awaro integration for Home Assistant

An integration for Home Assistant 2026.2 and later, installable through HACS as a
custom repository: `https://github.com/Di-Ny/awaro-homeassistant` (type Integration).
It reads the box directly: no broker, no bridge. One entry per box, by USB or by the
network.

- **USB**: the box plugged into the Home Assistant machine is discovered on its ESP32
  native port (`303A:1001`, Awaro Pro and LT; older boards with a USB-serial chip:
  network). The integration holds the port (only one program can: stop the bridge
  first) and reads the `@LNS` stream; with firmware 3.7.0 and later it also uses the
  USB API to declare a sensor, change its decoder, remove it and send downlinks. With
  firmware 3.6.x over USB: measurements only.
- **Network**: the integration creates on the box a webhook integration named
  **Home Assistant** (one of the 5 slots, with a bearer token) through which the box
  pushes each frame. It removes it when the entry is deleted: do not delete it on the
  box. When the box cannot reach Home Assistant (plain `http`, the local network
  address set in Home Assistant), the integration reads the recent packets of
  `GET /lns/api` every 30 s instead.
- In Home Assistant: one device per sensor (named by its DevEUI, or its DevAddr for
  ABP), one entity per decoded value, diagnostics (RSSI, SNR, SF, last seen, join
  status), the action `awaro.send_downlink` (returns the verdict of the box, `dlrc`).
  The AppKey typed in Home Assistant goes to the box only.
- Do not use it together with the `ha` integration (section 10) or the bridge for the
  same box: the sensors would show twice.

### Commands

The console prompt is `awaro> `. End each command with a carriage return. The console
starts a few seconds after power-up: a command sent earlier is lost.

| Command | Answer |
|---|---|
| `help` | list of commands |
| `info` | `key=value` lines: `name`, `mac`, `host`, `mode` (`ap`\|`sta`), `ssid`, `rssi`, `ip`, `eui`, `fw`, `hw`, `uptime`, `reset` |
| `info json` | the same in one JSON line |
| `wifi` | current network, main and backup SSID, Internet status |
| `temp` | box temperature |
| `lns` | mode, number of sensors, list of sensors (no keys) |
| `matter status` | Matter bridge state (boxes with Matter) |
| `matter window` | reopen Matter pairing for 15 minutes |
| `matter reset` | **forget every Matter controller**, then reboot |

Commands that change the configuration are locked on the console. Use the HTTP API of
sections 5 and 6 for them.

## 10. Integrations: what the box sends

An integration receives one message per event:

- `up`: every application uplink;
- `join`: a sensor has joined (`fport` is `-1`, `data` is empty);
- `test`: the Test button or `hook_test` (DevEUI `0000000000000000`, name `test`).

Common message, used by `webhook` and `mqtt`:

```json
{"type":"up","ts":1786289142,"deveui":"AABBCCDDEEFF0011","name":"cellar-probe","group":1,
 "decoder":"S31-LB","addr":"01000001","fport":2,"fcnt":4,"len":11,
 "data":"0E4400000000800116022A","rssi":-47,"snr":9.2,"sf":7,
 "decoded":{"bat":3.652,"temp":27.8,"hum":55.4}}
```

- `decoded` is present when the sensor has a decoder and the frame decodes.
- `"replay":true` marks a frame sent late, after a network outage. Replay exists only
  for sensors with history turned on (`set_hist`).
- `group` is a number: A = 1.
- ABP sensors have no DevEUI: `deveui` is `0000000000000000`. Tell them apart with `addr`.
- Identity of a sensor in topics and device ids: its DevEUI, or for an ABP sensor its
  DevAddr (8 hex) since 3.7.0, in the MQTT topics, the Home Assistant ids, ThingsBoard
  and Matter. Up to 3.6.x every ABP sensor shared `0000000000000000` (one topic, one
  Home Assistant device): automations reading that shared topic need updating after
  the update to 3.7.0.

Health of each integration: `hooks[].state`, `hooks[].smsg` and, from 3.7.0,
`hooks[].conn` in `GET /lns/api`. The connection to a broker takes about 20 s after
`hook_add`: test after that. `smsg` texts are in French:

| `smsg` | Meaning |
|---|---|
| `MQTT non connecté (broker ?)` | not connected yet, or no broker at this address |
| `broker injoignable (TCP)` | wrong host or port, broker stopped, firewall |
| `authentification refusée (token ?)` | user name and password, or ThingsBoard token, refused |
| `connexion refusée par le broker` | refused for another reason: see the broker's log |
| `publish MQTT refusé` | the broker refused a message |
| `HTTP <code>` | webhook answer; 400 and above is a failure |
| `heap interne insuffisant`, `client MQTT KO (heap ?)` | not enough memory (boxes without extended memory: one MQTT connection at a time) |
| suffix `· N à rejouer` | N frames waiting to be replayed after an outage |

### Webhook

`POST` to the URL, `Content-Type: application/json`, body as above. Timeout 6 s, one
retry. Success is any HTTP status below 400. The response body is not read: a webhook
cannot answer with a downlink.

### MQTT

- Publishes on `<prefix>/<DevEUI>/up`, QoS 1, not retained. Default prefix: `lns`.
  Example: `lns/AABBCCDDEEFF0011/up`.
- Body as above.
- No last-will message and no availability topic.

### Home Assistant and Domoticz (`ha`)

MQTT discovery: sensors appear without any configuration on the Home Assistant side.
For Home Assistant, the Awaro integration (section 9) is the alternative without a broker.

- Discovery, retained: `homeassistant/sensor/awaro_<DevEUI>/<field>/config`

```json
{"name":"temp","uniq_id":"awaro_AABBCCDDEEFF0011_temp",
 "stat_t":"awaro/AABBCCDDEEFF0011/state","val_tpl":"{{ value_json.temp }}",
 "stat_cla":"measurement","unit_of_meas":"°C","dev_cla":"temperature",
 "dev":{"ids":["awaro_AABBCCDDEEFF0011"],"name":"cellar-probe","mf":"FURGO","mdl":"Awaro LNS"}}
```

- State, not retained: `<prefix>/<DevEUI>/state`, default prefix `awaro`

```json
{"rssi":-47,"snr":9.2,"sf":7,"fcnt":4,"fport":2,"data":"0E44...","bat":3.652,"temp":27.8,"hum":55.4}
```

- Each sensor is one device, with one entity per decoded field plus three diagnostic
  entities: `rssi`, `snr`, `sf`.
- Every entity is a `sensor`. A door or leak state arrives as a number, 0 or 1.
- The device class comes from the unit of the field:

| Unit | Device class |
|---|---|
| `°C` | `temperature` |
| `%` | `humidity` (`battery` when the field name starts with `bat`) |
| `V`, `mV` | `voltage` |
| `hPa`, `Pa` | `pressure` |
| `lx` | `illuminance` |
| `dBm` | `signal_strength` |
| `A`, `mA` | `current` |
| `W` | `power` |
| `kWh` | `energy` |
| `ppm` | `carbon_dioxide` |

- The box itself is a device `awaro_gwXXXXXX`, with `temp`, `tempMax`, `rssi`, `heap`
  and `uptime`, published on `<prefix>/gwXXXXXX/state`.
- Deleting a sensor on the box does not remove its entities from Home Assistant:
  delete the device there.

### ThingsBoard (`tbgw`)

The box connects as a ThingsBoard **gateway device** with the access token of that
device. Each sensor becomes a ThingsBoard device named after its DevEUI (its DevAddr
for ABP).

- `v1/gateway/connect`: `{"device":"AABBCCDDEEFF0011","type":"Awaro Sensor"}`
- `v1/gateway/attributes`:
  `{"AABBCCDDEEFF0011":{"devEui":"AABBCCDDEEFF0011","friendlyName":"cellar-probe","group":1,"decoder":"S31-LB"}}`
- `v1/gateway/telemetry`:

```json
{"AABBCCDDEEFF0011":[{"ts":1786289142000,"values":{"fport":2,"fcnt":4,"rssi":-47,"snr":9.2,
 "sf":7,"rxCount":5,"fcntDown":0,"data":"0E44...","bat":3.652,"temp":27.8,"hum":55.4}}]}
```

The box also reports its own health on `v1/devices/me/attributes` (`fw`, `ip`, `ssid`,
`rssi`, `uptime`, `lnsDevices`...) and `v1/devices/me/telemetry` (`rxReceived`,
`freeHeap`, `txEmitted`, `fwState`...).

Shared attributes of the gateway device that the box obeys:

| Attribute | Value | Effect |
|---|---|---|
| `identify` | `true` | blinks the LED |
| `otaAuto` | `true` \| `false` | automatic or manual firmware updates |
| `otaTargetVersion` | `"3.6.10"` | with automatic updates: install this version if it is newer than the running one |
| `wifiForce` | `1` \| `2` | try the main or the backup Wi-Fi network once, then come back. Processed once per new value. |
| `wifiSwap` | any new value | exchange the main and backup networks, then reboot (since 3.6.6) |

### Matter bridge

An option in development, on boxes whose firmware has the Matter bridge (a `matter`
object in `GET /lns/api`). The box is then a Matter bridge and each sensor a bridged
device. From firmware 3.7.0 the option is **off by default** (a box paired before 3.7.0
keeps it on): turn it on with the **Matter (in development)** box of the Integrations
panel of `/lns`, or `action=matter&v=on` (section 5); it takes effect at the next
restart. The choice is also the key `lns_matter` (`1`/`0`) of the configuration
backup (`/export`, `/import`). `GET /lns/api` gives
`"matter":{"up":true,"fabrics":n,"eps":n,"enabled":true,"restart":false,"epmax":14}`.
At most **14 sensors** are exposed (`epmax`): beyond, the others do not appear in the
Matter controller. With a ThingsBoard integration, a box with Matter also publishes
`matterEnabled`, `matterFabrics` and `matterSensors` in its attributes (3.7.0).

| Decoded field | Matter device |
|---|---|
| unit `°C` | Temperature Sensor |
| unit `%` | Humidity Sensor |
| unit `hPa` or `Pa` | Pressure Sensor |
| unit `lx` | Light Sensor |
| unit `ppm` | Air Quality Sensor (CO2) |
| name starting with `bat`, unit `%`, `V` or `mV` | battery level of the device |

One field per kind and per sensor: a second temperature of the same sensor is not
exposed. The bridge is not certified by the Connectivity Standards Alliance.

## 11. Downlinks from MQTT and ThingsBoard

### MQTT (`mqtt` and `ha` integrations)

The box subscribes on the same broker, with the same prefix:

| Topic | Payload |
|---|---|
| `<prefix>/<id>/dl` | `{"fport":2,"data":"030001","confirmed":false}` |
| `<prefix>/dl` | same, plus `"id":"<name\|DevEUI\|DevAddr>"` |

```bash
mosquitto_pub -t 'lns/AABBCCDDEEFF0011/dl' -m '{"fport":2,"data":"030001"}'
```

- `<id>` is the sensor name, its DevEUI or its DevAddr. `fport` defaults to 1.
  `data` is hex, 51 bytes at most.
- **No answer is published.** Watch for the result in `packets[]` (`GET /lns/api`).
- **Do not publish these commands with the retain flag**: the broker would deliver
  them again at each reconnection of the box.
- A command published while the box is offline is lost.

### ThingsBoard

Server-side RPC to the sensor device, method `downlink`:

```json
{"method":"downlink","params":{"fport":2,"data":"01AF","confirmed":false}}
```

The box answers `{"success":true}` when the downlink is accepted, `{"success":false}`
otherwise.

Delivery rules are those of section 5 (class A waits for the next uplink).

## 12. Decoders

A decoder turns the payload into named values. A sensor has one decoder, set by name.

### Built-in decoders

Read the live list in `builtins[]`. In 3.6.10:

- **Whole brands**: `Milesight`, `Elsys`, `SenseCAP`, `Browan`.
- **Generic**: `cayenne` (Cayenne LPP).
- **Dragino**: `AQS01-L`, `AQS02-L`, `CO2-LE`, `CPL03-LB`, `CS01-LB`, `D2x-LB`,
  `DDS20-LB`, `DDS45-LB`, `DDS75-LB`, `DS03A-LB`, `LDDS20`, `LDDS45`, `LDDS75`, `LDS02`,
  `LDS12-LB`, `LHT52`, `LHT65`, `LHT65N`, `LMS01-LB`, `LSE01`, `LT-22222-L`, `LTC2-LB`,
  `LWL02`, `LWL04`, `MDS200-LB`, `PS-LB`, `S31-LB`, `SE01-LB`, `SN50V3-LB-MOD0` to
  `SN50V3-LB-MOD8`, `SPH01-LB`, `SVC01-LS2`, `T68DL`, `TrackerD`, `TS01-LB`, `WL03A-LB`.
- **Others**: `Vicki` (MClimate), `VentilO` (Watteco), `FurgoNode`, `Hautense` (FURGO).

Names are not case-sensitive. Field names depend on the decoder: `bat`, `temp`, `hum`,
`co2`, `illum` and `distance` are common. To learn the fields of a decoder, run
`codec_test` on a real payload, or read `decoded` in the first message.

### Decode tables

For a sensor without a built-in decoder, a table describes where each value sits in
the payload. Tokens are separated by spaces:

```
field:type@offset[/div][+add|-add][#unit]
@port
```

| Part | Meaning |
|---|---|
| `field` | name, letters, digits and `_`, 19 characters max |
| `type` | `u8 i8 u16 i16 u24 i24 u32 i32 f32`, big-endian. Add `l` for little-endian: `u16l`, `i24l`... |
| `offset` | byte position in the payload, from 0 |
| `/div` | divisor: `/10`, `/100`. A fraction multiplies: `/0.5` doubles. |
| `+add`, `-add` | constant added after the division (since 3.6.4) |
| `#unit` | unit, 7 characters max. It also sets the Home Assistant device class. |
| `@port` | the fields that follow apply to this FPort only. `@*`: any port again. |

Examples:

```
temp:i16@0/10#°C hum:u8@2/2#% bat:u16@3/1000#V
@2 temp:i16@0/10#°C hum:u8@2/2#% @5 bat:u16@0/1000#V
```

Limits: 8 tables, 24 fields per frame. Shareable tables and a request form for new
decoders live in the [lorawan2mqtt codec database](https://github.com/lorawan2mqtt/lorawan2mqtt).

## 13. Limits

| Item | Limit |
|---|---|
| Sensors | up to 128 declared sensors on Awaro Pro and Awaro LT (`max` in `GET /lns/api`) |
| Matter bridge | 14 sensors exposed at most (`matter.epmax`, 3.7.0) |
| Names (sensor, integration, decoder, table) | 23 characters once URL-encoded; longer is cut without error |
| `id` of `del`, `set_*`, `adr` | 19 characters once URL-encoded (a DevEUI or DevAddr fits) |
| Integrations | 5 |
| Decode tables | 8, spec of 511 characters (703 once URL-encoded, longer is refused), 24 fields per frame |
| Downlink | FPort 1 to 223, 51 bytes, one waiting per sensor |
| Packet log | `pkmax` in `GET /lns/api` |
| History | 100 or 1000 frames per sensor, lost at reboot |
| `/lns/api` query string (after `?`) | 899 characters; a longer one is ignored and only the state comes back |
| USB API request line | 1023 characters plus the terminator (firmware 3.7.0 and later) |
| Request bodies | `/resp` 6143 bytes; `/import` and `/lns/import` 8191 bytes up to 3.6.x; from 3.7.0 `/import` 8 KB and `/lns/import` the size of a full backup of the box (about 80 KB on Pro and LT), `413` beyond |
| Connections | 4 at a time, one request processed at a time |
| Slow calls | `/wifi_test` up to 25 s, `/ns_test` up to 18 s, `/wifi_scan` up to 3 s: the box answers nothing else meanwhile |

Version notes: decoded `fields` on USB and asynchronous update check since 3.4.0;
`adr_engine` since 3.4.1; `pn`, `ack`, `late` and immediate downlinks since 3.5.7;
longer tables and `+add` since 3.6.4; verdicts `addrc` and `hkrc` since 3.6.5;
Wi-Fi password rules of section 6 and `wifiSwap` since 3.6.6; `cfg_loaded` since 3.6.9;
since 3.7.0: USB API and `sys.usbapi`, verdicts `delrc`, `clsrc`, `decrc`, `csetrc`,
`crmrc`, `mtrc`, `test.errc`, `hooks[].conn`, `hgroups` written `AC`, Matter as an
option off by default (`matter.enabled`, `restart`, `epmax`, `lns_matter`), `mode` acting on
`local`/`forward` only, ABP sensors identified by their DevAddr, full LoRaWAN backup
import (`413` beyond the limit), NaN and infinite values sent as `null`.
