#!/usr/bin/env python3
"""Run the litmus tests under every schedule and check each verdict.

There are three suites: ``litmus`` for outcomes, ``examples`` for the programs in
the introduction, and ``races`` for orderings that leave raw memory unprotected.
Only the standard library may touch raw memory, so that one lives in the patched
checkout.

A test named ``BUG ...`` must be violated, and its replay token must fail the
same way. Any other test must be proved, not merely bounded, unless all that is
missing is that a polling task was made to let others go. Under
``--max-preemptions`` a pass may be bounded, as that is all a bound can claim.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import re
import subprocess
import sys
import typing as typ
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Suite(typ.NamedTuple):
    """A file of tests, the directory to run it from, and its namespace."""

    cwd: Path
    file: str
    space: str


SUITES = {
    "litmus": Suite(ROOT / "litmus", "litmus_tests.blood", "litmus"),
    "examples": Suite(ROOT / "examples", "examples_tests.blood", "examples"),
    "races": Suite(
        ROOT / ".deps" / "blood-src", "std/sync/race_tests.blood", "std.sync"
    ),
}
NAME = re.compile(r'^test "([^"]+)"', re.MULTILINE)
TOKEN = re.compile(r"--schedule (sched1_\S+)")
# The channel polls while another task is halfway through its slot.
POLLED = "not a proof: a fiber that kept yielding was made to wait"
VERDICT = re.compile(r"(proved|bounded|violated)\b.*")


def explore(blood: str, suite: Suite, *args: str) -> str:
    """Run ``blood test --explore`` in the suite's directory; return its output."""
    done = subprocess.run(
        [blood, "test", *args, "--explore", "--format", "tty"],
        cwd=suite.cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return done.stdout


def sections(suite: Suite, text: str) -> dict[str, str]:
    """Split a report into each test's own lines."""
    found: dict[str, str] = {}
    name = None
    for line in text.splitlines():
        head = re.match(re.escape(suite.space) + r"\.(.+) \(depth ", line)
        if head:
            name = head[1]
        if name is not None:
            found[name] = found.get(name, "") + line + "\n"
    return found


def fault(
    blood: str, suite: Suite, name: str, report: str, *, bounded: bool
) -> str | None:
    """Say what is wrong with one test's report, if anything."""
    verdict = VERDICT.search(report)
    word = verdict[1] if verdict else "nothing"
    polled = verdict is not None and verdict[0].endswith(POLLED)
    if not name.startswith("BUG "):
        return (
            None
            if word == "proved" or (word == "bounded" and (bounded or polled))
            else "expected a proof"
        )
    token = TOKEN.search(report)
    if word != "violated" or token is None:
        return "expected a violation with a replay token"
    again = explore(blood, suite, f"{suite.space}.{name}", "--schedule", token[1])
    return (
        None
        if "violated on the given schedule" in again
        else f"its token does not replay:\n{again}"
    )


def main() -> int:
    """Check every litmus test and report the failures."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blood", required=True, help="the patched compiler")
    parser.add_argument("--suite", choices=SUITES, default="litmus")
    parser.add_argument("--max-preemptions")
    args = parser.parse_args()
    bound = (
        []
        if args.max_preemptions is None
        else ["--max-preemptions", args.max_preemptions]
    )
    suite = SUITES[args.suite]
    names = NAME.findall((suite.cwd / suite.file).read_text(encoding="utf-8"))
    text = explore(args.blood, suite, suite.file, *bound)
    reports = sections(suite, text)
    bad = 0
    with cf.ThreadPoolExecutor(3) as pool:
        checks = {
            name: pool.submit(
                fault,
                args.blood,
                suite,
                name,
                reports.get(name, ""),
                bounded=bool(bound),
            )
            for name in names
        }
    for name, check in checks.items():
        report = reports.get(name, "")
        wrong = check.result()
        verdict = VERDICT.search(report)
        print(
            f"{'FAIL' if wrong else 'ok'}: {name}\n    {verdict[0] if verdict else 'no verdict'}",
            flush=True,
        )
        if wrong:
            print(f"    {wrong}\n{report}")
            bad += 1
    if not reports:
        print(text)
    print(f"{len(names) - bad} of {len(names)} {args.suite} tests as expected")
    return 1 if bad or not names else 0


if __name__ == "__main__":
    sys.exit(main())
