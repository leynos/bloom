# Testing every order at once

*A friendly introduction to permutation testing, linearizability and Bloom.*

Some bugs only happen when two things take place in just the wrong order. They
pass every test on your machine, pass again in continuous integration, and then
turn up in front of a customer, once, on a Tuesday.

This guide explains why such bugs hide so well, and how to make a computer look
for them properly. You need no background in concurrency theory. The examples
are in Blood, but read much like any modern language, and they are all real
tests, in [`examples/`](../examples/examples_tests.blood).

## A bug that passes its test

Ann and Bob arrive at a museum by different doors. Each door adds one to the
number of visitors:

```blood
priv fn count_in(visitors: std.sync.Atomic<u64>) {
    let seen = visitors.load(.SeqCst)
    visitors.store(seen + 1, .SeqCst)
}
```

The test lets both in at once and checks the total. `fork` starts a task, and
`join_ok` waits for it:

```blood
test "BUG two visitors are both counted" {
    provide { std.tasks.Tasks.Deterministic } {
        let visitors = std.sync.Atomic.new(0u64)
        scope {
            let ann = fork { count_in(visitors) }
            let bob = fork { count_in(visitors) }
            std.tasks.Task.join_ok(move ann)
            std.tasks.Task.join_ok(move bob)
        }
        assert visitors.load(.SeqCst) == 2
    }
}
```

Run it, and it passes. Yet it is wrong. If both doors read 0 before either
writes, both write 1, and one visitor has vanished.

Each door takes two steps, and there are only six orders for the four steps:

![Six orders of four steps: two count both visitors, four lose one](images/interleavings.svg)

Four of the six lose a visitor. So why does the test pass? Because the machine
does not pick among them fairly. A door takes nanoseconds, while starting a task
takes far longer, so Ann is usually done before Bob has begun. The bad orders
are rare in practice, not in principle.

## Why not run it a thousand times?

It is the natural thing to try, and it has three problems:

- **You are rolling loaded dice.** A thousand runs may be a thousand repeats of
  the same easy order.
- **A pass tells you little.** Nothing says which orders you have seen.
- **A failure slips through your fingers.** Run it again, and it passes.

*Permutation testing* takes the dice away. It runs the test once for each order
that could make a difference, on purpose. You will also hear *schedule
exploration*, *interleaving testing* or *stateless model checking*. (Statistics
has a permutation test too. It is unrelated.)

```mermaid
flowchart LR
    subgraph hope["Running it many times"]
        direction LR
        r1["easy order"] --> r2["easy order"] --> r3["easy order"] --> r4["🤷 probably fine?"]
    end
    subgraph know["Permutation testing"]
        direction LR
        p1["order 1"] --> p2["order 2"] --> p3["order 3"] --> p4["🐛 found, and repeatable"]
    end
```

## Letting Bloom look

Bloom is this idea for Blood. The test does not change. You only ask for more:

```bash
make build            # once: fetches, patches and builds Blood
cd examples
../bin/bloom test . -k "two visitors" --explore
```

Bloom finds the lost visitor on its second try, and shows how it happened. Here
are the lines that matter. Cell 6 is the number of visitors, and fibers 1 and 3
are Ann and Bob:

```text
violated on schedule 2 by assertion_failed: 1 != 2
  fiber 1: load cell 6 -> 0   in count_in
  fiber 3: load cell 6 -> 0   in count_in
  fiber 3: store cell 6 <- 1  in count_in
  fiber 1: store cell 6 <- 1  in count_in
```

That is the fifth row of the picture above. The report ends with a `rerun`
command, whose token brings back exactly this order, every time. (Say
`../bin/bloom` where it says `blood`.) No more chasing.

The bug is gone when the door counts in a single step:

```blood
let _ = visitors.fetch_add(1, .SeqCst)
```

```text
proved: no failure or data race in 2 schedules
```

Two schedules, because only one thing is left to vary: who counts first.

That word, *proved*, is the reason to bother. It does not say that the test
passed. It says that no order of these two doors can make it fail.

## Every step is safe, and the whole is not

Perhaps you know the cure already: "make it atomic". Here is a theatre with one
seat left, in which every single step is atomic:

```blood
priv fn book(free: std.sync.Atomic<u64>, sold: std.sync.Atomic<u64>) {
    if free.load(.SeqCst) > 0 {
        let _ = free.fetch_sub(1, .SeqCst)
        let _ = sold.fetch_add(1, .SeqCst)
    }
}
```

Ann looks: one seat free. Bob looks: one seat free. Both buy it.

```mermaid
sequenceDiagram
    participant Ann
    participant Seats as Free seats
    participant Bob
    Ann->>Seats: how many?
    Seats-->>Ann: 1
    Bob->>Seats: how many?
    Seats-->>Bob: 1
    Ann->>Seats: take one ✓
    Bob->>Seats: take one ✗
    Note over Ann,Bob: Two tickets, one seat, and an interesting evening
```

This is called *check then act*, and it is everywhere: "if the file does not
exist, create it", "if the user has no account, make one". The steps are fine.
The gap between them is not. Bloom sells the seat twice on its second try.

The cure is to look and book as one: with a lock held across both, or with a
single operation that does both. With a lock, Bloom proves the sale in 50
schedules.

## So what does "correct" mean?

With a total or a seat, the right answer is obvious. Shared objects such as
queues, caches and counters are harder. Calls overlap, so several answers may be
fine. Which ones?

The best answer we have is *linearizability*, from
[a 1990 paper by Maurice Herlihy and Jeannette Wing](https://mwhittaker.github.io/papers/html/herlihy1990linearizability.html).
In one sentence:

> Every call must *seem* to happen at one single moment, somewhere between when
> it began and when it returned.

Picture a machine that hands out numbered tickets: 0, 1, 2 and so on. Draw each
call as a bar, from start to finish. Now try to put one dot on each bar so that,
reading the dots from left to right, the answers are what a machine serving one
customer at a time would give:

![Three histories: one linearizable, two not](images/linearizability.svg)

If you can place the dots, nobody could ever tell that the calls overlapped. If
you cannot, somebody can tell, and that somebody will file a bug.

It is a good definition to have in your pocket, for two reasons:

- **You can reason simply.** A linearizable queue used by fifty tasks behaves
  like an ordinary queue used by one, in *some* order that respects real time.
- **It adds up.** If every object in a system is linearizable, so is the system,
  so each can be checked alone. Weaker definitions do not all have this property.

It does not glue calls together, though. The theatre's two counters are both
linearizable. It was *looking and then booking* that nobody had made one call.

## Checking it

Two questions have to be answered, and two tools fit together to do so:

```mermaid
flowchart LR
    bloom["🌸 Bloom<br/>tries every order"] -- "what each customer got,<br/>and when" --> verify["🔎 Blood's verify package<br/>can the dots be placed?"]
    verify -- "no" --> bug["🐛 violated"]
    verify -- "yes" --> bloom
```

First say what the machine should do when nobody else is around. This one's only
state is the next number, and a step is allowed if the customer got it:

```blood
impl verify.Model<u64, Took> for Machine {
    fn init(_m: Self, mut out: Vec<u64>) { out.push(0) }
    fn actions(_m: Self, next: u64, mut out: Vec<Took>) { out.push(Took { number: next }) }
    fn step(_m: Self, next: u64, a: Took) -> Option<u64> { if a.number == next { .Some(next + 1) } else { .None } }
}
```

Then let two customers loose on the real one, note when each call began and what
it returned, and ask whether that history makes sense:

```blood
test "a ticket machine is linearizable" {
    provide { std.tasks.Tasks.Deterministic } {
        verify.spec<Machine, u64, Took>(Machine {}).linearizable(customers(false), .{ name: "tickets" })
    }
}
```

Notice what the test does *not* say. It never lists the acceptable outcomes. It
describes a machine with no concurrency in it at all, and leaves the rest to the
tools. Bloom proves it in 500 schedules.

Now swap in a machine that reads the number and writes it back as two steps, as
the museum doors did. Bloom finds an order that goes wrong, and `verify` draws
the history that nobody can explain:

```text
tickets key 0: no linearization by t=3; 2 calls conflict
c0  |[=============== took 0 ===============]
c1  |             [== took 0 ==]
t   |0
                                            ^ impossible at t=3
```

There are the bars from the picture, with nowhere to put the dots.

## Should you use Bloom?

It suits you if you write Blood and:

- share state between tasks, and an odd order would do harm;
- have a test that fails now and then, and would like it to fail on demand;
- are building a lock, a queue, a cache or some other object that others rely
  on;
- have a shutdown or cancellation path, where things tend to get stuck.

It will not help much if your tasks share nothing, or if the bug is in the
arithmetic, which an ordinary or property test finds sooner. And do keep your
other tests. Bloom covers every *order* of one small scenario, not every input.

### Writing a test that explores well

- **Think small.** Two tasks and one or two operations each will expose most
  bugs. Every extra step multiplies the work.
- **Assert what must always hold**, and not what usually happens.
- **Leave out what does not matter.** Swap slow arithmetic or real files for
  stand-ins, as Blood's services allow.
- **Break it once.** Put the bug back and check that the test notices. A test
  that cannot fail is only decoration.

### Reading the answer

| Verdict      | Meaning                                                                 |
| ------------ | ----------------------------------------------------------------------- |
| **violated** | Some order fails. The report shows it, with a command to repeat it.     |
| **proved**   | No order of this test fails.                                            |
| **bounded**  | Nothing failed, but some orders were left out, and the report says why. |

A proof has edges. It is about this test and not about your whole program, and
Bloom's idea of memory is tidier than real hardware's. The
[architecture document](architecture.md#what-can-be-validated) says plainly what
it can and cannot see.

## Where next?

- Run the examples: `make test-examples`.
- See it on a real program, in the [Manday case study](case-study-manday.md).
- Look under the bonnet, in [how Bloom works](architecture.md).
- Find all the options in the [README](../README.md).
