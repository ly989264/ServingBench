#!/usr/bin/env python3
"""The per-request document from the records of one request, by the rules of segments.json.

This is the computation the monitoring machine used to do in two places, moved into the fetcher unchanged:
  - what Vector made of each record (a sparse row with the columns the record writes, the API server's three records of
    a request merged into one row, the filter's per-request sums one row per part, a shared cache-pool task one row
    per member, Mooncake's timing paired with the pool's save records);
  - what the ClickHouse view request_json made of the rows of one request (per part, per attempt, per request; the
    request's row from the API servers of both sides; the proxy's line; the level of each side; the JSON document).
The rules are read from the segment tree (segtree.Tree), so a change of segments.json changes the computation without a
code change. Numbers are kept as Python floats (the old tables stored Float32).

Standard library only; Python 3.9 and later.
"""
import datetime
import re

from segtree import Tree, range_name

API_EVENT = "api_summary"
PREFIXES = re.compile(r"^(?:chatcmpl-|cmpl-|resp[-_])")
ATTEMPT = re.compile(r"^(?P<x>.+)-(?P<att>[0-9a-f]{8})$")
LINE = re.compile(r"^(?P<ts>[0-9T:.+-]+) \((?P<proc>[^ ]+) pid=(?P<pid>[0-9]+)\) (?P<level>[A-Z]+) \[[^\]]*\] \[PD_DIAG\] (?P<json>\{.*\})$")
PROC_OF_ROLE = {"api": "api", "engine": "engine", "worker": "worker", "pool": "save", "native": "save"}
REQUEST_PROCS = ("api", "engine", "worker")
STRING_FIELDS = ("status", "finish_reason")
PROXY_PATHS = ["client_request_id", "route.retries", "latency_ms.e2e", "latency_ms.ttft", "latency_ms.retry_ms"]
PROXY_STR = ("request_id", "client_request_id", "api", "status", "p_addr", "d_addr")
PROXY_BOOL = ("stream", "include_usage")
PROXY_NUM = ("http_status", "n", "retries", "recompute_retries", "p_http_retries", "d_http_retries", "retry_ms", "api_gateway_ms",
             "proxy_to_p_ms", "p_total_ms", "proxy_to_d_ms", "d_first_ms", "d_total_ms", "ttft_ms", "e2e_ms")
SCHEMA = "vllm_pd.request.v2"


# ---- the line ----------------------------------------------------------------------------------------------------------

def parse_time_ms(text):
    """2026-11-11T09:30:01.123+08:00 as UTC epoch milliseconds, or None."""
    try:
        t = datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%f%z")
    except ValueError:
        return None
    return int(round(t.timestamp() * 1000))


def iso_ms(ms):
    """Epoch milliseconds as 2026-11-24T10:05:03.941Z."""
    t = datetime.datetime.fromtimestamp(ms / 1000.0, datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "%03d" % (ms % 1000) + "Z"


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def get_path(obj, parts):
    for p in parts:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(p)
    return obj


def to_float(v):
    """VRL to_float: numbers, booleans and numeric strings; None for anything else."""
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        try:
            return float(v)
        except ValueError:
            return None
    return None


def where_ok(ev, where):
    return all(get_path(ev, k.split(".")) == v for k, v in where.items())


def split_id(rid):
    """(x, attempt) of a vLLM request id: <prefix>-<X>-<8 hex>; no suffix gives attempt ''."""
    i = PREFIXES.sub("", rid, count=1)
    m = ATTEMPT.match(i)
    if m:
        return m.group("x"), m.group("att")
    return i, ""


def strip_prefix(s):
    return PREFIXES.sub("", s, count=1)


# ---- rules -------------------------------------------------------------------------------------------------------------

class Rules:
    """What segments.json says about the records: which fields go into which column, and the shape of the document."""

    def __init__(self, raw, model):
        self.raw = raw
        self.tree = Tree(raw)
        self.model = model
        self.config_id = raw.get("config_id", "")
        self.record_version = (raw.get("line") or {}).get("record_version")
        self.shared = set(raw.get("shared_members") or [])
        self.acc_ids = list(self.tree.acc_ids)
        self.cols = self._collect()
        self.mapped = {ev for (_, ev) in self.cols}
        self.passthrough = {x if isinstance(x, str) else x["event"] for x in raw.get("passthrough", [])} | self.mapped
        self.ranges = {}
        for side in ("prefill", "decode"):
            out = []
            seen = set()
            for n in self.tree.nodes(side, "ttft", "tpot", "background"):
                for s in n.src or []:
                    if "ranges" in s and range_name(s) not in seen:
                        seen.add(range_name(s))
                        out.append((range_name(s), s))
            self.ranges[side] = out
        self.all_ranges = list(self.tree.ranges())
        self.strat = self._strategies()
        self.proxy_sourced = self.tree.proxy_sourced()
        self.latest = set(self.tree.latest_columns())
        self.req_numeric = [k for k in self.tree.request_fields if k not in STRING_FIELDS and k != "http_status"]
        self.side_plan = {side: self._plan(side) for side in ("prefill", "decode")}

    def _collect(self):
        out = {}
        tree, raw = self.tree, self.raw
        for side in ("prefill", "decode"):
            for phase in ("ttft", "tpot", "background"):
                for node in tree.nodes(side, phase):
                    for src in node.src or []:
                        if "event" not in src or "ranges" in src:
                            continue
                        scale = 1000.0 if src.get("unit") == "s" else 1e-6
                        out.setdefault((side, src["event"]), []).append(dict(
                            col=node.column, field=src.get("field", "duration_ns"), where=src.get("where") or {}, scale=scale, how="sum"))
            for name, spec in raw.get("request", {}).items():
                if "ranges_until" in spec:
                    # T84: the sum of the ranges that ended no later than "until", in ms (segtree.Tree checks the spec)
                    out.setdefault((side, spec["event"]), []).append(dict(
                        col=name, field=None, until=spec["ranges_until"], where=spec.get("where") or {}, scale=1e-6, how="max"))
                    continue
                if name.endswith("_mono_ns"):
                    # T84: a monotonic clock reading, kept as the integer the record wrote (an interval subtracts two)
                    scale = None
                else:
                    scale = 1000.0 if spec.get("unit") == "s" else (1e-6 if spec["field"].endswith("_ns") else None)
                out.setdefault((side, spec["event"]), []).append(dict(
                    col=name, field=spec["field"], where=spec.get("where") or {}, scale=scale, how="max", member=spec.get("member")))
        return out

    def _strategies(self):
        out = {"status": "retain", "http_status": "max", "scope": "retain", "core_mono_ns": "max"}
        for name in self.all_ranges:
            out["rg__%s__exec" % name] = "retain"
            out["rg__%s__ns" % name] = "retain"
            out["rg__%s__total_ns" % name] = "max"
        for items in self.cols.values():
            for it in items:
                c = it["col"]
                if c in ("status", "finish_reason"):
                    out[c] = "retain" if c == "status" else "discard"
                else:
                    out[c] = "sum" if it["how"] == "sum" else "max"
        return out

    def _plan(self, side):
        tree = self.tree
        nodes = tree.nodes(side, "ttft", "tpot", "background")
        ev = []
        for n in nodes:
            if any("event" in s and "ranges" not in s for s in n.src or []) and n.column not in ev:
                ev.append(n.column)
        seen, l3 = set(), []
        for n in nodes:
            if n.column not in seen:
                seen.add(n.column)
                l3.append(n)
        first = []
        for n in tree.nodes(side, "ttft", "background"):
            if n.column not in first:
                first.append(n.column)
        first += self.req_numeric
        rest = [n.column for n in tree.nodes(side, "tpot")]
        return {"ev": ev, "l3": l3, "first": [c for c in first if c not in rest], "rest": rest}


# ---- one record into rows ------------------------------------------------------------------------------------------------

def ids(ev, event):
    """(internal, x, attempt, observation_id) as the collector's ids block gives them."""
    rid = None
    if isinstance(ev.get("request_id"), str):
        rid = ev["request_id"]
    elif event == API_EVENT and isinstance(ev.get("links"), list):
        ls = [l for l in ev["links"] if isinstance(l, dict) and l.get("kind") in ("request_id", "engine_request")
              and isinstance(l.get("request_id"), str)]
        if ls:
            rid = ls[0]["request_id"]
    x = att = None
    if isinstance(rid, str):
        x, att = split_id(rid)
    elif isinstance(ev.get("external_req_id"), str):
        x = strip_prefix(ev["external_req_id"])
    elif isinstance(ev.get("api_request_id"), str):
        x = strip_prefix(ev["api_request_id"])
    obs = ev.get("observation_id") if isinstance(ev.get("observation_id"), str) else None
    return rid, x, att, obs


def _apply_items(row, items, ev, rid):
    for it in items:
        col, field, scale = it["col"], it["field"], it["scale"]
        if it["where"] and not where_ok(ev, it["where"]):
            continue
        if it.get("until"):
            rs = get_path(ev, it["until"]["ranges"].split("."))
            until = get_path(ev, it["until"]["until"].split("."))
            if isinstance(rs, list) and is_int(until):
                # a range without duration_ns (the patch may write only start_ns and end_ns) counts end_ns - start_ns
                row[col] = float(sum(r["duration_ns"] if is_int(r.get("duration_ns")) else r["end_ns"] - r["start_ns"]
                                     for r in rs if isinstance(r, dict) and is_int(r.get("end_ns")) and r["end_ns"] <= until
                                     and (is_int(r.get("duration_ns")) or is_int(r.get("start_ns"))))) * scale
            continue
        if col.endswith("_mono_ns"):
            v = get_path(ev, field.split("."))
            if is_int(v):
                row[col] = v
            continue
        if "-" in field and scale is not None and not it.get("member"):
            a, b = field.split("-", 1)
            va, vb = get_path(ev, a.split(".")), get_path(ev, b.split("."))
            if is_int(va) and is_int(vb):
                f = float(va - vb) * scale
                prev = row.get(col)
                # a segment's sources add up (e.g. P submit = duration_ns - backend_mooncake_get + queue_wait_ns); a request field keeps the last
                row[col] = (prev + f) if it["how"] == "sum" and isinstance(prev, float) else f
            continue
        if it.get("member"):
            v = None
            mm = ev.get(it["member"])
            if isinstance(mm, list):
                ms = [m for m in mm if isinstance(m, dict) and m.get("request_id") == rid]
                if ms:
                    v = ms[0].get(field)
        elif "-" in field:
            a, b = field.split("-", 1)
            va, vb = get_path(ev, a.split(".")), get_path(ev, b.split("."))
            v = va - vb if is_int(va) and is_int(vb) else None
        else:
            v = get_path(ev, field.split("."))
        if v is None:
            continue
        if scale is None:
            row[col] = v
            continue
        f = to_float(v)
        if f is None:
            continue
        if it["how"] == "sum":
            prev = row.get(col)
            row[col] = (prev + f * scale) if isinstance(prev, float) else f * scale
        else:
            row[col] = f * scale


def _apply_ranges(row, rules, side, ev, event):
    for name, src in rules.ranges[side]:
        if event != src["event"] or not where_ok(ev, src.get("where") or {}):
            continue
        rs = get_path(ev, src["ranges"].split("."))
        if isinstance(rs, list):
            ok = [r for r in rs if isinstance(r, dict) and isinstance(r.get("execution_id"), str) and is_int(r.get("duration_ns"))]
            row["rg__%s__exec" % name] = [r["execution_id"] for r in ok]
            row["rg__%s__ns" % name] = [r["duration_ns"] for r in ok]
        t = get_path(ev, src["total"].split("."))
        if is_int(t):
            row["rg__%s__total_ns" % name] = t


def record_rows(rules, side, role, src_key, ts_ms, ev):
    """The rows one request-level record gives: [(x, kind, row)], kind "api" (merged later with the API server's other
    records of the request) or "line" (a row as it is). Nothing for a record no segment reads."""
    event = ev.get("event")
    if event not in rules.mapped:
        return []
    rid, x, att, obs = ids(ev, event)
    row = {"ts": ts_ms, "x": x, "attempt_id": att, "internal": rid, "observation_id": obs, "side": side, "instance": src_key[0],
           "proc": PROC_OF_ROLE.get(role, "api"), "scope": ev.get("scope"), "event": event, "src": src_key}
    items = rules.cols.get((side, event))
    if items:
        _apply_items(row, items, ev, rid)
    _apply_ranges(row, rules, side, ev, event)
    if ev.get("version") == rules.record_version:
        row["config_id"] = rules.config_id
    if event == "core_summary" and is_int(ev.get("timestamp_ns")):
        row["core_mono_ns"] = ev["timestamp_ns"]
    subs = []
    if event == API_EVENT and row["scope"] == "http":
        if is_int(ev.get("start_ns")) and is_int(ev.get("end_ns")):
            row["api_end_ts"] = ts_ms
            row["api_start_ts"] = ts_ms - int((ev["end_ns"] - ev["start_ns"]) / 1000000)
        subs = [l for l in (ev.get("links") or []) if isinstance(l, dict) and l.get("kind") == "engine_submission"
                and isinstance(l.get("external_req_id"), str)]
    members = []
    if event in rules.shared and not isinstance(rid, str):
        members = [m for m in (ev.get("members") or []) if isinstance(m, dict) and isinstance(m.get("request_id"), str)
                   and m["request_id"] != ""]
    row = {k: v for k, v in row.items() if v is not None}
    rows = [row]
    if subs:
        rows = [dict(row, x=strip_prefix(l["external_req_id"])) for l in subs]
    if members:
        out = []
        for base in rows:
            for m in members:
                mx, ma = split_id(m["request_id"])
                out.append(dict(base, internal=m["request_id"], x=mx, attempt_id=ma))
        rows = out
    res = []
    for r in rows:
        kind = "api" if event == API_EVENT and isinstance(r.get("observation_id"), str) and isinstance(r.get("x"), str) else "line"
        if not isinstance(r.get("x"), str) or r["x"] == "":
            if kind == "line":
                continue
        res.append((r["x"], kind, r))
    return res


def partial_row(rules, side, role, ts_ms, ev):
    """(x, row) of the filter's per-request sums (pd_seg_partial), or None."""
    rid, x, att, obs = ids(ev, ev.get("event"))
    if not isinstance(x, str) or x == "":
        return None
    cv = ev.get("config_version") if isinstance(ev.get("config_version"), str) else ""
    row = {"ts": ts_ms, "attempt_id": att if isinstance(att, str) else "", "side": side, "part": str(ev.get("part")),
           "proc": PROC_OF_ROLE.get(role, "worker"), "config_id": cv.split("@")[0],
           "first_mono_ns": ev.get("first_mono_ns"), "seq": ev.get("seq")}
    if isinstance(ev.get("first_exec"), str):
        row["first_exec"] = ev["first_exec"]
    segs = ev.get("segs") if isinstance(ev.get("segs"), dict) else {}
    for a in rules.acc_ids:
        s = segs.get(a)
        if isinstance(s, dict):
            row["acc__%s__ns" % a] = s.get("ns")
            row["acc__%s__steps" % a] = s.get("steps")
            row["acc__%s__first_ns" % a] = s.get("first_ns")
    return x, row


def proxy_row(ev):
    """The proxy's line of a request (pd_proxy_request) as the collector made it, or None."""
    r = {}
    for k in PROXY_STR:
        if isinstance(ev.get(k), str):
            r[k] = ev[k]
    for k in PROXY_BOOL:
        if isinstance(ev.get(k), bool):
            r[k] = 1 if ev[k] else 0
    for k in PROXY_NUM:
        if is_num(ev.get(k)):
            r[k] = ev[k]
    if not r.get("request_id"):
        return None
    return r


def level_of_record(ev):
    """diag_level of a core_summary[request] record as the view read it (JSONExtract ... Nullable(UInt8))."""
    v = ev.get("diag_level")
    if is_int(v) and 0 <= v <= 255:
        return v
    if isinstance(v, float) and v.is_integer() and 0 <= v <= 255:
        return int(v)
    return None


# ---- the merge of the API server's records ---------------------------------------------------------------------------------

def merge_api(rules, rows):
    """The API rows of one request in arrival order, merged per (process, observation, x) until scope http."""
    strat = rules.strat
    open_, out = {}, []
    for r in rows:
        key = (r.get("src"), r.get("observation_id"), r.get("x"))
        g = open_.get(key)
        if g is None:
            g = dict(r)
            open_[key] = g
        else:
            for k, v in r.items():
                how = strat.get(k, "discard")
                if k not in g:
                    g[k] = v
                elif how == "retain":
                    g[k] = v
                elif how == "sum" and is_num(v) and is_num(g[k]):
                    g[k] = g[k] + v
                elif how == "max" and is_num(v) and is_num(g[k]):
                    g[k] = max(g[k], v)
        if r.get("scope") == "http":
            out.append(open_.pop(key))
    out.extend(open_.values())
    return out


# ---- per side: part, attempt, request ------------------------------------------------------------------------------------

def _arg_min(pairs):
    """argMin over (arg, val) pairs, rows with a null arg or val skipped; None when none is left."""
    best = None
    for a, v in pairs:
        if a is None or v is None:
            continue
        if best is None or v < best[1]:
            best = (a, v)
    return best[0] if best else None


def _arg_max(pairs):
    best = None
    for a, v in pairs:
        if a is None or v is None:
            continue
        if best is None or v > best[1]:
            best = (a, v)
    return best[0] if best else None


def _max(vals):
    vals = [v for v in vals if v is not None]
    return max(vals) if vals else None


def _sum(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def fold(rules, side, rows):
    """One row per request on one side (the view's fold): rows are the request's rows of that side, config filtered."""
    plan = rules.side_plan[side]
    accs = rules.acc_ids
    parts = {}
    for r in rows:
        parts.setdefault((r.get("attempt_id", ""), r.get("part", "")), []).append(r)

    def pick(rs, c):
        if c in rules.latest:
            return _arg_max((r.get(c), r.get("core_mono_ns")) for r in rs)
        return _max(r.get(c) for r in rs)

    l1 = []
    for (att, part), rs in parts.items():
        g = {"attempt_id": att, "t0": min(r["ts"] for r in rs), "procs": {r.get("proc") for r in rs},
             "fm": _min(r.get("first_mono_ns") for r in rs),
             "l_fe": _arg_min((r.get("first_exec"), r.get("first_mono_ns")) for r in rs if r.get("first_exec", "") != "") or ""}
        for c in plan["ev"]:
            g["max_" + c] = pick(rs, c)
        for c in rules.req_numeric:
            g[c] = pick(rs, c)
        for a in accs:
            g["a_%s_ns" % a] = _max(r.get("acc__%s__ns" % a) for r in rs)
            g["a_%s_steps" % a] = _max(r.get("acc__%s__steps" % a) for r in rs)
            g["a_%s_first" % a] = _max(r.get("acc__%s__first_ns" % a) for r in rs)
        for name in rules.all_ranges:
            g["l_rx_" + name] = next((r["rg__%s__exec" % name] for r in rs if r.get("rg__%s__exec" % name)), [])
            g["l_rn_" + name] = next((r["rg__%s__ns" % name] for r in rs if r.get("rg__%s__ns" % name)), [])
            g["l_rt_" + name] = _max(r.get("rg__%s__total_ns" % name) for r in rs)
        l1.append(g)
    atts = {}
    for g in l1:
        atts.setdefault(g["attempt_id"], []).append(g)
    l3 = []
    for att, gs in atts.items():
        h = {"attempt_id": att, "t0": min(g["t0"] for g in gs),
             "lines": len(set().union(*(g["procs"] for g in gs)) & set(REQUEST_PROCS)),
             "fe": _arg_min((g["l_fe"], g["fm"]) for g in gs if g["l_fe"] != "") or ""}
        for c in plan["ev"]:
            h["e_" + c] = _max(g["max_" + c] for g in gs)
        for c in rules.req_numeric:
            h[c] = _max(g[c] for g in gs)
        for a in accs:
            h["b_%s_ns" % a] = _sum(g["a_%s_ns" % a] for g in gs)
            h["b_%s_steps" % a] = _sum(g["a_%s_steps" % a] for g in gs)
            h["b_%s_first" % a] = _arg_min((g["a_%s_first" % a], g["fm"]) for g in gs if g["a_%s_ns" % a] is not None)
        for name in rules.all_ranges:
            h["rx_" + name] = next((g["l_rx_" + name] for g in gs if g["l_rx_" + name]), [])
            h["rn_" + name] = next((g["l_rn_" + name] for g in gs if g["l_rn_" + name]), [])
            h["rt_" + name] = _max(g["l_rt_" + name] for g in gs)
        v = {"t0": h["t0"], "lines": h["lines"], "attempt_id": att}
        for n in plan["l3"]:
            v[n.column] = node_value(n, h)
        for c in rules.req_numeric:
            v[c] = h[c]
        if "forward" in accs and side == "decode":
            v["steps_rest"] = max(h.get("b_forward_steps") or 0, 1) - 1
        else:
            v["steps_rest"] = 0
        l3.append(v)
    if not l3:
        return None
    out = {}
    for c in plan["first"]:
        out[c] = _arg_min((v.get(c), v["t0"]) for v in l3)
    for c in plan["rest"]:
        out[c] = _sum(v.get(c) for v in l3)
    out["steps_rest"] = sum(v["steps_rest"] for v in l3)
    out["attempts"] = len({v["attempt_id"] for v in l3})
    out["lines"] = _arg_min((v["lines"], v["t0"]) for v in l3)
    # T62: the side's steps (core_summary[request] members[].executions) added up over its attempts, for the step tables
    out["executions_total"] = _sum(v.get("executions") for v in l3) if "executions" in rules.req_numeric else None
    return out


def _min(vals):
    vals = [v for v in vals if v is not None]
    return min(vals) if vals else None


def node_value(node, h):
    srcs = node.src or []
    if not srcs:
        return None
    parts = []
    if any("event" in s and "ranges" not in s for s in srcs):
        parts.append(h.get("e_" + node.column))
    for s in srcs:
        if "interval" in s:
            # T84: two monotonic readings of the same side and attempt (request fields), less a request field in ms
            iv = s["interval"]
            a, b = h.get(iv["from"]), h.get(iv["to"])
            if is_int(a) and is_int(b) and b >= a:
                m = h.get(iv["minus"]) if iv.get("minus") else None
                parts.append((b - a) / 1e6 - (m if is_num(m) else 0.0))
            else:
                parts.append(None)
            continue
        if "ranges" in s:
            name = range_name(s)
            rx, rn, rt, fe = h["rx_" + name], h["rn_" + name], h["rt_" + name], h["fe"]
            at = rx.index(fe) if fe in rx else -1
            if s["part"] == "first":
                parts.append(rn[at] / 1e6 if at >= 0 and at < len(rn) else None)
            else:
                parts.append((rt - rn[at]) / 1e6 if at >= 0 and at < len(rn) and rt is not None else None)
            continue
        if "event" in s:
            continue
        a, p = s["acc"], s.get("part", "total")
        ns, first = h.get("b_%s_ns" % a), h.get("b_%s_first" % a)
        if p == "total":
            parts.append(ns / 1e6 if ns is not None else None)
        elif p == "first":
            parts.append(first / 1e6 if first is not None else None)
        else:
            parts.append((ns - first) / 1e6 if ns is not None and first is not None else None)
    if len(parts) == 1:
        return parts[0]
    if all(x is None for x in parts):
        return None
    return sum(x for x in parts if x is not None)


# ---- the request: anchor, proxy, levels, document ---------------------------------------------------------------------------

def anchor(rules, api_rows):
    """The request's row from the API rows (proc api, part '') of both sides."""
    if not api_rows:
        return None
    P = [r for r in api_rows if r["side"] == "prefill"]
    D = [r for r in api_rows if r["side"] == "decode"]

    def mx(rs, c):
        return _max(r.get(c) for r in rs)

    def any_nonempty(rs, c):
        return next((r[c] for r in rs if isinstance(r.get(c), str) and r[c] != ""), "")

    s = {"t_min": min(r["ts"] for r in api_rows),
         "p_instance": P[0]["instance"] if P else "", "d_instance": D[0]["instance"] if D else "",
         "p_ts": _min(r.get("api_start_ts") for r in P) if any(r.get("api_start_ts") is not None for r in P) else _min(r["ts"] for r in P),
         "d_ts": _min(r.get("api_start_ts") for r in D) if any(r.get("api_start_ts") is not None for r in D) else _min(r["ts"] for r in D),
         "p_e2e_ms": mx(P, "official_e2e_ms"), "d_e2e_ms": mx(D, "official_e2e_ms"),
         "p_ttft_ms": mx(P, "official_ttft_ms"), "d_ttft_ms": mx(D, "official_ttft_ms"),
         "tpot_ms": mx(D, "official_tpot_ms"), "p_total_ms": mx(P, "api_total_ms"), "d_total_ms": mx(D, "api_total_ms"),
         "d_first_ms": mx(D, "official_ttft_ms"),
         "prompt_tokens": mx(P, "prompt_tokens") if mx(P, "prompt_tokens") is not None else mx(D, "prompt_tokens"),
         "cached_tokens": mx(P, "cached_tokens"), "output_tokens": mx(D, "output_tokens"),
         "status": any_nonempty(D, "status") or any_nonempty(api_rows, "status"),
         "finish_reason": any_nonempty(D, "finish_reason") or any_nonempty(api_rows, "finish_reason"),
         "http_status": mx(D, "http_status") if mx(D, "http_status") is not None else mx(P, "http_status")}
    return s


def proxy_summary(rules, rows):
    if not rows:
        return None
    px = {"found": True}
    for c, f in rules.proxy_sourced:
        px[c] = _max(r.get(f) for r in rows)
    px["client_request_id"] = next((r["client_request_id"] for r in rows if r.get("client_request_id")), "")
    for k, f in (("retries", "retries"), ("ttft_ms", "ttft_ms"), ("e2e_ms", "e2e_ms"), ("retry_ms", "retry_ms")):
        px[k] = _max(r.get(f) for r in rows)
    return px


def r3(v):
    return None if v is None else round(float(v), 3)


def value_of(node, vals):
    """The value of a segment: written directly, else the sum of its children, else None."""
    own = vals.get(node.column)
    if not node.children:
        return own
    if own is not None:
        return own
    kids = [value_of(c, vals) for c in node.children]
    if all(k is None for k in kids):
        return None
    return sum(k for k in kids if k is not None)


def json_node(node, vals, steps=None):
    v = value_of(node, vals)
    out = {"level": node.level, "ms": r3(v)}
    if steps is not None:
        out["per_step_ms"] = round(float(v) / steps, 3) if steps and steps > 0 and v is not None else None
    if node.children:
        out["sub"] = {c.id: json_node(c, vals, steps) for c in node.children}
    return out


def side_total(rules, role, s):
    own = s.get("p_total_ms" if role == "prefill" else "d_total_ms")
    if own is None or not own > 0:
        return None
    sourced = {c for c, _ in rules.proxy_sourced}
    head = 0.0
    for n in rules.tree.sides[role]["proxy"]:
        if role == "prefill" or n.column not in sourced:
            head += s.get(n.column) or 0.0
    return head + own


def not_collected(rules):
    tree = rules.tree
    out = ["session_id"] + ([] if rules.proxy_sourced else list(PROXY_PATHS))
    groups = (("ttft.p", "prefill", ("proxy", "ttft")), ("ttft.d", "decode", ("proxy", "ttft")),
              ("tpot.d", "decode", ("tpot",)), ("background.p", "prefill", ("background",)), ("background.d", "decode", ("background",)))
    groups = [g for g in groups if any(tree.sides[g[1]][ph] for ph in g[2])]
    for prefix, role, phases in groups:
        for ph in phases:
            for top in tree.sides[role][ph]:
                for n in top.walk():
                    if n.children or n.src:
                        continue
                    out.append(prefix + "." + ".sub.".join(n.path))
    return out


def build_doc(rules, req):
    """The document of one request (without cluster, seq, doc_version, closed), or None when it has no API row.
    req: {"api": [row], "line": [row], "partial": [row], "proxy": [row], "levels": [(side, level)]}."""
    cfg = rules.config_id
    api = [r for r in merge_api(rules, req.get("api", [])) if isinstance(r.get("x"), str) and r["x"] != ""]
    lines = []
    for r in api + req.get("line", []):
        r2 = dict(r)
        r2.setdefault("attempt_id", "")
        r2.setdefault("part", "")
        lines.append(r2)
    lines += req.get("partial", [])
    lines = [r for r in lines if r.get("config_id", "") == cfg]
    s = anchor(rules, [r for r in lines if r.get("proc") == "api" and r.get("part", "") == ""])
    if s is None:
        return None
    tree = rules.tree
    px = proxy_summary(rules, req.get("proxy", []))
    for side in ("prefill", "decode"):
        for n in tree.sides[side]["proxy"]:
            s.setdefault(n.column, None)
    if px:
        for c, _ in rules.proxy_sourced:
            s[c] = px.get(c)
    p = fold(rules, "prefill", [r for r in lines if r["side"] == "prefill"]) or {}
    d = fold(rules, "decode", [r for r in lines if r["side"] == "decode"]) or {}
    lv = {"prefill": [], "decode": []}
    for side, level in req.get("levels", []):
        lv[side].append(level)

    def side_level(side, inst):
        if not inst:
            return 0
        if not lv[side]:
            return 3
        known = [x for x in lv[side] if x is not None]
        v = min(known) if known else 3
        return 3 if v == 0 else v

    P, D = tree.sides["prefill"], tree.sides["decode"]

    def group(nodes, vals_of, steps=None):
        return {n.id: json_node(n, vals_of(n), steps) for n in nodes}

    def pv(n):
        return s if n.phase == "proxy" else p

    def dv(n):
        return s if n.phase == "proxy" else d

    steps = d.get("steps_rest", 0) if d else 0
    p_l1 = sum(value_of(x, p) or 0.0 for x in P["ttft"] if not x.outside_total)
    d_l1 = sum(value_of(x, d) or 0.0 for x in D["ttft"] if not x.outside_total)

    def recorded(role, vals):
        return max([n.level if vals.get(n.column) is not None else 0 for n in tree.nodes(role, "ttft", "tpot", "background")] or [0])

    background = {"p": group(P["background"], lambda n: p)}
    if D["background"]:
        background["d"] = group(D["background"], lambda n: d)
    tpot_ms = s["tpot_ms"]
    tpot = None if tpot_ms is None or round(float(tpot_ms), 3) == 0 else round(float(tpot_ms), 3)
    found = bool(px) if rules.proxy_sourced else False
    missing = not_collected(rules)
    if rules.proxy_sourced and not found:
        missing += list(PROXY_PATHS)
    for side, vals in (("prefill", p), ("decode", d)):
        n_ = vals.get("lines") or 0 if vals else 0
        if n_ != len(REQUEST_PROCS):
            missing.append("%s: %d of %d processes" % (side, n_, len(REQUEST_PROCS)))
    ts = s["p_ts"] if s["p_ts"] is not None else (s["d_ts"] if s["d_ts"] is not None else s["t_min"])
    doc = {
        "schema": SCHEMA,
        "request_id": req["x"],
        "session_id": None,
        "client_request_id": (px.get("client_request_id") or None) if found else None,
        "model": rules.model,
        "ts": iso_ms(ts),
        "route": {"p": s["p_instance"] or None, "d": s["d_instance"] or None,
                  "retries": min(int(px.get("retries") or 0), 255) if found else None},
        "result": {"status": s["status"], "finish_reason": s["finish_reason"], "http_status": s["http_status"]},
        "tokens": {"prompt": s["prompt_tokens"], "cached": s["cached_tokens"], "output": s["output_tokens"]},
        "latency_ms": {
            "e2e": r3(px.get("e2e_ms")) if found else None,
            "starts_at": "proxy" if found else "instance",
            "ttft": r3(px.get("ttft_ms")) if found else None,
            "tpot": tpot,
            "p_total": r3(side_total(rules, "prefill", s)),
            "d_total": r3(side_total(rules, "decode", s)),
            "retry_ms": r3(px.get("retry_ms")) if found else None,
            "official": {"p": {"e2e": r3(s["p_e2e_ms"]), "ttft": r3(s["p_ttft_ms"])},
                         "d": {"e2e": r3(s["d_e2e_ms"]), "ttft": r3(s["d_ttft_ms"]), "tpot": tpot}},
        },
        "ttft": {"p": group(P["proxy"] + P["ttft"], pv), "d": group(D["proxy"] + D["ttft"], dv)},
        "tpot": {"steps": steps, "d": group(D["tpot"], lambda n: d, steps)},
        "background": background,
        "checks": {"p_unattributed_ms": r3(s["p_total_ms"] - p_l1) if s["p_total_ms"] is not None and s["p_total_ms"] > 0 else None,
                   "d_first_unattributed_ms": r3(s["d_first_ms"] - d_l1) if s["d_first_ms"] is not None and s["d_first_ms"] > 0 else None},
        "recorded_level": {"p": recorded("prefill", p), "d": recorded("decode", d)},
        "diag_level": {"p": side_level("prefill", s["p_instance"]), "d": side_level("decode", s["d_instance"])},
        "attempts": max((p or {}).get("attempts", 0), (d or {}).get("attempts", 0)),
        "missing": missing,
        # T62: each side's start (its API server's earliest api_summary start) and steps, for the timeline and the
        # step tables of the board
        "sides": {"p": {"start": iso_ms(s["p_ts"]) if s["p_ts"] is not None and s["p_instance"] else None,
                        "executions": (p or {}).get("executions_total")},
                  "d": {"start": iso_ms(s["d_ts"]) if s["d_ts"] is not None and s["d_instance"] else None,
                        "executions": (d or {}).get("executions_total")}},
    }
    return doc


# ---- segment definitions (the contract endpoint) -----------------------------------------------------------------------------

GROUPS = (("ttft", "p", "prefill", ("proxy", "ttft")), ("ttft", "d", "decode", ("proxy", "ttft")),
          ("tpot", "d", "decode", ("tpot",)), ("background", "p", "prefill", ("background",)),
          ("background", "d", "decode", ("background",)))
GROUP_PREFIX = {("ttft", "p"): "p_", ("ttft", "d"): "d_", ("tpot", "d"): "d_rest_", ("background", "p"): "p_bg_",
                ("background", "d"): "d_bg_"}


def segment_defs(rules):
    """One entry per segment in definition order: what the ClickHouse side and the panel need, nothing about the
    records. column is the segment's column in request_doc; path the document path of its ms."""
    out, cols = [], set()
    tree = rules.tree
    order = 0
    for group, sk, role, phases in GROUPS:
        for ph in phases:
            for top in tree.sides[role][ph]:
                for n in top.walk():
                    order += 1
                    col = GROUP_PREFIX[(group, sk)] + "_".join(n.path) + "_ms"
                    if col in cols:
                        raise ValueError("segments.json: two segments give the column %s" % col)
                    cols.add(col)
                    out.append({
                        "code": ".".join(n.path), "group": group, "side": sk, "phase": ph, "order": order,
                        "parent": ".".join(n.path[:-1]) or None, "depth": n.depth, "from_level": n.from_level,
                        "unit": "ms", "column": col,
                        "doc_path": "%s.%s.%s.ms" % (group, sk, ".sub.".join(n.path)),
                        "label": n.label, "short": n.short, "proc": n.proc, "optional": n.optional,
                        "compare": n.compare, "outside_total": n.outside_total, "parallel": n.parallel,
                        "before_proxy": n.before_proxy, "has_src": bool(n.src),
                    })
    return out


def sides_info(rules):
    return {role: {"name": rules.tree.sides[role]["name"], "total_label": rules.tree.sides[role]["total_label"]}
            for role in ("prefill", "decode")}
