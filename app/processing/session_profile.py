import collections
import json
import logging
import os
import resource
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from app import settings as settings_store

logger = logging.getLogger("app.processing.session_profile")

PROFILE_ENV = "APP_SESSION_PROFILE"
INTERVAL_ENV = "APP_SESSION_PROFILE_INTERVAL_MS"
DEFAULT_INTERVAL_MS = 10.0
MAX_STACKS = 20000
STACK_DEPTH = 40
TOP_ROWS = 30
FILE_PREFIX = "session-profile-"
LOOP_PHASES = ("filter", "emit", "calibration_wait", "flush")
_IO_KEYS = ("rchar", "wchar", "syscr", "syscw", "read_bytes", "write_bytes")
_CG = Path("/sys/fs/cgroup")


def enabled() -> bool:
    return os.environ.get(PROFILE_ENV, "0").strip().lower() in ("1", "true", "on", "yes")


def metrics_dir() -> Path:
    return Path(settings_store.DATA_HOME) / "metrics"


def _proc_io() -> dict:
    out = {}
    try:
        with open("/proc/self/io") as f:
            for line in f:
                k, v = line.split(":")
                out[k] = int(v)
    except (OSError, ValueError):
        pass
    return out


def _psi() -> dict:
    out = {}
    for name in ("cpu", "io", "memory"):
        for path in (_CG / f"{name}.pressure", Path(f"/proc/pressure/{name}")):
            try:
                text = path.read_text()
            except OSError:
                continue
            for line in text.splitlines():
                kind, *rest = line.split()
                kv = dict(p.split("=") for p in rest)
                out[f"{name}_{kind}_us"] = int(kv["total"])
            out[f"{name}_source"] = str(path)
            break
    return out


def _cgroup() -> dict:
    out = {}
    try:
        for line in (_CG / "cpu.stat").read_text().splitlines():
            k, v = line.split()
            if k in ("usage_usec", "user_usec", "system_usec", "nr_throttled", "throttled_usec"):
                out[k] = int(v)
    except (OSError, ValueError):
        pass
    try:
        agg = collections.Counter()
        for line in (_CG / "io.stat").read_text().splitlines():
            for part in line.split()[1:]:
                k, v = part.split("=")
                if k in ("rbytes", "wbytes", "rios", "wios"):
                    agg[k] += int(v)
        out.update({f"io_{k}": v for k, v in agg.items()})
    except (OSError, ValueError):
        pass
    return out


def _cgroup_limits() -> dict:
    out = {}
    for name in ("cpu.max", "memory.max"):
        try:
            out[name] = (_CG / name).read_text().strip()
        except OSError:
            pass
    return out


def _delta(a: dict, b: dict) -> dict:
    return {k: b[k] - a[k] for k in b if k in a and isinstance(b[k], (int, float)) and not k.endswith("_source")}


class Sampler(threading.Thread):
    def __init__(self, interval_s: float):
        super().__init__(daemon=True, name="session-profile-sampler")
        self.interval = interval_s
        self.halt = threading.Event()
        self.cpu_ns = collections.Counter()
        self.wall = collections.Counter()
        self.thread_cpu_ns = collections.Counter()
        self.native_cpu_ns = 0
        self.samples = 0
        self.attributed = os.path.isdir("/proc/self/task")
        self._prev = {}

    @staticmethod
    def _stack(frame) -> list:
        out = []
        while frame is not None and len(out) < STACK_DEPTH:
            code = frame.f_code
            fn = code.co_filename
            i = fn.rfind("/app/")
            fn = fn[i + 1:] if i >= 0 else "/".join(fn.rsplit("/", 2)[-2:])
            out.append(f"{fn}:{code.co_name}")
            frame = frame.f_back
        out.reverse()
        return out

    def _task_cpu(self, tid: int):
        try:
            with open(f"/proc/self/task/{tid}/schedstat") as f:
                return int(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            return None

    def _add(self, key: str, delta: int) -> None:
        if key not in self.wall and len(self.wall) >= MAX_STACKS:
            key = "(other)"
        self.wall[key] += 1
        if delta > 0:
            self.cpu_ns[key] += delta

    def run(self) -> None:
        me = threading.get_native_id()
        step_ns = int(self.interval * 1e9)
        while not self.halt.wait(self.interval):
            self.samples += 1
            frames = sys._current_frames()
            by_native = {t.native_id: t for t in threading.enumerate()}
            tids = [int(t) for t in os.listdir("/proc/self/task")] if self.attributed else list(by_native)
            for tid in tids:
                if tid == me:
                    continue
                delta = 0
                if self.attributed:
                    ns = self._task_cpu(tid)
                    if ns is None:
                        continue
                    delta = ns - self._prev.get(tid, ns)
                    self._prev[tid] = ns
                th = by_native.get(tid)
                if th is None:
                    self.native_cpu_ns += max(delta, 0)
                    continue
                frame = frames.get(th.ident)
                if frame is None:
                    continue
                if not self.attributed:
                    delta = step_ns
                self.thread_cpu_ns[th.name] += max(delta, 0)
                self._add(th.name + ";" + ";".join(self._stack(frame)), delta)

    def stop(self) -> None:
        self.halt.set()
        self.join(timeout=5)


class SessionProfile:
    def __init__(self, session: str):
        self.session = session
        try:
            interval_ms = float(os.environ.get(INTERVAL_ENV, DEFAULT_INTERVAL_MS))
        except ValueError:
            interval_ms = DEFAULT_INTERVAL_MS
        self.sampler = Sampler(max(interval_ms, 1.0) / 1000.0)
        self._lock = threading.Lock()
        self._phase = {}
        self._base = None
        self._loop = None
        self._done = False

    @staticmethod
    def mark():
        return time.perf_counter_ns(), time.thread_time_ns(), time.process_time_ns()

    def add(self, name: str, mark) -> None:
        w = time.perf_counter_ns() - mark[0]
        t = time.thread_time_ns() - mark[1]
        p = time.process_time_ns() - mark[2]
        with self._lock:
            row = self._phase.setdefault(name, [0, 0, 0, 0])
            row[0] += w
            row[1] += t
            row[2] += p
            row[3] += 1

    def start(self) -> None:
        r = resource.getrusage(resource.RUSAGE_SELF)
        self._base = dict(wall=time.perf_counter(), user=r.ru_utime, sys=r.ru_stime, nvcsw=r.ru_nvcsw,
                          nivcsw=r.ru_nivcsw, inblock=r.ru_inblock, oublock=r.ru_oublock,
                          io=_proc_io(), psi=_psi(), cg=_cgroup())
        self.sampler.start()

    def loop_begin(self) -> None:
        self._loop = self.mark()

    def loop_end(self) -> None:
        if self._loop is not None:
            self.add("loop", self._loop)
            self._loop = None

    def _functions(self):
        weights = self.sampler.cpu_ns if self.sampler.attributed else self.sampler.wall
        unit = 1e-9 if self.sampler.attributed else self.sampler.interval
        self_w, incl_w = collections.Counter(), collections.Counter()
        for key, w in weights.items():
            frames = key.split(";")[1:]
            if not frames:
                continue
            self_w[frames[-1]] += w
            for fn in set(frames):
                incl_w[fn] += w
        total = sum(self_w.values()) or 1
        fmt = lambda c: [{"fn": k, "s": v * unit, "pct": 100.0 * v / total} for k, v in c.most_common(TOP_ROWS)]
        return fmt(self_w), fmt(incl_w)

    def finish(self, messages: int, db_path=None) -> None:
        if self._done or self._base is None:
            return
        self._done = True
        self.loop_end()
        self.sampler.stop()
        b = self._base
        r = resource.getrusage(resource.RUSAGE_SELF)
        wall = time.perf_counter() - b["wall"]
        user, sys_s = r.ru_utime - b["user"], r.ru_stime - b["sys"]
        phases = {k: dict(wall_s=v[0] / 1e9, thread_cpu_s=v[1] / 1e9, process_cpu_s=v[2] / 1e9, calls=v[3],
                          blocked_s=max(v[0] - v[1], 0) / 1e9) for k, v in self._phase.items()}
        loop = self._phase.get("loop")
        if loop:
            used = [self._phase[k] for k in LOOP_PHASES if k in self._phase]
            w = loop[0] - sum(u[0] for u in used)
            t = loop[1] - sum(u[1] for u in used)
            phases["read_normalize"] = dict(wall_s=w / 1e9, thread_cpu_s=t / 1e9, process_cpu_s=None, calls=messages,
                                            blocked_s=max(w - t, 0) / 1e9)
        top_self, top_incl = self._functions()
        sm = self.sampler
        report = {
            "ts": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(), "session": self.session,
            "messages": messages, "wall_s": wall, "user_s": user, "sys_s": sys_s,
            "cpu_utilisation": (user + sys_s) / wall if wall > 0 else None,
            "ctx_voluntary": r.ru_nvcsw - b["nvcsw"], "ctx_involuntary": r.ru_nivcsw - b["nivcsw"],
            "blocks_in": r.ru_inblock - b["inblock"], "blocks_out": r.ru_oublock - b["oublock"],
            "maxrss_mb": r.ru_maxrss / 1024, "cpus": os.cpu_count(), "cgroup_limits": _cgroup_limits(),
            "io": _delta(b["io"], _proc_io()), "psi_us": _delta(b["psi"], _psi()), "cgroup": _delta(b["cg"], _cgroup()),
            "psi_source": {k: v for k, v in _psi().items() if k.endswith("_source")},
            "db_bytes": self._db_bytes(db_path),
            "phases": phases,
            "threads_cpu_s": {k: v / 1e9 for k, v in sm.thread_cpu_ns.items()},
            "native_threads_cpu_s": sm.native_cpu_ns / 1e9,
            "sampler": dict(interval_s=sm.interval, samples=sm.samples, cpu_attributed=sm.attributed, stacks=len(sm.wall)),
            "top_self": top_self, "top_inclusive": top_incl,
            "folded_cpu_ns": dict(sm.cpu_ns.most_common(4000)), "folded_wall_samples": dict(sm.wall.most_common(4000)),
        }
        self._log(report)
        self._write(report)

    @staticmethod
    def _db_bytes(db_path):
        if db_path is None:
            return None
        try:
            return sum(p.stat().st_size for p in Path(db_path).parent.glob(Path(db_path).name + "*"))
        except OSError:
            return None

    def _log(self, rep: dict) -> None:
        mb = lambda v: (v or 0) / 1e6
        io = rep["io"]
        psi = rep["psi_us"]
        lines = [
            f"session profile {rep['session']}: wall={rep['wall_s']:.1f}s cpu={rep['user_s'] + rep['sys_s']:.1f}s "
            f"(user {rep['user_s']:.1f} sys {rep['sys_s']:.1f}) util={100 * (rep['cpu_utilisation'] or 0):.0f}% "
            f"messages={rep['messages']} ctx_vol={rep['ctx_voluntary']} ctx_invol={rep['ctx_involuntary']}",
            f"  io read={mb(io.get('rchar')):.0f}MB write={mb(io.get('wchar')):.0f}MB "
            f"disk_read={mb(io.get('read_bytes')):.0f}MB disk_write={mb(io.get('write_bytes')):.0f}MB "
            f"syscr={io.get('syscr', 0)} syscw={io.get('syscw', 0)} db={mb(rep['db_bytes']):.0f}MB "
            f"psi_io_some={psi.get('io_some_us', 0) / 1e6:.2f}s psi_io_full={psi.get('io_full_us', 0) / 1e6:.2f}s "
            f"psi_cpu_some={psi.get('cpu_some_us', 0) / 1e6:.2f}s",
            "  phases (wall / thread cpu / blocked):",
        ]
        for k, v in sorted(rep["phases"].items(), key=lambda kv: -kv[1]["wall_s"]):
            lines.append(f"    {k}: {v['wall_s']:.2f}s / {v['thread_cpu_s']:.2f}s / {v['blocked_s']:.2f}s calls={v['calls']}")
        lines.append("  threads cpu: " + ", ".join(f"{k}={v:.1f}s" for k, v in sorted(rep["threads_cpu_s"].items(), key=lambda kv: -kv[1])[:8]))
        lines.append("  top self:")
        for row in rep["top_self"][:15]:
            lines.append(f"    {row['s']:.2f}s {row['pct']:.1f}% {row['fn']}")
        logger.info("\n".join(lines))

    def _write(self, rep: dict) -> None:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in self.session)
        try:
            d = metrics_dir()
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{FILE_PREFIX}{safe}-{stamp}.json").write_text(json.dumps(rep, separators=(",", ":")))
        except OSError:
            logger.warning("session profile could not be written to %s", metrics_dir(), exc_info=True)


def create(session: str):
    return SessionProfile(session) if enabled() else None
