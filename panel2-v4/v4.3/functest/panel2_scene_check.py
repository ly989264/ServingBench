#!/usr/bin/env python3
"""面板二 v4.3 线下场景核对（test-glm53，方案第 6 节 O1、O2、O4）。

  python3 -I -S -B panel2_scene_check.py log <v1|v2|none> <P|D> <vLLM 日志文件> [...] [--since "MM-DD HH:MM:SS"]
      在 P、D 机器上执行：vLLM 日志中的 PD_DIAG_STARTUP 启动行（模型运行器、设备计时、D 的计时阶段）与补丁的异常。
      none：还原为无补丁后，日志中没有 [PD_DIAG] 行和 PD_DIAG_STARTUP 行，本次启动已完成。
  python3 -I -S -B panel2_scene_check.py db <v1|v2> <项目目录> <集群> [--minutes 30]
      在监控机上执行：经 ClickHouse 只读用户读取采集进程与各实例的状态文档、请求文档，核对采集进程状态、
      段定义版本、设备计时（各阶段没有设备值的步不超过请求数的 1%）。

每项打印一行「通过」或「不通过：原因」，最后一行为 RESULT；退出码 0 通过，1 不通过，2 参数错误。
只读、零影响：不写文件，不发信号，不启动或停止任何进程，不执行 docker 命令；ClickHouse 只用只读用户 vllm_reader
查询，直连本机端口（不经宿主机上设置的 HTTP 代理）。不打印口令。标准库，Python 3.6 及以上。
"""
import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

RUNNER = {
    "v1": "vllm_ascend.worker.model_runner_v1.NPUModelRunner",
    "v2": "vllm_ascend.worker.v2.model_runner.NPUModelRunner",
}
D_STAGES = "forward,sampling,prepare_inputs,lm_head,draft"
# Files of the diagnostic patches' own code: a traceback through one of them, or a warning or error that names one,
# is an exception of the patch.
PATCH_FILES = re.compile(r"pd_diagnostics\.py|[/\\]pd_hooks[/\\]|pd_hooks\.|pd_device_timing\.py|recompute_diagnostics\.py|"
                         r"ascend_store[/\\]diagnostics\.py|pd_diag_logfilter\.py")
TIME = re.compile(r"\b(DEBUG|INFO|WARNING|ERROR|CRITICAL) (\d\d-\d\d \d\d:\d\d:\d\d)\b")
LEVEL_BAD = re.compile(r"\b(WARNING|ERROR|CRITICAL) \d\d-\d\d \d\d:\d\d:\d\d\b")
STARTED = "Starting vLLM server on"
STAGES = {"P": ("forward", "sampling"), "D": ("forward", "sampling", "prepare_inputs", "lm_head", "draft")}
RULES = {"forward": ("forward",), "sampling": ("sampling",), "prepare_inputs": ("prepare_inputs",),
         "lm_head": ("lm_head", "lm_head_in_sample"), "draft": ("draft",)}
MAX_MISSING_PCT = 1.0   # steps without a device value, per stage and side: at most this share of the requests
FRESH_S = 180          # the fetcher writes its status documents every 60 s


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
        print("记录    " + text, flush=True)

    def finish(self):
        print("RESULT: %s" % ("OK（%d 项通过）" % self.good if not self.bad and self.good else
                              "不通过 %d 项，通过 %d 项" % (self.bad, self.good)))
        return 0 if not self.bad and self.good else 1


# ---- log ------------------------------------------------------------------------------------------------------------
def read_log(paths, since):
    """[(file, line)] of the lines at or after `since` ("MM-DD HH:MM:SS"; a line without its own time inherits that of
    the line before it); and [(file, why)] for files that cannot be read."""
    lines, errors = [], []
    for p in paths:
        try:
            f = open(p, "rb")
        except OSError as e:
            errors.append((p, e.strerror or str(e)))
            continue
        keep = since is None
        with f:
            for raw in f:
                text = raw.decode("utf-8", "replace").rstrip("\r\n")
                if since is not None:
                    m = TIME.search(text)
                    if m:
                        keep = m.group(2) >= since
                if keep and text.strip():
                    lines.append((p, text))
    return lines, errors


def startup_lines(lines):
    """(model_runner lines, device_timing lines) as [{key: value}] parsed from 'PD_DIAG_STARTUP worker k=v k=v'."""
    runners, timings = [], []
    for _, text in lines:
        i = text.find("PD_DIAG_STARTUP worker ")
        if i < 0:
            continue
        kv = dict(x.split("=", 1) for x in text[i + len("PD_DIAG_STARTUP worker "):].split() if "=" in x)
        if "model_runner" in kv:
            runners.append(kv)
        elif "device_timing" in kv:
            timings.append(kv)
    return runners, timings


def patch_exceptions(lines):
    """Exceptions of the patch: traceback frames in a patch file ('File ".../pd_diagnostics.py", line …', with or
    without vLLM's log prefix), and WARNING/ERROR/CRITICAL lines that name a patch file or PD_DIAG.
    [(file, line)], one per line found."""
    found = []
    for p, text in lines:
        if ('File "' in text and PATCH_FILES.search(text)) or \
                (LEVEL_BAD.search(text) and (PATCH_FILES.search(text) or "PD_DIAG" in text)):
            found.append((p, text))
    return found


def short(text, n=220):
    text = text.strip()
    return text if len(text) <= n else text[:n] + "…"


def cmd_log(o, runner, side, paths, since):
    lines, errors = read_log(paths, since)
    o.check(not errors and bool(lines),
            "日志 %d 个文件，%s共 %d 行" % (len(paths), "时刻 %s 之后" % since if since else "", len(lines)),
            "日志：%s" % ("；".join("%s：%s" % e for e in errors) if errors else
                         "%d 个文件%s没有内容" % (len(paths), "在时刻 %s 之后" % since if since else "")))
    if not lines:
        return
    if runner == "none":
        n_start = sum(1 for _, t in lines if STARTED in t)
        o.check(n_start > 0, "本次启动已完成：有 %d 行「%s」" % (n_start, STARTED),
                "日志中没有「%s」行：vLLM 还没有启动完成，或给的不是本次启动的日志" % STARTED)
        diag = [(p, t) for p, t in lines if "[PD_DIAG]" in t]
        o.check(not diag, "没有 [PD_DIAG] 行",
                "有 %d 行 [PD_DIAG]，第一行（%s）：%s" % (len(diag), diag[0][0], short(diag[0][1])) if diag else "")
        st = [(p, t) for p, t in lines if "PD_DIAG_STARTUP" in t]
        o.check(not st, "没有 PD_DIAG_STARTUP 行（运行中的 vLLM 没有诊断补丁）",
                "有 %d 行 PD_DIAG_STARTUP，第一行（%s）：%s" % (len(st), st[0][0], short(st[0][1])) if st else "")
        return
    runners, timings = startup_lines(lines)
    want = RUNNER[runner]
    other = sorted({r.get("model_runner") for r in runners if r.get("model_runner") != want})
    o.check(runners and not other,
            "model_runner 启动行 %d 行，都是 %s" % (len(runners), want),
            "model_runner 启动行：%s" % ("没有（补丁没有生效，或日志不是本次启动的）" if not runners else
                                        "%d 行中有不是 %s 的：%s" % (len(runners), want, "、".join(other))))
    t0 = [t for t in timings if t.get("tp_rank") == "0"]
    off = sorted({t.get("device_timing") for t in t0 if t.get("device_timing") != "on"})
    o.check(t0 and not off,
            "tp_rank=0 的 device_timing 启动行 %d 行，都是 on（tp_rank 非 0 的 %d 行不核对）" % (len(t0), len(timings) - len(t0)),
            "tp_rank=0 的 device_timing 启动行：%s" % (
                "没有（这一行在第一次执行请求之后才打印：先发送请求）" if not t0 else
                "%d 行中有 device_timing=%s" % (len(t0), "、".join(str(x) for x in off))))
    stages = sorted({t.get("runner_stages", "") for t in t0})
    if runner == "v2" and side == "D":
        wrong = [s for s in stages if s != D_STAGES]
        o.check(t0 and not wrong, "D 的 tp_rank=0 启动行都列出 5 个阶段 runner_stages=%s" % D_STAGES,
                "D 的 tp_rank=0 启动行的 runner_stages：%s（应为 %s）" % (
                    "、".join(s or "无" for s in wrong) if t0 else "没有 tp_rank=0 的行", D_STAGES))
    elif t0:
        o.info("tp_rank=0 启动行的 runner_stages：%s" % "、".join(s or "无" for s in stages))
    exc = patch_exceptions(lines)
    o.check(not exc, "日志中没有补丁的异常（经过补丁模块的 Traceback、提到补丁模块或 PD_DIAG 的 WARNING/ERROR 行）",
            "日志中有补丁的异常 %d 行，第一行（%s）：%s" % (len(exc), exc[0][0], short(exc[0][1])) if exc else "")


# ---- db -------------------------------------------------------------------------------------------------------------
def env_file(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for ln in f:
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


class ClickHouse:
    def __init__(self, port, password):
        self.url = "http://127.0.0.1:%s/" % port
        self.headers = {"X-ClickHouse-User": "vllm_reader", "X-ClickHouse-Key": password}
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def rows(self, sql):
        """GET (ClickHouse runs a GET read only); [dict] of JSONEachRow."""
        q = urllib.parse.urlencode({"database": "vllm_pd", "query": sql + " FORMAT JSONEachRow"})
        req = urllib.request.Request(self.url + "?" + q, headers=self.headers)
        try:
            with self.opener.open(req, timeout=60) as r:
                return [json.loads(x) for x in r.read().decode("utf-8").splitlines() if x.strip()]
        except urllib.error.HTTPError as e:
            raise RuntimeError("ClickHouse 返回 %s：%s" % (e.code, short(e.read().decode("utf-8", "replace"), 200)))
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError("连不上 %s：%s" % (self.url, getattr(e, "reason", e)))


def num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def coverage(status_rows):
    """Per side ("P", "D"): (records the worker processes accumulated, {rule: records whose stage has no device value},
    instances whose worker accumulated records) over the window, from the node filter's self-check counters in the
    instance status documents. The counters count from the process start, so the window's value per (instance, worker
    pid) is the newest minus the oldest; a process seen once counts in full. A process that writes several roles (TP 1:
    the Worker runs in the EngineCore process) sends the same counters under each role: only the "worker" copy is read.
    "accumulated" also counts the EngineCore's records in such a process, and a step without a forward has records
    without the stage, so it is not a count of steps: it only shows that records were read."""
    by = {}
    for r in status_rows:
        try:
            d = json.loads(r["doc"])
        except (ValueError, KeyError):
            continue
        side = {"prefill": "P", "decode": "D"}.get(d.get("side"))
        if side is None:
            continue
        for p in d.get("processes") or []:
            if p.get("role") != "worker":
                continue
            by.setdefault((side, d.get("instance"), p.get("pid")), []).append(p)
    out = {"P": [0, {}, set()], "D": [0, {}, set()]}
    for (side, inst, _), ps in by.items():
        first, last = ps[0], ps[-1]
        base = len(ps) > 1
        acc = num(last.get("accumulated")) - (num(first.get("accumulated")) if base else 0)
        fb0, fb1 = first.get("acc_fallback") or {}, last.get("acc_fallback") or {}
        o = out[side]
        o[0] += acc
        for k, v in fb1.items():
            o[1][k] = o[1].get(k, 0) + num(v) - (num(fb0.get(k)) if base else 0)
        if acc > 0:
            o[2].add(inst)
    return out


def cmd_db(o, runner, prj, cluster, minutes):
    path = os.path.join(os.path.abspath(prj), "clusters", cluster, "clickhouse.env")
    try:
        env = env_file(path)
    except OSError as e:
        o.check(False, "", "读不到 %s：%s" % (path, e.strerror or e))
        return
    port, pw = env.get("CLICKHOUSE_HTTP_PORT"), env.get("CH_READER_PASSWORD")
    if not port or not pw:
        o.check(False, "", "%s 中没有 CLICKHOUSE_HTTP_PORT 或 CH_READER_PASSWORD" % path)
        return
    ch = ClickHouse(port, pw)
    try:
        now = ch.rows("SELECT toUnixTimestamp(now()) AS t")[0]["t"]
    except (RuntimeError, IndexError, KeyError) as e:
        o.check(False, "", "ClickHouse（只读用户 vllm_reader，端口 %s）：%s" % (port, e))
        return
    o.check(True, "ClickHouse 可以用只读用户 vllm_reader 查询（端口 %s）" % port, "")
    try:
        fetch = ch.rows("SELECT toUnixTimestamp(ts) AS t, doc FROM status_doc WHERE scope = 'fetcher' "
                        "AND ts >= now() - INTERVAL 1 DAY ORDER BY ts DESC LIMIT 1")
        inst = ch.rows("SELECT instance, any(side) AS side, toUnixTimestamp(max(ts)) AS t, argMax(config_version, ts) AS cv "
                       "FROM status_doc WHERE scope = 'instance' AND ts >= now() - INTERVAL %d MINUTE GROUP BY instance "
                       "ORDER BY instance" % max(minutes, 10))
        docs = ch.rows("SELECT count() AS n, countIf(route_p != '' AND route_d != '') AS pd FROM request_doc FINAL "
                       "WHERE ts >= now() - INTERVAL %d MINUTE" % minutes)[0]
        st = ch.rows("SELECT side, doc FROM status_doc WHERE scope = 'instance' AND ts >= now() - INTERVAL %d MINUTE "
                     "ORDER BY instance, ts" % minutes)
    except (RuntimeError, IndexError, KeyError) as e:
        o.check(False, "", "ClickHouse 查询失败：%s" % e)
        return
    # the fetcher
    cv = None
    if fetch:
        f = json.loads(fetch[0]["doc"])
        cv, age, mism = f.get("config_version") or "", int(now) - int(fetch[0]["t"]), f.get("config_mismatch") or []
        o.check(age <= FRESH_S and cv.startswith("pd-diag-v4.3") and not mism,
                "采集进程：最近一份状态文档距今 %d 秒，段定义 %s，各实例的段定义一致" % (age, cv),
                "采集进程：%s" % "；".join(x for x in (
                    "最近一份状态文档距今 %d 秒（应在 %d 秒内：采集进程没有在运行，或入库进程没有在读取）" % (age, FRESH_S) if age > FRESH_S else "",
                    "段定义为 %s（应为 pd-diag-v4.3 开头）" % (cv or "空") if not cv.startswith("pd-diag-v4.3") else "",
                    "段定义与采集进程不一致的实例：%s" % "、".join(mism[:16]) if mism else "") if x))
    else:
        o.check(False, "", "采集进程：最近 1 天没有状态文档（采集进程没有安装或没有启动，或入库进程没有在读取）")
    # the instances
    sides = {"prefill": [], "decode": []}
    stale, wrong_cv = [], []
    for r in inst:
        sides.setdefault(r["side"], []).append(r["instance"])
        if int(now) - int(r["t"]) > FRESH_S:
            stale.append(r["instance"])
        if cv and r["cv"] != cv:
            wrong_cv.append("%s（%s）" % (r["instance"], r["cv"] or "空"))
    o.check(sides["prefill"] and sides["decode"] and not stale and not wrong_cv,
            "各实例：P %d 个、D %d 个最近 %d 秒内有状态文档，段定义都与采集进程相同" % (
                len(sides["prefill"]), len(sides["decode"]), FRESH_S),
            "各实例：%s" % "；".join(x for x in (
                "P %d 个、D %d 个有状态文档（两侧都应有）" % (len(sides["prefill"]), len(sides["decode"]))
                if not (sides["prefill"] and sides["decode"]) else "",
                "最近 %d 秒内没有状态文档：%s" % (FRESH_S, "、".join(stale[:16])) if stale else "",
                "段定义与采集进程不同：%s" % "、".join(wrong_cv[:16]) if wrong_cv else "") if x))
    # the requests
    n, pd = num(docs.get("n")), num(docs.get("pd"))
    o.check(pd > 0, "最近 %d 分钟的请求文档 %d 份，其中经过 P 和 D 的 %d 份" % (minutes, n, pd),
            "最近 %d 分钟的请求文档 %d 份，经过 P 和 D 的 %d 份（先按操作单发送请求或施加负载）" % (minutes, n, pd))
    # device timing: steps whose stage has no device value, at most 1% of the requests of the window (the number of
    # steps with the stage is not observable after the node filter; see 用法.md section 3)
    cov = coverage(st)
    limit = pd * MAX_MISSING_PCT / 100.0
    for side in ("P", "D"):
        acc, fb, insts = cov[side]
        if acc <= 0:
            o.check(False, "", "%s 的设备计时：最近 %d 分钟 Worker 进程没有读取到记录（节点过滤器的自检计数为 0）" % (side, minutes))
            continue
        for stage in STAGES[side]:
            miss = sum(fb.get(k, 0) for k in RULES[stage])
            o.check(miss <= limit,
                    "%s 的 %s：没有设备值的步 %d 个，不超过请求数 %d 的 %.0f%%（%d 个实例）" % (
                        side, stage, miss, pd, MAX_MISSING_PCT, len(insts)),
                    "%s 的 %s：没有设备值的步 %d 个，超过请求数 %d 的 %.0f%%（上限 %.1f，%d 个实例）" % (
                        side, stage, miss, pd, MAX_MISSING_PCT, limit, len(insts)))


def main():
    a = sys.argv[1:]

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            if i + 1 >= len(a):
                raise SystemExit(usage())
            v = a[i + 1]
            del a[i:i + 2]
            return v
        return default

    try:
        since = opt("--since")
        minutes = int(opt("--minutes", "30"))
    except ValueError:
        return usage()
    if since is not None and not re.match(r"^\d\d-\d\d \d\d:\d\d:\d\d$", since):
        print("--since 的格式为 \"MM-DD HH:MM:SS\"，与 vLLM 日志的时间相同，例如 \"12-03 15:20:00\"")
        return 2
    o = Out()
    if len(a) >= 4 and a[0] == "log" and a[1] in ("v1", "v2", "none") and a[2] in ("P", "D"):
        print("面板二 v4.3 场景核对（vLLM 日志）：期望运行器 %s，%s 侧" % (
            {"v1": "V1", "v2": "V2", "none": "无补丁"}[a[1]], a[2]), flush=True)
        cmd_log(o, a[1], a[2], a[3:], since)
    elif len(a) == 4 and a[0] == "db" and a[1] in ("v1", "v2") and minutes > 0:
        print("面板二 v4.3 场景核对（ClickHouse）：%s，集群 %s，最近 %d 分钟" % (
            {"v1": "V1", "v2": "V2"}[a[1]], a[3], minutes), flush=True)
        cmd_db(o, a[1], a[2], a[3], minutes)
    else:
        return usage()
    return o.finish()


def usage():
    print(__doc__.split("\n\n")[1])
    return 2


if __name__ == "__main__":
    sys.exit(main())
