"""Secret masking: LoRaWAN keys, passwords and tokens never reach the
terminal or a log, whatever path the text took (request echo on the serial
console, error message, debug trace, JSON printed with --json).

Some values are not keys but still give access: the Matter pairing code, the
user name of an integration (a ThingsBoard token on some firmware), and the
path of a webhook URL (services put their token there). They are masked too,
unless the user asks for them (--show-secrets). Keys and passwords are never
shown: the box does not return them anyway.
"""
import re
import urllib.parse

MASK = "***"

# Query or form keys whose value is a secret. `huser` is the access token of
# a ThingsBoard integration (and a broker user name otherwise: masked too).
QUERY_KEYS = ("appkey", "nwkskey", "appskey", "hpass", "huser", "pass",
              "password", "wifi_pswd", "wifi_pswd2", "token")
# JSON keys whose value is a secret.
JSON_KEYS = frozenset(("appkey", "nwkskey", "appskey", "hpass", "pass",
                       "password", "wifi_pswd", "wifi_pswd2", "token",
                       "access_token", "authorization"))

_QUERY_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])(%s)=([^&\s\"']+)"
                       % "|".join(QUERY_KEYS))
_HURL_RE = re.compile(r"(?i)(?<![A-Za-z0-9_])(hurl)=([^&\s\"']+)")
_JSON_RE = re.compile(r'(?i)"(%s)"\s*:\s*"([^"]+)"'
                      % "|".join(sorted(JSON_KEYS)))
_BASIC_RE = re.compile(r"(?i)(authorization:\s*(?:basic|bearer)\s+)\S+")


def mask_url(url):
    """Keep scheme, host and port; hide credentials, path and query, where a
    token often hides (https://api.example.com/hooks/<token> -> .../***)."""
    if not url:
        return url
    text = str(url)
    m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*://)?([^/?#]*)(.*)$", text)
    scheme, authority, rest = m.group(1) or "", m.group(2), m.group(3)
    if "@" in authority:
        authority = MASK + "@" + authority.rsplit("@", 1)[1]
    if rest.strip("/"):
        rest = "/" + MASK
    return scheme + authority + rest


def redact(text):
    """Mask secret values in free text (URLs, form bodies, JSON fragments)."""
    if not text:
        return text
    text = _QUERY_RE.sub(lambda m: "%s=%s" % (m.group(1), MASK), str(text))
    text = _HURL_RE.sub(lambda m: "%s=%s" % (
        m.group(1), mask_url(urllib.parse.unquote_plus(m.group(2)))), text)
    text = _JSON_RE.sub(lambda m: '"%s":"%s"' % (m.group(1), MASK), text)
    return _BASIC_RE.sub(lambda m: m.group(1) + MASK, text)


def _mask_keys(obj):
    if isinstance(obj, dict):
        return {k: (MASK if str(k).lower() in JSON_KEYS and v not in ("", None)
                    else _mask_keys(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_mask_keys(v) for v in obj]
    return obj


def _mask_access(obj):
    """Matter pairing code, integration user names and URLs, wherever a box
    state sits in the value (top level, or nested in a CLI result)."""
    if isinstance(obj, list):
        for v in obj:
            _mask_access(v)
        return
    if not isinstance(obj, dict):
        return
    matter = obj.get("matter")
    if isinstance(matter, dict):
        for k in ("code", "qr"):
            if matter.get(k):
                matter[k] = MASK
    hooks = obj.get("hooks")
    if isinstance(hooks, list):
        for h in hooks:
            if isinstance(h, dict):
                if h.get("user"):
                    h["user"] = MASK
                if h.get("url"):
                    h["url"] = mask_url(h["url"])
    for v in obj.values():
        if isinstance(v, (dict, list)):
            _mask_access(v)


def redact_obj(obj, show_secrets=False):
    """Copy of a JSON value with every secret masked. show_secrets keeps the
    pairing code, integration user names and URLs (keys stay masked)."""
    out = _mask_keys(obj)
    if not show_secrets:
        _mask_access(out)
    return out
