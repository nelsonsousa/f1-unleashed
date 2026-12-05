from __future__ import annotations

import json
import os
from array import array
from time import perf_counter_ns


class LatencyProbe:
    __slots__ = (
        "enabled", "_seq", "_line_read_ns", "_pending", "current_tag",
        "_line_t0", "_line_release_ns", "_line_tags",
        "t_read", "t_exit", "compute", "offset_ms", "topic_id", "n_out", "via",
        "rel_lag_ms",
        "_topics", "_topic_ids", "release_order_ns", "dropped",
    )

    def __init__(self) -> None:
        self.enabled = os.environ.get("F1U_LATENCY_PROBE") == "1"
        self._reset()

    def _reset(self) -> None:
        self._seq = 0
        self._line_read_ns = 0
        self._pending: dict = {}
        self.current_tag = None
        self._line_t0 = 0
        self._line_release_ns = 0
        self._line_tags: list = []
        self.t_read = array("q")
        self.t_exit = array("q")
        self.compute = array("q")
        self.offset_ms = array("q")
        self.topic_id = array("i")
        self.n_out = array("i")
        self.via = array("b")
        self.rel_lag_ms = array("i")
        self.release_order_ns = array("q")
        self.dropped = 0
        self._topics = []
        self._topic_ids = {}

    def enable(self) -> None:
        self.enabled = True
        self._reset()

    def disable(self) -> None:
        self.enabled = False

    def reset(self) -> None:
        keep = self.enabled
        self._reset()
        self.enabled = keep

    def mark_line_read(self) -> None:
        self._line_read_ns = perf_counter_ns()

    def begin_line(self) -> None:
        """Begin line."""
        self._line_t0 = perf_counter_ns()
        self._line_release_ns = 0
        self._line_tags = []

    def end_line(self) -> None:
        insert_ns = (perf_counter_ns() - self._line_t0) - self._line_release_ns
        n = len(self._line_tags)
        if n:
            share = insert_ns // n
            for tg in self._line_tags:
                rec = self._pending.get(tg)
                if rec is not None:
                    rec[1] += share
        self._line_tags = []

    def on_insert(self, topic: str) -> int:
        """On insert."""
        self._seq += 1
        tg = self._seq
        self._pending[tg] = [self._line_read_ns, 0, self._topic(topic), 0, 0, -1]
        self._line_tags.append(tg)
        return tg

    def on_direct(self, topic: str) -> int:
        """On direct."""
        return self.on_insert(topic)

    def add_release(self, tag, ns: int) -> None:
        """Add release."""
        self._line_release_ns += ns
        if tag is None:
            return
        rec = self._pending.get(tag)
        if rec is not None:
            rec[1] += ns

    def on_release_ts(self, utc_ns: int) -> None:
        self.release_order_ns.append(utc_ns)

    def set_release_lag(self, tag, lag_ms: int) -> None:
        """Set release lag."""
        if tag is None:
            return
        rec = self._pending.get(tag)
        if rec is not None:
            rec[5] = lag_ms

    def add_compute(self, tag, ns: int) -> None:
        if tag is None:
            return
        rec = self._pending.get(tag)
        if rec is not None:
            rec[1] += ns

    def on_append(self) -> None:
        """On append."""
        tg = self.current_tag
        if tg is None:
            return
        rec = self._pending.get(tg)
        if rec is None:
            return
        rec[3] = perf_counter_ns()
        rec[4] += 1

    def finish(self, tag, offset_ms, via: int = 0) -> None:
        """Finish."""
        if tag is None:
            return
        rec = self._pending.pop(tag, None)
        if rec is None:
            return
        if rec[4] == 0:
            self.dropped += 1
            return
        self.t_read.append(rec[0])
        self.compute.append(rec[1])
        self.topic_id.append(rec[2])
        self.t_exit.append(rec[3])
        self.n_out.append(rec[4])
        self.offset_ms.append(-1 if offset_ms is None else offset_ms)
        self.via.append(via)
        self.rel_lag_ms.append(rec[5])

    def abandon(self, tag) -> None:
        if tag is None:
            return
        if self._pending.pop(tag, None) is not None:
            self.dropped += 1

    def _topic(self, topic: str) -> int:
        tid = self._topic_ids.get(topic)
        if tid is None:
            tid = len(self._topics)
            self._topic_ids[topic] = tid
            self._topics.append(topic)
        return tid

    @property
    def topics(self):
        return list(self._topics)

    def records(self):
        """Records."""
        for i in range(len(self.t_read)):
            resid = self.t_exit[i] - self.t_read[i]
            comp = self.compute[i]
            yield (self._topics[self.topic_id[i]], self.offset_ms[i],
                   resid, comp, resid - comp, self.n_out[i], self.via[i],
                   self.rel_lag_ms[i])

    def dump_csv(self, path) -> int:
        n = 0
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("topic,offset_ms,residency_ns,compute_ns,idle_ns,n_out,via,rel_lag_ms\n")
            for row in self.records():
                fh.write("%s,%d,%d,%d,%d,%d,%d,%d\n" % row)
                n += 1
        return n

    def dump_release_order(self, path) -> int:
        with open(path, "w", encoding="utf-8") as fh:
            for v in self.release_order_ns:
                fh.write("%d\n" % v)
        return len(self.release_order_ns)

    def summary(self) -> dict:
        return {
            "messages": len(self.t_read),
            "dropped_no_output": self.dropped,
            "still_pending": len(self._pending),
            "released": len(self.release_order_ns),
            "topics": len(self._topics),
        }

    def dump_summary(self, path) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.summary(), fh, indent=2)


probe = LatencyProbe()
