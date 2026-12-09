# awaro

Companion CLI of **Awaro**, an autonomous LoRaWAN gateway with its own LoRaWAN
server (hardware product), see <https://awaro.fr>. One command line for people,
scripts and AI agents: everything the box does, without opening its web page.

```bash
pip install awaro
```

## Talking to a box

Every box command takes the box as its first argument:

- an IP address or host name: `192.168.1.50`, `awaro-A1B2C3.local` (HTTP API);
- or a serial port: `COM7`, `/dev/ttyACM0`, or `--port <port>` (USB API, firmware
  3.7.0+: no Wi-Fi needed, the box works as a USB dongle);
- or `mqtt://[user@]broker[:port]` for a box held on USB by a
  [lorawan2mqtt](https://github.com/lorawan2mqtt/lorawan2mqtt) bridge (0.0.3+, box
  firmware 3.7.0+): the command goes through the broker and the bridge, which keeps
  the port. The broker
  password comes from `AWARO_MQTT_PASS` or the file named by `AWARO_MQTT_PASS_FILE`,
  never from the command line.

Over the network, the commands work with firmware 3.6.x too, except `lns matter`
(3.7.0+). A serial port or an `mqtt://` address needs firmware 3.7.0+, with its USB
API: on an older box the CLI says so (exit code `5`) and the network still works.

`AWARO_TARGET` sets a default box, `AWARO_AUTH=user:pass` (or `-a user:pass`) its web
password. Over USB the web password does not apply.

For scripts and agents:

- `--json` prints the raw JSON answer of the box (secrets masked).
- Output is UTF-8 without BOM. Windows PowerShell 5.1 re-encodes it, adding a
  BOM, when it passes it to another program or writes it with `>`: read such
  output with a BOM-tolerant decoder (Python: `encoding="utf-8-sig"`), or call
  `awaro` from `cmd.exe`, PowerShell 7 or a subprocess.
- Exit codes: `0` ok, `1` refused by the box (the reason is on stderr), `2` usage,
  `3` box unreachable, `4` web password needed, `5` firmware too old.
- Destructive commands (`rm`, `clear`, `hook clear`, `table rm`, `reboot`, `wifi`,
  `restore`, `update --install`) ask for confirmation, or need `--yes` when there is
  no terminal.
- Keys, passwords and tokens are never printed. Give `-` instead of the value to read
  it from stdin: `--appkey -`. The Matter pairing code, integration user names and
  the path of integration URLs (where a token often hides) are masked too, unless
  `--show-secrets`.

## Commands

```bash
awaro find --json                          # boxes on the network and on USB ports
awaro find --port /dev/ttyUSB0             # also check this port (see below)
awaro status COM7                          # health report (here over USB)
awaro config 192.168.1.50                  # settings, no passwords
awaro wifi COM7 --ssid MyWifi --password - --yes --wait   # set up Wi-Fi over USB
awaro wifi 192.168.1.50 --scan             # networks the box sees
awaro server 192.168.1.50 --host eu1.cloud.thethings.network:1700 --yes  # external server
awaro identify 192.168.1.50                # blink the LED
awaro reboot COM7 --yes --wait              # restart and wait until it answers again

awaro qr "LW:D0:1122334455667788:AABBCCDDEEFF0011:AABB1122:C757"   # decode a QR code
awaro qr A840410000001234                  # a Dragino QR code: the DevEUI alone

awaro lns 192.168.1.50                     # LoRaWAN server overview
awaro lns 192.168.1.50 sensors             # declared sensors and their status
awaro lns 192.168.1.50 add --qr "LW:D0:..." --appkey - --name cellar --decoder LHT65N
awaro lns 192.168.1.50 add --deveui AABBCCDDEEFF0011 --joineui 1122334455667788 --appkey -
awaro lns 192.168.1.50 add-abp --devaddr 01A30001 --nwkskey - --appskey ...
awaro lns 192.168.1.50 rm cellar --yes
awaro lns 192.168.1.50 clear --yes          # every sensor
awaro lns 192.168.1.50 set-decoder cellar S31-LB
awaro lns 192.168.1.50 set-class valve01 c
awaro lns 192.168.1.50 set-history cellar on # keep the last 100 frames (1000 also)
awaro lns 192.168.1.50 history cellar --csv
awaro lns 192.168.1.50 packets --n 50 --sensor cellar
awaro lns 192.168.1.50 downlink valve01 03FF --fport 5
awaro lns 192.168.1.50 decoders            # built-in decoders by brand, your tables
awaro lns 192.168.1.50 test Milesight 01756403673401046865   # decode without storing
awaro lns 192.168.1.50 table set MyProbe temp:i16@0/10#°C hum:u8@2/2#%
awaro lns 192.168.1.50 table rm MyProbe --yes
awaro lns 192.168.1.50 hooks               # integrations and their health
awaro lns 192.168.1.50 hook add ha mqtt://192.168.1.10:1883 --user ha --password -   # waits for the broker connection
awaro lns 192.168.1.50 hook add mqtt mqtt://10.0.0.2:1883 --groups A,C   # groups A and C only
awaro lns 192.168.1.50 hook add webhook https://example.com/in --token -
awaro lns 192.168.1.50 hook add tbgw mqtts://tb.example.com:8883 --token -
awaro lns 192.168.1.50 hook test 0
awaro lns 192.168.1.50 hook rm 0 --yes
awaro lns 192.168.1.50 hook clear --yes
awaro lns 192.168.1.50 mode local          # or forward: the value is required
awaro lns 192.168.1.50 usb on              # USB event stream
awaro lns 192.168.1.50 relay off           # local mode: undeclared sensors not forwarded
awaro lns 192.168.1.50 matter on           # Matter bridge (in development, firmware 3.7.0+): at the next restart
awaro lns 192.168.1.50 adr off             # ADR engine; adr <sensor> <sf> moves one sensor

awaro backup 192.168.1.50                  # sensors (with keys), integrations, settings
awaro restore 192.168.1.50 backup.json --yes
awaro update 192.168.1.50 --install latest --yes
awaro api COM7 GET "/lns/api?pn=5"         # raw request to any route
AWARO_MQTT_PASS=... awaro lns mqtt://user@127.0.0.1:1883 sensors   # through the bridge

awaro log --port /dev/ttyACM0 --json       # live decoded frames, one JSON per line
awaro bridge --port /dev/ttyACM0 --mqtt-host 127.0.0.1   # MQTT + HA discovery
```

`awaro lns <command> --help` lists the options of each command.

## Which serial ports `find` writes to

`awaro find` sends text to a port to recognise an Awaro. By default it only does
so on the native USB port of an ESP32 (Espressif, USB JTAG/serial debug unit: Awaro
Pro and LT). CH340, CP210x and other candidate ports are listed as "not probed":
the same chips drive Zigbee and Z-Wave sticks, which unexpected text can disturb.
Check one of them by name with `--port <port>`; `--probe-all` writes to all of them,
on a machine where you know no such stick is plugged.

## On Linux

- The port of an Awaro Pro or LT is `/dev/ttyACM0`; `awaro find` also prints its
  stable name, `/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_<MAC>-if00`,
  which does not change with the plug order.
- Your user must be in the `dialout` group to open it.
- Opening the port never restarts the box (checked on an Awaro LT), and takes a lock:
  while the lorawan2mqtt bridge holds the port, `awaro ... --port` says the port is in
  use instead of stealing its lines. Go through the bridge (`mqtt://...`), use the
  box's IP address, or stop the bridge first.

## Over USB

The USB API (firmware 3.7.0+) carries the same HTTP API over the serial port; the
CLI handles its framing. What differs from the network:

- `backup` and `restore` need the network: over USB the box never sends keys out.
  `history` is always fetched as JSON (`--csv` is made by the CLI).
- A request line holds 1023 characters: a longer one is refused before sending,
  with the names of the values to shorten.
- An answer holds 512 KB on Awaro Pro and LT, 64 KB or 32 KB on older boards. A
  `history` too large shows the newest frames that fit (`--n` to choose); a
  `packets --n` too large says how many to ask.
- A change answered `500` or `503` may have been applied: the CLI never repeats
  it, reads the box again and says whether the change is there.
- After a restart (`wifi`, `reboot`, `update --install`) the port may come back
  under another name: the CLI finds it again by its USB serial number.

`awaro log` and `awaro bridge` read the USB event stream: every LoRaWAN frame
arrives already decoded by the gateway (firmware 3.4.0+), with named values, units
and Home Assistant device classes:

```
12:23:08  up   cellar           SF12 RSSI -84  bat=3.87V  temp=24.33°C
```

The bridge implementation lives in the open-source
[lorawan2mqtt](https://github.com/lorawan2mqtt/lorawan2mqtt) project, installed as a
dependency. The full API is documented in the
[Awaro API reference](https://github.com/Di-Ny/awaro/blob/main/docs/en/api-reference.md).

## For programs (0.4.0)

For a program that keeps a box connected (the [Awaro integration for Home Assistant](https://github.com/Di-Ny/awaro-homeassistant) is built on these modules):

```python
import asyncio
from awaro.aio import AsyncUsbLink, AwaroApi

async def main():
    link = AsyncUsbLink("/dev/serial/by-id/usb-Espressif_USB_JTAG_serial_debug_unit_AA:BB:CC:DD:EE:FF-if00",
                        serial_number="AA:BB:CC:DD:EE:FF",
                        on_event=print)                 # every @LNS frame, in the loop
    await link.start(wait=5)
    api = AwaroApi.usb(link)                            # or AwaroApi.http("192.0.2.10")
    print((await api.status())["sys"]["fw"])
    res = await api.downlink("AABBCCDDEEFF0011", 2, "0100")
    print(res.ok, res.code, res.reason)                 # the box's verdict
    await link.stop()

asyncio.run(main())
```

- `awaro.link.UsbLink` holds the port: one reader thread for the event stream and the
  answers, one request at a time, the request in flight failed at once when the port
  goes away, the port opened again (found by its USB serial number when renamed), a
  port held by another program reported as `busy`.
- `awaro.aio.AwaroApi` checks the verdict of each action (or the returned lists on
  firmware without verdicts) and returns `Result(ok, code, reason, state)`.
- `awaro.events` turns a stream line, a webhook body or a `packets[]` entry into one
  `Uplink` shape, with the sensor identity rule (DevEUI, DevAddr for ABP) and the unit to
  device class table of the firmware.
