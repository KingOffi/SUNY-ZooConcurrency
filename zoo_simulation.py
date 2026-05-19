"""Zoo concurrency simulation.

Demonstrates concurrency, starvation, and deadlock for an Operating Systems
assignment.

Scenario
--------
A zoo has 3 gates. Each gate is a thread holding four FIFO queues, one per
visitor priority class (Gold, Silver, School/Group, Regular). The zoo has two
areas with capacity: the Open Area (300) and the Theater (30). A visitor
selects Open, Theater, or Both. Visitors arrive at a random gate. Once inside,
they sit in a single, unordered list and leave at random times.

Modes
-----
By default the simulation is correct: aging prevents starvation and a fixed
lock-acquisition order prevents deadlock.

Two flags reproduce the failure modes for teaching purposes:

  --starvation  Each gate uses strict priority. Regular visitors can wait
                indefinitely while higher-priority queues keep being served.
  --deadlock    Visitors choosing Both grab the two area locks in an order
                that depends on visitor id parity. Two gates can each hold
                one lock and wait for the other -> deadlock.

Run `python zoo_simulation.py --help` for all flags.
"""

from __future__ import annotations

import argparse
import itertools
import logging
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from enum import IntEnum


class Priority(IntEnum):
    GOLD = 0
    SILVER = 1
    SCHOOL = 2
    REGULAR = 3


PRIORITY_NAMES = {
    Priority.GOLD: "Gold",
    Priority.SILVER: "Silver",
    Priority.SCHOOL: "School",
    Priority.REGULAR: "Regular",
}


class VisitOption(IntEnum):
    OPEN = 1
    THEATER = 2
    BOTH = 3


VISIT_OPTION_NAMES = {
    VisitOption.OPEN: "Open",
    VisitOption.THEATER: "Theater",
    VisitOption.BOTH: "Both",
}


@dataclass
class Visitor:
    visitor_id: int
    priority: Priority
    visit_option: VisitOption

    def __repr__(self) -> str:
        return (
            f"V{self.visitor_id}("
            f"{PRIORITY_NAMES[self.priority]},"
            f"{VISIT_OPTION_NAMES[self.visit_option]})"
        )


class Zoo:
    OPEN_CAP = 300
    THEATER_CAP = 30

    def __init__(self, deadlock_prone: bool = False) -> None:
        self.open_count = 0
        self.theater_count = 0
        self.open_lock = threading.Lock()
        self.theater_lock = threading.Lock()
        self.inside_lock = threading.Lock()
        self.inside: list[Visitor] = []
        self.deadlock_prone = deadlock_prone
        self.stop_event = threading.Event()
        self.stats = {
            "admitted_open": 0,
            "admitted_theater": 0,
            "admitted_both": 0,
            "left": 0,
            "rejected_full": 0,
        }
        self.admitted_by_priority = {p: 0 for p in Priority}
        self.arrived_by_priority = {p: 0 for p in Priority}
        self.stats_lock = threading.Lock()

    def record_arrival(self, visitor: Visitor) -> None:
        with self.stats_lock:
            self.arrived_by_priority[visitor.priority] += 1

    def _record_admission(self, visitor: Visitor) -> None:
        with self.stats_lock:
            self.admitted_by_priority[visitor.priority] += 1

    def try_admit(self, visitor: Visitor) -> bool:
        """Attempt to admit a visitor. Return True if admitted."""
        option = visitor.visit_option
        if option is VisitOption.OPEN:
            return self._admit_open(visitor)
        if option is VisitOption.THEATER:
            return self._admit_theater(visitor)
        return self._admit_both(visitor)

    def _admit_open(self, visitor: Visitor) -> bool:
        with self.open_lock:
            if self.open_count >= self.OPEN_CAP:
                return False
            self.open_count += 1
        self._add_inside(visitor)
        self._bump("admitted_open")
        self._record_admission(visitor)
        return True

    def _admit_theater(self, visitor: Visitor) -> bool:
        with self.theater_lock:
            if self.theater_count >= self.THEATER_CAP:
                return False
            self.theater_count += 1
        self._add_inside(visitor)
        self._bump("admitted_theater")
        self._record_admission(visitor)
        return True

    def _admit_both(self, visitor: Visitor) -> bool:
        if self.deadlock_prone:
            return self._admit_both_buggy(visitor)
        return self._admit_both_safe(visitor)

    def _admit_both_safe(self, visitor: Visitor) -> bool:
        """Always acquire open_lock before theater_lock.

        A global, consistent order across all paths that need both locks
        eliminates the circular-wait condition for deadlock.
        """
        with self.open_lock:
            with self.theater_lock:
                if (
                    self.open_count >= self.OPEN_CAP
                    or self.theater_count >= self.THEATER_CAP
                ):
                    return False
                self.open_count += 1
                self.theater_count += 1
        self._add_inside(visitor)
        self._bump("admitted_both")
        self._record_admission(visitor)
        return True

    def _admit_both_buggy(self, visitor: Visitor) -> bool:
        """Inconsistent lock order: half the visitors grab open first, the
        other half grab theater first. With several gate threads doing this
        concurrently, the four Coffman conditions all hold and the threads
        deadlock waiting for each other's lock.
        """
        if visitor.visitor_id % 2 == 0:
            first, second = self.open_lock, self.theater_lock
        else:
            first, second = self.theater_lock, self.open_lock
        first.acquire()
        # Widen the race window so the deadlock is reliably observable.
        time.sleep(0.002)
        second.acquire()
        try:
            if (
                self.open_count >= self.OPEN_CAP
                or self.theater_count >= self.THEATER_CAP
            ):
                return False
            self.open_count += 1
            self.theater_count += 1
        finally:
            second.release()
            first.release()
        self._add_inside(visitor)
        self._bump("admitted_both")
        self._record_admission(visitor)
        return True

    def _add_inside(self, visitor: Visitor) -> None:
        with self.inside_lock:
            self.inside.append(visitor)

    def _bump(self, key: str, delta: int = 1) -> None:
        with self.stats_lock:
            self.stats[key] += delta

    def random_leave(self) -> Visitor | None:
        """Pop a random visitor from the inside list and free their capacity."""
        with self.inside_lock:
            if not self.inside:
                return None
            idx = random.randrange(len(self.inside))
            visitor = self.inside.pop(idx)
        option = visitor.visit_option
        if option in (VisitOption.OPEN, VisitOption.BOTH):
            with self.open_lock:
                self.open_count -= 1
        if option in (VisitOption.THEATER, VisitOption.BOTH):
            with self.theater_lock:
                self.theater_count -= 1
        self._bump("left")
        return visitor


class Gate(threading.Thread):
    """A gate thread with one queue per priority class.

    With aging (default), every fourth dispatch pulls from the lowest-priority
    non-empty queue, so Regular visitors are guaranteed to make progress.
    With --starvation, the gate always picks the highest-priority non-empty
    queue, so low-priority visitors can starve.
    """

    AGING_EVERY = 4

    def __init__(
        self,
        gate_id: int,
        zoo: Zoo,
        starvation_mode: bool = False,
    ) -> None:
        super().__init__(name=f"Gate-{gate_id}", daemon=True)
        self.gate_id = gate_id
        self.zoo = zoo
        self.starvation_mode = starvation_mode
        self.queues: dict[Priority, deque[Visitor]] = {
            p: deque() for p in Priority
        }
        self.queue_lock = threading.Lock()
        self.not_empty = threading.Condition(self.queue_lock)
        self._dispatch_count = 0

    def enqueue(self, visitor: Visitor) -> None:
        with self.not_empty:
            self.queues[visitor.priority].append(visitor)
            self.not_empty.notify()

    def queue_sizes(self) -> dict[str, int]:
        with self.queue_lock:
            return {PRIORITY_NAMES[p]: len(q) for p, q in self.queues.items()}

    def _pop_next(self) -> Visitor | None:
        self._dispatch_count += 1
        if (
            not self.starvation_mode
            and self._dispatch_count % self.AGING_EVERY == 0
        ):
            # Aging: serve the lowest-priority non-empty queue.
            for p in reversed(list(Priority)):
                if self.queues[p]:
                    return self.queues[p].popleft()
        for p in Priority:
            if self.queues[p]:
                return self.queues[p].popleft()
        return None

    def _has_visitor(self) -> bool:
        return any(q for q in self.queues.values())

    def run(self) -> None:
        logging.info("%s starting", self.name)
        while not self.zoo.stop_event.is_set():
            with self.not_empty:
                while not self._has_visitor():
                    if self.zoo.stop_event.is_set():
                        return
                    self.not_empty.wait(timeout=0.25)
                visitor = self._pop_next()
            if visitor is None:
                continue
            if self.zoo.try_admit(visitor):
                logging.info("%s admitted %s", self.name, visitor)
            else:
                # Capacity is full for this visitor's chosen option. Put them
                # back at the tail of their priority queue so peers of the
                # same priority get a turn, and back off briefly to avoid
                # busy-spinning.
                with self.queue_lock:
                    self.queues[visitor.priority].append(visitor)
                self.zoo._bump("rejected_full")
                time.sleep(0.05)
        logging.info("%s stopping", self.name)


def visitor_generator(
    zoo: Zoo,
    gates: list[Gate],
    arrival_rate: float,
    duration: float,
) -> None:
    """Produce visitors at the requested rate and dispatch them to random gates."""
    visitor_id = itertools.count(1)
    # Weights skewed toward higher priorities make starvation easier to
    # observe under strict priority.
    priority_pool: list[Priority] = (
        [Priority.GOLD] * 35
        + [Priority.SILVER] * 30
        + [Priority.SCHOOL] * 15
        + [Priority.REGULAR] * 20
    )
    options = list(VisitOption)
    end_time = time.time() + duration
    interval = 1.0 / arrival_rate
    while time.time() < end_time and not zoo.stop_event.is_set():
        visitor = Visitor(
            visitor_id=next(visitor_id),
            priority=random.choice(priority_pool),
            visit_option=random.choice(options),
        )
        zoo.record_arrival(visitor)
        random.choice(gates).enqueue(visitor)
        time.sleep(interval)


def leaver_loop(zoo: Zoo, leave_rate: float) -> None:
    interval = 1.0 / leave_rate
    while not zoo.stop_event.is_set():
        visitor = zoo.random_leave()
        if visitor is not None:
            logging.info("Leaver: %s left", visitor)
        time.sleep(interval)


def deadlock_watchdog(zoo: Zoo, interval: float = 3.0) -> None:
    """Warn when no admissions or departures happen for a full interval.

    Useful when running with --deadlock so the user sees the hang reported
    instead of having to guess.
    """
    last_total = -1
    while not zoo.stop_event.is_set():
        time.sleep(interval)
        with zoo.stats_lock:
            total = sum(zoo.stats.values())
        if total == last_total and total > 0:
            logging.warning(
                "[WATCHDOG] No progress for ~%.0fs. Likely deadlock. "
                "stats=%s open=%d theater=%d",
                interval,
                zoo.stats,
                zoo.open_count,
                zoo.theater_count,
            )
        last_total = total


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--duration", type=float, default=20.0, help="Seconds of arrivals."
    )
    parser.add_argument(
        "--arrival-rate",
        type=float,
        default=40.0,
        help="Visitors generated per second across all gates.",
    )
    parser.add_argument(
        "--leave-rate",
        type=float,
        default=8.0,
        help="Random departures per second.",
    )
    parser.add_argument(
        "--starvation",
        action="store_true",
        help="Use strict priority. Demonstrates Regular-visitor starvation.",
    )
    parser.add_argument(
        "--deadlock",
        action="store_true",
        help="Use inconsistent lock order for Both-option visitors. The "
        "simulation is expected to hang.",
    )
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument(
        "--seed", type=int, default=None, help="Random seed for reproducibility."
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.seed is not None:
        random.seed(args.seed)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s [%(threadName)s] %(message)s",
    )

    zoo = Zoo(deadlock_prone=args.deadlock)
    gates = [Gate(i + 1, zoo, starvation_mode=args.starvation) for i in range(3)]
    for gate in gates:
        gate.start()

    leaver = threading.Thread(
        target=leaver_loop, args=(zoo, args.leave_rate), name="Leaver", daemon=True
    )
    leaver.start()

    watchdog = threading.Thread(
        target=deadlock_watchdog, args=(zoo,), name="Watchdog", daemon=True
    )
    watchdog.start()

    generator = threading.Thread(
        target=visitor_generator,
        args=(zoo, gates, args.arrival_rate, args.duration),
        name="Generator",
        daemon=True,
    )
    generator.start()

    try:
        generator.join()
        # Let queues drain a little before stopping.
        time.sleep(2.0)
    except KeyboardInterrupt:
        logging.warning("Interrupted by user.")
    finally:
        zoo.stop_event.set()
        for gate in gates:
            gate.join(timeout=2.0)
        leaver.join(timeout=2.0)

    print()
    print("===== Simulation report =====")
    print(
        f"Mode: starvation={'on' if args.starvation else 'off'}, "
        f"deadlock={'on' if args.deadlock else 'off'}"
    )
    print(f"Visitors inside zoo at end : {len(zoo.inside)}")
    print(f"Open area occupancy        : {zoo.open_count}/{zoo.OPEN_CAP}")
    print(f"Theater occupancy          : {zoo.theater_count}/{zoo.THEATER_CAP}")
    print(f"Counters                   : {zoo.stats}")
    for gate in gates:
        print(f"{gate.name} residual queues  : {gate.queue_sizes()}")

    print("\nPer-priority arrivals vs admissions:")
    print(f"  {'Class':<8} {'arrived':>8} {'admitted':>9} {'rate':>7}")
    for p in Priority:
        arrived = zoo.arrived_by_priority[p]
        admitted = zoo.admitted_by_priority[p]
        rate = f"{(admitted / arrived * 100):>6.1f}%" if arrived else "    n/a"
        print(f"  {PRIORITY_NAMES[p]:<8} {arrived:>8} {admitted:>9} {rate:>7}")
    if args.starvation:
        regular_left = sum(g.queue_sizes()["Regular"] for g in gates)
        print(
            f"\nRegular admission rate is much lower than Gold/Silver and "
            f"{regular_left} Regular visitors are still waiting. Strict "
            f"priority starved them while higher-priority queues kept being "
            f"served."
        )


if __name__ == "__main__":
    main()
