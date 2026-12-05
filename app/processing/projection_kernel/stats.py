import threading
import time



SAMPLE_EVERY = 16
SAMPLE_MASK = SAMPLE_EVERY - 1
SAMPLES_PER_TICK = 32


class Counter:
    __slots__ = ("name", "calls", "sampled", "ns", "max_ns", "_lock", "_stats")

    def __init__(self, name, stats):
        self.name = name
        self.calls = 0
        self.sampled = 0
        self.ns = 0
        self.max_ns = 0
        self._lock = threading.Lock()
        self._stats = stats

    def count(self):
        self.calls += 1
        return self.calls & SAMPLE_MASK == 1

    def add(self, ns):
        with self._lock:
            self.sampled += 1
            self.ns += ns
            if ns > self.max_ns:
                self.max_ns = ns
            due = not self.sampled % SAMPLES_PER_TICK
        if due:
            self._stats.tick()


class Stats:
    def __init__(self, sinks=(), interval_s=60.0, clock=time.monotonic, process_cpu=time.process_time):
        self.sinks = list(sinks)
        self.interval_s = interval_s
        self._clock = clock
        self._process_cpu = process_cpu
        self._counters = {}
        self._guard = threading.Lock()
        self._next = clock() + interval_s
        self._reported = {}
        self.cache_hits = 0
        self.cache_misses = 0

    def counter(self, name):
        with self._guard:
            c = self._counters.get(name)
            if c is None:
                c = self._counters[name] = Counter(name, self)
            return c

    def snapshot(self):
        proc = self._process_cpu()
        out = []
        for name in sorted(self._counters):
            c = self._counters[name]
            with c._lock:
                calls, sampled, ns, mx = c.calls, c.sampled, c.ns, c.max_ns
            mean_ns = ns / sampled if sampled else 0.0
            cpu = mean_ns * calls / 1e9
            row = {"backend": name, "calls": calls, "sampled": sampled, "sample_every": SAMPLE_EVERY,
                   "cpu_s": cpu, "mean_us": mean_ns / 1e3, "max_us": mx / 1e3,
                   "process_cpu_s": proc, "share": cpu / proc if proc > 0 else 0.0}
            if name == "numpy":
                row["cache_hits"] = self.cache_hits
                row["cache_misses"] = self.cache_misses
            out.append(row)
        return out

    def tick(self):
        now = self._clock()
        if now < self._next:
            return
        with self._guard:
            if now < self._next:
                return
            self._next = now + self.interval_s
        self.report(False)

    def report(self, final):
        rows = self.snapshot()
        with self._guard:
            rows = [r for r in rows if self._reported.get(r["backend"]) != r["calls"] and r["calls"]]
            for r in rows:
                self._reported[r["backend"]] = r["calls"]
        for row in rows:
            row["final"] = final
            for sink in self.sinks:
                sink(row)

    def format(self, row):
        text = (f"projection stats [{row['backend']}]{' final' if row['final'] else ''}: calls={row['calls']} "
                f"cpu~{row['cpu_s']:.2f}s mean={row['mean_us']:.1f}us max={row['max_us']:.0f}us "
                f"process_cpu={row['process_cpu_s']:.1f}s share={row['share'] * 100:.1f}%")
        if "cache_hits" in row:
            text += f" cache_hits={row['cache_hits']} cache_misses={row['cache_misses']}"
        return text
