# Case study: Manday

*What happened when Bloom met its first real program.*

[Manday](https://github.com/leynos/manday) is an explorer for the Mandelbrot
set, written in Blood. It shows you the next view before you ask for it, by
rendering ahead of your input. That makes it quick, and it makes it a fine place
for timing bugs to live. Bloom was built with Manday as its first test case, and
this is what we found, about both of them.

In short:

- Bloom found **no bug in Manday**, within the limits set out below.
- It found **every one of five bugs** that we planted there, including two
  that an ordinary run of the same tests did not notice.
- The exercise laid bare **two blind spots in Bloom**. One is now closed.

## Why Manday?

A good proving ground is small enough to understand, real enough to matter, and
concurrent in a way that somebody cares about. Manday renders on a worker task
while its window goes on answering input:

```mermaid
flowchart LR
    you(["🖱️ You"]) --> window["Window loop<br/>one turn per frame"]
    window -- "jobs<br/>(channel, 1 item)" --> worker["Worker"]
    worker --> rows["Rows, painted<br/>in parallel"]
    rows --> worker
    worker -- "finished pictures<br/>(channel, 1 item)" --> window
    window -. "live: which generation<br/>is still wanted" .-> rows
```

Each time you move, the window raises a *generation* number in `live`. Every row
looks at it before painting and gives up if it is out of date. So a render can
be abandoned halfway, and the picture is then *torn*: some rows painted, others
blank.

Nothing may go wrong between those two sides, and four things could:

| Promise                                       | If it were broken                             |
| --------------------------------------------- | --------------------------------------------- |
| A render that calls itself complete is whole  | Blank stripes, kept in the store as finished  |
| Closing the window always lets the worker go  | A window that closes and a program that stays |
| Input never leaves a stale or torn picture up | You look at one place and see another         |
| Input never puts a torn picture in the store  | Blank stripes, but only when you come back    |

Manday already had a model of this protocol, checked in every state, along with
tests that the code follows the model. But the model assumes that messages
arrive as they were sent. Whether the *threads and channels* keep to that was
an open question.

## Making it testable

Bloom needs no special types, so no line of Manday had to change for its sake.
Three changes made it explore *well*, and they were good ideas anyway:

1. **The protocol moved out of `main`.** The window loop's side of the
   conversation is now `manday.desk`, which knows nothing about windows. A test
   can play the user.
2. **The picture shrank.** Tests use one or two rows of one pixel. A bug between
   two rows does not need a thousand rows to show itself.
3. **The arithmetic went.** A stand-in kernel calls every pixel black. Building
   the real colour table took most of the time of a tiny render, over and over,
   and had nothing to do with timing.

The four tests in
[`desk_tests.blood`](https://github.com/leynos/manday/blob/bloom-schedules/app/src/desk_tests.blood)
state the four promises. They run once, on real threads, in Manday's ordinary
test suite. Under Bloom, the same tests run in every order.

## What Bloom said

No order that it tried broke a promise, got stuck or raced:

| Promise                                       | At most 1 preemption | At most 2  | No bound                 |
| --------------------------------------------- | -------------------- | ---------- | ------------------------ |
| A render that calls itself complete is whole  | 754 schedules        | not needed | **proved**, 32 schedules |
| Closing the window always lets the worker go  | 70                   | 7,127      | too many                 |
| Input never leaves a stale or torn picture up | 602                  | 96,604     | too many                 |
| Input never puts a torn picture in the store  | 588                  | 92,124     | too many                 |

The first row is not a misprint. With no bound Bloom may skip orders that are
equivalent to one it has tried, and with a bound it may not, so the *stronger*
result took fewer runs. [Keeping the numbers
down](architecture.md#keeping-the-numbers-down) explains why.

One preemption takes a minute or two, which suits everyday use. Two take about a
quarter of an hour. "Too many" means that 25 minutes were not enough. That was
measured on an earlier version of Bloom, before the change described under [The
channel that was not there](#the-channel-that-was-not-there), and has not been
tried since.

### Does silence mean anything?

A tool that finds nothing may simply be asleep. So `make test-manday` copies
Manday, plants one bug at a time, and expects each to be caught:

| Planted bug                               | Found on schedule | How it shows   | One ordinary run |
| ----------------------------------------- | ----------------- | -------------- | ---------------- |
| A torn render calls itself complete       | 1                 | wrong answer   | fails            |
| Staleness is checked only before the rows | 1                 | wrong answer   | depends on luck  |
| A result is shown whatever its generation | 557               | wrong picture  | **passes**       |
| Closing leaves the results channel open   | 33                | stuck for good | **passes**       |
| Closing leaves the jobs channel open      | 1                 | wrong answer   | fails            |

The last column is the same tests run once, on real threads. Two bugs pass
there every time we have tried, and a third comes and goes.

The third deserves a closer look. The window forgets to check which generation a
finished picture belongs to:

```mermaid
sequenceDiagram
    participant W as Window
    participant R as Worker
    W->>R: render view 1
    R->>R: paints every row
    Note over W: You zoom in: view 2 is wanted now
    R->>W: view 1, complete
    W->>W: shows it ✗
    Note over W: Whole, sharp, and of the wrong place
```

The picture has to be finished *before* you move and collected *after*. On a
real machine, that is a matter of microseconds.

## What Manday taught Bloom

### A bound beats a cap

Three of the four tests are too large to finish without a limit. The obvious
limit is a cap: try some thousands of schedules and stop. It is a poor one.
Capped at 3,000 schedules, Bloom **misses two of the five planted bugs**, the
very two that ordinary runs miss. Allowing one preemption finds all five, none
later than schedule 557. A search that is cut short has only shuffled the ends
of its runs, whereas a bounded one visits every stretch. That is why the README
says to reach for `--max-preemptions`, and not for a higher cap.

### The channel that was not there

Manday's channels hold one item. In a native build, Blood gives such a channel a
fast lock-free ring. In its virtual machine it used a plain queue behind a
mutex. We had explored Manday thoroughly, with a channel that its users never
run.

It came to light by sabotage. We weakened an ordering inside the ring, in a copy
of Blood's library, and Bloom said that all was well. It was right: the ring was
never built.

```mermaid
flowchart LR
    manday["Manday's channel<br/>of one item"] --> q{"Where does it run?"}
    q -- "native build" --> ring["Lock-free ring"]
    q -- "virtual machine, before" --> queue["Queue behind a mutex"]
    q -- "virtual machine, now" --> ring
```

Two things kept the ring out: one line that asked whether this was the virtual
machine, and a short timed wait that read the real clock. Bloom's patch removes
the first and turns the second into a yield. The figures on this page were
measured with the ring in place, unless they say otherwise.

The lesson is worth more than the fix. *Know which code your test really runs*,
and break it now and then to be sure.

### Weak orderings are still out of reach

Manday uses `Release` and `Acquire` on `live` and on the flag that marks a torn
picture. Would `Relaxed` do? Would it be wrong? Bloom cannot say. Both carry
plain values and guard no raw memory, so a mistake there would only show as a
value that arrives late, and Bloom's memory never delivers late. See
[Weak memory](architecture.md#weak-memory).

## How far to trust this

- One promise is **proved**, for two rows and two render workers. The others hold
  for every schedule with at most two preemptions. A bug that needs more could
  remain.
- That is on sequentially consistent memory, for these four scenarios.
- The window itself, the graphics library and the frame timing are not covered.
- Blood's own scheduler is replaced while exploring, so it is not tested.

## Try it

```bash
git clone --branch bloom-schedules https://github.com/leynos/manday ../manday
make -C ../manday deps
make test-manday MANDAY=../manday
```

Manday's side is described in its
[testing guide](https://github.com/leynos/manday/blob/bloom-schedules/docs/testing-and-verification.md#schedule-exploration).
