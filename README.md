# Bloom

Bloom is a proof of concept of [Loom](https://github.com/tokio-rs/loom) for
[Blood](https://github.com/anomalyco/blood). It runs a concurrent test under
every schedule of its tasks that could make a difference, and either finds one
that fails or reports that none does.

It is a patch to Blood 0.0.22 rather than a library. Tests need no special
types: whatever runs on `std.tasks` and `std.sync` can be explored as it is.

- [Introduction](docs/introduction.md): why some bugs hide, what it means for a
  concurrent object to be correct, and how Bloom helps. Start here.
- [Architecture](docs/architecture.md): what comes from Loom and from Miri, what
  can be validated, and how the number of schedules is kept down.
- [Case study](docs/case-study-manday.md): Bloom on a real program.

## Use

```bash
make build                                 # fetch, patch and build Blood
cd litmus                                  # or any other Blood package
../bin/bloom test . --explore              # explore every test
../bin/bloom test . --explore --max-preemptions 2
```

| Option                | Meaning                                              |
| --------------------- | ---------------------------------------------------- |
| `--explore`           | Run each test under every schedule that could differ |
| `--workers N`         | Width of parallel loops, 2 unless given              |
| `--max-preemptions N` | Leave out schedules that preempt more than `N` times |
| `--max-schedules N`   | Stop after `N` schedules, 100000 unless given        |
| `--schedule TOKEN`    | Replay the one schedule that a failure printed       |

Start with no bound. If a test hits `--max-schedules`, switch to
`--max-preemptions 1` or `2` rather than raising the cap: a search that is cut
short has only varied the ends of its runs, while a bounded one covers every
place where a few switches could go wrong.

A test ends in one of these verdicts:

- **proved**: every distinguishable schedule ran, and none failed.
- **bounded**: none failed, but some were left out. The report says why. A task
  that polls, as a channel can, is made to let others go, and that counts too.
- **violated**: a schedule failed or had a data race. The report lists its
  atomic operations, and gives a command to replay it.

## How it works

Blood's virtual machine already runs tasks as fibers. With `--explore`, a fiber
stops before each atomic operation, park and wake, and an explorer chooses which
one goes next. Each schedule runs the test again from the start.

Without a preemption bound, the explorer uses dynamic partial-order reduction
with sleep sets, so two orders of independent operations count as one. With a
bound the reduction is off, because it could discard the only representative
that fits in the bound.

The explorer's unit test compares it with brute force on random small programs:
both must see the same outcomes.

## Data races

In every schedule Bloom also looks for data races: two accesses to the same raw
memory, not both atomic and not both reads, that nothing orders. Only these
order anything:

- a release that an acquire reads from, fences included;
- starting a task, and joining it.

A futex wake does not, because hardware promises nothing there. This is how an
ordering that is too weak shows up, even though every run is sequentially
consistent: the values are right, but nothing protects the memory they guard.

Safe Blood cannot reach raw memory, so these races are bugs in the standard
library or in the compiler. `make test-races` checks known answers, and
`make test-orderings` weakens orderings in copies of the library's mutex,
channel, latch, semaphore and shared pointer, and expects each to be caught.

It matters most for optimized builds, which use the orderings as written. With
`--dev`, Blood 0.0.22 makes every atomic operation strong.

## Trying it on Manday

[Manday](https://github.com/leynos/manday) renders on a worker while its window
answers input. Its `manday.desk` tests run both sides, joined by two channels
and an atomic, on windows of one or two pixels. The
[case study](docs/case-study-manday.md) tells the whole story.

`make test-manday MANDAY=/path/to/manday` explores them with at most one
preemption, then plants five bugs in a copy. It finds no fault in Manday, and
finds every planted bug:

| Planted bug                               | Schedule | One ordinary run |
| ----------------------------------------- | -------- | ---------------- |
| A torn render calls itself complete       | 1        | fails            |
| Staleness is sampled before the rows      | 1        | depends on luck  |
| A result is shown whatever its generation | 557      | passes           |
| Closing leaves the results channel open   | 33       | passes           |
| Closing leaves the jobs channel open      | 1        | fails            |

Taken further by hand, one of the four tests is proved, in 32 schedules, and the
other three pass every schedule with at most two preemptions, up to 96,604 of
them. An earlier version finished none of those three in 25 minutes without a
bound.

Without a bound, but with a cap of 3,000 schedules, the third and fourth were
missed.

## What a proof does not cover

- **Weak memory.** Memory is sequentially consistent, whatever ordering the code
  asks for, so a load never returns a stale value. A weak ordering is found only
  if it causes a data race on raw memory. One that lets atomics alone disagree,
  as in store buffering, is not.
- **Code that only native builds run.** Blood's library sometimes takes another
  path in the virtual machine. It goes to sleep at once where native code first
  spins, for example. A channel is the same in both: Blood gives it a lock-free
  ring only in native code, but Bloom's patch does so everywhere.
- **Other inputs.** A proof is about one test, its seeds and its worker count.
- **Data races through a borrow.** A borrow of shared memory counts as one read,
  made when it starts. For the rest, Bloom relies on Blood's ownership rules.
- **Spurious wake-ups**, which never happen here.
- **Time.** The clock moves only when no task can run.
- **The task runtime's own counters.** For a scope without a concurrency limit,
  the runtime declares that the order of its bookkeeping cannot be observed. A
  race that this order hides can be missed.

## Development

`make all` runs every gate. Edit Blood in `.deps/blood-src`, then run
`make patch` to record the change in `patches/explore.patch`.

## Licence

Bloom is under the [ISC licence](LICENSE). The patch also quotes and changes
parts of Blood, which is copyright Anomaly and under the
[MIT licence](patches/LICENSE-blood).
