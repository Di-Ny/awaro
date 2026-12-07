#!/usr/bin/env python3
"""Keep the copies of the AI reference in step with their sources.

Sources (this repository):
    ai.md                       reference for AI assistants
    docs/en/api-reference.md    full API reference

Copies:
    skills/awaro/references/ai.md
    skills/awaro/references/api-reference.md
    <site>/ai.md                awaro.fr site (website-awaro.fr), served at /ai.md

Usage:
    python tools/sync_ai.py            copy the sources, then check every copy
    python tools/sync_ai.py --check    check only (exit 1 when a copy differs)
    python tools/sync_ai.py --site PATH | --no-site

The site folder defaults to $AWARO_SITE, else ../fg_loragw_mini/website-awaro.fr
next to this repository. Line endings are ignored when comparing (git may check a
file out with CRLF). Exit codes: 0 all copies identical, 1 a copy differs or is
missing, 2 usage error (source or site folder not found).
"""
import argparse
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAIRS = [
    ("ai.md", "skills/awaro/references/ai.md"),
    ("docs/en/api-reference.md", "skills/awaro/references/api-reference.md"),
]
SITE_PAIRS = [("ai.md", "ai.md")]


def default_site():
    env = os.environ.get("AWARO_SITE")
    if env:
        return env
    # ROOT is .../GIT/awaro (or a worktree next to it): the site lives in
    # .../GIT/fg_loragw_mini/website-awaro.fr
    return os.path.join(os.path.dirname(ROOT), "fg_loragw_mini", "website-awaro.fr")


def content(path):
    with open(path, "rb") as f:
        return f.read().replace(b"\r\n", b"\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare only, copy nothing")
    ap.add_argument("--site", help="folder of the awaro.fr site (default: %s)" % default_site())
    ap.add_argument("--no-site", action="store_true", help="leave the site out")
    args = ap.parse_args(argv)

    jobs = [(os.path.normpath(os.path.join(ROOT, s)), os.path.normpath(os.path.join(ROOT, d)))
            for s, d in PAIRS]
    if not args.no_site:
        site = os.path.abspath(args.site or default_site())
        if not os.path.isdir(site):
            print("error: site folder not found: %s (give --site PATH or --no-site)" % site)
            return 2
        jobs += [(os.path.normpath(os.path.join(ROOT, s)), os.path.normpath(os.path.join(site, d)))
                 for s, d in SITE_PAIRS]

    for src, _ in jobs:
        if not os.path.isfile(src):
            print("error: source not found: %s" % src)
            return 2

    if not args.check:
        for src, dst in jobs:
            if os.path.isfile(dst) and content(dst) == content(src):
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            print("copied  %s -> %s" % (os.path.relpath(src, ROOT), dst))

    bad = 0
    for src, dst in jobs:
        if not os.path.isfile(dst):
            print("MISSING %s" % dst)
            bad += 1
        elif content(dst) != content(src):
            print("DIFFERS %s (source %s)" % (dst, os.path.relpath(src, ROOT)))
            bad += 1
        else:
            print("ok      %s" % dst)
    if bad:
        print("%d copy(ies) out of step%s" % (bad, "" if args.check else " after copying"))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
