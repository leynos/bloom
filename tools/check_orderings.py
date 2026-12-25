#!/usr/bin/env python3
"""Weaken orderings in copies of Blood's standard library; exploring must notice.

Each fault turns one ordering that matters into one that is too weak. No value
that a sequentially consistent run computes depends on it, so only the race
check can tell. That the library passes as it is, `check_litmus.py --suite races`
shows. Faults that cannot affect one another share a copy, as a copy is slow to
start.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import re
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / ".deps" / "blood-src"
COPIES = ROOT / ".deps" / "weakened"
VERDICT = re.compile(r"(proved|bounded|violated)\b.*")


class Fault(typ.NamedTuple):
    """The test that must fail, and the text to find and replace in a file."""

    title: str
    test: str
    file: str
    old: str
    new: str


MUTEX = "Mutex protects what it holds"
SHARED = "Shared is freed after its last use"
CHANNEL = "Channel hands over a buffered item"
ROOM = "Channel makes a sender wait for room"
LATCH = "Latch orders what came before it"
SEMAPHORE = "Semaphore of one permit excludes"

# One copy each. The channel has a mutex of its own, so it stands alone,
# and one fault in it could hide another.
COPIES_OF = [
    [
        Fault(
            "unlock does not release",
            MUTEX,
            "mutex",
            "MUTEX_LOCKED, MUTEX_UNLOCKED, Ordering.Release",
            "MUTEX_LOCKED, MUTEX_UNLOCKED, Ordering.Relaxed",
        ),
        Fault(
            "dropping a count does not release",
            SHARED,
            "shared",
            "(ptr, 1u64, Ordering.Release)",
            "(ptr, 1u64, Ordering.Relaxed)",
        ),
        Fault(
            "counting down does not release",
            LATCH,
            "latch",
            "Ordering.AcqRel, Ordering.Acquire",
            "Ordering.Acquire, Ordering.Acquire",
        ),
    ],
    [
        Fault(
            "contended unlock does not release",
            MUTEX,
            "mutex",
            "cur, MUTEX_UNLOCKED, Ordering.Release",
            "cur, MUTEX_UNLOCKED, Ordering.Relaxed",
        ),
        Fault(
            "the last count does not acquire",
            SHARED,
            "shared",
            "let _ = std.rt.atomic_load_at<u64>(ptr, Ordering.Acquire)",
            "let _ = std.rt.atomic_load_at<u64>(ptr, Ordering.Relaxed)",
        ),
        Fault(
            "returning a permit does not release",
            SEMAPHORE,
            "semaphore",
            "cur + n, Ordering.AcqRel",
            "cur + n, Ordering.Acquire",
        ),
    ],
    [
        Fault(
            "a sent item is not released",
            CHANNEL,
            "channel",
            "(slot, want_w | 1, Ordering.Release)",
            "(slot, want_w | 1, Ordering.Relaxed)",
        ),
    ],
    [
        Fault(
            "a freed slot is not released",
            ROOM,
            "channel",
            "(slot, (pos + mask + 1) << 1, Ordering.Release);\n                return",
            "(slot, (pos + mask + 1) << 1, Ordering.Relaxed);\n                return",
        ),
    ],
]


def copy_with(number: int, faults: list[Fault]) -> Path:
    """Copy the checkout by hard links and plant the faults."""
    place = COPIES / str(number)
    if place.exists():
        shutil.rmtree(place)
    COPIES.mkdir(parents=True, exist_ok=True)
    skip = ("/out", "/.git", ".blood")
    subprocess.run(
        [
            "rsync",
            "-a",
            f"--link-dest={SRC}",
            *(f"--exclude={name}" for name in skip),
            f"{SRC}/",
            f"{place}/",
        ],
        check=True,
    )
    for fault in faults:
        path = place / "std" / "sync" / f"{fault.file}.blood"
        text = path.read_text(encoding="utf-8")
        if fault.old not in text:
            raise SystemExit(f"{fault.title}: the text to replace is gone")
        text = text.replace(fault.old, fault.new)
        # Break the hard link first: the original must keep its text.
        path.unlink()
        path.write_text(text, encoding="utf-8")
    return place


def explored(blood: str, number: int, faults: list[Fault], extra: list[str]) -> str:
    """Explore the faults' tests in a copy of their own; return the report."""
    tests = [f"std.sync.{fault.test}" for fault in faults]
    done = subprocess.run(
        [blood, "test", *tests, "--explore", "--format", "tty", *extra],
        cwd=copy_with(number, faults),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return done.stdout


def verdict_of(report: str, test: str) -> str:
    """Find what the report says of one test."""
    _, found, rest = report.partition(f"std.sync.{test} (depth ")
    verdict = VERDICT.search(rest.partition("\nstd.sync.")[0]) if found else None
    return verdict[0] if verdict else "no verdict"


def main() -> int:
    """Check that each fault is found as a data race."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blood", required=True, help="the patched compiler")
    parser.add_argument("-j", "--jobs", type=int, default=4)
    parser.add_argument("extra", nargs="*", help="more options for `blood test`")
    args = parser.parse_args()
    bad = 0
    with cf.ThreadPoolExecutor(args.jobs) as pool:
        runs = [
            pool.submit(explored, args.blood, i, faults, args.extra)
            for i, faults in enumerate(COPIES_OF)
        ]
        for faults, run in zip(COPIES_OF, runs, strict=True):
            report = run.result()
            missed = 0
            for fault in faults:
                verdict = verdict_of(report, fault.test)
                fine = verdict.startswith("violated") and "a data race" in verdict
                print(f"{'ok' if fine else 'FAIL'}: {fault.file}: {fault.title}")
                print(f"    {verdict}", flush=True)
                missed += not fine
            if missed:
                print(report)
            bad += missed
    total = sum(map(len, COPIES_OF))
    print(f"{total - bad} of {total} weakened orderings found")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
