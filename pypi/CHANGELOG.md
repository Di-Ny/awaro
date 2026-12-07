# Changelog of the `awaro` command-line tool

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The gateway firmware
has its own changelog at the root of this repository.

## [0.3.0] - unreleased

### Added
- USB transport: every box command also works over the USB serial port (`COM7`,
  `/dev/ttyACM0` or `--port`), through the USB API of firmware 3.7.0. An older firmware
  is detected and named, with the minimum version. A request over 1023 characters is
  refused before sending; a change answered 500 or 503 is checked by reading the box
  again, never repeated; a history too large for the board shows the newest frames
  that fit; after a restart the port is found again by its USB serial number.
- `awaro find` lists the Awaro Pro and LT on their native USB port (Espressif), checks
  each port without resetting the box, tells a box with the USB API from an older
  stream-only one, lists boxes protected by a web password, and has `--json`. It only
  writes to ESP32 native USB ports by default: CH340 and CP210x ports (also used by
  Zigbee and Z-Wave sticks) are listed as not probed, unless named with `--port` or
  `--probe-all` is given.
- `awaro server`: shows or changes the external LoRaWAN network server (`ns_host`,
  `ns_port`, second server). `awaro lns ... relay on|off`: in local mode, forward the
  frames of undeclared sensors to that external server (hybrid), or keep all traffic
  local.
- `--show-secrets`: without it, the Matter pairing code, integration user names and
  the path of integration URLs are masked in every output.
- `awaro qr`: decodes a LoRaWAN QR code (TS018: JoinEUI, DevEUI, ProfileID, serial...)
  and checks its CRC-16 checksum.
- `awaro lns ... add --qr`: DevEUI and JoinEUI from the QR code; the AppKey stays a
  separate option. Also `add-abp`, `rm`, `clear`, `sensors`, `set-decoder`, `set-class`,
  `set-history`, `history` (JSON or CSV), `packets --n`, `table set`, `table rm`,
  `hooks`, `hook add` (webhook, mqtt, ha, tbgw), `hook rm`, `hook test`, `hook clear`,
  `mode`.
- `awaro wifi`: shows, scans or changes the Wi-Fi, over the network or over USB, with
  `--wait` to get the new IP address over USB. The stored password is never erased by
  accident.
- `awaro config`, `awaro identify`, `awaro reboot`, and `awaro api` for a raw request
  to any route.
- `--json` on every box command, exit codes by kind of failure, `--yes` for
  destructive commands when there is no terminal.
- `awaro log --json`, `--count`, `--duration`.

- `python -m awaro` runs the CLI.
- `awaro lns <box> matter [on|off]`: the Matter bridge, an option in development and
  off by default since firmware 3.7.0. Without a value it shows the bridge; `on` or
  `off` saves the choice (verdict `mtrc`), which applies at the next restart: the box
  does not restart by itself. The overview shows the bridge too (on or off, running,
  sensors exposed out of the maximum, restart pending); the pairing code stays masked.
- Third transport: `mqtt://[user@]broker[:port][/base]` reaches a box held on USB by a
  lorawan2mqtt bridge (0.0.3+, relay on), through the broker; same checks as the
  other transports, broker password from `AWARO_MQTT_PASS` or `AWARO_MQTT_PASS_FILE`.
- `--qr` and `awaro qr` accept a QR code holding the DevEUI alone (Dragino): JoinEUI
  and AppKey then come from the label.
- `awaro reboot --wait`: waits until the box answers again (over USB, the port is
  found again by its USB serial number if it comes back under another name).
- `hook add` for mqtt, ha and tbgw waits for the broker connection reported by
  firmware 3.7.0 (`hooks[].conn`) and ends in error if it does not come (`--wait`,
  15 s by default); older firmware: a short wait, then the status. `hooks` shows
  `connected` / `NOT connected`.

### Changed
- Verdicts of firmware 3.7.0 used when present: `delrc`, `clsrc`, `decrc`, `csetrc`,
  `crmrc`, and the stable code `test.errc`; the list check stays for older firmware.
  `awaro api` also ends in error on these verdicts.
- Whether a box has the USB API is decided by its answers only (`@API`,
  `sys.usbapi`), never by its version number (test images are numbered 3.6.99.x).
- A command whose action the box refuses now ends with a non-zero exit code and the
  reason in words (verdicts `addrc`, `hkrc`, `dlrc`, `histrc`, and a check of the
  returned state for the actions without verdict).
- Decoder names are checked against the box before a sensor is declared or changed;
  values too long for the box are refused before sending.
- Keys, passwords and tokens are never printed, even in error messages or with
  `--debug`. `-` reads a secret from stdin.
- `awaro lns <box> decoders` groups the built-in decoders by brand.
- `hook add --groups` accepts `A,C`, `AC` or `1,3` and always sends `A,C`: glued
  letters mean "no filter" to firmware 3.6.x. The stored filter is checked.
- `lns mode` needs an explicit `local` or `forward`.

### Fixed
- `awaro restore` over USB says to use the network before reading the file; a file
  that is not a backup gives a clear message instead of a Python error.
- Into a pipe or a file, the output is always UTF-8 (cp1252 on Windows before).
- Serial reads take what has arrived instead of waiting for a full block.
- `awaro log` finds the `@LNS` marker anywhere in a line, and shows ABP sensors by
  their DevAddr.
- On Linux and macOS, opening the serial port no longer goes through the reset state
  of the ESP32 (DTR low while RTS high): on the bench, the former order restarted an
  Awaro LT at each opening, the new one never did. The port is also locked while open,
  so `awaro` and the lorawan2mqtt bridge no longer read the same port at once.
- `awaro find` prints the stable `/dev/serial/by-id/...` name of a port; the "firmware
  too old" message gives the box's IP address when the console told it; a secret read
  from stdin (`-`) loses a leading BOM (added by some Windows tools).

## [0.2.1]

- `awaro lns <box> decoders`: built-in decoders and custom decode tables.

## [0.2.0]

- `awaro lns`: LoRaWAN server overview, ADR engine switch and manual ADR, codec test,
  downlink, USB stream on or off.

## [0.1.0]

- `awaro backup`, `awaro restore`, `awaro update`; `-a user:pass` for boxes with a web
  password.

## [0.0.3]

- `awaro find`, `awaro status`, `awaro log`, `awaro bridge`.
