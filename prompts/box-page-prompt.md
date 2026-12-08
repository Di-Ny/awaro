# AI prompt of the box's own web pages (firmware 3.7.0)

From firmware 3.7.0 the configuration page (`/`) and the LoRaWAN server page (`/lns`)
of the box have an **AI** button at the bottom right (`✦ IA` on the French page,
`✦ AI` on the English one). It opens a panel "Installer avec l'IA" / "Set up with AI"
with the same two choices as on awaro.fr: **Guidez-moi pas à pas / Guide me step by
step** (chat assistant, the user does the clicks) and **Faites-le pour moi / Do it
for me** (agent on the user's computer). One click copies a short prompt: the
instructions of the chosen mode, then the live state of the box. The full reference
is not copied into the flash: the prompt points to <https://raw.githubusercontent.com/Di-Ny/awaro/main/ai.md> (plain text, for the AI), to its backup copy
<https://awaro.fr/ai.md> and,
for a person who has to paste it by hand, to <https://github.com/Di-Ny/awaro/blob/main/ai.md>.

This file describes what the firmware does (source: `webpage.html` and the `/lns`
page in `http_server.c` of the firmware, function `aiPrompt`). Keep it, `ai.md`
and the firmware in step: the prompt refers to sections 0 and 2 of `ai.md`.

## How the page builds it

When the panel opens, the page reads `GET /status`, `GET /config.json`,
`GET /lns/api?pn=1` and `GET /fw` (cached update state, no check). A request that
fails is replaced by an empty object and the panel says that part of the state could
not be read. Nothing is stored. Copy: `navigator.clipboard` when the context is
secure, else a visible text area and `execCommand('copy')` (the normal path on
`http://`); the text stays shown if the copy fails.

## Text of the prompt

`{LANG}` = `French` or `English`, the language of the page. Lines marked
`[guided]` or `[agent]` appear only in that mode.

```
[guided] I want to set up my Awaro box: a LoRaWAN gateway with a built-in LoRaWAN network server, made by FURGO. Please guide me step by step: one step at a time, tell me what I should see, and wait for my answer. I do the clicks myself, in the page of the box.
[agent]  Set up my Awaro box: a LoRaWAN gateway with a built-in LoRaWAN network server, made by FURGO. You are an AI agent on my computer: do the work yourself with the awaro command-line tool, with my OK before each change.
- Always reply in {LANG}, in plain words.
- First read https://raw.githubusercontent.com/Di-Ny/awaro/main/ai.md (backup copy: https://awaro.fr/ai.md) : the full reference for this box, written for you. Follow its rules (section 0). If you cannot open web pages, ask me to open https://github.com/Di-Ny/awaro/blob/main/ai.md and paste its content.
- Start by asking me what I want to achieve and what I already have (sensors, where their measurements should go). Then recommend one route of the reference (section 2).
[guided] - Never ask me for a Wi-Fi password, a sensor key (AppKey) or a token: I type them into the page of the box. If I send a screenshot, tell me exactly what to click next.
[agent]  - Read the state of the box yourself before changing anything (awaro status, awaro lns). Never show my passwords, keys or tokens. Never delete, reset, reboot, change the Wi-Fi or update the firmware unless I ask.

State of my box, read from its page on <date> UTC:
- <product>, firmware <fw> (hardware <hw>), name <name>.
- Page: <origin>/[ (also <other addresses>)].
- Wi-Fi: <wifi>.
- LoRaWAN: <mode>.
- Sensors: <n> of <max> declared (<a> active, <j> joined, <nv> never seen); <last radio frame>.
- Integrations: <integrations>.
- USB stream <on|off>. Web password: <set|none>.[ Matter bridge: …][ Firmware <v> available.]
```

Example (agent mode, English page):

```
State of my box, read from its page on 2026-12-07 14:05 UTC:
- Awaro LT, firmware 3.7.0 (hardware awaro_lt), name awaro-A1B2C3.
- Page: http://192.168.1.50/ (also http://awaro-A1B2C3.local/).
- Wi-Fi: joined "MyWifi" (main network), -52 dBm.
- LoRaWAN: built-in server only (plan eu868), Gateway ID A1B2C3FFFE0D0E0F.
- Sensors: 3 of 128 declared (2 active, 0 joined, 1 never seen); last radio frame 26 s ago.
- Integrations: #0 Auto Discovery MQTT "Home Assistant" to 192.168.1.10:1883, OK; #1 HTTP webhook "n8n" to n8n.example.com, failing: HTTP 401.
- USB stream on. Web password: none.
```

## Fields

| Line | Source | Wording |
|---|---|---|
| date | browser clock | ISO date and time to the minute, `UTC` |
| product, fw, hw | `/status` `sys.product`, `sys.fw`, `sys.hw` | as is (`Awaro` if missing) |
| name | `/config.json` `mdns` without `.local`, else `awaro-` + last 6 hex digits of `wifi_mac` | |
| page | `location.origin` | adds `http://<net.ip>/` and `http://<name>.local/` when the box is on a Wi-Fi network (not `192.168.4.x`) and they differ from the current address |
| Wi-Fi | `/status` `net.ssid`, `net.wnet`, `net.rssi`; `/config.json` `wifi_ssid`, `wifi_ssid2`, `gw_wifi_mode` | joined: `joined "<ssid>" (main|backup network), <rssi> dBm`. Otherwise `access point <name> open, ` (page opened on 192.168.4.1) or `not joined, `, then `network "<ssid>" saved` or `no network saved`, and `, at startup: access point` for `soft_ap`. Then `, backup network "<ssid2>" saved` when set |
| LoRaWAN | `/status` `lns.mode`, `lns.relay`, `ns.host`, `ns.port`, `ns.ready`, `ns.ack_age`; `/lns/api` `plan`, `subband`, `planok`; `/config.json` `gw_id` | `external server only, <host:port> (reachable, last answer N s ago | no answer)`, `hybrid, undeclared sensors forwarded to <host:port> (reachable | no answer)`, or `built-in server only`; then `(plan <plan>[ sub-band <n>])`, `plan not handled by the built-in server` when `planok` is false, `Gateway ID <gw_id>` |
| sensors | `/lns/api` `devices[]`, `max`; `/status` `lns.rx_age` | counts by status; `no radio frame since start` when `rx_age` is negative |
| integrations | `/lns/api` `hooks[]` | `#<idx> <HTTP webhook|MQTT|ThingsBoard|Auto Discovery MQTT> "<name>" to <host[:port]>, <OK|failing: <smsg>|not used yet>`, or `none yet` |
| USB, password | `/lns/api` `usb`; `/status` `sys.auth` | `on`/`off`; `set`/`none` |
| Matter | `/lns/api` `matter` (Matter boxes only) | `off (optional, in development)` when `enabled` is false, else `not running`, `paired with <n> controller(s), <eps> sensor(s) exposed` or `not paired yet`; then `, change pending until the next restart` when `restart` is true |
| update | `/fw` `avail`, `cur` | `Firmware <avail> available.` when newer than the running one |

## Never in the prompt

The page keeps these out, and must keep them out:

- passwords, keys and tokens (none of the four answers carries one);
- `hooks[].user` and the scheme, user, path and query of `hooks[].url` (a webhook
  URL can carry a token): only `host[:port]` is kept;
- `matter.code` and `matter.qr` (pairing code);
- `sys.authuser` (web user name), `/config.json` `remote` and any support or
  supervision setting;
- sensor DevEUIs and names.

Shown as they are: Wi-Fi network names (main and backup), the external server host
and the integration names and hosts, which the user typed and the assistant needs.
