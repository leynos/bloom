# How Bloom works, and where it comes from

Bloom borrows its purpose from [Loom](https://docs.rs/loom) and part of its
eyesight from [Miri](https://github.com/rust-lang/miri). This document says what
it took from each, what changed on the way to
[Blood](https://github.com/anomalyco/blood), what a verdict is worth, and how
Bloom keeps the number of schedules within reason.

New to the subject? The [introduction](introduction.md) starts from the
beginning. For Bloom at work on a real program, see the
[Manday case study](case-study-manday.md).

## The idea in one picture

A concurrent test normally runs in whatever order the machine happens to choose.
Bloom takes that choice away from the machine and makes it itself, again and
again, until no choice is left that could matter.

```mermaid
flowchart TD
    test(["Your test"]) --> run["Run it from the start<br/>in Blood's virtual machine"]
    run --> stop{"A task is about to do<br/>something others can see"}
    stop -- "choose who goes next" --> run
    stop -- "the run is over" --> judge{"Did it fail, get stuck<br/>or race?"}
    judge -- "yes" --> bug["🐛 violated<br/>with a token to replay it"]
    judge -- "no" --> more{"Any choice left<br/>that could matter?"}
    more -- "yes" --> run
    more -- "no" --> done["proved, or bounded<br/>if some were left out"]
```

## The parts

Bloom is a patch to Blood's compiler, not a library. That turns out to be the
most important design decision in it, because Blood already had most of what is
needed: a virtual machine that runs tests, with tasks as cooperative fibers and
a clock that is only pretend.

```mermaid
flowchart TB
    subgraph runner["Test runner"]
        cli["--explore, --max-preemptions,<br/>--schedule"] --> explore["explore.blood<br/>repeats runs, writes the report"]
    end
    subgraph vm["Virtual machine"]
        fibers["vm_fibers.blood<br/>tasks as fibers, parking, virtual time"]
        exec["vm_exec.blood, interp.blood<br/>run the instructions"]
        exec -- "stops before each<br/>visible operation" --> fibers
    end
    subgraph brain["New in Bloom"]
        schedule["schedule.blood<br/>which fiber next, and<br/>which schedules remain"]
        race["race.blood<br/>which accesses are ordered"]
    end
    explore -- "next run" --> fibers
    fibers -- "who may run,<br/>and what each would do" --> schedule
    schedule -- "this one" --> fibers
    exec -- "every atomic, raw access,<br/>free, spawn and join" --> race
    schedule --> explore
    race --> explore
```

A *visible operation* is one that another task could notice: an atomic load,
store or update, going to sleep on an address (a *park*), or waking a sleeper.
Everything else a task does is its own business, so Bloom never switches tasks
there.

## What came from Loom

Loom's promise is Bloom's too: run a small concurrent test under every execution
that could differ, so that a pass means something.

| Loom                                          | Bloom                                                |
| --------------------------------------------- | ---------------------------------------------------- |
| Runs a test over and over                     | The same                                             |
| Treats equivalent executions as one           | The same idea, with a different algorithm            |
| Bound on preemptions                          | The same: `--max-preemptions`                        |
| `yield_now` in spin loops                     | The same: a task that polls must let others go       |
| Checkpoint file to repeat a failure           | A short token on the command line                    |
| Finds deadlocks                               | The same                                             |
| `loom::cell::UnsafeCell` finds races          | Raw memory is watched directly, with no special type |
| `loom::sync` and `loom::thread` replace `std` | Not needed: the ordinary `std` is what runs          |
| Stale values from `Relaxed` loads             | **Missing**: see [Weak memory](#weak-memory)         |

Two of these deserve a word more.

**No replacement types.** A Rust program is compiled to machine code, which
nobody can interrupt politely, so Loom supplies stand-ins for `AtomicUsize`,
`Mutex` and the rest, and code has to be compiled against them. Blood runs tests
in a virtual machine, so Bloom interrupts the machine instead. The mutex under
test is the mutex that ships, down to its compare-and-swap loops, and code from
other packages is explored without its authors having to know.

**A different algorithm.** Loom follows
[CDSChecker](http://demsky.eecs.uci.edu/publications/c11modelcheck.pdf), whose
main subject is the C11 memory model. Bloom has no weak memory yet, so it could
use source sets with sleep sets, from
[Abdulla and others](https://www.researchgate.net/publication/319277772_Source_Sets_A_Foundation_for_Optimal_Dynamic_Partial_Order_Reduction),
which prunes a sequentially consistent search well.

## What came from Miri

Miri answers another question. It interprets one execution of a Rust program and
asks whether anything in it was *undefined behaviour*. Loom varies the schedule
and Miri inspects the run. Bloom does the first, and a small part of the second.

| Miri                                            | Bloom                                                                         |
| ----------------------------------------------- | ----------------------------------------------------------------------------- |
| Interprets the compiler's intermediate code     | The same, with an interpreter that Blood already had                          |
| Vector clocks find data races                   | The same, in `race.blood`                                                     |
| Freeing memory counts as a write                | The same                                                                      |
| Fences and chains of updates carry ordering     | The same                                                                      |
| Schedules picked at random, one per seed        | Schedules enumerated                                                          |
| Loads may return outdated values                | **Missing**                                                                   |
| Aliasing rules (Stacked and Tree Borrows)       | No counterpart: Blood's ownership checker aims to refuse them at compile time |
| Uninitialized memory, alignment, invalid values | Not Bloom's job                                                               |
| Memory leaks                                    | Not Bloom's job                                                               |

Bloom's race check asks one question of any two accesses to the same raw memory,
where at least one writes and at least one is not atomic: *does anything
guarantee their order?* Only three things count as a guarantee: a release that
an acquire reads from, starting a task, and joining it.

```mermaid
sequenceDiagram
    participant A as Task A
    participant M as Memory
    participant B as Task B
    A->>M: write the item
    A->>M: store "ready", Release
    M->>B: load "ready", Acquire
    Note over A,B: The release and the acquire put A's write before B's read
    M->>B: read the item ✓
    Note over A,B: Were the store Relaxed, the values would be the same,<br/>but nothing would promise it. Bloom reports a data race.
```

This is why Bloom can catch an ordering that is too weak without ever producing
a wrong value. It does not wait for the damage. It notices the missing promise.

It keeps two sets of clocks, and the difference matters. The explorer's record
what *did* affect what, to decide which schedules are worth running. The race
detector's record only what the language *promises*. A sleeper that was woken
did run after its waker, for example, but the hardware promises nothing about
the memory they share, so only the explorer counts it.

## What does and does not map to Blood

| In Rust                   | In Blood                               | What that means for Bloom                                                                               |
| ------------------------- | -------------------------------------- | ------------------------------------------------------------------------------------------------------- |
| Threads                   | Tasks in a `scope`                     | Maps well. Fibers stand in for threads, and every task is joined.                                       |
| Atomics and orderings     | `Atomic` and `Ordering`                | Maps well. The five orderings are the same.                                                             |
| `park` and futexes        | The same, inside `std`                 | Maps well, except that nobody wakes without cause.                                                      |
| `unsafe` and raw pointers | Sealed inside `std`                    | Ordinary Blood cannot have a data race of its own. Those found are bugs in the library or the compiler. |
| `UnsafeCell`              | No counterpart                         | The virtual machine sees raw accesses for itself.                                                       |
| Borrows                   | Borrows, without lifetimes written out | Only partly watched: a borrow of shared memory counts as one read, when it starts.                      |
| `Instant::now`, sleeping  | The `Clock` service                    | Virtual time, which moves only when every task is waiting.                                              |
| Calls to C                | The same                               | Does not map. The virtual machine cannot run C, so such a test is refused.                              |
| `cfg(loom)`               | `std.perf.steps()`                     | Blood's own library sometimes asks whether it is in the virtual machine, and acts differently.          |

The last row is a trap, and Bloom fell into it. Blood gives a channel whose
capacity is a power of two a lock-free ring, but used to give it a plain queue
under a mutex in the virtual machine. Bloom dutifully explored the queue, while
every real program used the ring. The patch now builds the ring in both places,
and the race tests assert that it is there.

Some such differences remain. The library spins briefly before it sleeps in
native code, and goes straight to sleep in the virtual machine. The task
runtime's worker threads are replaced by fibers altogether, so Bloom tests what
runs *on* the scheduler and never the scheduler itself.

## What can be validated

| Question                                            | Answer                                                                                |
| --------------------------------------------------- | ------------------------------------------------------------------------------------- |
| Can an unlucky order of tasks break this assertion? | Yes                                                                                   |
| Can this program get stuck?                         | Yes, if it is stuck for good. Spinning for ever only shows as a run that is too long. |
| Is this lock, channel or counter linearizable?      | Yes, for the calls that the test makes, with Blood's `verify` package                 |
| Does a weak ordering leave raw memory unprotected?  | Yes                                                                                   |
| Does a weak ordering let two *atomics* disagree?    | No: that needs stale values                                                           |
| Does the program work on other inputs?              | No: only on those that the test tries                                                 |
| Does it work with more tasks?                       | No, although most bugs of this kind need only two                                     |
| Is the compiler's output right?                     | No: the virtual machine runs before any machine code exists                           |
| Is it fast, or fair?                                | No                                                                                    |

### Reading a verdict

- **violated** is always real for sequentially consistent memory: that schedule
  can happen, and the token replays it.
- **proved** covers every schedule of *this test*, in this model.
- **bounded** means nothing failed, but something was left out. The report says
  what: a limit you set, or a polling task that was made to wait its turn.

### Weak memory

Real processors and compilers let one task see another's writes late. Bloom's
memory is *sequentially consistent*: a load always returns the latest value. So
Bloom misses this famous surprise, in which two tasks each announce themselves
and look for the other, and with `Relaxed` orderings neither sees anyone:

```mermaid
sequenceDiagram
    participant A as Task A
    participant X as x = 0
    participant Y as y = 0
    participant B as Task B
    A->>X: store 1
    B->>Y: store 1
    Y-->>A: load gives 0: B's store has not arrived
    X-->>B: load gives 0: A's store has not arrived
    Note over A,B: Possible on real hardware. Never produced by Bloom.
```

Finding it means keeping each atomic's past values and letting a load return any
that the rules still allow. Miri picks one at random. An explorer has to try
them all, which adds a second kind of choice to a search that is large already.
Neither tool claims the whole model: Loom
[treats `SeqCst` accesses as `AcqRel`](https://github.com/tokio-rs/loom#unsupported-features)
and does not produce load buffering, and Miri
[documents behaviours that it never shows](https://github.com/rust-lang/miri/blob/master/src/concurrency/weak_memory.rs).
This would be Bloom's next large step.

## Keeping the numbers down

Two tasks of ten steps each can interleave in 184,756 ways. Three can in about
5.6 *trillion*. A tool that tried them all would be correct and useless.

| Tasks | Steps each | Interleavings     |
| ----- | ---------- | ----------------- |
| 2     | 2          | 6                 |
| 2     | 10         | 184,756           |
| 3     | 5          | 756,756           |
| 3     | 10         | 5,550,996,791,340 |
| 4     | 10         | about 4.7 × 10²¹  |

Bloom has several defences, and they stack.

**1. Count only the steps that others can see.** A task may run a thousand
instructions between two atomic operations. Nobody can tell when it ran them, so
they are not steps at all.

**2. Explore one of each kind.** Most interleavings are duplicates. If two tasks
read the same value, or touch different ones, swapping the two steps changes
nothing. Orders that differ only by such swaps are equivalent, and one
representative is enough. This is *partial-order reduction*:

![A search tree of six orders, with two pruned](images/pruning.svg)

Bloom does this *dynamically*. It starts with one run and looks for pairs of
steps in it that did conflict: same address, and at least one of them wrote. For
each such pair it asks whether the other order was possible, and only then adds
a branch. *Source sets* choose which branch to add, and *sleep sets* remember
what a sibling branch has covered already. Nothing is planned in advance, so
conflicts that never happen cost nothing.

**3. Know what truly conflicts.** The finer the notion of conflict, the fewer
the branches. A wake that found nobody asleep, for instance, need not be ordered
against another wake.

**4. Leave the task runtime's bookkeeping out.** Starting and finishing tasks
updates counters whose order no program can observe. The runtime declares them
so. This is a promise made by hand, and therefore listed among the
[limits](../README.md#what-a-proof-does-not-cover).

**5. Do not let a task spin for ever.** A task that polls could be scheduled
endlessly, with nothing new to see. After two fruitless polls it has to let
another task go. Bloom then says *bounded* and not *proved*, because it did hold
something back.

**6. If all else fails, bound the preemptions.** A *preemption* takes the
processor away from a task that could have carried on. Most timing bugs need
only one or two, a rule of thumb that Loom relies on too. With
`--max-preemptions 2`, Bloom tries every way to interrupt at two places, and no
more. Growth is then polynomial in the length of the test, not exponential.

Defences 2 and 6 do not combine. The representative that partial-order reduction
keeps may need three preemptions where a discarded twin needed one, so with a
bound Bloom turns the reduction off. For small tests, no bound can be *faster* as
well as stronger: one of Manday's is proved in 32 schedules, but has 754 with at
most one preemption.

```mermaid
flowchart TD
    start(["Explore with no bound"]) --> q{"Did it finish?"}
    q -- "yes" --> proved["🎉 Proved"]
    q -- "no" --> small{"Can the test<br/>be smaller?"}
    small -- "yes: fewer tasks,<br/>rows or messages" --> start
    small -- "no" --> bound["Use --max-preemptions 1, then 2"]
    bound --> bounded["Bounded: no bug within reach<br/>of that many preemptions"]
```

Do not simply raise `--max-schedules` and take what comes. The search goes
deepest first, so one that is cut short has varied only the ends of its runs and
says next to nothing about their beginnings.

Bloom keeps only the current branch in memory, never a set of states it has
seen, so a long search needs patience and not a bigger machine.

## Who tests the tester?

A checker that wrongly says "fine" is worse than none, so Bloom is checked in
ways that do not trust it:

- **Brute force.** On random small programs, a unit test compares the reduced
  search with one that tries everything. Both must see the same outcomes.
- **Known answers.** The [litmus tests](../litmus/litmus_tests.blood) are small
  programs whose possible outcomes are known. Those named `BUG` must be caught,
  and each token must replay.
- **Sabotage.** `make test-orderings` weakens orderings in copies of Blood's
  mutex, channel, latch, semaphore and shared pointer. Each must be reported as
  a data race.
- **A real program.** `make test-manday` plants bugs in
  [Manday](case-study-manday.md) and expects each to be found.
