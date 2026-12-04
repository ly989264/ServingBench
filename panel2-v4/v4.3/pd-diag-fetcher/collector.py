#!/usr/bin/env python3
"""The fetcher's in-memory part: records in, documents out.

Every record line read from an instance or a proxy worker goes through feed(). Records are merged by request key X; a
request is written (emit_doc) when it is complete by the rules below, and its values are kept for late_window_seconds
so that a record arriving late rewrites it with doc_version + 1.

  complete    the proxy's line (unless the proxy source is off), and on both sides api_summary[http] and
              core_summary[request]; then complete_quiet_seconds without a new record of the request.
              With the proxy source off the same rule without the proxy's line, written as no_proxy.
  no_proxy    no proxy line; both sides complete, or one side complete and nothing at all from the other side (a request
              sent to P or D directly); then no_proxy_wait_seconds without a new record.
  incomplete  incomplete_idle_seconds without a new record, the required records still not all there; missing lists
              them ("required: <side> <record>").
  evicted     more than max_open_requests requests open: the oldest is written as it is.
The first version of a document is 1, of an incomplete or evicted one 0 (a request whose complete document was written
earlier, perhaps before a restart or more than written_index_seconds ago, then never loses it to a later incomplete one);
every rewrite adds 1. A request with no record of an API server gives no document (no_api_dropped).

No I/O here: the caller passes the clock, gets the documents through emit_doc and the counts through status().
Standard library only; Python 3.9 and later.
"""
import collections
import json

import mcmatch
import pdcalc

REQUIRED = (("prefill", "http"), ("prefill", "core"), ("decode", "http"), ("decode", "core"))
REQUIRED_NAME = {"http": "api_summary[http]", "core": "core_summary[request]"}
WRITTEN_INDEX_S = 1200.0


class Req:
    __slots__ = ("x", "data", "flags", "sides", "first_seen", "last_seen", "min_seq", "state", "version", "written_at",
                 "dirty", "refetched", "closed")

    def __init__(self, x, now):
        self.x = x
        self.data = {"x": x, "api": [], "line": [], "partial": [], "proxy": [], "levels": []}
        self.flags = set()
        self.sides = set()
        self.first_seen = now
        self.last_seen = now
        self.min_seq = {}
        self.state = "open"
        self.version = None
        self.written_at = None
        self.dirty = False
        self.refetched = False
        self.closed = None


class Collector:
    def __init__(self, rules, cfg, emit_doc, now):
        self.rules = rules
        self.cfg = cfg
        self.emit_doc = emit_doc
        self.proxy_on = bool((cfg.get("proxy_source") or {}).get("enabled", True))
        self.reqs = collections.OrderedDict()      # open and recently written requests, oldest first
        self.written = collections.OrderedDict()    # x -> time written (index of written requests)
        self.refetch_until = {}                     # source -> last seq read before the restart
        self.c = collections.Counter()
        self.refetch_skipped = set()
        self.selfchecks = {}                        # (source, role, pid) -> latest pd_filter_selfcheck
        self.proxy_checks = {}                      # source -> latest pd_proxy_selfcheck
        self.config_seen = {}                       # source -> config_version last reported
        self.sides_of = {}                          # source -> prefill / decode
        self.assoc = mcmatch.Associator(self._native, cfg.get("mooncake_window_seconds", mcmatch.MATCH_WINDOW_S))
        self.now = now

    # ---- input --------------------------------------------------------------------------------------------------------

    def feed(self, source, side, role, seq, line, now):
        """One record line (the third column of the record reading interface) of an instance (side prefill / decode) or
        of a proxy worker (side None, role proxy)."""
        self.now = now
        m = pdcalc.LINE.match(line)
        if not m:
            self.c["unparsed"] += 1
            return
        try:
            ev = json.loads(m.group("json"))
        except ValueError:
            self.c["unparsed"] += 1
            return
        if not isinstance(ev, dict) or not isinstance(ev.get("event"), str):
            self.c["unparsed"] += 1
            return
        ts = pdcalc.parse_time_ms(m.group("ts"))
        if ts is None:
            self.c["unparsed"] += 1
            return
        pid = int(m.group("pid"))
        event = ev["event"]
        self.c["records"] += 1
        if side:
            self.sides_of[source] = side
        if role == "proxy":
            if event == "pd_proxy_request":
                r = pdcalc.proxy_row(ev)
                if r is not None:
                    self._add(r["request_id"], source, seq, "proxy", r, now, flag="proxy")
            elif event == "pd_proxy_selfcheck":
                self.proxy_checks[source] = ev
            return
        if role == "mooncake":
            self.assoc.add_native(source, ev, now, meta=(source, seq, ts, m.group("proc"), pid, side))
            return
        if event == "pd_file_open":
            return
        if event == "pd_filter_selfcheck":
            self.selfchecks[(source, role, pid)] = (ts, ev)
            if isinstance(ev.get("config_version"), str):
                self.config_seen[source] = ev["config_version"]
            return
        if event == "pd_seg_partial":
            if isinstance(ev.get("config_version"), str):
                self.config_seen[source] = ev["config_version"]
            got = pdcalc.partial_row(self.rules, side, role, ts, ev)
            if got:
                self._add(got[0], source, seq, "partial", got[1], now, side=side)
            return
        if event not in self.rules.passthrough:
            self.c["other_records"] += 1
            return
        if event == "pool_task" and ev.get("operation") == "save":
            self.assoc.add_task(source, pid, ev, now, meta=(source, seq, ts, m.group("proc"), pid, side))
        self._request_record(source, side, role, seq, ts, pid, ev, now)

    def _request_record(self, source, side, role, seq, ts, pid, ev, now):
        event = ev["event"]
        scope = ev.get("scope") if isinstance(ev.get("scope"), str) else ev.get("phase")
        if event == "core_summary" and scope == "request":
            _, x, _, _ = pdcalc.ids(ev, event)
            if isinstance(x, str) and x != "":
                self._add(x, source, seq, "levels", (side, pdcalc.level_of_record(ev)), now, side=side, flag=(side, "core"))
        for x, kind, row in pdcalc.record_rows(self.rules, side, role, (source, role, pid), ts, ev):
            flag = (side, "http") if event == pdcalc.API_EVENT and row.get("scope") == "http" else None
            self._add(x, source, seq, kind, row, now, side=side, flag=flag)

    def _native(self, inst, meta, rec):
        source, seq, ts, proc, pid, side = meta
        for x, kind, row in pdcalc.record_rows(self.rules, side, "native", (source, "native", pid), ts, rec):
            self._add(x, source, seq, kind, row, self.now, side=side)

    def _add(self, x, source, seq, kind, item, now, side=None, flag=None):
        r = self.reqs.get(x)
        if r is None:
            if x in self.written:
                if seq is not None and seq <= self.refetch_until.get(source, -1):
                    self.refetch_skipped.add(x)
                else:
                    self.c["late_dropped"] += 1
                return
            r = Req(x, now)
            self.reqs[x] = r
        if r.state == "written":
            if now - r.written_at > float(self.cfg.get("late_window_seconds", 120)):
                self.c["late_dropped"] += 1
                return
            r.dirty = True
            self.c["late_records"] += 1
        if seq is not None and seq <= self.refetch_until.get(source, -1):
            r.refetched = True
        r.data[kind].append(item)
        if flag is not None:
            r.flags.add(flag)
        if side:
            r.sides.add(side)
        r.last_seen = now
        if seq is not None and r.state == "open":
            if source not in r.min_seq or seq < r.min_seq[source]:
                r.min_seq[source] = seq

    # ---- output -------------------------------------------------------------------------------------------------------

    def tick(self, now):
        """Writes what is due; call about once a second."""
        self.now = now
        cfg = self.cfg
        quiet_c = float(cfg.get("complete_quiet_seconds", 10))
        quiet_np = float(cfg.get("no_proxy_wait_seconds", 30)) if self.proxy_on else quiet_c
        idle = float(cfg.get("incomplete_idle_seconds", 120))
        late = float(cfg.get("late_window_seconds", 120))
        self.assoc.expire(now)
        for x in list(self.reqs):
            r = self.reqs[x]
            quiet = now - r.last_seen
            if r.state == "written":
                if r.dirty and quiet >= quiet_c:
                    self._write(r, r.closed, now, rewrite=True)
                elif not r.dirty and now - r.written_at > late:
                    del self.reqs[x]
                continue
            closed = self._verdict(r, quiet, quiet_c, quiet_np, idle)
            if closed:
                self._write(r, closed, now)
        open_ = [r for r in self.reqs.values() if r.state == "open"]
        over = len(open_) - int(cfg.get("max_open_requests", 20000))
        if over > 0:
            for r in sorted(open_, key=lambda q: q.first_seen)[:over]:
                self._write(r, "evicted", now)
        while self.written:
            x, t = next(iter(self.written.items()))
            if now - t <= WRITTEN_INDEX_S or x in self.reqs:
                break
            del self.written[x]

    def _verdict(self, r, quiet, quiet_c, quiet_np, idle):
        both = all(f in r.flags for f in REQUIRED)
        has_proxy = "proxy" in r.flags
        if both and quiet >= quiet_c:
            if not self.proxy_on:
                return "no_proxy"
            if has_proxy:
                return "complete"
        if not has_proxy and quiet >= quiet_np:
            if both:
                return "no_proxy"
            for side, other in (("prefill", "decode"), ("decode", "prefill")):
                if (side, "http") in r.flags and (side, "core") in r.flags and other not in r.sides:
                    return "no_proxy"
        if quiet >= idle:
            return "incomplete"
        return None

    def missing_required(self, r):
        out = []
        for side, what in REQUIRED:
            if (side, what) not in r.flags:
                out.append("required: %s %s" % (side, REQUIRED_NAME[what]))
        if self.proxy_on and "proxy" not in r.flags:
            out.append("required: proxy pd_proxy_request")
        return out

    def _write(self, r, closed, now, rewrite=False):
        doc = pdcalc.build_doc(self.rules, r.data)
        if doc is None:
            if not rewrite:
                self.c["no_api_dropped"] += 1
                del self.reqs[r.x]
            r.dirty = False
            return
        if rewrite:
            r.version += 1
        else:
            r.version = 1 if closed in ("complete", "no_proxy") else 0
            if r.refetched and closed == "incomplete":
                r.version = 0
        if closed == "incomplete":
            doc["missing"] = doc["missing"] + self.missing_required(r)
        self.emit_doc(doc, r.version, closed)
        self.c["docs_written"] += 1
        self.c["closed_" + closed] += 1
        if rewrite:
            self.c["docs_rewritten"] += 1
        r.state, r.closed, r.written_at, r.dirty = "written", closed, now, False
        r.min_seq = {}
        self.written[r.x] = now
        self.written.move_to_end(r.x)

    def flush_all(self, now):
        """Writes every open request now, by the rules as if the waits were over (offline replay)."""
        for x in list(self.reqs):
            r = self.reqs[x]
            if r.state == "open":
                closed = self._verdict(r, 1e9, 0, 0, 1e9) or "incomplete"
                self._write(r, closed, now)
            elif r.dirty:
                self._write(r, r.closed, now, rewrite=True)

    # ---- cursors ------------------------------------------------------------------------------------------------------

    def safe_points(self):
        """source -> the smallest seq of a record that a request not yet written still needs (or a Mooncake pairing
        still waiting for)."""
        out = {}
        for r in self.reqs.values():
            if r.state != "open":
                continue
            for s, q in r.min_seq.items():
                if s not in out or q < out[s]:
                    out[s] = q
        for meta in self.assoc.pending_metas():
            if meta:
                s, q = meta[0], meta[1]
                if q is not None and (s not in out or q < out[s]):
                    out[s] = q
        return out

    def open_count(self):
        return sum(1 for r in self.reqs.values() if r.state == "open")

    def mark_written(self, xs, now):
        """The written requests found at the end of the output queue at start (the index survives a restart)."""
        for x in xs:
            self.written[x] = now
