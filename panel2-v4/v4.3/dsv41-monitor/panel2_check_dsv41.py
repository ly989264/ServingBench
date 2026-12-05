#!/usr/bin/env python3
"""面板二 dsv41-flash-1 至 dsv41-flash-5 监控端配置的检查脚本。
只读：不写文件，不启动或停止容器。放在材料目录 /root/panel2-dsv41-monitor/，以 root 执行。
每项检查打印一行「通过」或「不通过：原因」，最后一行为 RESULT。

  python3 panel2_check_dsv41.py before  <项目目录>   前提：材料完整；项目 vllm-panel2 为 glm53 v4.3 上线后的状态；
                                                      发布目录、tools/、端口、网络、镜像、插件；dsv41 的名称都未被占用
  python3 panel2_check_dsv41.py files   <项目目录>   备份；放入的 compose.yaml 与五个集群目录与材料相同，glm53 部分未改
  python3 panel2_check_dsv41.py up      <项目目录>   dsv41 的 ClickHouse 健康、建表完成、库中有四张表和一个视图、
                                                      入库进程未启动、数据源能连接（最多等 3 分钟）；glm53 的容器
                                                      未重建、未重启，数据源能连接；.env 与看板提供者未改
  python3 panel2_check_dsv41.py removed <项目目录>   回退的结果：dsv41 的容器、数据源、集群目录和数据目录都已去掉，
                                                      项目文件与备份相同，glm53 不受影响

<项目目录> 为 /data/grafana/panels/projects/vllm-panel2，其上两级为面板根目录。Grafana 账号取自环境变量 GRAFANA_URL、
GRAFANA_USER、GRAFANA_PASSWORD（或 GRAFANA_TOKEN），没有时取自 /root/.vllm-pd-grafana.env，与 tools/ 中的脚本相同。
标准库，Python 3.6 及以上。
"""
import base64
import calendar
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

HERE = os.path.dirname(os.path.abspath(__file__))
SITE_DIR = "/root/panel2-dsv41-monitor"
VERSION = "v4.3"
CLUSTERS = ("dsv41-flash-1", "dsv41-flash-2", "dsv41-flash-3", "dsv41-flash-4", "dsv41-flash-5")
BASES = dict(zip(CLUSTERS, (21030, 21040, 21050, 21060, 21070)))
GLM = ("glm53-0", "glm53-1", "glm53-2")
BACKUP = "v4.3-dsv41-monitor"
COMPOSE_V43_SHA256 = "b8ecb8e8020ae6c4ee55eaba7440dc1d099c2634d7db9475b1125ed1a81c3c78"   # ServingBench 72b4c35
ENV_KEYS = {"PORT_BASES", "PANEL2_VERSION", "CLICKHOUSE_IMAGE", "PYTHON_IMAGE"}
PYTHON_IMAGE = "python:3.12.16-slim"
CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:26.8.36.3"
PLUGIN = "grafana-clickhouse-datasource"
NETWORK = "vllm-pd-monitor"
TABLES = ["db_interface", "request_doc", "request_json", "segment_def", "status_doc"]
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")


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


# ---- helpers ---------------------------------------------------------------------------------------------------------
def run(args, timeout=120):
    try:
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def last(text):
    lines = [x for x in text.splitlines() if x.strip()]
    return lines[-1].strip() if lines else ""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def same(a, b):
    return os.path.isfile(a) and os.path.isfile(b) and sha256(a) == sha256(b)


def tree(top):
    out = set()
    for d, _, files in os.walk(top):
        for n in files:
            out.add(os.path.relpath(os.path.join(d, n), top))
    return out


def env_file(path):
    out = {}
    for x in read(path).splitlines():
        x = x.strip()
        if "=" in x and not x.startswith("#"):
            k, v = x.split("=", 1)
            out[k.strip()] = v.strip().strip("'").strip('"')
    return out


def host_arch():
    m = platform.machine().lower()
    return {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(m, m)


def ds_name(cluster):
    return "vllm-panel2-clickhouse-%s" % cluster


def ds_names(text):
    return re.findall(r"^  - name:\s*(\S+)\s*$", text, re.M)


def without_dsv41_ds(text):
    for c in CLUSTERS:
        text = re.sub(r"^  - name: %s\n.*?(?=^  - name:|^\S)" % re.escape(ds_name(c)), "", text, flags=re.S | re.M)
    return text


def without_dsv41_services(text):
    for c in CLUSTERS:
        text = re.sub(r"^  clickhouse-%s:\n.*?(?=^  clickhouse-|^networks:)" % re.escape(c), "", text, flags=re.S | re.M)
    return text


def started_at(name):
    """(status, health, started epoch) of a container, or None when it does not exist."""
    rc, out = run(["docker", "inspect", name, "--format",
                   "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}} {{.State.ExitCode}} {{.State.StartedAt}}"])
    if rc != 0:
        return None
    st, health, code, ts = (out.split() + ["", "", "", ""])[:4]
    try:
        t = calendar.timegm(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        t = None
    return st, health, code, t


def credentials():
    vals = {k: os.environ.get(k, "") for k in GRAFANA_KEYS}
    if vals["GRAFANA_URL"] and (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        return vals
    path = os.environ.get("VLLM_PD_GRAFANA_ENV") or CREDENTIALS_FILE
    if not os.path.isfile(path):
        print("不通过：没有 Grafana 账号：凭据文件 %s 不存在，环境变量 GRAFANA_URL 等也未设置" % path)
        print("RESULT: 不通过")
        sys.exit(1)
    script = 'set -a; . "$1" >/dev/null 2>&1; shift; for k in "$@"; do printf "%s=%s\\0" "$k" "${!k}"; done'
    p = subprocess.run(["bash", "-c", script, "_", path] + list(GRAFANA_KEYS), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for item in p.stdout.decode("utf-8", "replace").split("\0"):
        if "=" in item:
            k, v = item.split("=", 1)
            vals[k] = vals.get(k) or v
    return vals


class Grafana:
    def __init__(self):
        v = credentials()
        self.url = v["GRAFANA_URL"].rstrip("/")
        if v.get("GRAFANA_TOKEN"):
            self.auth = "Bearer " + v["GRAFANA_TOKEN"]
        else:
            raw = "%s:%s" % (v.get("GRAFANA_USER") or "admin", v["GRAFANA_PASSWORD"])
            self.auth = "Basic " + base64.b64encode(raw.encode("utf-8")).decode("ascii")

    def call(self, method, path):
        req = urllib.request.Request(self.url + path, method=method, headers={"Authorization": self.auth})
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

    def ds_health(self, name):
        """(exists, ok, message) of a data source given by name."""
        code, d = self.call("GET", "/api/datasources/name/%s" % name)
        if code == 404:
            return False, False, "不存在"
        if code != 200:
            return False, False, "返回码 %s" % code
        code, h = self.call("GET", "/api/datasources/uid/%s/health" % d.get("uid"))
        ok = code == 200 and (h or {}).get("status") == "OK"
        return True, ok, (h or {}).get("message") or "返回码 %s" % code


class Paths:
    def __init__(self, prj):
        self.prj = os.path.abspath(prj)
        self.root = os.path.dirname(os.path.dirname(self.prj))
        self.mat = os.path.join(HERE, "vllm-panel2")
        self.release = os.path.join(self.root, "releases", "vllm-panel2", VERSION)
        self.backup = os.path.join(self.root, "backup", BACKUP)
        self.tools = os.path.join(self.root, "tools")

    def p(self, *a):
        return os.path.join(self.prj, *a)

    def b(self, *a):
        return os.path.join(self.backup, *a)


def resident(cluster):
    return ["vllm-panel2-clickhouse-%s" % cluster, "vllm-panel2-ingest-%s" % cluster]


def glm_unchanged(o, p, g):
    """glm53's nine containers neither recreated nor restarted since the backup (their start times are earlier than the
    backup's grafana/ folder), the six resident ones running, and their three data sources reachable."""
    ref = p.b("grafana")
    if not o.check(os.path.isdir(ref), "备份目录 %s 存在" % ref, "没有备份目录 %s" % ref):
        return
    t_ref = int(os.stat(ref).st_mtime)
    for c in GLM:
        for name in resident(c) + ["vllm-panel2-init-%s" % c]:
            s = started_at(name)
            if s is None:
                o.check(False, "", "没有 glm53 的容器 %s" % name)
                continue
            st, health, code, t = s
            run_ok = st == "running" if "init" not in name else (st == "exited" and code == "0")
            o.check(run_ok and t is not None and t < t_ref,
                    "%s %s，启动时间早于备份（未重建、未重启）" % (name, "在运行" if "init" not in name else "已完成"),
                    "%s 状态 %s，启动时间 %s，备份时间 %s：glm53 的容器被重建或重启过" % (
                        name, st, time.strftime("%m-%d %H:%M:%S", time.gmtime(t)) if t else "?",
                        time.strftime("%m-%d %H:%M:%S", time.gmtime(t_ref))))
        exists, ok, msg = g.ds_health(ds_name(c))
        o.check(exists and ok, "数据源 %s 能连接 ClickHouse" % ds_name(c), "数据源 %s：%s" % (ds_name(c), msg))


# ---- the checks ------------------------------------------------------------------------------------------------------
def cmd_before(p, o):
    sums = os.path.join(HERE, "SHA256SUMS")
    bad, n = [], 0
    if os.path.isfile(sums):
        for ln in read(sums).splitlines():
            if ln.strip():
                h, name = ln.split(None, 1)
                n += 1
                f = os.path.join(HERE, os.path.relpath(name.strip(), SITE_DIR))
                if not os.path.isfile(f) or sha256(f) != h:
                    bad.append(os.path.relpath(name.strip(), SITE_DIR))
    o.check(n > 0 and not bad, "材料目录中 %d 个文件与 SHA256SUMS 一致" % n,
            "材料目录 %s 中这些文件缺少或与 SHA256SUMS 不一致：%s" % (HERE, "、".join(bad[:5]) or "没有 SHA256SUMS"))
    if not o.check(os.path.isdir(p.prj), "项目目录 %s 存在" % p.prj, "没有项目目录 %s" % p.prj):
        return
    f = p.p("compose.yaml")
    o.check(os.path.isfile(f) and sha256(f) == COMPOSE_V43_SHA256, "compose.yaml 为 glm53 v4.3 上线时的原文件",
            "compose.yaml 与 glm53 v4.3 上线时的原文件不同（上线后改过）：停止，带回该文件的改动")
    env = env_file(p.p(".env")) if os.path.isfile(p.p(".env")) else {}
    o.check(set(env) == ENV_KEYS and env.get("PANEL2_VERSION") == VERSION and env.get("PORT_BASES") == "21000-21990",
            ".env 为 PANEL2_VERSION=v4.3 等四行，端口段 21000-21990",
            ".env 应为 PORT_BASES、PANEL2_VERSION、CLICKHOUSE_IMAGE、PYTHON_IMAGE 四行，PANEL2_VERSION=v4.3，现有：%s"
            % "、".join("%s=%s" % (k, env[k]) for k in sorted(env) if "PASSWORD" not in k))
    cl = sorted(os.listdir(p.p("clusters"))) if os.path.isdir(p.p("clusters")) else []
    o.check(cl == list(GLM), "项目的集群目录为 glm53-0、glm53-1、glm53-2", "项目的集群目录应为 glm53-0、-1、-2，现有：%s" % ("、".join(cl) or "无"))
    ds = read(p.p("grafana", "datasources.yaml")) if os.path.isfile(p.p("grafana", "datasources.yaml")) else ""
    tail = [x for x in ds.splitlines() if x.strip()][-1:]
    o.check(ds_names(ds) == [ds_name(c) for c in GLM] and tail == ["deleteDatasources: []"],
            "grafana/datasources.yaml 有 glm53 三个数据源，以 deleteDatasources: [] 结尾",
            "grafana/datasources.yaml 应只有 glm53 三个数据源并以 deleteDatasources: [] 结尾，现有数据源：%s；最后一行：%s"
            % ("、".join(ds_names(ds)) or "无", (tail or ["无"])[0]))
    o.check(os.path.isfile(p.p("grafana", "dashboards.yaml")), "grafana/dashboards.yaml 存在", "没有 grafana/dashboards.yaml")
    o.check(not os.path.exists(p.backup), "备份目录 %s 尚未建立" % p.backup, "备份目录 %s 已存在：已做过一次，按回退处理后再开始" % p.backup)
    vf, sf = os.path.join(p.release, "VERSION"), os.path.join(p.release, "SHA256SUMS")
    if o.check(os.path.isfile(vf) and read(vf).strip() == VERSION and os.path.isfile(sf),
               "发布目录 %s 存在（版本 %s）" % (p.release, VERSION), "没有发布目录 %s 或其中的 VERSION、SHA256SUMS" % p.release):
        bad, n = [], 0
        for ln in read(sf).splitlines():
            if ln.strip():
                h, name = ln.split(None, 1)
                n += 1
                if not os.path.isfile(os.path.join(p.release, name.strip())) or sha256(os.path.join(p.release, name.strip())) != h:
                    bad.append(name.strip())
        o.check(not bad, "发布目录中 %d 个文件与其 SHA256SUMS 一致" % n, "发布目录中这些文件与其 SHA256SUMS 不一致：%s" % "、".join(bad[:5]))
    rl = os.path.join(p.tools, "grafana_reload.py")
    o.check(os.path.isfile(rl) and '"--only"' in read(rl), "tools/grafana_reload.py 支持 --only",
            "没有 tools/grafana_reload.py 或它不支持 --only：目录整理时的版本不同，停止")
    ports = [str(BASES[c] + k) for c in CLUSTERS for k in (0, 1)]
    rc, out = run([sys.executable, os.path.join(p.tools, "port_check.py"), "--root", p.root] + ports)
    o.check(last(out).startswith("RESULT: OK"), "端口 %s 空闲（tools/port_check.py）" % "、".join(ports),
            "端口不全空闲：执行 tools/port_check.py %s 查看（%s）" % (" ".join(ports), last(out)[:120]))
    rc, _ = run(["docker", "network", "inspect", NETWORK, "--format", "{{.Name}}"])
    o.check(rc == 0, "docker 网络 %s 存在" % NETWORK, "没有 docker 网络 %s" % NETWORK)
    for image in (CLICKHOUSE_IMAGE, PYTHON_IMAGE):
        rc, out = run(["docker", "image", "inspect", image, "--format", "{{.Architecture}}"])
        o.check(rc == 0 and out.strip() == host_arch(), "镜像 %s 在本机（%s）" % (image, out.strip()),
                "镜像 %s 不在本机或架构不是 %s：%s" % (image, host_arch(), last(out)[:120]))
    rc, out = run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    taken = [x for x in out.split() if any(x.endswith("-" + c) and x.startswith("vllm-panel2-") for c in CLUSTERS)]
    o.check(rc == 0 and not taken, "没有名为 vllm-panel2-*-dsv41-flash-<n> 的容器", "已有容器：%s" % ("、".join(taken) or last(out)[:120]))
    dirs = [d for d in ("/data/vllm-panel2-clickhouse-%s" % c for c in CLUSTERS) if os.path.exists(d)]
    o.check(not dirs, "数据目录 /data/vllm-panel2-clickhouse-dsv41-flash-<n> 都不存在", "已有数据目录：%s" % "、".join(dirs))
    g = Grafana()
    code, _ = g.call("GET", "/api/plugins/%s/settings" % PLUGIN)
    o.check(code == 200, "Grafana 中有插件 %s" % PLUGIN, "Grafana 中没有插件 %s（返回码 %s）" % (PLUGIN, code))
    have = [ds_name(c) for c in CLUSTERS if g.ds_health(ds_name(c))[0]]
    o.check(not have, "Grafana 中没有 dsv41 的数据源", "Grafana 中已有数据源：%s" % "、".join(have))
    for c in GLM:
        for name in resident(c):
            s = started_at(name)
            o.check(s is not None and s[0] == "running", "glm53 的容器 %s 在运行" % name,
                    "glm53 的容器 %s 状态为 %s" % (name, s[0] if s else "不存在"))


def cmd_files(p, o):
    for n in ("compose.yaml", ".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"):
        o.check(os.path.isfile(p.b(n)), "已备份 %s" % n, "备份目录 %s 中没有 %s" % (p.backup, n))
    o.check(os.path.isfile(p.b("compose.yaml")) and sha256(p.b("compose.yaml")) == COMPOSE_V43_SHA256,
            "备份的 compose.yaml 为 glm53 v4.3 的原文件", "备份的 compose.yaml 不是 glm53 v4.3 的原文件")
    o.check(same(p.p("compose.yaml"), os.path.join(p.mat, "compose.yaml")), "compose.yaml 与材料逐字节相同",
            "项目的 compose.yaml 与材料 %s 不同" % os.path.join(p.mat, "compose.yaml"))
    if os.path.isfile(p.p("compose.yaml")) and os.path.isfile(p.b("compose.yaml")):
        o.check(without_dsv41_services(read(p.p("compose.yaml"))) == read(p.b("compose.yaml")),
                "compose.yaml 去掉 dsv41 的服务后与备份逐字节相同（glm53 部分未改）", "compose.yaml 中 glm53 的部分与备份不同")
    for n in (".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"):
        o.check(same(p.p(n), p.b(n)), "%s 与备份相同（未改）" % n, "%s 与备份不同" % n)
    cl = sorted(os.listdir(p.p("clusters"))) if os.path.isdir(p.p("clusters")) else []
    o.check(cl == sorted(GLM + CLUSTERS), "项目的集群目录为 glm53 三个与 dsv41 五个", "项目的集群目录为：%s" % "、".join(cl))
    for c in CLUSTERS:
        src, dst = os.path.join(p.mat, "clusters", c), p.p("clusters", c)
        want, have = tree(src), tree(dst) if os.path.isdir(dst) else set()
        diff = sorted(x for x in want & have if not same(os.path.join(src, x), os.path.join(dst, x)))
        o.check(want == have and not diff, "集群目录 %s 的 %d 个文件与材料相同" % (c, len(want)),
                "集群目录 %s 与材料不符：缺少 %s；多出 %s；不同 %s" % (c, "、".join(sorted(want - have)) or "无",
                                                       "、".join(sorted(have - want)) or "无", "、".join(diff) or "无"))


def tables_of(container):
    rc, out = run(["docker", "exec", container, "sh", "-c",
                   "clickhouse-client --password \"$CLICKHOUSE_PASSWORD\" -q "
                   "\"SELECT name FROM system.tables WHERE database = 'vllm_pd' ORDER BY name\""], timeout=60)
    return out.split() if rc == 0 else None


def up_checks(p, g):
    res = []
    for c in CLUSTERS:
        ch, init, ingest = ("vllm-panel2-%s-%s" % (k, c) for k in ("clickhouse", "init", "ingest"))
        s = started_at(ch)
        res.append((s is not None and s[0] == "running" and s[1] == "healthy", "ClickHouse %s 在运行，健康检查通过" % ch,
                    "ClickHouse %s 状态 %s，健康检查 %s" % (ch, s[0] if s else "不存在", s[1] if s else "-")))
        s = started_at(init)
        _, log = run(["docker", "logs", init])
        res.append((s is not None and s[0] == "exited" and s[2] == "0" and last(log).startswith("RESULT: OK"),
                    "建表任务 %s 已完成（退出码 0，RESULT: OK）" % init,
                    "建表任务 %s 状态 %s、退出码 %s，最后一行：%s" % (init, s[0] if s else "不存在", s[2] if s else "-", last(log)[:150])))
        t = tables_of(ch)
        res.append((t == TABLES, "%s 中库 vllm_pd 有 %s" % (ch, "、".join(TABLES)),
                    "%s 中库 vllm_pd 的表为：%s" % (ch, "、".join(t) if t is not None else "读取失败")))
        res.append((started_at(ingest) is None, "入库进程 %s 未启动（没有这个容器）" % ingest,
                    "入库进程 %s 已存在：本次不启动入库进程，按 docker rm -fv %s 删除" % (ingest, ingest)))
        exists, ok, msg = g.ds_health(ds_name(c))
        res.append((exists and ok, "数据源 %s 能连接 ClickHouse" % ds_name(c), "数据源 %s：%s" % (ds_name(c), msg)))
    return res


def cmd_up(p, o):
    g = Grafana()
    t0 = time.time()
    while True:
        res = up_checks(p, g)
        if all(r[0] for r in res) or time.time() - t0 > 180:
            break
        time.sleep(5)
    for ok, good, bad in res:
        o.check(ok, good, bad)
    for n in (".env", "grafana/dashboards.yaml"):
        o.check(same(p.p(n), p.b(n)), "%s 与备份相同（未改）" % n, "%s 与备份不同" % n)
    ds = read(p.p("grafana", "datasources.yaml"))
    o.check(without_dsv41_ds(ds) == read(p.b("grafana", "datasources.yaml")),
            "grafana/datasources.yaml 去掉 dsv41 各项后与备份相同（glm53 各项未改）", "grafana/datasources.yaml 中 glm53 的部分与备份不同")
    glm_unchanged(o, p, g)


def cmd_removed(p, o):
    g = Grafana()
    rc, out = run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    left = [x for x in out.split() if x.startswith("vllm-panel2-") and any(x.endswith("-" + c) for c in CLUSTERS)]
    o.check(rc == 0 and not left, "dsv41 的容器都已删除", "还有容器：%s" % ("、".join(left) or last(out)[:120]))
    have = [ds_name(c) for c in CLUSTERS if g.ds_health(ds_name(c))[0]]
    o.check(not have, "Grafana 中 dsv41 的数据源都已删除", "Grafana 中还有数据源：%s" % "、".join(have))
    for n in ("compose.yaml", ".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"):
        o.check(same(p.p(n), p.b(n)), "%s 与备份相同" % n, "%s 与备份不同" % n)
    cl = sorted(os.listdir(p.p("clusters"))) if os.path.isdir(p.p("clusters")) else []
    o.check(cl == list(GLM), "项目的集群目录为 glm53 三个", "项目的集群目录为：%s" % "、".join(cl))
    dirs = [d for d in ("/data/vllm-panel2-clickhouse-%s" % c for c in CLUSTERS) if os.path.exists(d)]
    o.check(not dirs, "数据目录 /data/vllm-panel2-clickhouse-dsv41-flash-<n> 已改名", "数据目录未改名：%s" % "、".join(dirs))
    glm_unchanged(o, p, g)


def main():
    a = sys.argv[1:]
    cmds = {"before": cmd_before, "files": cmd_files, "up": cmd_up, "removed": cmd_removed}
    if len(a) != 2 or a[0] not in cmds:
        print(__doc__)
        return 2
    o = Out()
    cmds[a[0]](Paths(a[1]), o)
    return o.finish()


if __name__ == "__main__":
    sys.exit(main())
