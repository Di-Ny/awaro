"""Errors of the awaro CLI. Each one maps to a process exit code, so a script
or an agent can tell what went wrong without parsing the message."""

EXIT_OK = 0
EXIT_REFUSED = 1       # the box refused the request, or the change is not visible
EXIT_USAGE = 2         # bad arguments, missing --yes (argparse also uses 2)
EXIT_UNREACHABLE = 3   # network or serial failure, timeout
EXIT_AUTH = 4          # the box asks for its web password, or refused it
EXIT_FIRMWARE = 5      # this feature needs a newer firmware


class AwaroError(Exception):
    """Base error. `answer` keeps the box answer and `status` its HTTP-like
    code, when there is one."""
    exit_code = EXIT_REFUSED

    def __init__(self, message, answer=None, status=None):
        super().__init__(message)
        self.answer = answer
        self.status = status


class Refused(AwaroError):
    exit_code = EXIT_REFUSED


class UsageError(AwaroError):
    exit_code = EXIT_USAGE


class TransportError(AwaroError):
    exit_code = EXIT_UNREACHABLE


class AuthError(AwaroError):
    exit_code = EXIT_AUTH


class FirmwareTooOld(AwaroError):
    exit_code = EXIT_FIRMWARE
