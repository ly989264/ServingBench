#!/usr/bin/env python3
"""The fetcher: reads the diagnostic records of every instance and proxy worker of a cluster, merges them per request,
computes the latency segments, and writes one document per request into the output queue, for the ingest process of
the monitoring machine to read through interface one.

  python3 pd_fetcher.py --config /data/pd-diag-new/fetcher/fetcher.json

Everything else sits beside the config file (fixed paths, see the interface specification): segments.json, spool/
(the output queue), summary/ (the request summary log), cursor.json (cursors and safe points), fetcher.lock.

Sources:
  - each instance of fetcher.json "instances": GET <url>/pd_diag/v1/lines?run=<run>&after=<seq>&max_bytes=<n>, every
    fetch_interval_seconds, again at once while there is more;
  - each proxy worker's read-only Unix socket <proxy_source.socket_dir>/proxy.<pid>.sock, the same request.
Per source a cursor (run, last seq read) and a safe point (the smallest seq a request not yet written still needs) go to
cursor.json every 5 seconds; after a restart each source is read again from its safe point, and the requests already in
the output queue (its last 20 minutes) are skipped.

The fetcher takes an exclusive lock on fetcher.lock at start and exits at once when another one holds it. It is not
restarted automatically. Standard library only; Python 3.9 and later.
"""
import argparse
import collections
import fcntl
import glob
import hashlib
import http.client
import http.server
import json
import os
import queue
import re
import socket
import socketserver
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import collector  # noqa: E402
import pdcalc  # noqa: E402

INTERFACE = "pd_diag/v1"
STATUS_SCHEMA = "pd_diag.status.v1"
CONTRACT_SCHEMA = "pd_diag.contract.v1"
SPOOL_FILE_BYTES = 64 * 1024 * 1024
SUMMARY_FILE_BYTES = 64 * 1024 * 1024
FSYNC_S = 1.0
SEGMENTS_CHECK_S = 2.0
CURSOR_S = 5.0
STATUS_S = 60.0
REBUILD_S = 1200.0
DEFAULTS = {
    "listen_port": 9300, "fetch_interval_seconds": 1, "fetch_max_bytes": 262144, "fetch_timeout_seconds": 2,
    "fetch_backoff_max_seconds": 30, "spool_max_gib": 2, "summary_log_max_gib": 16,
    "proxy_source": {"enabled": True, "socket_dir": "/data/pd-diag-new/proxy-sock"},
    "complete_quiet_seconds": 10, "no_proxy_wait_seconds": 30, "incomplete_idle_seconds": 120,
    "max_open_requests": 20000, "late_window_seconds": 120,
}
SPOOL_NAME = re.compile(r"^docs\.(\d+)\.jsonl$")
SEQ_IN_LINE = re.compile(rb'"seq":(\d+)')
RID_IN_LINE = re.compile(rb'"request_id":"((?:[^"\\]|\\.)*)"')
FETCH_THREADS = 16


def log(msg):
    sys.stderr.write("%s pd_fetcher: %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), msg))
    sys.stderr.flush()


def iso_now(t=None):
    return pdcalc.iso_ms(int((time.time() if t is None else t) * 1000))


def load_config(path):
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    out = json.loads(json.dumps(DEFAULTS))
    for k, v in cfg.items():
        if k == "proxy_source" and isinstance(v, dict):
            out["proxy_source"].update(v)
        else:
            out[k] = v
    if not isinstance(out.get("cluster"), str) or not out["cluster"]:
        raise SystemExit("fetcher.json：cluster 必填")
    if not isinstance(out.get("instances"), list) or not out["instances"]:
        raise SystemExit("fetcher.json：instances 必填，每个实例一项")
    names = set()
    for i in out["instances"]:
        if not (isinstance(i, dict) and i.get("name") and i.get("role") in ("prefill", "decode") and str(i.get("url", "")).startswith("http://")):
            raise SystemExit("fetcher.json：instances 的每一项要有 name、role（prefill 或 decode）、url（http://<地址>:<端口>）：%r" % (i,))
        if i["name"] in names:
            raise SystemExit("fetcher.json：实例名 %s 出现两次" % i["name"])
        names.add(i["name"])
    return out


def load_segments(path):
    with open(path, "rb") as f:
        raw_bytes = f.read()
    raw = json.loads(raw_bytes.decode("utf-8"))
    version = "%s@%s" % (raw.get("config_id", "?"), hashlib.sha1(raw_bytes).hexdigest()[:8])
    return raw, version


# ---- the output queue --------------------------------------------------------------------------------------------------

class Spool:
    """Documents, one JSON per line, in files docs.<seq of the first line>.jsonl of at most 64 MiB; at most max_bytes in
    all (the oldest files go first, their documents counted as log_dropped). seq goes up by one per document; a new
    queue starts at the current time in microseconds."""

    def __init__(self, root, max_bytes):
        self.dir = os.path.join(root, "spool")
        os.makedirs(self.dir, exist_ok=True)
        self.max_bytes = max_bytes
        self.lock = threading.Lock()
        self.files = []          # [first seq], ascending
        self.sizes = {}
        self.index = {}          # first seq -> [byte offset of line k*STEP]
        self.fh = None
        self.cur = None
        self.cur_lines = 0
        self.dirty = False
        self.c = collections.Counter()
        self._open_existing()

    STEP = 1024

    def _path(self, first):
        return os.path.join(self.dir, "docs.%d.jsonl" % first)

    def _open_existing(self):
        firsts = sorted(int(m.group(1)) for m in (SPOOL_NAME.match(n) for n in os.listdir(self.dir)) if m)
        for first in firsts:
            self.files.append(first)
            self.sizes[first] = os.path.getsize(self._path(first))
        self.next_seq = None
        while self.files:
            last = self.files[-1]
            p = self._path(last)
            with open(p, "rb+") as f:
                data = f.read()
                cut = data.rfind(b"\n") + 1
                if cut < len(data):
                    f.truncate(cut)          # a line written only in part: dropped, the document is written again
                    self.c["truncated_lines"] += 1
                    data = data[:cut]
            self.sizes[last] = len(data)
            if not data:
                os.unlink(p)
                self.files.pop()
                del self.sizes[last]
                continue
            nl = data.rstrip(b"\n").rfind(b"\n")
            m = SEQ_IN_LINE.search(data[nl + 1:])
            self.next_seq = int(m.group(1)) + 1 if m else last + data.count(b"\n")
            self.cur = last
            self.cur_lines = self.next_seq - last
            self.fh = open(p, "ab")
            break
        if self.next_seq is None:
            self.next_seq = int(time.time() * 1e6)

    def head(self):
        return self.next_seq - 1

    def oldest(self):
        return self.files[0] if self.files else self.next_seq

    def append(self, make_line):
        """make_line(seq) -> the line's bytes (with its newline); returns the seq given."""
        with self.lock:
            seq = self.next_seq
            data = make_line(seq)
            if self.fh is None or self.sizes.get(self.cur, 0) >= SPOOL_FILE_BYTES:
                self._rotate(seq)
            off = self.sizes[self.cur]
            if self.cur_lines % self.STEP == 0:
                self.index.setdefault(self.cur, []).append(off)
            self.fh.write(data)
            self.fh.flush()
            self.sizes[self.cur] = off + len(data)
            self.cur_lines += 1
            self.next_seq = seq + 1
            self.dirty = True
            self._trim()
            return seq

    def _rotate(self, seq):
        if self.fh is not None:
            os.fsync(self.fh.fileno())
            self.fh.close()
        self.cur = seq
        self.cur_lines = 0
        self.files.append(seq)
        self.sizes[seq] = 0
        self.index[seq] = []
        self.fh = open(self._path(seq), "ab")

    def _trim(self):
        total = sum(self.sizes.values())
        while total > self.max_bytes and len(self.files) > 1:
            first = self.files.pop(0)
            nxt = self.files[0]
            self.c["log_dropped"] += nxt - first
            total -= self.sizes.pop(first)
            self.index.pop(first, None)
            try:
                os.unlink(self._path(first))
            except OSError:
                pass

    def sync(self):
        with self.lock:
            if self.fh is not None and self.dirty:
                os.fsync(self.fh.fileno())
                self.dirty = False

    def _file_index(self, first):
        idx = self.index.get(first)
        if idx is not None and (first != self.cur or idx):
            return idx
        idx = []
        with open(self._path(first), "rb") as f:
            off, k = 0, 0
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                pos = 0
                while True:
                    if k % self.STEP == 0:
                        idx.append(off + pos)
                    n = chunk.find(b"\n", pos)
                    if n < 0:
                        k_carry = True
                        break
                    pos = n + 1
                    k += 1
                    if pos >= len(chunk):
                        break
                off += len(chunk)
        self.index[first] = idx
        return idx

    def read(self, after, max_bytes):
        """(lines, first available seq, head seq) for the documents after `after`, at most max_bytes (one at least)."""
        with self.lock:
            if not self.files:
                return [], self.next_seq, self.head()
            want = max(after + 1, self.files[0])
            if want > self.head():
                return [], self.files[0], self.head()
            first = max(f for f in self.files if f <= want)
            files = [f for f in self.files if f >= first]
            sizes = {f: self.sizes[f] for f in files}
            idx = self._file_index(first)
        k = want - first
        start = idx[min(k // self.STEP, len(idx) - 1)] if idx else 0
        skip = k - (min(k // self.STEP, len(idx) - 1) * self.STEP if idx else 0)
        out, size = [], 0
        for f in files:
            try:
                fh = open(self._path(f), "rb")
            except OSError:
                break
            with fh:
                if f == first:
                    fh.seek(start)
                end = sizes[f]
                while fh.tell() < end:
                    line = fh.readline()
                    if not line.endswith(b"\n"):
                        break
                    if skip > 0:
                        skip -= 1
                        continue
                    if out and size + len(line) > max_bytes:
                        return out, self.files[0], self.head()
                    out.append(line)
                    size += len(line)
        return out, self.files[0], self.head()

    def recent_request_ids(self, seconds):
        """The request ids of the documents in the files written within the last `seconds` (and the file before)."""
        cutoff = time.time() - seconds
        with self.lock:
            files = list(self.files)
        pick = []
        for f in reversed(files):
            pick.append(f)
            try:
                if os.path.getmtime(self._path(f)) < cutoff:
                    break
            except OSError:
                break
        out = set()
        for f in pick:
            try:
                with open(self._path(f), "rb") as fh:
                    for line in fh:
                        if b'"vllm_pd.request.' not in line[:40]:
                            continue
                        m = RID_IN_LINE.search(line)
                        if m:
                            out.add(json.loads(b'"' + m.group(1) + b'"'))
            except OSError:
                pass
        return out

    def bytes_used(self):
        with self.lock:
            return sum(self.sizes.values())


class SummaryLog:
    """One line per request for people on the proxy machine: summary/summary.<start>.<n>.log, 64 MiB each, max_bytes in
    all (the oldest go first). Each file starts with a header line (# ...), written again when it changes (a new
    segment definition)."""

    def __init__(self, root, max_bytes):
        self.dir = os.path.join(root, "summary")
        os.makedirs(self.dir, exist_ok=True)
        self.max_bytes = max_bytes
        self.start = time.strftime("%Y%m%dT%H%M%S")
        self.n = 0
        self.fh = None
        self.size = 0
        self.header = None

    def write(self, line, header):
        new_file = self.fh is None or self.size >= SUMMARY_FILE_BYTES
        if new_file:
            if self.fh is not None:
                self.fh.close()
            self.fh = open(os.path.join(self.dir, "summary.%s.%04d.log" % (self.start, self.n)), "ab")
            self.n += 1
            self.size = 0
            self._trim()
        data = (line + "\n").encode("utf-8")
        if new_file or header != self.header:
            data = (header + "\n").encode("utf-8") + data
            self.header = header
        self.fh.write(data)
        self.fh.flush()
        self.size += len(data)

    def _trim(self):
        files = sorted(glob.glob(os.path.join(self.dir, "summary.*.log")), key=lambda p: os.path.getmtime(p))
        total = sum(os.path.getsize(p) for p in files)
        while total > self.max_bytes and len(files) > 1:
            p = files.pop(0)
            total -= os.path.getsize(p)
            os.unlink(p)

    def bytes_used(self):
        return sum(os.path.getsize(p) for p in glob.glob(os.path.join(self.dir, "summary.*.log")))


SUMMARY_SAFE = re.compile(r"^[A-Za-z0-9._:/@+\-]+$")
SUMMARY_PROCESSES = re.compile(r"^(prefill|decode): (\d+) of (\d+) processes$")


def summary_header(cluster, model, schema, config_version):
    return "# pd_fetcher summary cluster=%s model=%s schema=%s segments=%s units=ms" % (
        _sv(cluster), _sv(model), _sv(schema), _sv(config_version))


def _sv(v):
    """A value as the summary line writes it: - for null, a plain string as it is, other strings and numbers as JSON."""
    if v is None:
        return "-"
    if isinstance(v, str):
        return v if SUMMARY_SAFE.match(v) else json.dumps(v, ensure_ascii=False)
    return json.dumps(v)


def _seg_empty(node, key):
    return node.get(key) is None and all(_seg_empty(c, key) for c in (node.get("sub") or {}).values())


def _segs(group, path, skip, key="ms"):
    """name=value in the document's order; a segment with a value in its subtree writes its children in parentheses;
    segments of `skip` (not collected) are left out."""
    out = []
    for name, node in group.items():
        p = path + "." + name
        if p in skip:
            continue
        s = _sv(node.get(key))
        sub = node.get("sub") or {}
        if sub and not all(_seg_empty(c, key) for c in sub.values()):
            inner = _segs(sub, p + ".sub", skip, key)
            if inner:
                s += "(" + inner + ")"
        out.append(name + "=" + s)
    return " ".join(out)


def _group_empty(group, key="ms"):
    return all(_seg_empty(n, key) for n in group.values())


def summary_line(doc, version, closed, not_collected):
    """The request's line of the request summary log. not_collected: pdcalc.not_collected of the segment definition
    in use (segments without a source, left out; with session_id and the proxy fields, left out of missing)."""
    r, res, tok, lat = doc["route"], doc["result"], doc["tokens"], doc["latency_ms"]
    off, ck, sides = lat["official"], doc["checks"], doc["sides"]
    skip = set(not_collected)
    procs, other = {}, []
    for m in doc.get("missing") or []:
        g = SUMMARY_PROCESSES.match(m) if isinstance(m, str) else None
        if g:
            procs[g.group(1)] = "%s/%s" % (g.group(2), g.group(3))
        elif m != "session_id" and m not in skip and m not in pdcalc.PROXY_PATHS:
            other.append(m)
    head = [doc["ts"], _sv(doc["request_id"]), "%s→%s" % (r.get("p") or "-", r.get("d") or "-"), _sv(res.get("status")),
            "closed=" + _sv(closed)]
    if version != 1:
        head.append("doc_version=" + _sv(version))
    head += ["http_status=" + _sv(res.get("http_status")), "finish_reason=" + _sv(res.get("finish_reason")),
             "prompt_tokens=" + _sv(tok.get("prompt")), "cached_tokens=" + _sv(tok.get("cached")),
             "output_tokens=" + _sv(tok.get("output")),
             "e2e=" + _sv(lat.get("e2e")), "ttft=" + _sv(lat.get("ttft")), "tpot=" + _sv(lat.get("tpot")),
             "retries=" + _sv(r.get("retries")), "retry_ms=" + _sv(lat.get("retry_ms")),
             "attempts=" + _sv(doc.get("attempts")), "client_request_id=" + _sv(doc.get("client_request_id"))]
    parts = [" ".join(head)]
    tp, td = doc["ttft"]["p"], doc["ttft"]["d"]
    if r.get("p") is None and _group_empty(tp) and lat.get("p_total") is None and off["p"]["ttft"] is None \
            and off["p"]["e2e"] is None and ck.get("p_unattributed_ms") is None:
        parts.append("[P] -")
    else:
        p = ["[P]", "total=" + _sv(lat.get("p_total")), "api_ttft=" + _sv(off["p"]["ttft"])]
        if off["p"]["e2e"] != off["p"]["ttft"]:
            p.append("api_e2e=" + _sv(off["p"]["e2e"]))
        p.append("diag_level=" + _sv(doc["diag_level"]["p"]))
        if "prefill" in procs:
            p.append("processes=" + procs["prefill"])
        p += [_segs(tp, "ttft.p", skip), "unattributed=" + _sv(ck.get("p_unattributed_ms"))]
        parts.append(" ".join(x for x in p if x))
    if r.get("d") is None and _group_empty(td) and lat.get("d_total") is None and off["d"]["ttft"] is None \
            and off["d"]["e2e"] is None and ck.get("d_first_unattributed_ms") is None:
        parts.append("[D] -")
    else:
        t0, t1 = pdcalc.parse_time_ms(doc["ts"] or ""), pdcalc.parse_time_ms(sides["d"].get("start") or "")
        d = ["[D]", "start=" + ("-" if t0 is None or t1 is None else "%+d" % (t1 - t0)),
             "total=" + _sv(lat.get("d_total")), "api_ttft=" + _sv(off["d"]["ttft"]), "api_e2e=" + _sv(off["d"]["e2e"]),
             "diag_level=" + _sv(doc["diag_level"]["d"])]
        if "decode" in procs:
            d.append("processes=" + procs["decode"])
        d += [_segs(td, "ttft.d", skip), "unattributed=" + _sv(ck.get("d_first_unattributed_ms"))]
        parts.append(" ".join(x for x in d if x))
    tg, steps = doc["tpot"]["d"], doc["tpot"]["steps"]
    if _group_empty(tg):
        parts.append("[TPOT] -")
    elif steps:
        parts.append("[TPOT/step] steps=%s %s" % (_sv(steps), _segs(tg, "tpot.d", skip, "per_step_ms")))
    else:
        parts.append("[TPOT/total] steps=%s %s" % (_sv(steps), _segs(tg, "tpot.d", skip)))
    for side in ("p", "d"):
        g = (doc.get("background") or {}).get(side)
        if g is not None:
            parts.append("[BG.%s] %s" % (side.upper(), "-" if _group_empty(g) else _segs(g, "background." + side, skip)))
    if other:
        parts.append("[missing] " + ",".join(_sv(m) for m in other))
    return " ".join(parts)


# ---- sources ------------------------------------------------------------------------------------------------------------

class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("localhost", timeout=timeout)
        self.sock_path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self.sock_path)
        self.sock = s


class Source:
    def __init__(self, name, side, kind, target):
        self.name, self.side, self.kind, self.target = name, side, kind, target
        self.run = None
        self.after = 0
        self.c = collections.Counter()      # errors, backoffs, run_changes, ring_overwritten_lines, rejected_429, fetches
        self.overwritten = 0                # X-PD-Overwritten, the provider's own count
        self.first_seq = self.head_seq = None
        self.instance_hdr = self.host_hdr = None
        self.fail_streak = 0
        self.next_at = 0.0
        self.last_ok = None
        self.last_error = None
        self.gone = False

    def request(self, timeout, max_bytes):
        q = {"after": str(self.after), "max_bytes": str(max_bytes)}
        if self.run:
            q["run"] = self.run
        path = "/pd_diag/v1/lines?" + urllib.parse.urlencode(q)
        if self.kind == "instance":
            u = urllib.parse.urlsplit(self.target)
            conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
        else:
            conn = UnixHTTPConnection(self.target, timeout)
        try:
            conn.request("GET", path, headers={"Connection": "close"})
            resp = conn.getresponse()
            body = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
        finally:
            conn.close()


def _hint(headers, name):
    v = headers.get(name.lower())
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


# ---- the fetcher --------------------------------------------------------------------------------------------------------

class Fetcher:
    def __init__(self, config_path):
        self.config_path = os.path.abspath(config_path)
        self.root = os.path.dirname(self.config_path)
        self.cfg = load_config(self.config_path)
        self.cluster = self.cfg["cluster"]
        self.model = self.cfg.get("model") or self.cluster
        self.seg_path = os.path.join(self.root, "segments.json")
        self.cursor_path = os.path.join(self.root, "cursor.json")
        self.lock_fh = open(os.path.join(self.root, "fetcher.lock"), "w")
        try:
            fcntl.flock(self.lock_fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise SystemExit("另一个采集进程正在运行（%s 被锁），本进程退出" % os.path.join(self.root, "fetcher.lock"))
        raw, self.config_version = load_segments(self.seg_path)
        self.seg_stat = self._seg_stat()
        self.rules = pdcalc.Rules(raw, self.model)
        self.defs = pdcalc.segment_defs(self.rules)
        self.seg_changes = []
        self.seg_change_total = 0
        self.seg_errors = 0
        self.spool = Spool(self.root, int(float(self.cfg["spool_max_gib"]) * (1 << 30)))
        self.summary = SummaryLog(self.root, int(float(self.cfg["summary_log_max_gib"]) * (1 << 30)))
        self.log_write_errors = 0
        self._nc_rules, self._not_collected = None, []
        self.col = collector.Collector(self.rules, self.cfg, self._emit, time.monotonic())
        # The collector and the segment definition are changed by the main loop and read by the HTTP threads (status and
        # contract endpoints): both sides hold col_lock. Order: col_lock before lock, never the other way.
        self.col_lock = threading.RLock()
        self.sources = collections.OrderedDict()
        for inst in self.cfg["instances"]:
            self.sources[inst["name"]] = Source(inst["name"], inst["role"], "instance", inst["url"].rstrip("/"))
        self.proxy_cfg = self.cfg["proxy_source"]
        self.inbox = queue.Queue(maxsize=10000)
        self.stop = threading.Event()
        self.started = time.time()
        self.minute_counts = collections.Counter()
        self._restore()

    def _seg_stat(self):
        try:
            st = os.stat(self.seg_path)
            return (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            return None

    # ---- restart ------------------------------------------------------------------------------------------------------

    def _restore(self):
        try:
            cur = json.load(open(self.cursor_path))
        except (OSError, ValueError):
            cur = {}
        for name, st in (cur.get("sources") or {}).items():
            src = self.sources.get(name)
            if src is None and name.startswith("proxy."):
                continue          # proxy workers are found again by listing the socket folder; a restarted proxy has a new run
            if src is None:
                continue
            src.run = st.get("run")
            read = int(st.get("read") or 0)
            safe = st.get("safe")
            src.after = max(0, (int(safe) - 1) if safe is not None else read)
            self.col.refetch_until[name] = read
        self.proxy_restore = {k: v for k, v in (cur.get("sources") or {}).items() if k.startswith("proxy.")}
        ids = self.spool.recent_request_ids(REBUILD_S)
        self.col.mark_written(ids, time.monotonic())
        if cur:
            log("从游标文件续读：%d 个来源；写出队列末尾 %d 秒内已写出的请求 %d 个，重新读到时跳过" % (len(cur.get("sources") or {}), int(REBUILD_S), len(ids)))

    def save_cursor(self):
        safe = self.col.safe_points()
        out = {"saved_at": iso_now(), "sources": {}}
        for name, src in list(self.sources.items()):
            out["sources"][name] = {"run": src.run, "read": src.after, "safe": safe.get(name, src.after + 1)}
        tmp = self.cursor_path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(out, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.cursor_path)

    # ---- output -------------------------------------------------------------------------------------------------------

    def _emit(self, doc, version, closed):
        head = {"schema": doc["schema"], "cluster": self.cluster, "seq": None, "doc_version": version, "closed": closed}

        def make(seq):
            head["seq"] = seq
            body = dict(head)
            for k, v in doc.items():
                if k not in body:
                    body[k] = v
            return (json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self.spool.append(make)
        except OSError as e:
            self.log_write_errors += 1
            log("写出队列写入失败：%s" % e)
            return
        try:
            if self._nc_rules is not self.rules:
                self._nc_rules, self._not_collected = self.rules, pdcalc.not_collected(self.rules)
            line = summary_line(doc, version, closed, self._not_collected)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            self.log_write_errors += 1
            log("请求摘要行生成失败（%s）：%s %s" % (doc.get("request_id"), type(e).__name__, e))
            return
        try:
            self.summary.write(line, summary_header(self.cluster, doc.get("model"), doc["schema"], self.config_version))
        except OSError:
            self.log_write_errors += 1

    def emit_status(self, doc):
        def make(seq):
            body = {"schema": STATUS_SCHEMA, "cluster": self.cluster, "seq": seq}
            body.update(doc)
            return (json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self.spool.append(make)
        except OSError as e:
            self.log_write_errors += 1
            log("写出队列写入失败：%s" % e)

    # ---- fetching -----------------------------------------------------------------------------------------------------

    def _proxy_scan(self):
        if not self.proxy_cfg.get("enabled", True):
            return
        d = self.proxy_cfg.get("socket_dir") or DEFAULTS["proxy_source"]["socket_dir"]
        seen = set()
        for p in glob.glob(os.path.join(d, "proxy.*.sock")):
            m = re.match(r"^proxy\.(\d+)\.sock$", os.path.basename(p))
            if not m:
                continue
            name = "proxy.%s" % m.group(1)
            seen.add(name)
            if name not in self.sources:
                src = Source(name, None, "proxy", p)
                st = self.proxy_restore.pop(name, None)
                if st:
                    src.run = st.get("run")
                    read = int(st.get("read") or 0)
                    safe = st.get("safe")
                    src.after = max(0, (int(safe) - 1) if safe is not None else read)
                    self.col.refetch_until[name] = read
                self.sources[name] = src
        for name, src in list(self.sources.items()):
            if src.kind == "proxy" and name not in seen:
                src.gone = True

    def fetch_one(self, src):
        """One request to a source; returns True when there is more to read at once."""
        timeout = float(self.cfg["fetch_timeout_seconds"])
        max_bytes = int(self.cfg["fetch_max_bytes"])
        try:
            status, h, body = src.request(timeout, max_bytes)
        except (OSError, http.client.HTTPException) as e:
            if src.kind == "proxy" and isinstance(e, (ConnectionRefusedError, FileNotFoundError)):
                src.gone = True          # a socket left behind by an exited proxy worker
                return False
            self._fail(src, "%s: %s" % (type(e).__name__, e))
            return False
        src.c["fetches"] += 1
        run = h.get("x-pd-run")
        if status == 409:
            src.c["run_changes"] += 1
            src.run, src.after = run, 0
            with self.col_lock:
                self.col.refetch_until[src.name] = -1
            return True
        if status == 429:
            src.c["rejected_429"] += 1
            self._fail(src, "429")
            return False
        if status != 200:
            self._fail(src, "HTTP %d" % status)
            return False
        first, head, last = _hint(h, "X-PD-First-Seq"), _hint(h, "X-PD-Head-Seq"), _hint(h, "X-PD-Last-Seq")
        ow = _hint(h, "X-PD-Overwritten")
        if src.run is None:
            src.run = run
        elif run and run != src.run:
            src.c["run_changes"] += 1
            src.run, src.after = run, 0
            with self.col_lock:
                self.col.refetch_until[src.name] = -1
            return True
        if first is not None and first > src.after + 1 and src.after >= 0:
            src.c["ring_overwritten_lines"] += first - src.after - 1
        src.first_seq, src.head_seq = first, head
        if ow is not None:
            src.overwritten = ow
        src.instance_hdr, src.host_hdr = h.get("x-pd-instance"), h.get("x-pd-host")
        lines = []
        for raw in body.split(b"\n"):
            if not raw:
                continue
            parts = raw.split(b"\t", 2)
            if len(parts) != 3:
                src.c["bad_lines"] += 1
                continue
            try:
                lines.append((int(parts[0]), parts[1].decode("utf-8", "replace"), parts[2].decode("utf-8", "replace")))
            except ValueError:
                src.c["bad_lines"] += 1
        if lines:
            self.inbox.put((src, lines))
        if last is not None:
            src.after = max(src.after, last)
        elif lines:
            src.after = lines[-1][0]
        src.fail_streak = 0
        src.last_ok = time.time()
        return head is not None and src.after < head

    def _fail(self, src, why):
        src.c["errors"] += 1
        src.last_error = why
        if src.fail_streak == 0:
            src.c["backoffs"] += 1
        src.fail_streak += 1
        delay = min(float(self.cfg["fetch_backoff_max_seconds"]), float(self.cfg["fetch_interval_seconds"]) * (2 ** min(src.fail_streak, 10)))
        src.next_at = time.monotonic() + delay

    def fetch_loop(self, k, n):
        interval = float(self.cfg["fetch_interval_seconds"])
        while not self.stop.is_set():
            t0 = time.monotonic()
            mine = [s for i, s in enumerate(list(self.sources.values())) if i % n == k]
            for src in mine:
                if src.gone or t0 < src.next_at:
                    continue
                more, rounds = True, 0
                while more and not self.stop.is_set() and rounds < 64:
                    more = self.fetch_one(src)
                    rounds += 1
            self.stop.wait(max(0.0, interval - (time.monotonic() - t0)))

    # ---- the main loop ------------------------------------------------------------------------------------------------

    def reload_segments(self):
        st = self._seg_stat()
        if st == self.seg_stat:
            return
        self.seg_stat = st
        try:
            raw, version = load_segments(self.seg_path)
            rules = pdcalc.Rules(raw, self.model)
            defs = pdcalc.segment_defs(rules)
        except (OSError, ValueError, KeyError, SystemExit) as e:
            self.seg_errors += 1
            log("segments.json 读取失败，继续用上一版：%s" % e)
            return
        if version == self.config_version:
            return
        old = {(d["group"], d["side"], d["code"]) for d in self.defs}
        new = {(d["group"], d["side"], d["code"]) for d in defs}
        change = {"ts": iso_now(), "from": self.config_version, "to": version,
                  "added": sorted("%s.%s.%s" % k for k in new - old), "removed": sorted("%s.%s.%s" % k for k in old - new)}
        self.seg_changes.append(change)
        self.seg_change_total += 1
        self.seg_changes = self.seg_changes[-20:]
        log("segments.json 已更新：%s → %s，新增段 %d、删去段 %d" % (self.config_version, version, len(change["added"]), len(change["removed"])))
        self.rules, self.defs, self.config_version = rules, defs, version
        self.col.rules = rules

    def status_docs(self):
        now = time.time()
        ts = iso_now(now)
        safe = self.col.safe_points()
        behind = self._behind()
        sc = self.col.selfchecks
        for name, src in list(self.sources.items()):
            if src.kind != "instance":
                continue
            procs, ring, level, cv = [], None, None, self.col.config_seen.get(name)
            for (s, role, pid), (_, ev) in sorted(sc.items(), key=lambda kv: (kv[0][1], kv[0][2])):
                if s != name:
                    continue
                p = {"role": role, "pid": pid}
                for k in ("seen", "written", "accumulated", "partials_written", "evicted", "inflight", "dropped", "errors",
                          "config_errors", "version_dropped", "rank_dropped", "no_event", "outlet_dropped_lines",
                          "exec_missing", "cand_maps", "cand_applied", "cand_unpaired", "cand_evicted_full"):
                    if k in ev:
                        p[k] = ev[k]
                if isinstance(ev.get("acc_fallback"), dict):
                    p["acc_fallback"] = ev["acc_fallback"]
                if isinstance(ev.get("mooncake"), dict):
                    p["mooncake"] = ev["mooncake"]
                procs.append(p)
                if isinstance(ev.get("ring"), dict):
                    ring = ev["ring"]
                if isinstance(ev.get("diag_level"), int):
                    level = ev["diag_level"]
            self.emit_status({
                "scope": "instance", "ts": ts, "instance": name, "side": src.side, "run_id": src.run, "host": src.host_hdr,
                "config_version": cv, "diag_level": level, "processes": procs, "ring": ring,
                "fetch": {"errors": src.c["errors"], "backoffs": src.c["backoffs"], "behind_seconds": behind.get(name, 0),
                          "run_changes": src.c["run_changes"], "ring_overwritten_lines": src.c["ring_overwritten_lines"],
                          "rejected_429": src.c["rejected_429"], "read_seq": src.after, "safe_seq": safe.get(name),
                          "head_seq": src.head_seq, "provider_overwritten": src.overwritten}})
        for name, src in list(self.sources.items()):
            if src.kind != "proxy":
                continue
            ev = self.col.proxy_checks.get(name) or {}
            px = {k: ev.get(k) for k in ("queued", "queue_full", "written", "errors", "queue_len", "last_error") if k in ev}
            self.emit_status({
                "scope": "proxy", "ts": ts, "instance": name, "run_id": src.run, "gone": src.gone,
                "proxy": px, "buffer_overwritten": src.overwritten,
                "fetch": {"errors": src.c["errors"], "backoffs": src.c["backoffs"], "behind_seconds": behind.get(name, 0),
                          "run_changes": src.c["run_changes"], "ring_overwritten_lines": src.c["ring_overwritten_lines"],
                          "rejected_429": src.c["rejected_429"], "read_seq": src.after, "head_seq": src.head_seq}})
        self.emit_status(self.fetcher_doc(ts))

    def fetcher_doc(self, ts):
        c = self.col.c
        mism = sorted(n for n, v in self.col.config_seen.items() if v != self.config_version)
        a = self.col.assoc.counts
        return {
            "scope": "fetcher", "ts": ts, "instance": "fetcher", "interface": INTERFACE,
            "doc_schemas": [pdcalc.SCHEMA, STATUS_SCHEMA], "config_version": self.config_version,
            "config_mismatch": mism, "segment_changes": self.seg_change_total,
            "segment_changes_recent": list(self.seg_changes), "segments_errors": self.seg_errors,
            "open_requests": self.col.open_count(), "docs_written": c["docs_written"], "docs_rewritten": c["docs_rewritten"],
            "closed": {k: c["closed_" + k] for k in ("complete", "no_proxy", "incomplete", "evicted")},
            "late_records": c["late_records"], "late_dropped": c["late_dropped"], "refetch_skipped": len(self.col.refetch_skipped),
            "no_api_dropped": c["no_api_dropped"], "unparsed": c["unparsed"],
            "log_dropped": self.spool.c["log_dropped"], "log_write_errors": self.log_write_errors,
            "spool_bytes": self.spool.bytes_used(), "summary_bytes": self.summary.bytes_used(),
            "mooncake": {k: a[k] for k in ("native_lines", "matched_calls", "records_written", "tasks_incomplete",
                                          "lines_unmatched", "lines_unparsed", "bytes_mismatch", "mooncake_dropped")},
            "proxy_source": bool(self.proxy_cfg.get("enabled", True)), "started": iso_now(self.started),
        }

    def _behind(self):
        """source -> seconds since the oldest request still waiting on it was first seen."""
        now = time.monotonic()
        out = {}
        for r in self.col.reqs.values():
            if r.state != "open":
                continue
            for s in r.min_seq:
                out[s] = max(out.get(s, 0), int(now - r.first_seen))
        return out

    def status_api(self):
        now = time.time()
        srcs = []
        behind = self._behind()
        for name, src in list(self.sources.items()):
            srcs.append({"name": name, "kind": src.kind, "side": src.side, "run": src.run, "read_seq": src.after,
                         "head_seq": src.head_seq, "errors": src.c["errors"], "backoffs": src.c["backoffs"],
                         "run_changes": src.c["run_changes"], "ring_overwritten_lines": src.c["ring_overwritten_lines"],
                         "last_ok_seconds": None if src.last_ok is None else round(now - src.last_ok, 1),
                         "last_error": src.last_error, "behind_seconds": behind.get(name, 0), "gone": src.gone})
        return {"interface": INTERFACE, "major": 1, "cluster": self.cluster,
                "doc_schemas": {"request": pdcalc.SCHEMA, "status": STATUS_SCHEMA, "contract": CONTRACT_SCHEMA},
                "config_version": self.config_version, "head_seq": self.spool.head(), "oldest_seq": self.spool.oldest(),
                "open_requests": self.col.open_count(), "sources": srcs, "fetcher": self.fetcher_doc(iso_now(now))}

    def contract_api(self):
        return {"schema": CONTRACT_SCHEMA, "interface": INTERFACE, "cluster": self.cluster,
                "config_version": self.config_version, "config_id": self.rules.config_id,
                "sides": pdcalc.sides_info(self.rules), "segments": self.defs}

    def run(self):
        threads = [threading.Thread(target=self.fetch_loop, args=(k, FETCH_THREADS), daemon=True, name="fetch-%d" % k)
                   for k in range(FETCH_THREADS)]
        server = Server(("0.0.0.0", int(self.cfg["listen_port"])), Handler)
        server.fetcher = self
        threads.append(threading.Thread(target=server.serve_forever, daemon=True, name="http"))
        for t in threads:
            t.start()
        log("开始运行：集群 %s，%d 个实例，接口一端口 %s，段定义 %s" % (self.cluster, len(self.cfg["instances"]), self.cfg["listen_port"], self.config_version))
        last = {"tick": 0.0, "sync": 0.0, "seg": 0.0, "cursor": 0.0, "status": time.monotonic(), "scan": 0.0}
        try:
            while not self.stop.is_set():
                try:
                    src, lines = self.inbox.get(timeout=0.2)
                    now = time.monotonic()
                    with self.col_lock:
                        for seq, role, line in lines:
                            self.col.feed(src.name, src.side, role, seq, line, now)
                    continue_draining = True
                except queue.Empty:
                    continue_draining = False
                self.col_lock.acquire()
                try:
                    self._periodic(last, continue_draining)
                finally:
                    self.col_lock.release()
        finally:
            self.stop.set()
            server.shutdown()

    def _periodic(self, last, continue_draining):
        """The work done between batches of records: ticks, fsync, segment reloads, proxy scans, cursor, status."""
        now = time.monotonic()
        if now - last["tick"] >= 1.0 or not continue_draining:
            if now - last["tick"] >= 1.0:
                self.col.tick(now)
                last["tick"] = now
        if now - last["sync"] >= FSYNC_S:
            self.spool.sync()
            last["sync"] = now
        if now - last["seg"] >= SEGMENTS_CHECK_S:
            self.reload_segments()
            last["seg"] = now
        if now - last["scan"] >= float(self.cfg["fetch_interval_seconds"]):
            self._proxy_scan()
            last["scan"] = now
        if now - last["cursor"] >= CURSOR_S:
            self.save_cursor()
            last["cursor"] = now
        if now - last["status"] >= STATUS_S:
            self.status_docs()
            last["status"] = now


# ---- interface one ------------------------------------------------------------------------------------------------------

class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _json(self, code, obj):
        self._send(code, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    def do_GET(self):
        f = self.server.fetcher
        u = urllib.parse.urlsplit(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/pd_diag/v1/docs":
                try:
                    after = int(q.get("after", ["0"])[0])
                    max_bytes = int(q.get("max_bytes", ["4194304"])[0])
                except ValueError:
                    return self._json(400, {"error": "after、max_bytes 要是整数"})
                if after < 0 or not 1 <= max_bytes <= 67108864:
                    return self._json(400, {"error": "after 不小于 0，max_bytes 取 1–67108864"})
                lines, first, head = f.spool.read(after, max_bytes)
                last = after
                if lines:
                    m = SEQ_IN_LINE.search(lines[-1])
                    last = int(m.group(1)) if m else after
                return self._send(200, b"".join(lines), "application/x-ndjson; charset=utf-8",
                                  {"X-PD-Cluster": f.cluster, "X-PD-First-Seq": first, "X-PD-Head-Seq": head, "X-PD-Last-Seq": last,
                                   "X-PD-Interface": INTERFACE})
            if u.path == "/pd_diag/v1/contract":
                with f.col_lock:
                    body = f.contract_api()
                return self._json(200, body)
            if u.path == "/pd_diag/v1/status":
                with f.col_lock:
                    body = f.status_api()
                return self._json(200, body)
            return self._json(404, {"error": "没有这个端点", "endpoints": ["/pd_diag/v1/docs", "/pd_diag/v1/contract", "/pd_diag/v1/status"]})
        except (BrokenPipeError, ConnectionResetError):
            pass


def main():
    ap = argparse.ArgumentParser(description="T62 采集进程")
    ap.add_argument("--config", required=True, help="fetcher.json 的路径；写出队列等都在它所在的目录")
    a = ap.parse_args()
    Fetcher(a.config).run()


if __name__ == "__main__":
    main()
