# Awaro

**A plug-and-play LoRaWAN gateway with everything on board.**

8-channel LoRaWAN gateway (ESP32-S3 + Semtech SX1302) with a **local network server**
built in: sensors join directly on the box, payloads are decoded on the box, and clean
data comes out over **MQTT, HTTP webhooks, Home Assistant / Domoticz auto-discovery**
or ThingsBoard — no external server, no cloud required.

🦜 Product page: [awaro.fr](https://awaro.fr)

## What's in this repository

| Path | Content |
|---|---|
| [`docs/`](docs/) | User documentation (tutorials, support sheets) and the [API reference](docs/en/api-reference.md) |
| [`pypi/`](pypi/) | The `awaro` command-line tool and Python library ([PyPI](https://pypi.org/project/awaro/)) |
| [`ai.md`](ai.md), [`skills/`](skills/), [`prompts/`](prompts/) | Reference, skill and prompts for AI assistants that set up a gateway |
| [`examples/`](examples/) | Integration examples |
| [`CHANGELOG.md`](CHANGELOG.md) | Firmware release notes |
| [`ROADMAP.md`](ROADMAP.md) | Upcoming features being worked on |

The gateway **firmware is proprietary** and not part of this repository.
Payload decoders are shared through the open
[lorawan2mqtt codec database](https://github.com/lorawan2mqtt/lorawan2mqtt) (MIT): codecs
import directly into the gateway's web interface, and contributions benefit every user.

## License

Everything in this repository is under the [MIT license](LICENSE.md): use it anywhere,
including commercially, as long as the copyright notice is kept.
The **Awaro** name, logo and mascot are not covered by the license: see
[TRADEMARKS.md](TRADEMARKS.md).
