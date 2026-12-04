#!/usr/bin/env python3
"""Mooncake's own timing of a batch write, paired with the pool's save records: the three segments under P's background
put (submit, wait_for_transfer, finalize).

The rules are those of the monitoring machine's former scripts/native_put.py, unchanged. A timing record (role mooncake,
the JSON of patch 04b's mc_batch_put / mc_batch_upsert lines) belongs to a call of a pool_task[save] record (its
native_calls: native_tid, start_wall_ns, end_wall_ns, submitted_keys, submitted_bytes) when it comes from the same
instance, the same process (the pool record's pid= in its line prefix, the timing record's JSON pid), the same thread
(native_tid), has the same submitted_keys, and its wall_ns lies within the call's start_wall_ns and end_wall_ns. The byte
count only tells several such records apart, and exactly one must be left; a matched record whose submitted_bytes differ
from the call's is counted (bytes_mismatch). When every call of a task has its record, one record pd_native_put (record
version 2) is made for the task and handed on like any other record of the instance. A task whose records do not all
arrive within the window, and a record no task claims within it, are dropped and counted.

Standard library only; Python 3.9 and later.
"""
import json

MC_EVENTS = ("mc_batch_put", "mc_batch_upsert")
PHASES = (("submit", "phase2_submit_transfers_us"), ("wait_for_transfer", "phase3_wait_transfers_us"),
          ("finalize", "phase4_finalize_batch_put_us"), ("start_batch_put", "phase1_start_batch_put_us"))
MATCH_WINDOW_S = 120.0


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def parse_mc(e):
    """A Mooncake record (dict) as the fields the pairing reads, or None when it is not a timing record."""
    if not isinstance(e, dict) or e.get("event") not in MC_EVENTS:
        return None
    out = {"pid": _int(e.get("pid")), "tid": _int(e.get("native_tid")), "keys": _int(e.get("submitted_keys")),
           "bytes": _int(e.get("submitted_bytes")), "wall_ns": _int(e.get("wall_ns")), "scope": e.get("timing_scope"),
           "status": e.get("status"), "complete": e.get("complete") is True}
    if None in (out["pid"], out["tid"], out["keys"], out["bytes"], out["wall_ns"]):
        return None
    for _, field in PHASES:
        out[field] = _int(e.get(field))
    return out


def save_calls(rec):
    out = []
    for c in rec.get("native_calls") or []:
        if not isinstance(c, dict):
            continue
        op = str(c.get("operation") or "")
        if "put" not in op and "upsert" not in op:
            continue
        try:
            out.append((int(c["native_tid"]), int(c["start_wall_ns"]), int(c["end_wall_ns"]),
                        int(c["submitted_keys"]), int(c["submitted_bytes"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


class _Task:
    __slots__ = ("inst", "pid", "rec", "calls", "matched", "seen", "meta")

    def __init__(self, inst, pid, rec, calls, now, meta):
        self.inst, self.pid, self.rec, self.calls, self.meta = inst, pid, rec, calls, meta
        self.matched = [None] * len(calls)
        self.seen = now


class Associator:
    """Feed with add_task (pool records) and add_native (Mooncake records); write(inst, meta, record) gets every
    pd_native_put made. meta is what add_task was given with the pool record (its line's time, process name, pid)."""

    def __init__(self, write, window_s=MATCH_WINDOW_S):
        self.write = write
        self.window_s = window_s
        self.tasks = {}        # inst -> [task]
        self.natives = {}      # (inst, pid, tid) -> [(native, arrival, meta)]
        self.counts = dict.fromkeys(("native_lines", "save_records", "calls", "matched_calls", "bytes_mismatch",
                                     "records_written", "tasks_incomplete", "lines_unmatched", "lines_unparsed",
                                     "stats_lines", "mooncake_dropped"), 0)

    @staticmethod
    def _pick(fits, nbytes):
        if len(fits) == 1:
            return 0
        same = [i for i, (_, n) in enumerate(fits) if n["bytes"] == nbytes]
        return same[0] if len(same) == 1 else None

    def _try(self, task):
        for i, (tid, start, end, keys, nbytes) in enumerate(task.calls):
            if task.matched[i] is not None:
                continue
            lines = self.natives.get((task.inst, task.pid, tid)) or []
            fits = [(j, n) for j, (n, _, _) in enumerate(lines) if n["keys"] == keys and start <= n["wall_ns"] <= end]
            k = self._pick(fits, nbytes) if fits else None
            if k is None:
                continue
            j, n = fits[k]
            task.matched[i] = n
            self.counts["matched_calls"] += 1
            if n["bytes"] != nbytes:
                self.counts["bytes_mismatch"] += 1
            del lines[j]
        if all(m is not None for m in task.matched):
            self._emit(task)
            return True
        return False

    def _emit(self, task):
        rec = task.rec
        stages = {}
        for seg, field in PHASES:
            vals = [m[field] for m in task.matched]
            if any(v is None for v in vals):
                continue
            stages[seg] = {"duration_ns": sum(vals) * 1000}
        out = {"event": "pd_native_put", "version": 2, "request_id": rec.get("request_id"),
               "execution_id": rec.get("execution_id"), "task_id": rec.get("task_id"), "tp_rank": rec.get("tp_rank"),
               "operation": rec.get("operation"), "native_calls": len(task.calls),
               "timing_scopes": sorted({m["scope"] for m in task.matched if m["scope"]}),
               "status": "ok" if all(m["status"] == "ok" for m in task.matched) else "error",
               "stages": stages, "pool_record_id": rec.get("record_id"), "timestamp_ns": rec.get("timestamp_ns")}
        if not rec.get("request_id"):
            out["members"] = [{"request_id": m.get("request_id")} for m in rec.get("members") or []
                              if isinstance(m, dict) and m.get("request_id")]
        self.write(task.inst, task.meta, out)
        self.counts["records_written"] += 1

    def add_task(self, inst, pid, rec, now, meta=None):
        if rec.get("event") != "pool_task" or rec.get("operation") != "save":
            return
        self.counts["save_records"] += 1
        calls = save_calls(rec)
        if not calls:
            return
        self.counts["calls"] += len(calls)
        task = _Task(inst, pid, rec, calls, now, meta)
        if not self._try(task):
            self.tasks.setdefault(inst, []).append(task)

    def add_native(self, inst, rec, now, meta=None):
        """A Mooncake record. mc_timing_stats lines are counted (their dropped count is the queue's); other records are
        skipped; a timing record that cannot be read is counted (lines_unparsed)."""
        if isinstance(rec, dict) and rec.get("event") == "mc_timing_stats":
            self.counts["stats_lines"] += 1
            d = _int(rec.get("dropped"))
            if d is not None:
                self.counts["mooncake_dropped"] = max(self.counts["mooncake_dropped"], d)
            return
        n = parse_mc(rec)
        if n is None:
            if isinstance(rec, dict) and rec.get("event") in MC_EVENTS:
                self.counts["lines_unparsed"] += 1
            return
        self.counts["native_lines"] += 1
        self.natives.setdefault((inst, n["pid"], n["tid"]), []).append((n, now, meta))
        waiting = self.tasks.get(inst) or []
        for task in list(waiting):
            if task.pid == n["pid"] and any(m is None and c[0] == n["tid"] for c, m in zip(task.calls, task.matched)) \
                    and self._try(task):
                waiting.remove(task)

    def expire(self, now):
        for inst, tasks in self.tasks.items():
            keep = [t for t in tasks if now - t.seen <= self.window_s]
            self.counts["tasks_incomplete"] += len(tasks) - len(keep)
            self.tasks[inst] = keep
        for key in list(self.natives):
            keep = [x for x in self.natives[key] if now - x[1] <= self.window_s]
            self.counts["lines_unmatched"] += len(self.natives[key]) - len(keep)
            if keep:
                self.natives[key] = keep
            else:
                del self.natives[key]

    def pending_metas(self):
        """The meta of every task and record still waiting (the fetcher keeps their sources' safe points)."""
        for tasks in self.tasks.values():
            for t in tasks:
                yield t.meta
        for lines in self.natives.values():
            for _, _, meta in lines:
                yield meta


def dumps(o):
    return json.dumps(o, separators=(",", ":"))
