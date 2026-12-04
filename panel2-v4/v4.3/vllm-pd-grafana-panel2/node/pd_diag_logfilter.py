"""Logging handler for the pd032 [PD_DIAG] lines, loaded into vLLM through VLLM_LOGGING_CONFIG_PATH.

What it does in each process, driven by segments.json (the same file the monitoring machine uses):
  - only the events segments.json names are read (api_summary, core_summary, worker_summary), and only records whose
    "version" is line.record_version; any other [PD_DIAG] line is dropped and counted;
  - per-step records matched by an "accumulate" rule (event plus top-level fields such as scope or phase) are not
    written; the value at the rule's path (for example stages.forward.duration_ns) is added up per request and written
    as one cumulative line per request every few seconds (event "pd_seg_partial"); a null value adds nothing;
    v3.1-extra: the rule's value may be a list of paths, of which the first that is not null is taken (a device time,
    else the host time); the self-check line counts per rule the records whose value came from a later path
    ("acc_fallback", {rule id: count}; only when segments.json has such a rule); a list of one path (a device time
    only, no fallback) counts instead the records that have the path's parent object but no value at the path (the
    step's stage is there, its device time is not: the step adds nothing, the segment stays empty for it);
    v3.1-extra, only when segments.json has "missing_execution_id": "own_step_first_null": a matched record with no
    execution_id counts as a step of its own and makes the rule's first-step value of its requests unknown (first_ns
    null; when it is a request's first record, the request's first step is unknown: first_exec null, every first_ns
    null); the self-check line counts these records ("exec_missing"). Without the key a record with no execution_id
    takes its record_id as the step, as in v3;
  - request-level records matched by a "passthrough" rule are written unchanged (see "Output" below);
  - worker lines of TP ranks other than 0 are dropped;
  - v3.1-extra, only when segments.json has a "candidate" section: a request's first-candidate step (the step that
    started its KV load: on D the read from P, on P a load from the cache pool) does not name the request, so its values
    (the Worker's submit; the EngineCore's lookup, alloc and other) are kept per execution_id for a while (hold_steps,
    hold_seconds) and added to the requests that records of the same process name for that execution_id (candidate.map:
    D's pd_transfer_summary[link] in the EngineCore, D's pd_transfer_summary[task] and P's pool_task[load_submit] in the
    Worker), whichever comes first; a request that the step's own record already names is not added again. The sums go
    into the request's pd_seg_partial line under the candidate rules' ids. Each process does this on its own, so it holds
    for TP > 1, where the Worker of rank 0 and the EngineCore are different processes. The self-check line counts the
    named pairs (cand_maps), the values added (cand_applied), steps whose named requests did not get every value before
    the step left the buffer (cand_unpaired), and steps pushed out by hold_steps before hold_seconds (cand_evicted_full);
  - every minute it writes one self-check line (event "pd_filter_selfcheck");
    T58: the line carries diag_level, the PD_DIAG_LEVEL in effect in this process (1, 2 or 3; see _diag_level);
  - when segments.json changes on disk it is read again, without restarting vLLM.
Any error is caught and counted here; nothing is raised into vLLM.

Output (T62): no files. Every line written gets a role (api, engine, worker, pool; mooncake below) and is put into the
instance buffer of this vLLM instance, which the API server process keeps in memory and patch 01 serves as
GET /pd_diag/v1/lines (claim_ring() below). Each line is
  2026-11-11T09:30:01.123+08:00 (EngineCore_DP0 pid=4711) INFO [pd_diagnostics.py:104] [PD_DIAG] {...}
  - The handler created first in a process tree (the API server of a vLLM instance, created when vLLM reads its logging
    configuration, before it starts its EngineCore and Worker processes) names a Unix socket for the instance,
    <PD_DIAG_OUTLET_DIR, default /data/pd-diag-new/outlet>/<instance>.<8 hex digits>.sock, and writes the path to
    PD_DIAG_OUTLET, which the EngineCore and Worker processes inherit.
  - Every other process puts its lines on a send queue (PD_DIAG_SEND_QUEUE_MIB, default 4 MiB of lines; full: the oldest
    are dropped and counted, outlet_dropped_lines); a send thread ships the queue every 200 ms over the socket. The
    caller never waits: it only appends to the queue.
  - Patch 01 calls claim_ring() in the API server when it installs its middleware. That process then binds the socket,
    starts a receive thread and keeps the instance buffer (PD_DIAG_RING_MIB; default 24 MiB when the command line's
    --kv-transfer-config has kv_role kv_consumer, else 64 MiB; full: the oldest are dropped and counted). Its own lines
    go straight into the buffer. Lines get sequence numbers from 1 in the order the buffer receives them.
  - Mooncake (patch 04c): in a process where the Mooncake store library is loaded and exports pd_timing_drain, the timer
    thread reads its timing records once a second and writes them with role mooncake, as
    <time of the put> (<this process> pid=<pid>) INFO [mooncake:0] [PD_DIAG] {...}, only on a TP rank in
    roles.keep_tp_rank; the self-check line counts them (mooncake: drained, rank_dropped, errors).
Without patch 01 (no claim) nothing receives the lines: they stay on the send queues until those are full.

Instance: the name the monitoring side maps to P0, D17 and so on (the X-PD-Instance header). PD_DIAG_INSTANCE
set to a name or a port is used as it is. Not set, or set to "auto": the port of this vLLM, taken from its own command
line (--port 8001 or --port=8001), so that one set of variables serves every DP rank a launch script starts on the
machine. With no --port on the command line (none at all, or only in a --config file) it is vLLM's default 8000 and the
source is "default", which the post-deployment check reports. It is written back to PD_DIAG_INSTANCE, with its source in
PD_DIAG_INSTANCE_SOURCE, when the handler is created, before vLLM starts its EngineCore and Worker processes, so they
inherit the same instance. The self-check lines carry the source and the --data-parallel-rank of the command line, if
any.

Environment: PD_DIAG_INSTANCE (see above), PD_DIAG_MAPPING (path of segments.json, default: next to this file),
PD_DIAG_SEND_QUEUE_MIB, PD_DIAG_RING_MIB (read once, when the process starts writing; see "Output"), PD_DIAG_OUTLET_DIR.
segments.json's line.log_dir, rotate_mib and keep_hours are not read.
The three variables holding a path (PD_DIAG_MAPPING, PD_DIAG_OUTLET_DIR, and PD_DIAG_OUTLET inherited from the parent
process) are ignored when the path is in /data/pd-diag, the earlier panel two's folder: a value left in a start file
or an environment shared with that installation never makes this version read or write there.

Written for Python 3.9 and later; standard library only.
"""

import atexit
import collections
import ctypes
import hashlib
import json
import logging
import multiprocessing
import os
import re
import selectors
import socket
import struct
import sys
import threading
import time

__all__ = ["PdDiagHandler", "DropPdDiag", "VllmTextFormatter", "claim_ring"]

_MARK = "[PD_DIAG]"
_RANK_RE = re.compile(r"_TP(\d+)")
_OUTLET_ENV = "PD_DIAG_OUTLET"
_OUTLET_DIR = "/data/pd-diag-new/outlet"
_OLD_DIR = "/data/pd-diag"
_SEND_INTERVAL_S = 0.2
_LEN = struct.Struct("!I")
_MAX_FRAME = 64 << 20          # a frame longer than this is not a line: the receiver drops the connection
_DRAIN_CAP = 65536             # bytes per pd_timing_drain call
_MIB = 1 << 20


def _where(spec):
    """A rule's "where" (top-level field -> value) as a hashable tuple."""
    return tuple(sorted((spec.get("where") or {}).items()))


def _where_ok(obj, where):
    for k, v in where:
        if obj.get(k) != v:
            return False
    return True


def _get_path(obj, path):
    """The value at a dotted path (a tuple of keys), or None where a level is missing or not an object."""
    for k in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj
_DEFAULT_MAPPING = os.path.join(os.path.dirname(os.path.abspath(__file__)), "segments.json")


def _iso_time(seconds):
    """Wall time with milliseconds and the local UTC offset, e.g. 2026-11-11T09:30:01.123+08:00."""
    local = time.localtime(seconds)
    offset = local.tm_gmtoff if hasattr(local, "tm_gmtoff") else -time.timezone
    sign = "+" if offset >= 0 else "-"
    offset = abs(int(offset))
    ms = int((seconds - int(seconds)) * 1000)
    return "%s.%03d%s%02d:%02d" % (time.strftime("%Y-%m-%dT%H:%M:%S", local), ms, sign, offset // 3600, (offset % 3600) // 60)


def _proc_name(record):
    return getattr(record, "vllm_process_name", None) or record.processName


def _is_pd_diag(record):
    msg = record.msg
    return isinstance(msg, str) and msg.startswith(_MARK)


def argv_value(argv, *names):
    """The value of an option in a command line ("--port 8001" or "--port=8001"; vLLM also accepts "--data_parallel_rank"),
    or None."""
    for i, a in enumerate(argv):
        if not a.startswith("-"):
            continue
        opt, eq, val = a.partition("=")
        opt = opt[:2] + opt[2:].replace("_", "-") if opt.startswith("--") else opt
        if opt in names:
            if eq:
                return val
            if i + 1 < len(argv):
                return argv[i + 1]
    return None


def argv_port(argv):
    return argv_value(argv, "--port")


def argv_dp_rank(argv):
    """--data-parallel-rank (or -dpn) of the command line as an int, or None."""
    v = argv_value(argv, "--data-parallel-rank", "-dpn")
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def resolve_instance(environ=None, argv=None):
    """(instance, source) of this process. Source "env": PD_DIAG_INSTANCE set by hand to a name or a port; "argv": the
    --port of the command line; "default": no --port, so vLLM's default 8000. Not set by hand, the result and its source
    are written back to the environment, for the processes started later."""
    environ = os.environ if environ is None else environ
    argv = sys.argv if argv is None else argv
    value = (environ.get("PD_DIAG_INSTANCE") or "").strip()
    if value and value != "auto":
        src = environ.get("PD_DIAG_INSTANCE_SOURCE")
        return value, (src if src in ("argv", "default") else "env")
    port = argv_port(argv)
    value, src = (port, "argv") if port else ("8000", "default")
    environ["PD_DIAG_INSTANCE"] = value
    environ["PD_DIAG_INSTANCE_SOURCE"] = src
    return value, src


class DropPdDiag(logging.Filter):
    """For vLLM's own console handler: keeps [PD_DIAG] records out of stdout and serving.log."""

    def filter(self, record):
        try:
            return not _is_pd_diag(record)
        except Exception:
            return True


class VllmTextFormatter(logging.Formatter):
    """vLLM 0.32's console format, without importing vLLM: same prefix, same date format, same handling of newlines."""

    def __init__(self, fmt=None, datefmt="%m-%d %H:%M:%S", style="%", log_level=None):
        if fmt is None:
            fmt = (os.environ.get("VLLM_LOGGING_PREFIX", "") + "(%(vllm_process_name)s pid=%(process)d) "
                   "%(levelname)s %(asctime)s [%(fileinfo)s:%(lineno)d] %(message)s")
        super().__init__(fmt, datefmt, style)

    def format(self, record):
        record.fileinfo = record.filename
        if not hasattr(record, "vllm_process_name"):
            record.vllm_process_name = record.processName
        msg = super().format(record)
        if record.message != "":
            parts = msg.split(record.message)
            msg = msg.replace("\n", "\r\n" + parts[0])
        return msg


class _Config:
    """The parts of segments.json the node needs, checked once when loaded."""

    def __init__(self, path):
        with open(path, "rb") as f:
            raw_bytes = f.read()
        raw = json.loads(raw_bytes.decode("utf-8"))
        if raw.get("version") != 2:
            raise ValueError("segments.json: version must be 2")
        line = raw["line"]
        self.version = "%s@%s" % (raw.get("config_id", "?"), hashlib.sha1(raw_bytes).hexdigest()[:8])
        self.flush_s = float(line.get("flush_seconds", 5))
        self.selfcheck_s = float(line.get("selfcheck_seconds", 60))
        self.evict_s = float(line.get("idle_evict_seconds", 120))
        self.max_requests = int(line.get("max_requests", 20000))
        self.record_version = line.get("record_version")
        roles = raw["roles"]
        self.by_name = [(r["contains"], r["role"]) for r in roles["by_process_name"]]
        self.by_prefix = [(r["prefix"], r["role"], tuple(r.get("from", ())), tuple(r.get("except", ())))
                          for r in roles.get("by_event_prefix", [])]
        self.keep_ranks = frozenset(int(x) for x in roles.get("keep_tp_rank", [0]))
        self.ranked = frozenset(roles.get("ranked_roles", ["worker", "pool"]))
        self.acc = {}
        self.acc_lists = []     # v3.1-extra: ids of the rules whose value is a list of paths
        acc_rules = set()
        for a in raw.get("accumulate", []):
            if a["key"] not in ("request_id", "request_ids"):
                raise ValueError("segments.json: accumulate key must be request_id or request_ids")
            value = a.get("value", "duration_ns")
            if isinstance(value, list):
                if not value or not all(isinstance(v, str) and v for v in value):
                    raise ValueError("segments.json: accumulate value must be a path or a list of paths")
                paths = tuple(tuple(v.split(".")) for v in value)
                if a["id"] not in self.acc_lists:
                    self.acc_lists.append(a["id"])
            else:
                paths = (tuple(value.split(".")),)
            spec = (a["id"], a["role"], a["key"], _where(a), a.get("empty_key", "drop_and_count"), paths)
            self.acc.setdefault(a["event"], []).append(spec)
            acc_rules.add((a["event"], spec[3]))
        # "passthrough": a list of event names (every record of the event) or {"event", "where"} rules.
        rules = set()
        for p in raw.get("passthrough", []):
            rules.add((p, ()) if isinstance(p, str) else (p["event"], _where(p)))
        # Records a segment source or a request field reads are written too, so a mapping change cannot silently drop
        # them; a rule that is already an accumulate rule is left to the accumulation.
        stack = []
        for side in raw.get("sides", {}).values():
            for phase in ("proxy", "ttft", "tpot", "background"):
                stack.extend(side.get(phase, []))
        while stack:
            node = stack.pop()
            stack.extend(node.get("children", []))
            for src in node.get("src") or []:
                if "event" in src:
                    rules.add((src["event"], _where(src)))
        for spec in raw.get("request", {}).values():
            if "event" in spec:
                rules.add((spec["event"], _where(spec)))
        self.pass_rules = {}
        for event, where in sorted(rules - acc_rules):
            self.pass_rules.setdefault(event, []).append(where)
        # v3.1-extra: first-candidate steps (module docstring). Absent: nothing of it runs.
        cand = raw.get("candidate") or {}
        self.cand_map, self.cand_acc = {}, {}
        for m in cand.get("map", []):
            self.cand_map.setdefault(m["event"], []).append(_where(m))
        for a in cand.get("accumulate", []):
            self.cand_acc.setdefault(a["event"], []).append(
                (a["id"], a["role"], _where(a), tuple(a.get("value", "duration_ns").split("."))))
        mode = raw.get("missing_execution_id")
        if mode not in (None, "own_step_first_null"):
            raise ValueError("segments.json: missing_execution_id must be own_step_first_null")
        self.exec_strict = mode == "own_step_first_null"
        self.cand_steps = int(cand.get("hold_steps", 8192))
        self.cand_seconds = float(cand.get("hold_seconds", 120))
        self.events = frozenset(self.acc) | frozenset(self.pass_rules) | frozenset(self.cand_map) | frozenset(self.cand_acc)


class _Acc:
    __slots__ = ("total", "steps", "first", "last_exec")

    def __init__(self):
        self.total = 0
        self.steps = 0
        self.first = 0
        self.last_exec = None


class _Req:
    __slots__ = ("role", "rid", "part", "seq", "acc", "dirty", "seen", "first_mono", "last_mono", "tp_rank", "proc",
                 "first_exec", "first_unknown")

    def __init__(self, role, rid, part, tp_rank, proc):
        self.role, self.rid, self.part, self.tp_rank, self.proc = role, rid, part, tp_rank, proc
        # The request's first step in this role: the first execution_id of any accumulated record that names it,
        # whether or not that record has a value. "first" sums are taken at this step only.
        self.first_exec = None
        self.first_unknown = False      # v3.1-extra, missing_execution_id: the first record had no execution_id
        self.seq = 0
        self.acc = {}
        self.dirty = False
        self.seen = time.monotonic()
        self.first_mono = None
        self.last_mono = None


def _diag_level():
    """T58: the PD_DIAG_LEVEL in effect in this process, for the self-check line. The patches' own pd_diagnostics.diag_level()
    (a (level, source) pair) when that module is already loaded (nothing is imported here), else the same rule on the
    environment: exactly "1", "2" or "3" is that level; unset, empty or anything else (" 2 ", "2x", "0") is 3. Never raises."""
    try:
        mod = sys.modules.get("vllm.v1.metrics.pd_diagnostics")
        fn = getattr(mod, "diag_level", None) if mod is not None else None
        if fn is not None:
            v = fn()
            v = getattr(v, "level", v)
            if isinstance(v, int) and not isinstance(v, bool) and v in (1, 2, 3):
                return v
    except Exception:
        pass
    v = os.environ.get("PD_DIAG_LEVEL")
    return int(v) if v in ("1", "2", "3") else 3


def _env_mib(name, default):
    """A size in MiB from the environment: a number above 0 and at most 65536 (e.g. "4", "0.0625"), else the default."""
    v = (os.environ.get(name) or "").strip()
    try:
        x = float(v) if v else default
    except ValueError:
        return default
    return x if 0 < x <= 65536 else default


def _default_ring_mib(argv):
    """24 for a decode instance (kv_role kv_consumer in the command line's --kv-transfer-config), else 64."""
    try:
        cfg = json.loads(argv_value(argv, "--kv-transfer-config") or "{}")
        return 24 if isinstance(cfg, dict) and cfg.get("kv_role") == "kv_consumer" else 64
    except Exception:
        return 64


def _env_path(name):
    """A path from the environment, or None when unset, empty or in the earlier panel two's folder (module docstring)."""
    v = os.environ.get(name)
    if not v:
        return None
    n = os.path.normpath(v)
    if n == _OLD_DIR or n.startswith(_OLD_DIR + "/"):
        return None
    return v


def _outlet_path(instance):
    """The instance's socket path, named once by the first process and inherited through PD_DIAG_OUTLET."""
    path = _env_path(_OUTLET_ENV)
    if not path:
        d = _env_path("PD_DIAG_OUTLET_DIR") or _OUTLET_DIR
        name = re.sub(r"[^A-Za-z0-9._-]", "_", str(instance))[:40]
        path = os.path.join(d, "%s.%s.sock" % (name, os.urandom(4).hex()))
        os.environ[_OUTLET_ENV] = path
    return path


class _Outlet:
    """A process's send queue and send thread (module docstring, "Output"). put() never blocks on the socket."""

    def __init__(self, path, cap_bytes):
        self.path, self.cap, self.pid = path, cap_bytes, os.getpid()
        self.mu = threading.Lock()          # the queue
        self.smu = threading.Lock()         # the socket: one send at a time
        self.q = collections.deque()
        self.size = 0
        self.dropped = 0                    # outlet_dropped_lines
        self.failed = 0                     # lines of batches whose send failed (outlet_send_failed_lines)
        self.sock = None
        self.next_connect = 0.0
        self.stopped = False
        self.gen = 0                        # the current send thread; resume() starts a new one
        self._start()

    def _start(self):
        self.gen += 1
        threading.Thread(target=self._loop, args=(self.gen,), name="pd-diag-send", daemon=True).start()

    def put(self, role, data):
        n = len(role) + len(data) + 5
        with self.mu:
            self.q.append((role, data))
            self.size += n
            while self.size > self.cap and len(self.q) > 1:
                r, d = self.q.popleft()
                self.size -= len(r) + len(d) + 5
                self.dropped += 1

    def take_all(self):
        with self.mu:
            items, self.q, self.size = list(self.q), collections.deque(), 0
        return items

    def _loop(self, gen):
        while not self.stopped and self.gen == gen and os.getpid() == self.pid:
            time.sleep(_SEND_INTERVAL_S)
            try:
                self.send()
            except Exception:
                pass

    def send(self, wait=None):
        """Ships the queue. wait=None: the send thread (blocks as long as the receiver does not read); a number: at exit,
        waits at most that long for the socket and for the send."""
        if not self.smu.acquire(timeout=-1 if wait is None else wait):
            return
        try:
            if self.stopped or os.getpid() != self.pid or not self.q:
                return
            if self.sock is None:
                now = time.monotonic()
                if wait is None and now < self.next_connect:
                    return
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                try:
                    s.settimeout(1.0)
                    s.connect(self.path)
                except OSError:
                    s.close()
                    self.next_connect = now + 1.0   # no receiver yet (or any more): the lines stay queued
                    return
                self.sock = s
            self.sock.settimeout(wait)
            items = self.take_all()
            if not items:
                return
            data = b"".join(_LEN.pack(len(r) + 1 + len(d)) + r + b"\t" + d for r, d in items)
            try:
                self.sock.sendall(data)
            except OSError:
                self.failed += len(items)       # how much of it arrived is not known: not sent again
                try:
                    self.sock.close()
                except OSError:
                    pass
                self.sock = None
                self.next_connect = time.monotonic() + 1.0
        finally:
            self.smu.release()

    def stop(self):
        self.stopped = True

    def stop_and_take(self):
        """For claim_ring(), before the receiver exists: no more sends, a send in progress finished (it cannot have
        connected: nothing listens yet), and the queued lines in their order."""
        self.stopped = True
        if self.smu.acquire(timeout=2.0):
            self.smu.release()
        return self.take_all()

    def resume(self, items):
        """Undoes stop_and_take() when claim_ring() could not bind the socket: the lines go back to the front of the
        queue and a new send thread starts, as before the claim."""
        with self.mu:
            self.q.extendleft(reversed(items))
            self.size += sum(len(r) + len(d) + 5 for r, d in items)
        self.stopped = False
        self._start()


class _Ring:
    """The instance buffer: served lines "<seq>\\t<role>\\t<line>\\n", at most cap bytes of them (the oldest go first)."""

    def __init__(self, cap_mib):
        self.cap_mib = cap_mib
        self.cap = int(cap_mib * _MIB)
        self.mu = threading.Lock()
        self.buf = []
        self.off = 0
        self.size = 0
        self.head = 0
        self.overwritten_lines = 0
        self.overwritten_bytes = 0

    def append(self, recs):
        """recs: (role bytes, line bytes) in the order received."""
        with self.mu:
            for role, line in recs:
                self.head += 1
                e = b"%d\t%s\t%s\n" % (self.head, role, line)
                self.buf.append(e)
                self.size += len(e)
            buf = self.buf
            while self.size > self.cap and len(buf) - self.off > 1:
                e = buf[self.off]
                buf[self.off] = None
                self.off += 1
                self.size -= len(e)
                self.overwritten_lines += 1
                self.overwritten_bytes += len(e)
            if self.off > 4096 and self.off * 2 > len(buf):
                del buf[:self.off]
                self.off = 0

    def read(self, after, max_bytes):
        """(first, head, last, overwritten, [served lines]) for the lines after sequence number `after`, at most
        max_bytes of them (a single longer line is returned alone)."""
        with self.mu:
            n = len(self.buf) - self.off
            first = self.head - n + 1
            out, size, last = [], 0, after
            if n and after < self.head:
                i = self.off + max(0, after + 1 - first)
                end = len(self.buf)
                while i < end:
                    e = self.buf[i]
                    if out and size + len(e) > max_bytes:
                        break
                    out.append(e)
                    size += len(e)
                    i += 1
                    if size >= max_bytes:
                        break
                if out:
                    last = first + (i - self.off) - 1
            return first, self.head, last, self.overwritten_lines, out


class _Receiver:
    """The receive thread of the API server process: accepts the send threads' connections and puts what they send
    into the ring. Frames: 4-byte big-endian length, then "<role>\\t<line>"."""

    def __init__(self, path, ring):
        self.path, self.ring = path, ring
        self.errors = 0
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        _clean_stale(d, os.path.basename(path).split(".")[0] + ".")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.bind(path)
            s.listen(64)
            s.setblocking(False)
        except OSError:
            s.close()
            raise
        self.sock = s
        self.ino = os.stat(path).st_ino
        self.sel = selectors.DefaultSelector()
        self.sel.register(s, selectors.EVENT_READ, None)
        self.pid = os.getpid()
        threading.Thread(target=self._loop, name="pd-diag-recv", daemon=True).start()

    def _loop(self):
        while os.getpid() == self.pid:
            try:
                for key, _ in self.sel.select(timeout=1.0):
                    if key.data is None:
                        try:
                            c, _ = self.sock.accept()
                        except OSError:
                            continue
                        c.setblocking(False)
                        self.sel.register(c, selectors.EVENT_READ, bytearray())
                    else:
                        self._read(key.fileobj, key.data)
            except Exception:
                self.errors += 1
                time.sleep(0.1)

    def _read(self, c, buf):
        try:
            data = c.recv(1 << 20)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:
            self._close(c)          # an unfinished frame at the end is dropped
            return
        buf += data
        off, recs, end = 0, [], len(buf)
        while end - off >= 4:
            (n,) = _LEN.unpack_from(buf, off)
            if n > _MAX_FRAME:
                self.errors += 1
                self._close(c)
                return
            if end - off - 4 < n:
                break
            role, _, line = bytes(buf[off + 4:off + 4 + n]).partition(b"\t")
            recs.append((role, line))
            off += 4 + n
        del buf[:off]
        if recs:
            self.ring.append(recs)

    def _close(self, c):
        try:
            self.sel.unregister(c)
        except Exception:
            pass
        try:
            c.close()
        except OSError:
            pass

    def unlink(self):
        if os.getpid() != self.pid:
            return
        try:
            if os.stat(self.path).st_ino == self.ino:
                os.unlink(self.path)
        except OSError:
            pass


def _clean_stale(d, prefix):
    """Removes this instance's sockets that nobody listens on any more (left by an API server that was killed)."""
    try:
        names = os.listdir(d)
    except OSError:
        return
    for name in names:
        if not (name.startswith(prefix) and name.endswith(".sock")):
            continue
        p = os.path.join(d, name)
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.settimeout(0.2)
            s.connect(p)
        except ConnectionRefusedError:
            try:
                os.unlink(p)
            except OSError:
                pass
        except OSError:
            pass
        finally:
            s.close()


def _find_drain():
    """pd_timing_drain of the Mooncake store library if this process has loaded it, else None. Never loads a library."""
    names = ["libmooncake_store.so"]
    try:
        with open("/proc/self/maps") as f:
            for row in f:
                p = row.split(None, 5)
                if len(p) == 6:
                    path = p[5].strip()
                    if "mooncake" in os.path.basename(path) and ".so" in path and path not in names:
                        names.append(path)
    except OSError:
        pass
    mode = getattr(os, "RTLD_NOLOAD", 0) | getattr(os, "RTLD_LOCAL", 0)
    if not getattr(os, "RTLD_NOLOAD", 0):
        return None
    for name in names:
        try:
            fn = ctypes.CDLL(name, mode=mode).pd_timing_drain
        except (OSError, AttributeError):
            continue
        fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        fn.restype = ctypes.c_ssize_t
        return fn
    return None


def _self_tp_rank():
    """This process's TP rank from vLLM's parallel state when it is set up (nothing is imported here), else None."""
    try:
        ps = sys.modules.get("vllm.distributed.parallel_state")
        if ps is not None and ps.model_parallel_is_initialized():
            return int(ps.get_tensor_model_parallel_rank())
    except Exception:
        pass
    return None


# This process's send queue, or its instance buffer and receive thread once claimed. Per process, not per handler:
# uvicorn applies vLLM's logging configuration a second time when the API server starts serving, which closes the
# handlers made first and makes new ones.
_PROC = {"pid": None}


def _proc():
    st = _PROC
    if st["pid"] != os.getpid():
        st.clear()
        st.update(pid=os.getpid(), lock=threading.Lock(), outlet=None, ring=None, receiver=None)
    return st


def _outlet(st):
    """The process's send queue, made on first use (with the lock held)."""
    if st["outlet"] is None:
        path = _env_path(_OUTLET_ENV)
        if path:
            st["outlet"] = _Outlet(path, int(_env_mib("PD_DIAG_SEND_QUEUE_MIB", 4) * _MIB))
    return st["outlet"]


def _send(role, data):
    st = _proc()
    ring = st["ring"]
    if ring is None:
        with st["lock"]:
            ring = st["ring"]
            if ring is None:
                out = _outlet(st)
                if out is not None:
                    out.put(role, data)
                return
    ring.append(((role, data),))


def claim_ring():
    """Called by patch 01 in the API server process: from now on this process keeps the instance buffer and receives
    the other processes' lines. Returns the ring object (read(), cap_mib, instance, host), or None when the socket
    path is not set (the filter is not loaded) or the socket cannot be bound. Repeated calls return the same ring."""
    try:
        st = _proc()
        with st["lock"]:
            if st["ring"] is not None:
                return st["ring"]
            path = _env_path(_OUTLET_ENV)
            if not path:
                return None
            ring = _Ring(_env_mib("PD_DIAG_RING_MIB", _default_ring_mib(sys.argv)))
            ring.instance, ring.host = resolve_instance()[0], socket.gethostname()
            # This process's lines from before the claim go into the buffer first, in their order, while nothing
            # listens on the socket yet: none of them can arrive through the socket after the ones taken here. No line
            # is added meanwhile (_send() takes the same lock).
            out = st["outlet"]
            early = out.stop_and_take() if out is not None else []
            ring.append(early)
            try:
                st["receiver"] = _Receiver(path, ring)
            except Exception:
                if out is not None:
                    out.resume(early)           # no receiver: this process keeps its send queue, as before the claim
                raise
            atexit.register(st["receiver"].unlink)
            st["ring"] = ring
            return ring
    except Exception:
        return None


class PdDiagHandler(logging.Handler):
    """Writes this process's [PD_DIAG] lines as described in the module docstring."""

    def __init__(self, mapping=None, level=logging.INFO):
        super().__init__(level)
        # Our own lock around all state: pool lines arrive from a background thread of the Worker process while runner
        # lines arrive from its main thread, and the flush thread reads the same state. It does not rely on the
        # logging handler lock, so it holds however the handler is called.
        self._mu = threading.RLock()
        try:
            # Here and not at the first line: vLLM starts its EngineCore before this process writes any [PD_DIAG] line.
            inst, _ = resolve_instance()
            _outlet_path(inst)
        except Exception:
            pass
        self._mapping = mapping or _env_path("PD_DIAG_MAPPING") or _DEFAULT_MAPPING
        self._pid = None
        self._counts = {}
        self._fallback = None       # v3.1-extra: {accumulate rule id: records whose value came from a later path}
        self._cfg = None
        self._cfg_mtime = None
        self._cfg_errors = 0
        self._last_cfg_error = ""
        try:
            self._load_config(first=True)
        except Exception as exc:
            self._cfg_errors += 1
            self._last_cfg_error = "%s: %s" % (type(exc).__name__, exc)
        atexit.register(self._at_exit)
        if hasattr(os, "register_at_fork"):
            os.register_at_fork(after_in_child=self._reinit_lock)

    def _reinit_lock(self):
        # A forked child gets a copy of the lock in whatever state another thread left it; start with a fresh one.
        self._mu = threading.RLock()

    # ---- process state -------------------------------------------------------------------------------------------

    def _init_process(self):
        # After a fork the parent's queue, socket and ring stay referenced here and are never used by the child, so the
        # child cannot send the parent's queued lines a second time.
        self._pid = os.getpid()
        self._run = "%x%x" % (int(time.time() * 1000), os.getpid())
        self._host = socket.gethostname()
        self._instance, self._instance_source = resolve_instance()
        self._dp_rank = argv_dp_rank(sys.argv)
        self._roles = {}            # role -> process name, in the order first written (the self-check lines)
        self._self_proc = multiprocessing.current_process().name
        self._self_rank = None
        self._mc_fn = None
        self._mc_buf = None
        self._mc_next_look = time.monotonic()
        self._mc = None             # {"drained", "rank_dropped", "errors"} once the library is found
        self._reqs = {}
        self._counts = dict.fromkeys(
            ("seen", "written", "dropped", "no_event", "rank_dropped", "accumulated", "empty_key_dropped", "errors",
             "partials_written", "evicted", "forced", "config_reloads", "version_dropped"), 0)
        if self._cfg is not None and (self._cfg.cand_map or self._cfg.cand_acc):
            self._counts.update(cand_maps=0, cand_applied=0, cand_unpaired=0, cand_evicted_full=0)
        self._fallback = dict.fromkeys(self._cfg.acc_lists, 0) if self._cfg is not None and self._cfg.acc_lists else None
        if self._cfg is not None and self._cfg.exec_strict:
            self._counts["exec_missing"] = 0
        self._cand = collections.OrderedDict()
        now = time.monotonic()
        self._next_flush = now
        self._next_check = now + (self._cfg.selfcheck_s if self._cfg else 60)
        self._next_stat = now + 2
        self._thread = threading.Thread(target=self._ticker, name="pd-diag-flush", daemon=True)
        self._thread.start()

    def _load_config(self, first=False):
        mtime = os.stat(self._mapping).st_mtime_ns
        cfg = _Config(self._mapping)
        self._cfg_mtime = mtime
        if not first and self._pid is not None:
            # Close the running sums under the old version before switching.
            self._flush_partials(force_all=True, reason="config_change")
            self._reqs = {}
            self._cand = collections.OrderedDict()
            self._counts["config_reloads"] += 1
            if cfg.cand_map or cfg.cand_acc:
                for k in ("cand_maps", "cand_applied", "cand_unpaired", "cand_evicted_full"):
                    self._counts.setdefault(k, 0)
            if cfg.exec_strict:
                self._counts.setdefault("exec_missing", 0)
            if cfg.acc_lists:
                if self._fallback is None:
                    self._fallback = {}
                for k in cfg.acc_lists:
                    self._fallback.setdefault(k, 0)
        self._cfg = cfg

    # ---- logging entry point -------------------------------------------------------------------------------------

    def emit(self, record):
        try:
            if not _is_pd_diag(record):
                return
            with self._mu:
                if self._pid != os.getpid():
                    self._init_process()
                if self._cfg is None:
                    return
                self._handle(record)
        except Exception:
            try:
                self._counts["errors"] = self._counts.get("errors", 0) + 1
            except Exception:
                pass

    def handleError(self, record):  # never print tracebacks into vLLM's stderr
        pass

    def _handle(self, record):
        c = self._counts
        c["seen"] += 1
        cfg = self._cfg
        if record.args and len(record.args) == 1 and record.msg == "[PD_DIAG] %s":
            payload = record.args[0]
        else:
            payload = record.getMessage()[len(_MARK):].lstrip()
        if not isinstance(payload, str):
            payload = str(payload)
        event = _field_str(payload, "event")
        if not event:
            c["no_event"] += 1      # not a [PD_DIAG] record (or a damaged one): dropped
            return
        if event not in cfg.events:
            c["dropped"] += 1       # an event segments.json does not read
            return
        proc = _proc_name(record)
        role = self._role(proc, event)
        tp_rank = None
        if role in cfg.ranked:
            tp_rank = _field_int(payload, "tp_rank")
            if tp_rank is None:
                m = _RANK_RE.search(proc)
                tp_rank = int(m.group(1)) if m else 0
            self._self_rank, self._self_proc = tp_rank, proc
            if tp_rank not in cfg.keep_ranks:
                c["rank_dropped"] += 1
                return
        obj = json.loads(payload)
        if cfg.record_version is not None and obj.get("version") != cfg.record_version:
            c["version_dropped"] += 1
            return
        if event in cfg.cand_acc or event in cfg.cand_map:
            self._candidate(cfg, event, obj, role, tp_rank, proc)
        specs = cfg.acc.get(event)
        if specs and self._accumulate_obj(specs, obj, role, tp_rank, proc):
            c["accumulated"] += 1
            return
        for where in cfg.pass_rules.get(event, ()):
            if _where_ok(obj, where):
                self._write(role, proc, record, payload)
                c["written"] += 1
                return
        c["dropped"] += 1

    def _role(self, proc, event):
        cfg = self._cfg
        role = None
        for needle, r in cfg.by_name:
            if needle in proc:
                role = r
                break
        for prefix, r, from_roles, excepted in cfg.by_prefix:
            if event.startswith(prefix) and event not in excepted and (not from_roles or role in from_roles):
                return r
        return role or "api"

    # ---- accumulation ---------------------------------------------------------------------------------------------

    def _accumulate_obj(self, specs, obj, role, tp_rank, proc):
        """Adds the record's values to its requests. True when an accumulate rule matched the record, which is then
        not written, also when its value is null or it names no request."""
        strict = self._cfg.exec_strict
        if strict:
            exe = obj.get("execution_id")
            if not (isinstance(exe, str) and exe):
                exe = None
        else:
            exe = obj.get("execution_id") or obj.get("record_id")
        mono = obj.get("timestamp_ns")
        matched = False
        for acc_id, acc_role, key, where, empty, paths in specs:
            if not _where_ok(obj, where):
                continue
            if strict and exe is None and not matched:
                self._counts["exec_missing"] += 1       # once per record
            matched = True
            value = _get_path(obj, paths[0])
            fell_back = False
            left_empty = (value is None and len(paths) == 1 and len(paths[0]) > 1
                          and isinstance(_get_path(obj, paths[0][:-1]), dict))
            if value is None and len(paths) > 1:
                # a list of paths: the first that is not null; a later one is counted below once the record counts
                for p in paths[1:]:
                    value = _get_path(obj, p)
                    if value is not None:
                        fell_back = True
                        break
            has = isinstance(value, int) and not isinstance(value, bool)
            if key == "request_ids":
                ids = obj.get("request_ids")
                if ids is not None and not isinstance(ids, list):
                    self._counts["errors"] += 1
                    continue
                if not ids:
                    if obj.get("request_id"):
                        ids = [obj["request_id"]]
                    else:
                        self._counts["empty_key_dropped"] += 1
                        continue
            else:
                rid = obj.get("request_id")
                if not rid:
                    self._counts["empty_key_dropped"] += 1
                    continue
                ids = (rid,)
            if ((fell_back and has) or left_empty) and self._fallback is not None:
                self._fallback[acc_id] = self._fallback.get(acc_id, 0) + 1
            now = time.monotonic()
            for rid in ids:
                st = self._reqs.get((role, rid))
                if st is None:
                    if len(self._reqs) >= self._cfg.max_requests:
                        self._force_oldest()
                    st = _Req(role, rid, "%s-%d-%d" % (self._run, os.getpid(), time.monotonic_ns()), tp_rank, proc)
                    self._reqs[(role, rid)] = st
                if strict:
                    if st.first_exec is None and not st.first_unknown:
                        if exe is None:
                            st.first_unknown = True     # the first step is not in the log: every first value unknown
                        else:
                            st.first_exec = exe
                elif st.first_exec is None:
                    st.first_exec = exe
                st.seen = now
                if not has:
                    continue
                a = st.acc.get(acc_id)
                if a is None:
                    a = st.acc[acc_id] = _Acc()
                if strict and exe is None:
                    a.steps += 1            # a step of its own
                    a.first = None          # which step it was is not in the log: the first-step value is unknown
                elif exe != a.last_exec:
                    a.steps += 1
                    a.last_exec = exe
                a.total += value
                if strict and st.first_unknown:
                    a.first = None
                elif a.first is not None and exe == st.first_exec:
                    a.first += value
                st.dirty = True
                if isinstance(mono, int):
                    if st.first_mono is None:
                        st.first_mono = mono
                    st.last_mono = mono
        return matched

    # ---- first-candidate steps (v3.1-extra) -------------------------------------------------------------------------

    def _candidate(self, cfg, event, obj, role, tp_rank, proc):
        """Keeps a step's candidate values and the requests named for its execution_id; adds each value to each request
        once. Only reads the record: what happens to it afterwards (accumulated, written, dropped) is as before."""
        exe = obj.get("execution_id")
        if not isinstance(exe, str) or not exe:
            return
        now = time.monotonic()
        ent = self._cand.get(exe)
        changed = False
        for acc_id, acc_role, where, path in cfg.cand_acc.get(event, ()):
            if not _where_ok(obj, where):
                continue
            value = _get_path(obj, path)
            if not isinstance(value, int) or isinstance(value, bool):
                continue
            if ent is None:
                ent = self._cand_entry(exe, now)
            ids = obj.get("request_ids")
            ent["vals"][(role, acc_id)] = (value, frozenset(ids) if isinstance(ids, list) else frozenset(), tp_rank, proc)
            changed = True
        for where in cfg.cand_map.get(event, ()):
            rid = obj.get("request_id")
            if _where_ok(obj, where) and isinstance(rid, str) and rid:
                if ent is None:
                    ent = self._cand_entry(exe, now)
                if rid not in ent["rids"]:
                    ent["rids"].add(rid)
                    self._counts["cand_maps"] += 1
                    changed = True
                break
        if changed:
            self._cand_apply(ent)

    def _cand_entry(self, exe, now):
        cfg = self._cfg
        while self._cand:
            k, old = next(iter(self._cand.items()))
            if len(self._cand) < cfg.cand_steps and now - old["t"] <= cfg.cand_seconds:
                break
            self._cand.popitem(last=False)
            if now - old["t"] <= cfg.cand_seconds:
                self._counts["cand_evicted_full"] += 1     # pushed out by hold_steps before hold_seconds ran out
            # requests were named for this step but not every value reached them (a value never came in this process)
            if old["rids"] and (not old["vals"] or len(old["done"]) < len(old["rids"]) * len(old["vals"])):
                self._counts["cand_unpaired"] += 1
        ent = {"t": now, "vals": {}, "rids": set(), "done": set()}
        self._cand[exe] = ent
        return ent

    def _cand_apply(self, ent):
        for rid in ent["rids"]:
            for (role, acc_id), (value, ids, tp_rank, proc) in ent["vals"].items():
                key = (rid, role, acc_id)
                if key in ent["done"]:
                    continue
                ent["done"].add(key)
                if rid in ids:
                    continue        # the step's own record names the request: its sums already have this step
                st = self._reqs.get((role, rid))
                if st is None:
                    if len(self._reqs) >= self._cfg.max_requests:
                        self._force_oldest()
                    st = _Req(role, rid, "%s-%d-%d" % (self._run, os.getpid(), time.monotonic_ns()), tp_rank, proc)
                    self._reqs[(role, rid)] = st
                st.seen = time.monotonic()
                a = st.acc.get(acc_id)
                if a is None:
                    a = st.acc[acc_id] = _Acc()
                a.steps += 1
                a.total += value
                if self._cfg.exec_strict and st.first_unknown:
                    a.first = None
                st.dirty = True
                self._counts["cand_applied"] += 1

    def _force_oldest(self):
        oldest = min(self._reqs.values(), key=lambda s: s.seen)
        if oldest.dirty:
            self._write_partial(oldest, "forced")
        del self._reqs[(oldest.role, oldest.rid)]
        self._counts["forced"] += 1

    def _flush_partials(self, force_all=False, reason="periodic"):
        now = time.monotonic()
        gone = []
        for k, st in self._reqs.items():
            if st.dirty:
                self._write_partial(st, reason)
            if force_all or now - st.seen > self._cfg.evict_s:
                gone.append(k)
        for k in gone:
            del self._reqs[k]
        self._counts["evicted"] += len(gone)

    def _write_partial(self, st, reason):
        segs = {}
        for acc_id, a in st.acc.items():
            segs[acc_id] = {"ns": a.total, "steps": a.steps, "first_ns": a.first}
        st.seq += 1
        row = {
            "event": "pd_seg_partial", "version": 1, "config_version": self._cfg.version,
            "instance": self._instance, "host": self._host, "pid": os.getpid(), "role": st.role,
            "tp_rank": st.tp_rank, "request_id": st.rid, "part": st.part, "seq": st.seq, "reason": reason,
            "first_mono_ns": st.first_mono, "last_mono_ns": st.last_mono, "first_exec": st.first_exec, "segs": segs,
            "timestamp_ns": time.monotonic_ns(), "record_id": "seg-%s-%d" % (st.part, st.seq),
        }
        self._write_raw(st.role, st.proc, json.dumps(row, separators=(",", ":")))
        st.dirty = False
        self._counts["partials_written"] += 1

    # ---- output ---------------------------------------------------------------------------------------------------

    def _write(self, role, proc, record, payload):
        line = "%s (%s pid=%d) %s [%s:%d] [PD_DIAG] %s" % (
            _iso_time(record.created), proc, record.process or os.getpid(), record.levelname,
            record.filename, record.lineno, payload)
        self._put(role, proc, line)

    def _write_raw(self, role, proc, payload):
        line = "%s (%s pid=%d) INFO [pd_diag_logfilter.py:0] [PD_DIAG] %s" % (
            _iso_time(time.time()), proc, os.getpid(), payload)
        self._put(role, proc, line)

    def _put(self, role, proc, line):
        if role not in self._roles and role != "mooncake":
            self._roles[role] = proc
        _send(role.encode("ascii", "replace"), line.encode("utf-8", "replace"))

    def _selfcheck(self):
        row = dict(self._counts)
        if self._fallback is not None:
            row["acc_fallback"] = dict(self._fallback)
        row.update(event="pd_filter_selfcheck", version=1, config_version=self._cfg.version if self._cfg else None,
                   config_errors=self._cfg_errors, last_config_error=self._last_cfg_error or None,
                   instance=self._instance, host=self._host, pid=os.getpid(), inflight=len(self._reqs),
                   instance_source=self._instance_source, dp_rank_argv=self._dp_rank, files=[],
                   python=sys.version.split()[0], diag_level=_diag_level(), timestamp_ns=time.monotonic_ns())
        st = _proc()
        out = st["outlet"]
        row["outlet_dropped_lines"] = out.dropped if out is not None else 0
        row["outlet_send_failed_lines"] = out.failed if out is not None else 0
        if st["ring"] is not None:
            r = st["ring"]
            row["ring"] = {"cap_mib": r.cap_mib, "overwritten_lines": r.overwritten_lines,
                           "overwritten_bytes": r.overwritten_bytes}
            row["receive_errors"] = st["receiver"].errors
        if self._mc is not None:
            row["mooncake"] = dict(self._mc)
        payload = json.dumps(row, separators=(",", ":"))
        for role, proc in list(self._roles.items()):
            self._write_raw(role, proc, payload)

    # ---- Mooncake timing records (patch 04c) ------------------------------------------------------------------------

    def _mooncake(self, now):
        """Reads the library's timing records (outside the lock: the call does not hold the GIL) and writes them."""
        if self._mc_fn is None:
            if now < self._mc_next_look:
                return
            self._mc_next_look = now + 10
            self._mc_fn = _find_drain()
            if self._mc_fn is None:
                return
            self._mc_buf = ctypes.create_string_buffer(_DRAIN_CAP)
            self._mc = {"drained": 0, "rank_dropped": 0, "errors": 0}
        chunks = []
        for _ in range(16):
            try:
                n = self._mc_fn(self._mc_buf, _DRAIN_CAP)
            except Exception:
                n = -1
            if n < 0 or n > _DRAIN_CAP:
                self._mc["errors"] += 1
                break
            if n == 0:
                break
            chunks.append(self._mc_buf.raw[:n])
            if n < _DRAIN_CAP // 2:
                break
        if not chunks:
            return
        rank = _self_tp_rank()
        with self._mu:
            if self._pid != os.getpid() or self._cfg is None:
                return
            if rank is None:
                rank = self._self_rank
            if rank is None:
                m = _RANK_RE.search(self._self_proc or "")
                rank = int(m.group(1)) if m else None
            keep = rank is not None and rank in self._cfg.keep_ranks
            pid = os.getpid()
            for chunk in chunks:
                for raw in chunk.split(b"\n"):
                    if not raw.strip():
                        continue
                    self._mc["drained"] += 1
                    if not keep:
                        self._mc["rank_dropped"] += 1
                        continue
                    k = raw.find(b"[PD_DIAG] ")
                    payload = (raw[k + 10:] if k >= 0 else raw).decode("utf-8", "replace").strip()
                    wall = _field_int(payload, "wall_ns")
                    t = wall / 1e9 if wall is not None and wall > 0 else time.time()
                    self._put("mooncake", self._self_proc,
                              "%s (%s pid=%d) INFO [mooncake:0] [PD_DIAG] %s" % (_iso_time(t), self._self_proc, pid,
                                                                                payload))

    # ---- timer ----------------------------------------------------------------------------------------------------

    def _ticker(self):
        me = os.getpid()
        while os.getpid() == me:
            time.sleep(1.0)
            try:
                if self._pid == me:
                    self._mooncake(time.monotonic())
            except Exception:
                try:
                    self._mc["errors"] += 1
                except Exception:
                    pass
            try:
                with self._mu:
                    if self._pid == me:
                        self._tick()
            except Exception:
                try:
                    self._counts["errors"] += 1
                except Exception:
                    pass

    def _tick(self):
        now = time.monotonic()
        if now >= self._next_stat:
            self._next_stat = now + 2
            try:
                mtime = os.stat(self._mapping).st_mtime_ns
                if mtime != self._cfg_mtime:
                    try:
                        self._load_config()
                    except Exception as exc:
                        self._cfg_mtime = mtime   # do not retry until the file changes again
                        self._cfg_errors += 1
                        self._last_cfg_error = "%s: %s" % (type(exc).__name__, exc)
            except OSError:
                pass
        if self._cfg is None:
            return
        if now >= self._next_flush:
            self._next_flush = now + self._cfg.flush_s
            self._flush_partials()
        if now >= self._next_check:
            self._next_check = now + self._cfg.selfcheck_s
            self._selfcheck()

    def flush(self):
        pass        # nothing is buffered in files any more; the send thread ships the queue every 200 ms

    def _at_exit(self):
        """At exit and at close() (also when logging is configured again: the process goes on, so does the instance
        buffer): writes the running sums and a self-check line, then ships the send queue, waiting at most 1 s."""
        try:
            with self._mu:
                if self._pid == os.getpid() and self._cfg is not None:
                    self._flush_partials(force_all=True, reason="exit")
                    self._selfcheck()
            st = _proc()
            if st["ring"] is None and st["outlet"] is not None:
                st["outlet"].send(wait=1.0)
        except Exception:
            pass

    def close(self):
        self._at_exit()
        super().close()


def _field_str(payload, name):
    """The string value of a top-level key, read without parsing the whole line (keys are written without spaces).
    emit() adds "event" after all other fields, so the last occurrence is the top-level one."""
    i = payload.rfind('"%s":"' % name)
    if i < 0:
        return ""
    i += len(name) + 4
    j = payload.find('"', i)
    return payload[i:j] if j > i else ""


def _field_int(payload, name):
    i = payload.find('"%s":' % name)
    if i < 0:
        return None
    i += len(name) + 3
    j = i
    while j < len(payload) and payload[j] in "-0123456789":
        j += 1
    try:
        return int(payload[i:j])
    except ValueError:
        return None
