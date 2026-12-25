#!/usr/bin/env python3
"""Explore Manday's schedules, then plant concurrency bugs and expect each to be found.

Works on a copy of the checkout, so Manday itself is never changed. The mutants
that also pass one ordinary, native run show what exploring adds.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import typing as typ
from pathlib import Path

COPY = Path(__file__).resolve().parent.parent / ".deps" / "manday-mutants"
TESTS = "manday.desk.tests"
HEAD = re.compile(r"manday\.desk\.tests\.(.+) \(depth ")
VERDICT = re.compile(r"(proved|bounded|violated)\b.*")


class Mutant(typ.NamedTuple):
    """One planted bug: ``old`` becomes ``new`` in ``file``."""

    name: str
    file: str
    old: str
    new: str


MUTANTS = (
    Mutant(
        "a torn render calls itself complete",
        "render.blood",
        "complete: !torn.load(.Acquire)",
        "complete: true",
    ),
    Mutant(
        "staleness is sampled once, before the rows",
        "render.blood",
        "    let torn = std.sync.Atomic.new(false)\n",
        "    let torn = std.sync.Atomic.new(false)\n    let early = live.load(.Acquire) == job.ticket.gen\n",
    ),
    Mutant(
        "a result is shown whatever its generation",
        "session.blood",
        " || t.gen != s.gen { return .Keep }",
        " { return .Keep }",
    ),
    Mutant(
        "closing leaves the results channel open",
        "desk.blood",
        "    std.sync.Channel.close(done)\n",
        "",
    ),
    Mutant(
        "closing leaves the jobs channel open",
        "desk.blood",
        "    std.sync.Channel.close(jobs)\n",
        "",
    ),
)
# The second half of "staleness is sampled once".
EARLY = ("complete: !torn.load(.Acquire)", "complete: early")


def run(blood: str, *args: str) -> tuple[int, str]:
    """Run the desk tests in the copy."""
    env = os.environ | {"BLOOD_CC": str(COPY / "tools" / "wgpu-cc")}
    done = subprocess.run(
        [blood, "test", "app", "-k", TESTS, *args, "--format", "tty"],
        cwd=COPY,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return done.returncode, done.stdout


def verdicts(text: str) -> dict[str, str]:
    """Map each explored test to its verdict line."""
    found: dict[str, str] = {}
    name = ""
    for line in text.splitlines():
        head = HEAD.match(line)
        name = head[1] if head else name
        verdict = VERDICT.search(line)
        if name and verdict:
            found.setdefault(name, verdict[0])
    return found


def replace(source: Path, old: str, new: str) -> None:
    """Replace ``old``, which must occur exactly once."""
    text = source.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise SystemExit(f"{source.name}: expected one {old!r}")
    source.write_text(text.replace(old, new), encoding="utf-8")


def main() -> int:
    """Check Manday as it is, then every mutant."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manday", type=Path, help="a Manday checkout with its dependencies fetched"
    )
    parser.add_argument("--blood", required=True, help="the patched compiler")
    parser.add_argument("explore", nargs="*", help="options for --explore, after --")
    args = parser.parse_args()
    COPY.mkdir(parents=True, exist_ok=True)
    for part in ("app", "pkg", "tools"):
        shutil.copytree(
            args.manday / part,
            COPY / part,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(".blood"),
        )
    shutil.copy(args.manday / "workspace.blood", COPY)
    # Ordinary runs are native, so they link the window's library.
    shutil.copytree(
        args.manday / ".deps" / "wgpu", COPY / ".deps" / "wgpu", dirs_exist_ok=True
    )
    source = args.manday / "app" / "src"
    target = COPY / "app" / "src"
    explore = ["--explore", *args.explore]

    code, text = run(args.blood, *explore)
    found = verdicts(text)
    for name, verdict in found.items():
        print(f"{name}\n    {verdict}", flush=True)
    bad = 0
    if code != 0 or not found:
        print(text)
        bad += 1
    for mutant in MUTANTS:
        replace(target / mutant.file, mutant.old, mutant.new)
        if "sampled once" in mutant.name:
            replace(target / mutant.file, *EARLY)
        once, plain = run(args.blood)
        if "executed=4" not in plain:
            print(plain)
            raise SystemExit(f"{mutant.name}: the ordinary run did not run every test")
        _, text = run(args.blood, *explore)
        shutil.copy(source / mutant.file, target / mutant.file)
        caught = {n: v for n, v in verdicts(text).items() if v.startswith("violated")}
        print(
            f"{'caught' if caught else 'MISSED'}: {mutant.name} (one ordinary run {'passes' if once == 0 else 'fails'})",
            flush=True,
        )
        for name, verdict in caught.items():
            print(f"    {name}: {verdict}")
        if not caught:
            print(text)
            bad += 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
