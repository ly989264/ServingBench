#!/usr/bin/env python3
"""面板二功能测试（v4.2.1 起）：部署或上线完成后，确认面板二整条链路工作正常。

  python3 -I -S -B panel2_functest.py send <服务入口> [--count 20]
      在 proxy 所在机器上执行：向集群的服务入口（http://<地址>:<端口>）依次发送固定数量的请求（缺省 20 个）。
      唯一会产生业务请求的子命令；不写文件。
  python3 -I -S -B panel2_functest.py node <集群配置文件> --node <本机地址> [--minutes 15]
      在集群每台机器上执行（只读）：本机各实例的诊断记录接口应答，最近 N 分钟的诊断记录为新格式（含入队等待所需的两个时刻）；
      proxy 所在机器另核对采集进程的段定义、请求文档和请求摘要日志。
  python3 -I -S -B panel2_functest.py monitor <项目目录> <集群> [--minutes 15]
      在监控机上执行（只读）：入库进程的状态，ClickHouse 中最近 N 分钟的请求文档和各段的值，看板全部查询，
      「P 侧分段时延分布」「D 侧分段时延分布」中第 1 级各段（含入队等待 enqueue_wait）有值。

每项打印一行「通过」或「不通过：原因」，最后一行为 RESULT。node、monitor 在数据未到齐时每 10 秒重查一次，最多等 2 分钟。
只读、零影响：不写文件，不启动、停止或重启任何容器和进程，不发信号；node 直连读取实例的诊断记录接口（与采集进程相同的只读接口，
不经宿主机上设置的 HTTP 代理），
proxy 所在机器上经 docker exec 在 proxy 容器中运行只读的 Python 代码；monitor 经 Grafana 执行只读查询，经 docker exec
在入库进程容器中读取它的状态接口。不打印口令。标准库，Python 3.6 及以上。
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

# Direct connections only, as the fetcher's: a forward proxy set on the host (http_proxy and the like) would answer
# for the instances, the service entry and Grafana itself (for example 403) instead of passing the request on.
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

INTERFACE = "pd_diag/v1"
FETCHER_PORT = 9300
FETCHER_DIR = "/data/pd-diag-new/fetcher"
PLUGIN = "grafana-clickhouse-datasource"
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
SEG_TABLES = (("p", "P 侧分段时延分布"), ("d", "D 侧分段时延分布"))
WAIT_S, RETRY_S = 120, 10
PROMPT = "请用三句话介绍大语言模型推理中的 prefill 和 decode 两个阶段。"
MAX_TOKENS = 32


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

    def finish(self):
        print("RESULT: %s" % ("OK（%d 项通过）" % self.good if not self.bad else "不通过 %d 项，通过 %d 项" % (self.bad, self.good)))
        return 0 if not self.bad else 1


def wait_all(collect):
    """collect() -> [(ok, good, bad)]; repeated every RETRY_S seconds for up to WAIT_S until every item passes."""
    t0 = time.time()
    while True:
        res = collect()
        if all(r[0] for r in res) or time.time() - t0 > WAIT_S:
            return res
        time.sleep(RETRY_S)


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
    """'2026-12-01T14:33:05.371Z' or '2026-12-01T22:33:05.371+08:00' -> seconds since the epoch, or None."""
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:?\d\d)?", s or "")
    if not m:
        return None
    t = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S")) + float(m.group(2) or 0)
    z = m.group(3) or "Z"
    if z != "Z":
        sign = 1 if z[0] == "+" else -1
        t -= sign * (int(z[1:3]) * 3600 + int(z[-2:]) * 60)
    return t


# ---- send ------------------------------------------------------------------------------------------------------------
def http_json(url, data=None, timeout=10):
    req = urllib.request.Request(url, data=None if data is None else json.dumps(data).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="GET" if data is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read() or b"null")


def cmd_send(o, entry, count, model):
    entry = entry.rstrip("/")
    if not re.match(r"^http://[^/]+:\d+$", entry):
        o.check(False, "", "服务入口应写成 http://<地址>:<端口>，现为 %s" % entry)
        return
    if not model:
        why = "返回中没有模型"
        try:
            _, m = http_json(entry + "/v1/models")
            model = ((m or {}).get("data") or [{}])[0].get("id")
        except (urllib.error.URLError, OSError, ValueError, IndexError, AttributeError) as e:
            why = str(e)[:100]
        if not o.check(bool(model), "服务入口 %s 应答，模型名 %s" % (entry, model),
                       "从 %s/v1/models 取不到模型名（%s）：确认服务入口的地址和端口，或用 --model 写明模型名" % (entry, why)):
            return
    print("开始发送：%s UTC，%d 个请求，每个最多输出 %d 个 token" % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), count, MAX_TOKENS), flush=True)
    ok, errs, secs = 0, [], []
    for i in range(1, count + 1):
        t = time.time()
        try:
            code, r = http_json(entry + "/v1/completions", {"model": model, "prompt": PROMPT, "max_tokens": MAX_TOKENS,
                                                             "temperature": 0, "stream": False}, timeout=300)
            if code == 200 and (r or {}).get("choices"):
                ok += 1
                secs.append(time.time() - t)
            else:
                errs.append("第 %d 个返回 %s" % (i, code))
        except urllib.error.HTTPError as e:
            errs.append("第 %d 个返回 %s" % (i, e.code))
        except (urllib.error.URLError, OSError, ValueError) as e:
            errs.append("第 %d 个：%s" % (i, str(e)[:80]))
    o.check(ok == count, "%d 个请求都返回 200，平均耗时 %.1f 秒" % (count, sum(secs) / len(secs) if secs else 0),
            "%d 个请求中 %d 个成功：%s" % (count, ok, "；".join(errs[:5])))
    print("发送结束：%s UTC" % time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), flush=True)


# ---- node ------------------------------------------------------------------------------------------------------------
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
    conf["FETCHER_MACHINE"] = conf.get("FETCHER_MACHINE") or conf.get("PROXY_MACHINE", "")
    conf["FETCHER_CONTAINER"] = conf.get("FETCHER_CONTAINER") or conf.get("PROXY_CONTAINER", "")
    conf["nodes"] = nodes
    return conf


def instance_names(conf):
    """(address, port) -> instance name, numbered as the fetcher numbers them: P0, P1, … and D0, D1, …"""
    out = {}
    for side in ("P", "D"):
        k = 0
        for n in conf["nodes"]:
            if n["side"] == side:
                for p in n["ports"]:
                    out[(n["addr"], p)] = "%s%d" % (side, k)
                    k += 1
    return out


def read_lines(url, after, max_bytes, timeout=10):
    """GET <url>/pd_diag/v1/lines; (status, headers with lower-case names, body). One retry after 1 s when the instance
    is busy (429). vLLM's API server sends the header names in lower case (x-pd-run)."""
    q = urllib.parse.urlencode({"after": after, "max_bytes": max_bytes})
    for k in range(2):
        try:
            with urllib.request.urlopen("%s/pd_diag/v1/lines?%s" % (url, q), timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            if e.code == 429 and k == 0:
                time.sleep(1)
                continue
            return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, b""
        except (urllib.error.URLError, OSError) as e:
            return 0, {}, str(e).encode("utf-8")
    return 0, {}, b""


def recent_records(url, since):
    """The instance's record lines newer than `since`, read from the newest end. (status, run, [records], why)."""
    code, h, b = read_lines(url, 0, 1)
    if code == 200 and not h.get("x-pd-run"):
        return 0, None, [], "应答中没有 x-pd-run 响应头"
    if code != 200:
        return code, None, [], (b.decode("utf-8", "replace")[:100] if code == 0 else "返回 %s" % code)
    head, first = int(h.get("x-pd-head-seq") or 0), int(h.get("x-pd-first-seq") or 1)
    recs, back = [], 2000
    while True:
        after = max(first - 1, head - back)
        lines, cur = [], after
        for _ in range(64):
            code, h2, body = read_lines(url, cur, 4 << 20)
            if code != 200:
                return code, h.get("x-pd-run"), [], "读取失败，返回 %s" % code
            chunk = body.decode("utf-8", "replace").splitlines()
            lines += chunk
            last_seq = int(h2.get("x-pd-last-seq") or cur)
            if not chunk or last_seq >= head or last_seq == cur:
                break
            cur = last_seq
        recs = []
        oldest = None
        for x in lines:
            parts = x.split("\t", 2)
            if len(parts) != 3:
                continue
            t = iso_epoch(parts[2].split(" ", 1)[0])
            oldest = t if oldest is None or (t is not None and t < oldest) else oldest
            if t is None or t < since or "[PD_DIAG] " not in parts[2]:
                continue
            try:
                recs.append(json.loads(parts[2].split("[PD_DIAG] ", 1)[1]))
            except ValueError:
                continue
        if after <= first - 1 or (oldest is not None and oldest < since) or back >= 256000:
            return 200, h.get("x-pd-run"), recs, ""
        back *= 4


def dig(d, path):
    for k in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def node_checks(conf, addr, minutes):
    res = []
    names = instance_names(conf)
    since = time.time() - minutes * 60
    for n in [x for x in conf["nodes"] if x["addr"] == addr]:
        dead, totals, with_req = [], {"sub": 0, "sub_ok": 0, "core": 0, "core_ok": 0, "http": 0}, []
        for p in n["ports"]:
            name = names[(n["addr"], p)]
            code, runid, recs, why = recent_records("http://%s:%d" % (addr, p), since)
            if code != 200:
                dead.append("%s（端口 %d：%s）" % (name, p, why))
                continue
            sub = [r for r in recs if r.get("event") == "api_summary" and r.get("scope") == "engine_submission"]
            core = [r for r in recs if r.get("event") == "core_summary" and r.get("scope") == "request"]
            http = [r for r in recs if r.get("event") == "api_summary" and r.get("scope") == "http"]
            totals["sub"] += len(sub)
            totals["sub_ok"] += sum(1 for r in sub if isinstance(dig(r, "stages.add_request.end_ns"), int))
            totals["core"] += len(core)
            totals["core_ok"] += sum(1 for r in core if isinstance(dig(r, "stages.queue.start_ns"), int))
            totals["http"] += len(http)
            if http:
                with_req.append(name)
        k = len(n["ports"])
        res.append((not dead, "%s 机器 %d 个实例的诊断记录接口都应答（补丁已在运行的 vLLM 中生效）" % (n["side"], k),
                    "%s 机器 %d 个实例中 %d 个的诊断记录接口没有应答：%s" % (
                        n["side"], k, len(dead), "、".join(dead[:16]) + ("等 %d 个" % len(dead) if len(dead) > 16 else ""))))
        t = totals
        good = t["http"] > 0 and t["sub"] > 0 and t["core"] > 0 and t["sub_ok"] == t["sub"] and t["core_ok"] == t["core"]
        if t["http"] == 0:
            why = "最近 %d 分钟本机各实例没有请求的诊断记录：先执行 send 发送请求" % minutes
        else:
            why = "诊断记录不是新格式：api_summary[engine_submission] %d 条中 %d 条有 stages.add_request.end_ns，" \
                  "core_summary[request] %d 条中 %d 条有 stages.queue.start_ns" % (t["sub"], t["sub_ok"], t["core"], t["core_ok"])
        res.append((good, "%s 机器最近 %d 分钟的诊断记录为新格式：api_summary[http] %d 条；入队等待所需的 api_summary[engine_submission] "
                    "%d 条、core_summary[request] %d 条都带时刻；有请求的实例 %s" % (
                        n["side"], minutes, t["http"], t["sub"], t["core"], "、".join(with_req[:8]) + ("等 %d 个" % len(with_req) if len(with_req) > 8 else "")),
                    "%s 机器：%s" % (n["side"], why)))
    return res


# Runs inside the proxy container (python3 -I -S -B -c FETCHER_PROBE <minutes>): reads the fetcher's three endpoints
# on 127.0.0.1 and the newest request summary log file; prints one JSON line. Read only.
FETCHER_PROBE = r'''
import calendar, glob, json, os, re, sys, time, urllib.request
minutes = float(sys.argv[1]); since = time.time() - minutes * 60
base = "http://127.0.0.1:%d/pd_diag/v1/" % int(sys.argv[2])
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
inst = [x for x in s.get("sources", []) if x.get("kind") == "instance"]
f = s.get("fetcher") or {}
enq = {x["side"]: x["doc_path"] for x in c.get("segments", []) if x.get("code") == "enqueue_wait"}
out.update(interface=s.get("interface"), config_version=s.get("config_version"), contract_version=c.get("config_version"),
           instances=len(inst), late=[x["name"] for x in inst if x.get("last_ok_seconds") is None or x["last_ok_seconds"] > 10],
           log_write_errors=f.get("log_write_errors"), enqueue=sorted(enq))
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
closed = {}
for d in rec:
    closed[d.get("closed")] = closed.get(d.get("closed"), 0) + 1
out.update(docs=len(rec), closed=closed,
           p_enq=sum(1 for d in rec if isinstance(dig(d, enq.get("p", "-")), (int, float))),
           d_enq=sum(1 for d in rec if isinstance(dig(d, enq.get("d", "-")), (int, float))))
files = sorted(glob.glob(sys.argv[3] + "/summary/summary.*.log"), key=os.path.getmtime)
out["summary_file"] = os.path.basename(files[-1]) if files else None
if files:
    with open(files[-1], "rb") as fh:
        fh.seek(max(0, os.path.getsize(files[-1]) - (16 << 20)))
        text = fh.read().decode("utf-8", "replace").splitlines()
    hdr = [x for x in text if x.startswith("# pd_fetcher summary ")]
    m = re.search(r" segments=(\S+)", hdr[-1]) if hdr else None
    out["summary_version"] = m.group(1) if m else None
    lines = [x for x in text if not x.startswith("#") and (ep(x.split(" ", 1)[0]) or 0) >= since]
    num = r"enqueue_wait=-?\d"
    out["summary_lines"] = len(lines)
    out["summary_p_enq"] = sum(1 for x in lines if re.search(num, x.split(" [P] ", 1)[-1].split(" [D] ", 1)[0]) and " [P] " in x)
    out["summary_d_enq"] = sum(1 for x in lines if " [D] " in x and re.search(num, x.split(" [D] ", 1)[1].split(" [TPOT", 1)[0]))
print(json.dumps(out))
'''


def fetcher_checks(conf, minutes):
    pc = conf["FETCHER_CONTAINER"]
    rc, out, err = run(["docker", "exec", pc, "python3", "-I", "-S", "-B", "-c", FETCHER_PROBE, str(minutes),
                        str(FETCHER_PORT), FETCHER_DIR], timeout=120)
    try:
        s = json.loads(last(out))
    except ValueError:
        s = {"error": last(err or out)[:200] or "退出码 %d" % rc}
    if "error" in s:
        return [(False, "", "proxy 容器 %s 中读不到采集进程（127.0.0.1:%d）：%s" % (pc, FETCHER_PORT, s["error"]))]
    res = []
    res.append((s.get("interface") == INTERFACE and not s.get("late"),
                "采集进程：接口 %s，%d 个实例最近一次读取都在 10 秒内" % (s.get("interface"), s.get("instances")),
                "采集进程：接口 %s，这些实例超过 10 秒没有读到：%s" % (s.get("interface"), "、".join((s.get("late") or [])[:8]))))
    res.append((s.get("enqueue") == ["d", "p"] and s.get("contract_version") == s.get("config_version"),
                "段定义 %s：P、D 两侧都有入队等待（enqueue_wait）段" % s.get("config_version"),
                "段定义 %s：有入队等待段的一侧为 %s（应为 P、D 两侧）" % (s.get("config_version"), "、".join(s.get("enqueue") or []) or "无")))
    cl = "，".join("%s %d" % (k, v) for k, v in sorted((s.get("closed") or {}).items(), key=lambda x: str(x[0])))
    res.append((s.get("docs", 0) > 0 and s.get("p_enq", 0) > 0 and s.get("d_enq", 0) > 0,
                "请求文档：最近 %d 分钟 %d 份（%s），P 侧入队等待有值 %d 份，D 侧 %d 份" % (minutes, s["docs"], cl, s["p_enq"], s["d_enq"]),
                "请求文档：最近 %d 分钟 %d 份%s，P 侧入队等待有值 %d 份，D 侧 %d 份%s" % (
                    minutes, s.get("docs", 0), "（%s）" % cl if cl else "", s.get("p_enq", 0), s.get("d_enq", 0),
                    "：先执行 send 发送请求，约 1 分钟后再执行本命令" if not s.get("docs") else "")))
    res.append((s.get("summary_file") and s.get("summary_version") == s.get("config_version") and s.get("summary_lines", 0) > 0
                and s.get("summary_p_enq", 0) > 0 and s.get("summary_d_enq", 0) > 0 and s.get("log_write_errors") == 0,
                "请求摘要日志 %s：段定义版本与采集进程相同，最近 %d 分钟 %d 行，[P] 带 enqueue_wait 数值 %d 行，[D] %d 行，写入失败 0 次" % (
                    s.get("summary_file"), minutes, s.get("summary_lines", 0), s.get("summary_p_enq", 0), s.get("summary_d_enq", 0)),
                "请求摘要日志 %s：段定义版本 %s（采集进程为 %s），最近 %d 分钟 %s 行，[P] 带 enqueue_wait 数值 %s 行，[D] %s 行，写入失败 %s 次" % (
                    s.get("summary_file") or "（%s/summary/ 中没有文件）" % FETCHER_DIR, s.get("summary_version"), s.get("config_version"),
                    minutes, s.get("summary_lines", 0), s.get("summary_p_enq", 0), s.get("summary_d_enq", 0), s.get("log_write_errors"))))
    return res


def cmd_node(o, conf_path, addr, minutes):
    if not os.path.isfile(conf_path):
        o.check(False, "", "没有集群配置文件 %s（操作单中写集群配置文件的一步写的文件）" % conf_path)
        return
    conf = load_conf(conf_path)
    here = [n for n in conf["nodes"] if n["addr"] == addr]
    is_fetcher = conf["FETCHER_MACHINE"] == addr
    if not here and not is_fetcher:
        o.check(False, "", "配置文件 %s 中没有本机地址 %s" % (conf_path, addr))
        return
    for ok, good, bad in wait_all(lambda: node_checks(conf, addr, minutes) + (fetcher_checks(conf, minutes) if is_fetcher else [])):
        o.check(ok, good, bad)


# ---- monitor ---------------------------------------------------------------------------------------------------------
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

    def query(self, ds_uid, sql, minutes, ref="A"):
        """(error, column names, columns) of one SQL query through the data source."""
        now = int(time.time() * 1000)
        q = {"refId": ref, "datasource": {"type": PLUGIN, "uid": ds_uid}, "rawSql": sql, "format": 1,
             "queryType": "table", "editorType": "sql"}
        code, r = self.call("POST", "/api/ds/query", {"queries": [q], "from": str(now - minutes * 60000), "to": str(now)})
        res = ((r or {}).get("results") or {}).get(ref) or {}
        err = res.get("error") or (None if code == 200 else (r or {}).get("message") or code)
        names, cols = [], []
        for fr in res.get("frames") or []:
            names = [f.get("name") for f in (fr.get("schema") or {}).get("fields") or []]
            cols = (fr.get("data") or {}).get("values") or []
            break
        return err, names, cols


def ingest_status(container, port):
    code = "import urllib.request as u;print(u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:%s/status',timeout=5).read().decode())" % port  # direct connection, no proxy from the container's environment
    rc, out, err = run(["docker", "exec", container, "python3", "-I", "-c", code], timeout=30)
    try:
        return json.loads(last(out))
    except ValueError:
        return {"_error": last(err or out)[:150] or "退出码 %d" % rc}


def board_query(g, board, minutes):
    """Runs the board's queries with its variables at their current values, as Grafana does: (number of queries,
    [panel titles with an error], {panel title: (column names, columns)})."""
    vals, ds_uid = {}, None

    def subst(s):
        for k in sorted(vals, key=len, reverse=True):
            many = vals[k] if isinstance(vals[k], list) else [vals[k]]
            s = s.replace("${%s:singlequote}" % k, ",".join("'%s'" % x.replace("'", "\\'") for x in many))
            s = s.replace("${%s:text}" % k, ",".join(many))
            for form in ("${%s}" % k, "[[%s]]" % k, "$" + k):
                s = s.replace(form, ",".join(many))
        return s

    errs = []
    for v in (board.get("templating") or {}).get("list") or []:
        cur = v.get("current") or {}
        if v.get("type") == "datasource":
            vals[v["name"]] = ds_uid = cur.get("value")
        elif v.get("type") == "query":
            sql = v.get("query") if isinstance(v.get("query"), str) else (v.get("query") or {}).get("rawSql") or ""
            err, _, cols = g.query(subst((v.get("datasource") or {}).get("uid") or ds_uid), subst(sql), minutes, "V")
            if err:
                errs.append("看板变量 %s：%s" % (v["name"], str(err)[:120]))
            got = [str(x) for x in (cols[0] if cols else [])]
            all_ = cur.get("value") in ("$__all", ["$__all"])
            vals[v["name"]] = got if all_ else (got[:1] if v.get("multi") else (got[0] if got else ""))
        else:
            val = cur.get("value")
            if isinstance(val, list):
                val = val[0] if val else ""
            vals[v["name"]] = "" if val is None else str(val)
    panels, tables, n = [], {}, 0
    for x in board.get("panels") or []:
        panels += [x] + (x.get("panels") or [])
    for x in panels:
        for t in x.get("targets") or []:
            if not t.get("rawSql"):
                continue
            n += 1
            ds = subst(((t.get("datasource") or x.get("datasource") or {}).get("uid")) or ds_uid or "")
            err, names, cols = g.query(ds, subst(t["rawSql"]), minutes, t.get("refId", "A"))
            if err:
                errs.append("「%s」：%s" % (x.get("title"), str(err)[:120]))
            elif x.get("title") not in tables:
                tables[x.get("title")] = (names, cols)
    return n, errs, tables


def seg_rows(names, cols):
    """The rows of a segment distribution table: {(section, name): values with / requests}; section is ttft, tpot or
    background, from the table's group rows (第一步, 第二步起, 后台任务)."""
    if "阶段" not in names or "有值 / 请求" not in names:
        return None
    a, b = cols[names.index("阶段")], cols[names.index("有值 / 请求")]
    out, sec = {}, "ttft"
    for label, have in zip(a, b):
        label, have = str(label), str(have)
        if have.strip() == "-1":
            sec = "tpot" if label.startswith("第二步") else "background" if label.startswith("后台") else "ttft"
            continue
        name = re.sub(r"^[├└│\s]+", "", label)
        m = re.match(r"^(\d+)\s*/\s*(\d+)$", have)
        out.setdefault((sec, name), (int(m.group(1)), int(m.group(2))) if m else (0, 0))
    return out


def monitor_checks(p, minutes):
    res = []
    cdir = os.path.join(p["prj"], "clusters", p["cluster"])
    ingest = "%s-ingest-%s" % (p["name"], p["cluster"])
    rc, out, _ = run(["docker", "inspect", ingest, "--format", "{{.State.Status}}"])
    port = env_file(os.path.join(cdir, "clickhouse.env")).get("INGEST_STATUS_PORT") or "18191"
    st = ingest_status(ingest, port) if out.strip() == "running" else {"_error": "容器状态 %s" % (out.strip() or "不存在")}
    age = st.get("last_doc_age_seconds")
    good = "_error" not in st and st.get("fetch_failures") == 0 and not st.get("blocked") and age is not None and age <= 180
    res.append((good, "入库进程 %s：在读取采集进程，没有停止读取，最近一份文档距今 %.0f 秒，已写入请求文档 %s 份" % (
        ingest, age or 0, st.get("docs_request")),
        "入库进程 %s：%s" % (ingest, st["_error"] if "_error" in st else "连续连接采集进程失败 %s 次，停止读取的原因：%s，最近一份文档距今 %s 秒（应在 180 秒内）" % (
            st.get("fetch_failures"), st.get("blocked") or "无", age))))
    v = credentials()
    if not v or not v.get("GRAFANA_URL"):
        return res + [(False, "", "没有 Grafana 账号：凭据文件 %s 不存在，环境变量 GRAFANA_URL 等也未设置" % CREDENTIALS_FILE)]
    g = Grafana(v)
    e = env_file(os.path.join(cdir, "grafana.env"))
    ds, uid = e.get("GRAFANA_DS_UID"), e.get("GRAFANA_BOARD_UID")
    # the segment definition in use: that of the fetcher's newest status document (an instance's status documents
    # carry the instance's own configuration hash)
    err, _, cols = g.query(ds, "SELECT config_version FROM vllm_pd.status_doc WHERE scope = 'fetcher' AND config_version != '' "
                               "ORDER BY ts DESC LIMIT 1", minutes)
    cv = str(cols[0][0]) if not err and cols and cols[0] else None
    # ClickHouse, through the data source (read-only account)
    err, _, cols = g.query(ds, "SELECT code, side FROM vllm_pd.segment_def FINAL WHERE config_version = '%s' AND code = 'enqueue_wait' "
                               "ORDER BY side" % (cv or "").replace("'", ""), minutes)
    sides = [str(x) for x in (cols[1] if len(cols) > 1 else [])]
    res.append((not err and sides == ["d", "p"], "ClickHouse 段定义表：%s 中 P、D 两侧都有入队等待段" % cv,
                "ClickHouse 段定义表：%s" % (str(err)[:150] if err else "%s 中有入队等待段的一侧为 %s（应为 P、D 两侧）" % (cv, "、".join(sides) or "无"))))
    err, _, cols = g.query(ds, "SELECT count(), countIf(p_enqueue_wait_ms IS NOT NULL), countIf(d_enqueue_wait_ms IS NOT NULL), "
                               "uniqExact(route_d) FROM vllm_pd.request_doc WHERE ts >= now() - INTERVAL %d MINUTE" % minutes, minutes)
    c = [int((x or [0])[0] or 0) for x in cols] if not err and len(cols) == 4 else [0, 0, 0, 0]
    res.append((not err and c[0] > 0 and c[1] > 0 and c[2] > 0,
                "ClickHouse 请求文档：最近 %d 分钟 %d 份，P 侧入队等待有值 %d 份，D 侧 %d 份，涉及 D 实例 %d 个" % (minutes, c[0], c[1], c[2], c[3]),
                "ClickHouse 请求文档：%s" % (str(err)[:150] if err else "最近 %d 分钟 %d 份，P 侧入队等待有值 %d 份，D 侧 %d 份%s" % (
                    minutes, c[0], c[1], c[2], "：先执行 send 发送请求，约 1 分钟后再执行本命令" if not c[0] else ""))))
    err, _, cols = g.query(ds, "SELECT count() FROM vllm_pd.status_doc WHERE ts >= now() - INTERVAL 3 MINUTE", minutes)
    k = int((cols[0] or [0])[0] or 0) if not err and cols else 0
    res.append((not err and k > 0, "ClickHouse 状态文档：最近 3 分钟 %d 份" % k,
                "ClickHouse 状态文档：%s" % (str(err)[:150] if err else "最近 3 分钟没有（采集进程每分钟写一批）")))
    # the board
    code, b = g.call("GET", "/api/dashboards/uid/%s" % uid)
    if code != 200:
        return res + [(False, "", "Grafana 中没有看板 %s（返回码 %s）" % (uid, code))]
    n, errs, tables = board_query(g, b["dashboard"], minutes)
    res.append((not errs, "看板「%s」的 %d 个查询都没有报错（最近 %d 分钟）" % (b["dashboard"].get("title"), n, minutes),
                "看板的查询报错：%s" % "；".join(errs[:3])))
    err, _, cols = g.query(ds, "SELECT side, phase, label FROM vllm_pd.segment_def FINAL WHERE config_version = '%s' AND depth = 1 "
                               "AND phase IN ('ttft', 'tpot') AND optional = 0 ORDER BY side, ord" % (cv or "").replace("'", ""), minutes)
    need = {}
    if not err and len(cols) == 3:
        for side, phase, label in zip(*cols):
            need.setdefault(str(side), []).append((str(phase), re.sub(r"（[^（）]*）$", "", str(label)).strip()))
    for side, title in SEG_TABLES:
        rows = seg_rows(*tables[title]) if title in tables else None
        if rows is None or not need.get(side):
            res.append((False, "", "看板中「%s」%s" % (title, "没有结果" if rows is None else "：段定义表中没有第 1 级的段")))
            continue
        enq = rows.get(("ttft", "enqueue_wait"), (0, 0))
        res.append((enq[0] > 0, "「%s」中入队等待（enqueue_wait）有值：%d / %d" % (title, enq[0], enq[1]),
                    "「%s」中入队等待（enqueue_wait）没有值（%d / %d）" % (title, enq[0], enq[1])))
        empty = ["%s%s" % ("第二步起 " if ph == "tpot" else "", nm) for ph, nm in need[side] if rows.get((ph, nm), (0, 0))[0] == 0]
        res.append((not empty, "「%s」中第 1 级的 %d 段都有值" % (title, len(need[side])),
                    "「%s」中这些第 1 级的段没有值：%s" % (title, "、".join(empty))))
    return res


def cmd_monitor(o, prj, cluster, minutes):
    prj = os.path.abspath(prj)
    if not os.path.isfile(os.path.join(prj, "clusters", cluster, "grafana.env")):
        o.check(False, "", "%s 中没有集群 %s 的文件（部署或上线操作单中放入项目文件的一步放入）" % (prj, cluster))
        return
    p = {"prj": prj, "name": os.path.basename(prj), "cluster": cluster}
    for ok, good, bad in wait_all(lambda: monitor_checks(p, minutes)):
        o.check(ok, good, bad)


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
        minutes = int(opt("--minutes", "15"))
        count = int(opt("--count", "20"))
    except ValueError:
        print("--minutes、--count 应为整数")
        return 2
    node, model = opt("--node"), opt("--model")
    o = Out()
    if a[:1] == ["send"] and len(a) == 2 and 1 <= count <= 200:
        cmd_send(o, a[1], count, model)
    elif a[:1] == ["node"] and len(a) == 2 and node:
        cmd_node(o, a[1], node, minutes)
    elif a[:1] == ["monitor"] and len(a) == 3:
        cmd_monitor(o, a[1], a[2], minutes)
    else:
        print(__doc__.split("\n\n")[1])
        return 2
    return o.finish()


if __name__ == "__main__":
    sys.exit(main())
