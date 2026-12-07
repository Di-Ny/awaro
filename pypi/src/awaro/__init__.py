"""Companion CLI of the Awaro LoRaWAN gateway: https://awaro.fr.

One command line for people, scripts and AI agents: find a box on the network
or on USB, read its state, declare sensors (from their QR code), choose
decoders, read the last frames, send downlinks, add integrations, back up,
update. Every box command works over the network (HTTP API) or over the USB
serial port (USB API, firmware 3.7.0+), with --json output.

`awaro log` and `awaro bridge` read the USB event stream; the bridge to MQTT
and Home Assistant lives in the open-source lorawan2mqtt project, installed
as a dependency.
"""

__version__ = "0.3.0"

from .cli import main  # noqa: F401,E402  (console-script entry point)
