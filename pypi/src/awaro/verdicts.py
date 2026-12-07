"""Verdict fields of /lns/api actions, turned into success or a reason in words.

Every action answers the full state of the LoRaWAN server; some add a verdict
field (API reference, section 5). A missing verdict means the box ignored the
action: query over 899 characters, or a firmware without that action.
"""

TABLES = {
    "addrc": {
        1: (True, "added"),
        0: (True, "replaced: the session restarts, the sensor must join again"),
        -1: (False, "invalid field, or the sensor table is full"),
        -2: (False, "error on the box"),
    },
    "hkrc": {
        1: (True, "added"),
        0: (True, "replaced (same type and URL)"),
        -1: (False, "no free slot: 5 integrations at most"),
        -2: (False, "refused: unknown type, empty URL, or ThingsBoard without token"),
    },
    "dlrc": {
        0: (True, "accepted"),
        -1: (False, "invalid input: sensor id, FPort (1-223) or hex payload"),
        -2: (False, "sensor unknown, or not joined yet"),
        -3: (False, "payload too long: 51 bytes at most"),
    },
    "mtrc": {                    # action=matter (firmware 3.7.0)
        1: (True, "saved: applies at the next restart of the box"),
        0: (True, "already so"),
        -1: (False, "invalid value (on or off)"),
        -2: (False, "this firmware has no Matter bridge"),
        -3: (False, "not saved: the box could not write its settings"),
    },
    "histrc": {
        1: (True, "done"),
        0: (False, "sensor not found"),
        -1: (False, "invalid sensor id"),
        -2: (False, "not enough memory: history needs a box with extended memory"),
    },
}

FIELDS = tuple(TABLES)

NO_VERDICT = ("no verdict in the answer: the box ignored the request (query over "
              "899 characters, or a firmware without this action)")


def verdict(answer, field):
    """(ok, code, reason) for one verdict field of an answer."""
    if not isinstance(answer, dict) or field not in answer:
        return False, None, NO_VERDICT
    code = answer[field]
    try:
        ok, reason = TABLES[field][int(code)]
    except (KeyError, TypeError, ValueError):
        return False, code, "unknown %s code %r" % (field, code)
    return ok, code, reason


def any_failure(answer):
    """First failing verdict among those present: (field, code, reason) or None.
    Used for raw calls, where the expected verdict is not known."""
    if not isinstance(answer, dict):
        return None
    for field in FIELDS:
        if field in answer:
            ok, code, reason = verdict(answer, field)
            if not ok:
                return field, code, reason
    for action, (field, _) in ACTION_VERDICTS.items():
        if field in answer:
            ok, code, reason = action_verdict(answer, action)
            if not ok:
                return field, code, reason
    test = answer.get("test")
    if isinstance(test, dict) and (test.get("err") or test.get("errc")):
        return "test.errc", test.get("errc"), TEST_ERRC.get(test.get("errc"),
                                                             test.get("err") or "")
    return None


# Verdicts of firmware 3.7.0 for the actions that had none (doc/USB_API.md of
# the firmware, "API changes in 3.7.0"). Older firmware gives none: then the
# returned list decides.   action -> (field, {code: (ok, reason)})
ACTION_VERDICTS = {
    "del": ("delrc", {1: (True, "deleted"), 0: (False, "sensor not found"),
                      -1: (False, "invalid sensor id")}),
    "set_class": ("clsrc", {1: (True, "done"), 0: (False, "sensor not found"),
                            -1: (False, "invalid sensor id")}),
    "set_decoder": ("decrc", {1: (True, "done"), 0: (False, "sensor not found"),
                              -1: (False, "invalid sensor id"),
                              -2: (False, "unknown decoder")}),
    "codec_set": ("csetrc", {1: (True, "added"), 0: (True, "replaced"),
                             -1: (False, "8 tables already"),
                             -2: (False, "reserved name: a built-in decoder has it"),
                             -3: (False, "invalid decode table, or no name"),
                             -4: (False, "decode table too long (511 characters max)"),
                             -5: (False, "not enough memory on the box")}),
    "codec_rm": ("crmrc", {1: (True, "removed"), 0: (False, "no such table")}),
}

# Stable code test.errc of codec_test (firmware 3.7.0), next to the French text.
TEST_ERRC = {"nomem": "not enough memory on the box",
             "spec_too_long": "decode table too long (511 characters max)",
             "bad_payload": "invalid hex payload",
             "bad_spec": "invalid decode table",
             "unknown_decoder": "unknown decoder"}


def action_verdict(answer, action):
    """(ok, code, reason) when the box gave the verdict of `action`, else
    None (older firmware, or names not known yet): check the list instead."""
    spec = ACTION_VERDICTS.get(action)
    if not spec or not isinstance(answer, dict) or spec[0] not in answer:
        return None
    field, table = spec
    code = answer[field]
    try:
        ok, reason = table[int(code)]
    except (KeyError, TypeError, ValueError):
        return False, code, "unknown %s code %r" % (field, code)
    return ok, code, reason
