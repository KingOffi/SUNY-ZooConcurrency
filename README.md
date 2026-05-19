# Zoo Concurrency Simulation

A multi-threaded Python simulation of a zoo with three gates and four visitor
priority classes, written for an Operating Systems course assignment. The
program demonstrates concurrency and, on demand, reproduces classic
**starvation** and **deadlock** failures so that the mitigations can be
compared side by side.

## Scenario

- 3 gates, each running on its own thread.
- 4 visitor priority classes: **Gold**, **Silver**, **School/Group**,
  **Regular** (highest to lowest).
- 2 visiting options with capacity: **Open Area** (300) and **Theater** (30).
  A visitor picks one of them or both.
- Visitors arrive at a random gate. Each gate keeps one FIFO queue per
  priority class and admits the highest-priority visitor it can.
- Visitors that get in are added to a single, unordered list and leave at
  random times, freeing capacity.

## Requirements

- Python **3.9+**. The source uses modern type hints (e.g. `list[Gate]`,
  `Visitor | None`) but defers their evaluation with
  `from __future__ import annotations`, so 3.9 is enough.
- No third-party packages. `requirements.txt` is intentionally empty.

## Running

From the project root:

```bash
# Default: correct behavior (aging + consistent lock order).
python zoo_simulation.py

# Reproduce starvation of low-priority (Regular) visitors.
python zoo_simulation.py --starvation

# Reproduce deadlock between gates competing for the two area locks.
# The simulation is expected to hang; the watchdog reports it after ~3s.
python zoo_simulation.py --deadlock

# Tune the workload.
python zoo_simulation.py --duration 30 --arrival-rate 60 --leave-rate 10

# Reproduce a run exactly.
python zoo_simulation.py --seed 42
```

Useful flags:

| Flag                | Default | Description |
| ------------------- | ------- | ----------- |
| `--duration`        | 20.0    | Seconds during which visitors are generated. |
| `--arrival-rate`    | 40.0    | Visitors created per second. |
| `--leave-rate`      | 8.0     | Random departures per second. |
| `--starvation`      | off     | Use strict priority instead of aging. |
| `--deadlock`        | off     | Use an inconsistent lock-acquisition order for visitors choosing both areas. |
| `--quiet`           | off     | Suppress per-event log lines; print only the final report. |
| `--seed`            | -       | Random seed for reproducibility. |

## What you should observe

### Default mode

The program logs gate admissions and random departures, then prints a
summary at the end. Every priority class makes progress and the program
terminates cleanly.

### `--starvation`

Each gate always pops the highest-priority non-empty queue. Because Gold
and Silver visitors arrive faster than the zoo can empty out, the Regular
queues grow without bound. The final report calls this out:

```
Look at the Regular row in each gate's residual queues
(total left waiting: 87). Under strict priority these visitors were
starved while Gold/Silver kept entering.
```

### `--deadlock`

Visitors picking "Both" acquire the open-area lock and the theater lock
in an order that depends on their id. With several gate threads running
concurrently, the threads form a cycle of "holds A, waits for B" and the
simulation stops making progress. A watchdog thread reports the hang:

```
[WATCHDOG] No progress for ~3s. Likely deadlock.
```

Press `Ctrl+C` to exit.

## How starvation and deadlock are prevented (default mode)

- **Aging.** Every fourth dispatch a gate forces a pop from the
  lowest-priority non-empty queue, guaranteeing that Regular visitors
  eventually advance even under heavy Gold/Silver load.
- **Global lock ordering.** The "Both" admission path always takes
  `open_lock` before `theater_lock`. With a total order on the locks, no
  cycle of waits can form and Coffman's *circular wait* condition is
  broken.

The full discussion, including academic and textbook references, is in
[`report.md`](report.md).

## Project layout

```
.
├── README.md            How to run the simulation.
├── report.md            Report on concurrency, starvation, and deadlock.
├── requirements.txt     (Empty - stdlib only.)
└── zoo_simulation.py    The simulation program.
```

## License

Educational use.
