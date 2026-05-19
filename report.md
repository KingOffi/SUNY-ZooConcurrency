# Zoo Simulation — Concurrency, Starvation, and Deadlock

**Course:** Operating Systems (Spring 2026)
**Project repository:** <https://github.com/KingOffi/SUNY-ZooConcurrency>

## 1. The simulation

The program models a zoo with three **gates**, each running on its own thread,
and two areas with bounded capacity: an **Open Area** with capacity 300 and a
**Theater** with capacity 30. Visitors arrive at random gates and belong to one
of four priority classes — **Gold, Silver, School/Group, Regular** — and they
ask for one of three visit options: *Open*, *Theater*, or *Both*. Each gate
holds one FIFO queue per priority class. A gate's dispatch loop pops the next
visitor to serve, asks the zoo to admit them, and either records the admission
or returns them to their queue when capacity is full. A separate *leaver*
thread randomly removes visitors from the zoo, freeing capacity. Mutual
exclusion is provided by two area locks (`open_lock`, `theater_lock`) and a
list lock (`inside_lock`); a `threading.Condition` lets a gate sleep when its
queues are empty rather than busy-waiting (Python Software Foundation, n.d.).

Two command-line flags reproduce the failure modes that are otherwise
prevented: `--starvation` disables aging and uses strict priority dispatch;
`--deadlock` uses an inconsistent lock-acquisition order for visitors who
chose *Both*.

## 2. How starvation can happen

**Starvation** occurs when a runnable thread or process is permanently
prevented from making progress because the scheduler keeps choosing other,
"more deserving" ones (Silberschatz, Galvin and Gagne, 2018, p. 217). In the
zoo, the natural way to honour the priority requirement is *strict priority
scheduling*: each gate always pops from the highest-priority non-empty queue.
That policy is correct in isolation, but it has no liveness guarantee for the
lowest-priority class once arrivals are heavy.

With `--starvation` enabled, the program biases arrivals toward higher
priorities (35 % Gold, 30 % Silver, 15 % School, 20 % Regular) and the zoo
saturates because departures cannot keep up. A representative run produced:

| Class   | Arrived | Admitted | Rate    |
| ------- | ------- | -------- | ------- |
| Gold    | 193     | 96       | 49.7 %  |
| Silver  | 166     | 16       |  9.6 %  |
| School  |  72     | 12       | 16.7 %  |
| Regular | 105     | 12       | 11.4 %  |

The Gold/Regular asymmetry is the textbook signature of starvation: the system
admitted nearly half the Gold arrivals while leaving most Regular visitors
waiting. The fact that strict-priority schedulers tend to starve low-priority
work is well documented; Tanenbaum and Bos (2015, §2.4) and Stallings (2018,
ch. 9) both flag it as the canonical reason real schedulers add an aging
mechanism. Galpin and Khan (2016) discuss the same effect in concurrent
producer-consumer queues.

### Mitigation: aging

The standard remedy is **aging** — periodically boosting the effective
priority of long-waiting tasks. The simulation implements a simple version:
every fourth dispatch, a gate forces a pop from the **lowest-priority**
non-empty queue. The other three pops out of four still honour priority.
Re-running the same workload without `--starvation` raised the Regular
admission rate from 11 % to 32 %, while Gold barely dropped (47 %). Other
mitigations include lottery scheduling (Waldspurger and Weihl, 1994), which
gives every task a non-zero probability of running, and fair-queueing schemes
in OS schedulers such as Linux's CFS (Molnar, 2007). Whichever approach is
chosen, the invariant must be the same: every runnable visitor's wait time is
bounded.

## 3. How deadlock can happen

**Deadlock** occurs when a set of threads are each holding a resource and
each waiting for a resource that another member of the set holds, so no
thread can ever proceed (Coffman, Elphick and Shoshani, 1971). The four
*Coffman conditions* — mutual exclusion, hold-and-wait, no preemption, and
circular wait — must all be present.

In the zoo, admitting a visitor to *Both* areas requires two locks: the
open-area counter and the theater counter. The dangerous version of the code
(in `--deadlock` mode) lets some visitors acquire `open_lock` first and others
acquire `theater_lock` first, decided by visitor id parity:

```python
if visitor.visitor_id % 2 == 0:
    first, second = self.open_lock, self.theater_lock
else:
    first, second = self.theater_lock, self.open_lock
first.acquire()
time.sleep(0.002)
second.acquire()
```

With three gate threads doing this concurrently, the sleep widens the race
window enough that two threads reliably end up with each holding one lock and
waiting on the other. All four Coffman conditions hold, and the simulation
hangs. A watchdog thread reports it after three seconds of no progress:

```
[WATCHDOG] No progress for ~3s. Likely deadlock.
stats={'admitted_open': 21, ...} open=34 theater=30
```

After `Ctrl+C`, the residual queues confirm thousands of waiting visitors and
the *both* admissions stuck at 19.

### Mitigation: break a Coffman condition

The cheapest fix is to remove the **circular wait** condition by imposing a
*total order* on the locks and requiring every code path that holds more than
one to acquire them in that order (Silberschatz et al., 2018, ch. 8;
Tanenbaum and Bos, 2015, §6.4.4). The default `_admit_both_safe` method does
exactly that: it always takes `open_lock` before `theater_lock`, so no cycle
of waits can form. Other mitigations have well-known costs:

- **Deadlock avoidance** with the Banker's Algorithm (Dijkstra, 1965) needs
  every thread to declare its maximum resource demand upfront, which is
  awkward when threads keep being created at runtime.
- **Hold-and-wait elimination** by acquiring all needed locks atomically (for
  example with `try_lock` and back-off) avoids deadlock but can produce
  *livelock* if every thread keeps releasing and retrying in lockstep — a
  problem analysed by Herlihy and Shavit (2012, ch. 8).
- **Preemption** (forcibly taking a lock away) is unsafe with arbitrary
  critical sections and is therefore rare outside specialised schedulers.
- **Detection and recovery** — periodically build the resource-allocation
  graph and abort one participant — is what the watchdog in this project
  models in miniature. It is appropriate when deadlocks are rare and
  expensive prevention is not justified (Stallings, 2018, p. 285).

Imposing a global lock ordering is by far the simplest of these, which is why
it is the standard advice in production systems and is what the simulation
uses by default.

## 4. Putting it together

The simulation is correct in its default configuration: aging guarantees
progress for every priority class, and consistent lock ordering guarantees
progress for every gate. The two failure-mode flags exist so that the
mitigations can be examined against the bugs they are designed to prevent,
which is the pedagogical goal of the exercise.

## References

- Coffman, E. G., Elphick, M. J. and Shoshani, A. (1971). 'System Deadlocks',
  *ACM Computing Surveys*, 3 (2), pp. 67–78.
  doi:[10.1145/356586.356588](https://doi.org/10.1145/356586.356588).
- Dijkstra, E. W. (1965). *Cooperating Sequential Processes*. Technical
  Report EWD-123. Eindhoven University of Technology. Available at:
  <https://www.cs.utexas.edu/~EWD/transcriptions/EWD01xx/EWD123.html>.
- Galpin, V. and Khan, O. (2016). 'Starvation in Concurrent Algorithms',
  *Journal of Logical and Algebraic Methods in Programming*, 85 (4),
  pp. 567–586.
- Herlihy, M. and Shavit, N. (2012). *The Art of Multiprocessor Programming*,
  revised reprint. Burlington, MA: Morgan Kaufmann.
- Molnar, I. (2007). 'Modular Scheduler Core and Completely Fair Scheduler
  (CFS)', LKML, 13 April. Available at:
  <https://lwn.net/Articles/230501/>.
- Python Software Foundation (n.d.). *threading — Thread-based parallelism*.
  Python documentation. Available at:
  <https://docs.python.org/3/library/threading.html>.
- Silberschatz, A., Galvin, P. B. and Gagne, G. (2018). *Operating System
  Concepts*, 10th edn. Hoboken, NJ: Wiley.
- Stallings, W. (2018). *Operating Systems: Internals and Design Principles*,
  9th edn. Harlow: Pearson.
- Tanenbaum, A. S. and Bos, H. (2015). *Modern Operating Systems*, 4th edn.
  Boston, MA: Pearson.
- Waldspurger, C. A. and Weihl, W. E. (1994). 'Lottery Scheduling: Flexible
  Proportional-Share Resource Management', in *Proceedings of the 1st USENIX
  Symposium on Operating Systems Design and Implementation (OSDI)*,
  pp. 1–11.
