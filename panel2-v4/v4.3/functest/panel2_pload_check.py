#!/usr/bin/env python3
"""面板二 P 侧 KV 读取段核对（只读）：P 侧 start_load_kv 下的 wait_for_transfer 没有值时，逐层确认值在哪一层缺失。

  python3 -I -S -B panel2_pload_check.py node <集群配置文件> --node <P 机器地址> [--minutes 30]
      在 P 机器上执行：读取本机各 P 实例的诊断记录接口，统计最近 N 分钟的缓存池读取任务记录 pool_task[operation=load]，
      核对其中是否带有 Mooncake 读取调用的时长 associated_stages.backend_mooncake_get.duration_ns。
  python3 -I -S -B panel2_pload_check.py fetcher <集群配置文件> [--minutes 30]
      在 proxy 所在机器上执行：经 docker exec 在 proxy 容器中读取采集进程的段定义和最近 N 分钟的请求文档，
      核对 wait_for_transfer 有取值规则、请求文档中有值。
  python3 -I -S -B panel2_pload_check.py monitor <项目目录> <集群> [--minutes 30]
      在监控机上执行：经 Grafana 只读查询 ClickHouse 的段定义表和请求文档表，并核对看板中 P 侧两张分段表的查询
      引用 wait_for_transfer 的列、表中这一行有值。

每项打印一行「通过」「不通过：原因」或「信息」，最后一行为 RESULT。判读方法见同目录的使用说明。
只读、零影响：不写文件，不启动、停止或重启任何容器和进程，不发信号，不发业务请求；直连各实例和 Grafana，
不经宿主机上设置的 HTTP 代理；不打印口令。标准库，Python 3.6 及以上。
"""
import base64
import calendar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

FETCHER_PORT = 9300
FETCHER_DIR = "/data/pd-diag-new/fetcher"
PLUGIN = "grafana-clickhouse-datasource"
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
STATUSES = ("succeeded", "backend_failure", "unknown_result", "exception")
MG = "associated_stages.backend_mooncake_get.duration_ns"
CODES = ("start_load_kv", "start_load_kv.submit", "start_load_kv.wait_for_transfer")
COLS = ("p_start_load_kv_ms", "p_start_load_kv_submit_ms", "p_start_load_kv_wait_for_transfer_ms")
P_TABLES = ("P 侧分段时延分布", "P 侧分段明细")


class Out:
    def __init__(self):
        self.bad = self.good = 0

    def check(self, cond, good, bad):
        if cond:
            self.good += 1
            print("通过    " + good, flush=True)
        else:
            self.bad += 1
            print("不通过：" + bad, flush=True)
        return cond

    def info(self, text):
        print("信息    " + text, flush=True)

    def finish(self, layer):
        if self.bad:
            print("RESULT: 不通过 %d 项，通过 %d 项（%s）" % (self.bad, self.good, layer))
            return 1
        print("RESULT: OK（%d 项通过，%s）" % (self.good, layer))
        return 0


def run(args, timeout=120):
    try:
        p = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 124, "", "超时（%d 秒）" % timeout
    except OSError as e:
        return 127, "", str(e)


def last(text):
    ls = [x for x in (text or "").splitlines() if x.strip()]
    return ls[-1].strip() if ls else ""


def iso_epoch(s):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?", s or "")
    if not m:
        return None
    t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")) + float(m.group(2) or 0)
    z = m.group(3) or "Z"
    if z != "Z":
        t -= (1 if z[0] == "+" else -1) * (int(z[1:3]) * 3600 + int(z[-2:]) * 60)
    return t


def dig(d, path):
    for k in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


# ---- node: the P instances' records ----------------------------------------------------------------------------------
def ports_of(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def load_conf(path):
    conf, nodes = {}, []
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.split("#", 1)[0].strip()
            if ln.startswith("node "):
                x = ln.split()
                if len(x) == 6 and x[2] in ("P", "D"):
                    nodes.append({"addr": x[1], "side": x[2], "container": x[3], "ports": ports_of(x[5])})
            elif "=" in ln:
                k, _, v = ln.partition("=")
                conf[k.strip()] = v.strip().strip('"').strip("'")
    conf["FETCHER_CONTAINER"] = conf.get("FETCHER_CONTAINER") or conf.get("PROXY_CONTAINER", "")
    conf["nodes"] = nodes
    return conf


def read_lines(url, after, max_bytes, timeout=10):
    """GET <url>/pd_diag/v1/lines: (status, headers with lower-case names, body); one retry after 1 s on 429 (the
    interface serves two reads at a time; the fetcher holds one of them)."""
    q = urllib.parse.urlencode({"after": after, "max_bytes": max_bytes})
    for k in range(2):
        try:
            with urllib.request.urlopen("%s/pd_diag/v1/lines?%s" % (url, q), timeout=timeout) as r:
                return r.status, {a.lower(): b for a, b in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429 and k == 0:
                time.sleep(1)
                continue
            return e.code, {}, b""
        except (urllib.error.URLError, OSError) as e:
            return 0, {}, str(e).encode("utf-8")
    return 0, {}, b""


def recent_records(url, since):
    """The instance's records newer than `since`, read from the newest end: (status, [(role, record)], why)."""
    code, h, b = read_lines(url, 0, 1)
    if code != 200:
        return code, [], (b.decode("utf-8", "replace")[:100] if code == 0 else "返回 %s" % code)
    head, first = int(h.get("x-pd-head-seq") or 0), int(h.get("x-pd-first-seq") or 1)
    back = 2000
    while True:
        after = max(first - 1, head - back)
        lines, cur = [], after
        for _ in range(64):
            code, h2, body = read_lines(url, cur, 4 << 20)
            if code != 200:
                return code, [], "读取失败，返回 %s" % code
            chunk = body.decode("utf-8", "replace").splitlines()
            lines += chunk
            nxt = int(h2.get("x-pd-last-seq") or cur)
            if not chunk or nxt >= head or nxt == cur:
                break
            cur = nxt
        recs, oldest = [], None
        for x in lines:
            parts = x.split("\t", 2)
            if len(parts) != 3:
                continue
            t = iso_epoch(parts[2].split(" ", 1)[0])
            oldest = t if oldest is None or (t is not None and t < oldest) else oldest
            if t is None or t < since or "[PD_DIAG] " not in parts[2]:
                continue
            try:
                recs.append((parts[1], json.loads(parts[2].split("[PD_DIAG] ", 1)[1])))
            except ValueError:
                continue
        if after <= first - 1 or (oldest is not None and oldest < since) or back >= 256000:
            return 200, recs, ""
        back *= 4


def cmd_node(o, conf_path, addr, minutes):
    if not os.path.isfile(conf_path):
        o.check(False, "", "没有集群配置文件 %s" % conf_path)
        return "P 机器"
    conf = load_conf(conf_path)
    here = [n for n in conf["nodes"] if n["addr"] == addr and n["side"] == "P"]
    if not here:
        o.check(False, "", "配置文件 %s 中没有地址为 %s 的 P 机器" % (conf_path, addr))
        return "P 机器"
    since = time.time() - minutes * 60
    dead, ops, keys = [], {}, {}
    load = with_mg = with_get = 0
    for n in here:
        for p in n["ports"]:
            code, recs, why = recent_records("http://%s:%d" % (addr, p), since)
            if code != 200:
                dead.append("端口 %d：%s" % (p, why))
                continue
            for role, r in recs:
                if r.get("event") != "pool_task" or r.get("scope") != "task":
                    continue
                k = "%s/%s" % (r.get("operation"), r.get("status"))
                ops[k] = ops.get(k, 0) + 1
                if r.get("operation") == "load" and r.get("status") in STATUSES:
                    load += 1
                    with_mg += is_int(dig(r, MG))
                    with_get += is_int(dig(r, "associated_stages.backend_get.duration_ns"))
                    for s in (r.get("associated_stages") or {}):
                        keys[s] = keys.get(s, 0) + 1
            sc = [r for role, r in recs if r.get("event") == "pd_filter_selfcheck"]
            levels = sorted({str(r.get("diag_level")) for r in sc})
            versions = sorted({str(r.get("config_version")) for r in sc})
            o.info("端口 %d：最近 %d 分钟日志过滤器自检记录 %d 条，段定义版本 %s，诊断级别 %s" % (
                p, minutes, len(sc), "、".join(versions) or "无", "、".join(levels) or "无"))
    k = sum(len(n["ports"]) for n in here)
    o.check(not dead, "本机 %d 个 P 实例的诊断记录接口都应答" % k, "这些 P 实例的诊断记录接口没有应答：%s" % "、".join(dead[:8]))
    o.info("最近 %d 分钟的缓存池任务记录 pool_task（操作/终态 条数）：%s" % (
        minutes, "，".join("%s %d" % kv for kv in sorted(ops.items())) or "无"))
    submits = sum(v for x, v in ops.items() if x.startswith("load_submit/"))
    if submits and not load:
        o.check(False, "", "最近 %d 分钟有 %d 条异步加载的提交记录 pool_task[operation=load_submit]，没有后台读取线程的读取任务记录 "
                "pool_task[operation=load]（终态 %s）：P 为异步加载，读取任务记录没有到达诊断记录接口" % (
                    minutes, submits, "、".join(STATUSES)))
        return "P 机器：异步加载，缺读取任务记录"
    if not o.check(load > 0, "最近 %d 分钟有 %d 条缓存池读取任务记录 pool_task[operation=load]（终态 %s）" % (
            minutes, load, "、".join(STATUSES)),
            "最近 %d 分钟没有缓存池读取任务记录 pool_task[operation=load]（终态 %s）：这段时间 P 没有从缓存池读取 KV，"
            "start_load_kv、submit、wait_for_transfer 都为空属正常" % (minutes, "、".join(STATUSES))):
        return "P 机器：没有缓存池读取任务"
    o.info("读取任务记录中 associated_stages 的各项（项名 条数）：%s" % "，".join("%s %d" % kv for kv in sorted(keys.items())))
    o.check(with_mg == load, "%d 条读取任务记录都带 Mooncake 读取调用的时长 %s" % (load, MG),
            "%d 条读取任务记录中 %d 条带 %s，%d 条带 backend_get：诊断补丁的 Mooncake 读取调用计时没有记入读取任务" % (
                load, with_mg, MG, with_get))
    return "P 机器：读取任务记录" + ("带 wait_for_transfer 的来源" if with_mg == load else "缺 wait_for_transfer 的来源")


# ---- fetcher: the segment definition and the request documents ---------------------------------------------------------
# Runs inside the proxy container (python3 -I -S -B -c FETCHER_PROBE <minutes> <port> <dir>); prints one JSON line.
FETCHER_PROBE = r'''
import calendar, json, re, sys, time, urllib.request
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
minutes = float(sys.argv[1]); since = time.time() - minutes * 60
base = "http://127.0.0.1:%d/pd_diag/v1/" % int(sys.argv[2])
codes = ("start_load_kv", "start_load_kv.submit", "start_load_kv.wait_for_transfer")
def get(p):
    with urllib.request.urlopen(base + p, timeout=20) as r:
        return r.read(), r.headers
def ep(t):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", t or "")
    return calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")) + float(m.group(2) or 0) if m else None
def dig(d, path):
    for k in path.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d
out = {}
try:
    s = json.loads(get("status")[0]); c = json.loads(get("contract")[0])
except Exception as e:
    print(json.dumps({"error": str(e)[:200]})); sys.exit(0)
paths = {x["code"]: x.get("doc_path") for x in c.get("segments", []) if x.get("side") == "p" and x.get("code") in codes}
out.update(config_version=s.get("config_version"), paths=paths)
try:
    seg = json.load(open(sys.argv[3] + "/segments.json", encoding="utf-8"))
    def find(nodes, want):
        for n in nodes or []:
            if isinstance(n, dict):
                if n.get("id") == want:
                    return n
                r = find(n.get("children"), want)
                if r:
                    return r
    side = seg.get("sides", {}).get("prefill", {})
    lk = None
    for v in side.values():
        if isinstance(v, list):
            lk = lk or find(v, "start_load_kv")
    wt = find((lk or {}).get("children"), "wait_for_transfer")
    out["file_config_id"] = seg.get("config_id")
    out["wait_src"] = sorted({x.get("field") for x in (wt or {}).get("src") or []})
except Exception as e:
    out["file_error"] = str(e)[:200]
head, oldest, back = int(s.get("head_seq") or 0), int(s.get("oldest_seq") or 0), 2000
while True:
    after = max(oldest - 1, head - back); cur, docs = after, []
    for _ in range(256):
        body, h = get("docs?after=%d&max_bytes=4194304" % cur)
        rows = body.splitlines()
        docs += [json.loads(x) for x in rows if x.strip()]
        nxt = int(h.get("X-PD-Last-Seq") or cur)
        if not rows or nxt >= head or nxt == cur:
            break
        cur = nxt
    req = [d for d in docs if str(d.get("schema", "")).startswith("vllm_pd.request.")]
    first = min([ep(d.get("ts")) or 0 for d in req] or [0])
    if after <= oldest - 1 or first < since or back >= 1024000:
        break
    back *= 4
rec = [d for d in req if (ep(d.get("ts")) or 0) >= since]
out["docs"] = len(rec)
out["have"] = {k: sum(1 for d in rec if isinstance(dig(d, p or "-"), (int, float))) for k, p in paths.items()}
print(json.dumps(out))
'''


def cmd_fetcher(o, conf_path, minutes):
    if not os.path.isfile(conf_path):
        o.check(False, "", "没有集群配置文件 %s" % conf_path)
        return "采集进程"
    pc = load_conf(conf_path)["FETCHER_CONTAINER"]
    rc, out, err = run(["docker", "exec", pc, "python3", "-I", "-S", "-B", "-c", FETCHER_PROBE, str(minutes),
                        str(FETCHER_PORT), FETCHER_DIR], timeout=180)
    try:
        s = json.loads(last(out))
    except ValueError:
        s = {"error": last(err or out)[:200] or "退出码 %d" % rc}
    if "error" in s:
        o.check(False, "", "proxy 容器 %s 中读不到采集进程（127.0.0.1:%d）：%s" % (pc, FETCHER_PORT, s["error"]))
        return "采集进程"
    o.info("采集进程的段定义版本 %s；%s/segments.json 的 config_id %s" % (
        s.get("config_version"), FETCHER_DIR, s.get("file_config_id") or s.get("file_error")))
    src = s.get("wait_src") or []
    o.check(src == [MG], "采集进程的段定义中 P 侧 wait_for_transfer 的取值规则为 %s" % MG,
            "采集进程的段定义中 P 侧 wait_for_transfer 的取值规则为 %s（应为 %s）：采集进程用的不是 v4.2.1 起的段定义" % (
                "、".join(map(str, src)) or "空", MG))
    have = s.get("have") or {}
    o.info("最近 %d 分钟请求文档 %d 份；P 侧有值的份数：start_load_kv %s，submit %s，wait_for_transfer %s" % (
        minutes, s.get("docs", 0), have.get(CODES[0], 0), have.get(CODES[1], 0), have.get(CODES[2], 0)))
    lk, wt = have.get(CODES[0], 0), have.get(CODES[2], 0)
    if not o.check(s.get("docs", 0) > 0 and lk > 0, "最近 %d 分钟有 %d 份请求文档的 P 侧 start_load_kv 有值" % (minutes, lk),
                   "最近 %d 分钟 %d 份请求文档中 P 侧 start_load_kv 都没有值：这段时间 P 没有从缓存池读取 KV，"
                   "或读取任务记录没有到达采集进程（在 P 机器上执行 node 子命令核对）" % (minutes, s.get("docs", 0))):
        return "采集进程：请求文档中没有 start_load_kv"
    o.check(wt == lk, "P 侧 start_load_kv 有值的 %d 份请求文档中 wait_for_transfer 都有值" % lk,
            "P 侧 start_load_kv 有值的 %d 份请求文档中 wait_for_transfer 有值的只有 %d 份" % (lk, wt))
    return "采集进程：请求文档" + ("有 wait_for_transfer" if wt == lk else "缺 wait_for_transfer")


# ---- monitor: ClickHouse and the board ---------------------------------------------------------------------------------
def env_file(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for x in f:
            x = x.strip()
            if "=" in x and not x.startswith("#"):
                k, v = x.split("=", 1)
                out[k.strip()] = v.strip().strip("'").strip('"')
    return out


def credentials():
    vals = {k: os.environ.get(k, "") for k in GRAFANA_KEYS}
    if vals["GRAFANA_URL"] and (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        return vals
    path = os.environ.get("VLLM_PD_GRAFANA_ENV") or CREDENTIALS_FILE
    if not os.path.isfile(path):
        return None
    script = 'set -a; . "$1" >/dev/null 2>&1; shift; for k in "$@"; do printf "%s=%s\\0" "$k" "${!k}"; done'
    _, out, _ = run(["bash", "-c", script, "_", path] + list(GRAFANA_KEYS), timeout=30)
    for item in out.split("\0"):
        if "=" in item:
            k, v = item.split("=", 1)
            vals[k] = vals.get(k) or v
    return vals


class Grafana:
    def __init__(self, v):
        self.url = v["GRAFANA_URL"].rstrip("/")
        if v.get("GRAFANA_TOKEN"):
            self.auth = "Bearer " + v["GRAFANA_TOKEN"]
        else:
            raw = "%s:%s" % (v.get("GRAFANA_USER") or "admin", v.get("GRAFANA_PASSWORD") or "")
            self.auth = "Basic " + base64.b64encode(raw.encode("utf-8")).decode("ascii")

    def call(self, method, path, data=None):
        req = urllib.request.Request(self.url + path, method=method,
                                     data=None if data is None else json.dumps(data).encode("utf-8"),
                                     headers={"Authorization": self.auth, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"null")
            except ValueError:
                return e.code, None
        except (urllib.error.URLError, OSError, ValueError) as e:
            return 0, {"message": str(e)}

    def query(self, ds_uid, sql, minutes):
        now = int(time.time() * 1000)
        q = {"refId": "A", "datasource": {"type": PLUGIN, "uid": ds_uid}, "rawSql": sql, "format": 1,
             "queryType": "table", "editorType": "sql"}
        code, r = self.call("POST", "/api/ds/query", {"queries": [q], "from": str(now - minutes * 60000), "to": str(now)})
        res = ((r or {}).get("results") or {}).get("A") or {}
        err = res.get("error") or (None if code == 200 else (r or {}).get("message") or code)
        for fr in res.get("frames") or []:
            return err, (fr.get("data") or {}).get("values") or []
        return err, []


def cmd_monitor(o, prj, cluster, minutes):
    cdir = os.path.join(os.path.abspath(prj), "clusters", cluster)
    if not os.path.isfile(os.path.join(cdir, "grafana.env")):
        o.check(False, "", "%s 中没有集群 %s 的文件" % (prj, cluster))
        return "监控机"
    v = credentials()
    if not v or not v.get("GRAFANA_URL"):
        o.check(False, "", "没有 Grafana 账号：凭据文件 %s 不存在，环境变量 GRAFANA_URL 等也未设置" % CREDENTIALS_FILE)
        return "监控机"
    g = Grafana(v)
    e = env_file(os.path.join(cdir, "grafana.env"))
    ds, uid = e.get("GRAFANA_DS_UID"), e.get("GRAFANA_BOARD_UID")
    err, cols = g.query(ds, "SELECT config_version FROM vllm_pd.status_doc WHERE scope = 'fetcher' AND config_version != '' "
                            "ORDER BY ts DESC LIMIT 1", minutes)
    cv = str(cols[0][0]) if not err and cols and cols[0] else ""
    err, cols = g.query(ds, "SELECT code, has_src, column_name FROM vllm_pd.segment_def FINAL WHERE config_version = '%s' "
                            "AND side = 'p' AND code LIKE 'start_load_kv%%' ORDER BY ord" % cv.replace("'", ""), minutes)
    rows = dict((str(c), (int(h), str(n))) for c, h, n in zip(*cols)) if not err and len(cols) == 3 else {}
    o.check(rows.get(CODES[2], (0, ""))[0] == 1,
            "ClickHouse 段定义表：采集进程当前的段定义 %s 中 P 侧 wait_for_transfer 有取值规则" % cv,
            "ClickHouse 段定义表：%s" % (str(err)[:150] if err else "段定义 %s 中 P 侧 wait_for_transfer %s" % (
                cv or "（状态文档中没有采集进程的段定义版本）", "没有取值规则" if CODES[2] in rows else "不存在")))
    err, cols = g.query(ds, "SELECT count(), %s FROM vllm_pd.request_doc WHERE ts >= now() - INTERVAL %d MINUTE" % (
        ", ".join("countIf(%s IS NOT NULL)" % c for c in COLS), minutes), minutes)
    c = [int((x or [0])[0] or 0) for x in cols] if not err and len(cols) == 4 else [0, 0, 0, 0]
    o.info("ClickHouse 请求文档：最近 %d 分钟 %d 份；P 侧有值的份数：start_load_kv %d，submit %d，wait_for_transfer %d" % (
        minutes, c[0], c[1], c[2], c[3]))
    o.check(not err and c[1] > 0 and c[3] == c[1],
            "ClickHouse 请求文档：P 侧 start_load_kv 有值的 %d 份中 wait_for_transfer 都有值" % c[1],
            "ClickHouse 请求文档：%s" % (str(err)[:150] if err else "最近 %d 分钟 P 侧 start_load_kv 有值 %d 份，wait_for_transfer 有值 %d 份" % (
                minutes, c[1], c[3])))
    code, b = g.call("GET", "/api/dashboards/uid/%s" % uid)
    if code != 200:
        o.check(False, "", "Grafana 中没有看板 %s（返回码 %s）" % (uid, code))
        return "监控机"
    panels = []
    for x in b["dashboard"].get("panels") or []:
        panels += [x] + (x.get("panels") or [])
    for title in P_TABLES:
        sql = " ".join(t.get("rawSql") or "" for p in panels if p.get("title") == title for t in p.get("targets") or [])
        o.check(COLS[2] in sql, "看板「%s」的查询引用列 %s" % (title, COLS[2]),
                "看板「%s」的查询%s：看板是按 wait_for_transfer 没有取值规则的段定义生成的" % (
                    title, "不存在" if not sql else "没有引用列 %s" % COLS[2]))
    lk, wt = c[1], c[3]
    return "监控机：" + ("ClickHouse 和看板都有 wait_for_transfer" if lk and wt == lk and o.bad == 0 else "见不通过的各项")


def main():
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        print("请用 python3 -I -S -B 执行")
        return 2
    a = sys.argv[1:]

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1] if i + 1 < len(a) else None
            del a[i:i + 2]
            return v
        return default

    try:
        minutes = int(opt("--minutes", "30"))
    except ValueError:
        print("--minutes 应为整数")
        return 2
    node = opt("--node")
    o = Out()
    if a[:1] == ["node"] and len(a) == 2 and node:
        layer = cmd_node(o, a[1], node, minutes)
    elif a[:1] == ["fetcher"] and len(a) == 2:
        layer = cmd_fetcher(o, a[1], minutes)
    elif a[:1] == ["monitor"] and len(a) == 3:
        layer = cmd_monitor(o, a[1], a[2], minutes)
    else:
        print(__doc__.split("\n\n")[1])
        return 2
    return o.finish(layer)


if __name__ == "__main__":
    sys.exit(main())
