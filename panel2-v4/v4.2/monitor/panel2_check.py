#!/usr/bin/env python3
"""面板二 v4.2.3 监控机侧检查脚本：线上 glm53-0、glm53-1、glm53-2 上线操作单中监控机侧的检查。
只读：不写文件，不启动或停止容器。放在材料目录 /root/panel2-v4.2.3/（与 panel2-v4.2.3.tar 同一目录），以 root 执行。
每项检查打印一行「通过」或「不通过：原因」，最后一行为 RESULT。<集群> 可写一个集群，或用逗号隔开的几个集群。

  python3 panel2_check.py before  <项目目录> <集群>                   前提：项目为空，文件夹、端口、网络、镜像、插件
  python3 panel2_check.py release <项目目录>                          材料中的发布包、运行镜像和发布目录（文件、版本、属主 root:root）
  python3 panel2_check.py owner   <项目目录>                          releases/<项目>/ 下全部文件的属主是否为 root:root
  python3 panel2_check.py files   <项目目录> <集群>                   备份和放入的文件
  python3 panel2_check.py up      <项目目录> <集群>                   容器、建表、入库进程在运行，Grafana 数据源能连接
                                                                      ClickHouse（最多等 3 分钟）；采集进程还没有启动时，
                                                                      入库进程按间隔重试，判为通过；入库容器的代理环境
                                                                      变量不使采集进程的地址经过代理（只打印变量名）
  python3 panel2_check.py linked  <项目目录> <集群>                   入库进程已连上采集进程并核对通过（最多等 2 分钟）
  python3 panel2_check.py board   <项目目录> <集群>                   看板文件、Grafana 中的数据源和看板
  python3 panel2_check.py data    <项目目录> <集群> [--minutes <分钟，默认 60>]   看板的全部查询（最多等 2 分钟），
                                                                      D 侧两张分段表中各组的合计行在该组最下面
  python3 panel2_check.py removed <项目目录> <集群>                   回退的结果

<项目目录> 为 /data/grafana/panels/projects/<项目>，其上两级为面板根目录。Grafana 账号取自环境变量 GRAFANA_URL、
GRAFANA_USER、GRAFANA_PASSWORD（或 GRAFANA_TOKEN），没有时取自 /root/.vllm-pd-grafana.env，与 tools/ 中的脚本相同。
标准库，Python 3.6 及以上。
"""
import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Direct connections only: a forward proxy set on the host (http_proxy and the like) is not used for the cluster's,
# Grafana's or the fetcher's addresses, which are all reachable directly.
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "v4.2.3"
RELEASE_TAR = "panel2-%s.tar" % VERSION
PYTHON_IMAGE = "python:3.12.16-slim"
PYTHON_VERSION = "Python 3.12.16"
CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:26.8.36.3"
PLUGIN = "grafana-clickhouse-datasource"
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
KEY_PANELS = ("请求数", "P 侧分段时延分布", "D 侧分段时延分布", "Top-100 最慢请求")
SUM_TABLES = ("D 侧分段时延分布", "D 侧分段明细")
SUM_GROUPS = ("第一步", "第二步起 · 每步")


class Out:
    def __init__(self):
        self.bad = self.good = 0

    def ok(self, s):
        self.good += 1
        print("通过    " + s, flush=True)

    def fail(self, s):
        self.bad += 1
        print("不通过：" + s, flush=True)

    def check(self, cond, good, bad):
        (self.ok if cond else self.fail)(good if cond else bad)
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


def body(path):
    """The file without comments and blank lines."""
    return "\n".join(x.split("#", 1)[0].rstrip() for x in read(path).splitlines() if x.split("#", 1)[0].strip())


def env_file(path):
    out = {}
    for x in read(path).splitlines():
        x = x.strip()
        if "=" in x and not x.startswith("#"):
            k, v = x.split("=", 1)
            out[k.strip()] = v.strip().strip("'").strip('"')
    return out


def tree(top):
    out = set()
    for d, _, files in os.walk(top):
        for n in files:
            out.add(os.path.relpath(os.path.join(d, n), top))
    return out


def host_arch():
    m = platform.machine().lower()
    return {"aarch64": "arm64", "arm64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(m, m)


def credentials():
    vals = {k: os.environ.get(k, "") for k in GRAFANA_KEYS}
    if vals["GRAFANA_URL"] and (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        return vals
    path = os.environ.get("VLLM_PD_GRAFANA_ENV") or CREDENTIALS_FILE
    if not os.path.isfile(path):
        raise SystemExit("不通过：没有 Grafana 账号：凭据文件 %s 不存在，环境变量 GRAFANA_URL 等也未设置\nRESULT: 不通过" % path)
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


class Paths:
    """The project; with one cluster, also that cluster's directory and container names."""
    def __init__(self, prj, cluster=None):
        self.prj = os.path.abspath(prj)
        self.name = os.path.basename(self.prj)
        self.root = os.path.dirname(os.path.dirname(self.prj))
        self.mat = os.path.join(HERE, self.name)                     # the project's files in the material
        self.release = os.path.join(self.root, "releases", self.name, VERSION)
        self.backup = os.path.join(self.root, "backup", "%s-%s" % (VERSION, self.name))
        self.cluster = cluster
        if cluster:
            self.cdir = os.path.join(self.prj, "clusters", cluster)
            self.ch, self.init, self.ingest = ("%s-%s-%s" % (self.name, k, cluster) for k in ("clickhouse", "init", "ingest"))

    def of(self, cluster):
        return Paths(self.prj, cluster)

    def folder_uid(self, title):
        f = re.search(r"\{\s*uid:\s*([^,}\s]+)\s*,\s*title:\s*%s\s*[,}]" % re.escape(title),
                      read(os.path.join(self.root, "grafana", "folders.yaml")))
        return f.group(1) if f else None


def sums_check(o, what, tar):
    p, s = os.path.join(HERE, tar), os.path.join(HERE, tar + ".sha256")
    if not (os.path.isfile(p) and os.path.isfile(s)):
        return o.fail("材料目录中没有 %s 或 %s" % (tar, tar + ".sha256"))
    o.check(read(s).split()[:1] == [sha256(p)], "%s 与 %s 一致" % (tar, tar + ".sha256"),
            "%s 的 SHA-256 与 %s 不一致：拷贝中损坏，重新拷贝" % (tar, tar + ".sha256"))


# ---- the checks ------------------------------------------------------------------------------------------------------
def cmd_before(p, o, clusters):
    sums_check(o, "发布包", RELEASE_TAR)
    if not os.path.isdir(p.prj):
        o.fail("没有项目目录 %s：目录整理未完成" % p.prj)
        return
    have = tree(p.prj)
    want = {".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"}
    if o.check(have == want, "项目目录中只有 .env 和 grafana/ 的两个文件",
               "项目目录中的文件应只有 .env 和 grafana/ 的两个文件，现有：%s" % ("、".join(sorted(have)) or "无")):
        keys = [x.split("=", 1)[0].strip() for x in body(os.path.join(p.prj, ".env")).splitlines()]
        o.check(keys == ["PORT_BASES"], ".env 只有 PORT_BASES 一行", ".env 应只有 PORT_BASES 一行，现有：%s" % "、".join(keys))
        for n, key in (("dashboards.yaml", "providers"), ("datasources.yaml", "datasources")):
            b = body(os.path.join(p.prj, "grafana", n))
            o.check(re.search(r"^%s:\s*\[\]\s*$" % key, b, re.M) is not None, "grafana/%s 为空（%s: []）" % (n, key),
                    "grafana/%s 不是空的（应为 %s: []）：项目已装过其他集群，停止" % (n, key))
    have_c = sorted(os.listdir(os.path.join(p.mat, "clusters"))) if os.path.isdir(os.path.join(p.mat, "clusters")) else []
    o.check(have_c == sorted(clusters), "材料目录 %s 中有集群 %s" % (p.mat, "、".join(clusters)),
            "材料目录 %s 中的集群为 %s，应为 %s" % (p.mat, "、".join(have_c) or "无", "、".join(clusters)))
    g = Grafana()
    for title in re.findall(r"<(.+?) 文件夹的 UID>", read(os.path.join(p.mat, "grafana", "dashboards.yaml"))):
        uid = p.folder_uid(title)
        if o.check(uid is not None, "grafana/folders.yaml 中有文件夹 %s（UID %s）" % (title, uid),
                   "grafana/folders.yaml 中没有文件夹 %s" % title):
            code, _ = g.call("GET", "/api/folders/" + uid)
            o.check(code == 200, "Grafana 中有文件夹 %s" % title, "Grafana 中没有文件夹 %s（返回码 %s）：执行 tools/grafana_folders.py" % (title, code))
    compose = read(os.path.join(p.mat, "compose.yaml"))
    ports = re.findall(r'"(\d+):\d+"', compose)
    net = (re.findall(r"^\s+(\S+):\s*\{external:\s*true\}", compose, re.M) or ["vllm-pd-monitor"])[0]
    rc, out = run([sys.executable, os.path.join(p.root, "tools", "port_check.py"), "--root", p.root] + ports)
    o.check(last(out).startswith("RESULT: OK"), "端口 %s 空闲（tools/port_check.py）" % "、".join(ports),
            "端口 %s 不全空闲：执行 tools/port_check.py %s 查看（%s）" % ("、".join(ports), " ".join(ports), last(out)[:120]))
    rc, _ = run(["docker", "network", "inspect", net, "--format", "{{.Name}}"])
    o.check(rc == 0, "docker 网络 %s 存在" % net, "没有 docker 网络 %s：目录整理未完成" % net)
    for image in (CLICKHOUSE_IMAGE, PYTHON_IMAGE):     # both already on the monitor, loaded for test-glm53
        rc, out = run(["docker", "image", "inspect", image, "--format", "{{.Architecture}}"])
        o.check(rc == 0 and out.strip() == host_arch(), "镜像 %s 在本机（%s）" % (image, out.strip()),
                "镜像 %s 不在本机或架构不是 %s：%s" % (image, host_arch(), last(out)[:120]))
    code, _ = g.call("GET", "/api/plugins/%s/settings" % PLUGIN)
    o.check(code == 200, "Grafana 中有插件 %s" % PLUGIN, "Grafana 中没有插件 %s（返回码 %s）" % (PLUGIN, code))


def cmd_release(p, o):
    sums_check(o, "发布包", RELEASE_TAR)
    rc, out = run(["docker", "run", "--rm", "--network", "none", PYTHON_IMAGE, "python3", "-V"])
    o.check(last(out) == PYTHON_VERSION, "运行镜像 %s 能运行（%s）" % (PYTHON_IMAGE, PYTHON_VERSION),
            "运行镜像 %s 不能运行：%s" % (PYTHON_IMAGE, last(out)[:120]))
    sums = os.path.join(p.release, "SHA256SUMS")
    if not o.check(os.path.isfile(sums), "发布目录 %s 已解开" % p.release, "没有发布目录 %s 或其中的 SHA256SUMS" % p.release):
        return
    bad, n = [], 0
    for ln in read(sums).splitlines():
        if ln.strip():
            h, name = ln.split(None, 1)
            n += 1
            f = os.path.join(p.release, name.strip())
            if not os.path.isfile(f) or sha256(f) != h:
                bad.append(name.strip())
    o.check(not bad, "发布目录中 %d 个文件与 SHA256SUMS 一致" % n, "发布目录中这些文件与 SHA256SUMS 不一致：%s" % "、".join(bad[:5]))
    v = os.path.join(p.release, "VERSION")
    o.check(os.path.isfile(v) and read(v).strip() == VERSION, "发布版本 %s" % VERSION, "发布目录的 VERSION 不是 %s" % VERSION)
    owner_check(o, p.release)


def owner_check(o, top):
    """Every file and directory under top owned by root:root (a tar unpacked by root without --no-same-owner keeps the
    build machine's uid)."""
    n, bad = 0, []
    for d, dirs, files in os.walk(top):
        for x in [d] + [os.path.join(d, f) for f in files]:
            n += 1
            st = os.lstat(x)
            if st.st_uid != 0 or st.st_gid != 0:
                bad.append("%s（%d:%d）" % (os.path.relpath(x, top), st.st_uid, st.st_gid))
    o.check(n > 0 and not bad, "%s 下 %d 个文件和目录的属主都是 root:root" % (top, n),
            "%s 下 %d 个文件和目录的属主不是 root:root，例如 %s" % (top, len(bad), "、".join(bad[:3])) if bad
            else "没有目录 %s" % top)


def cmd_owner(p, o):
    owner_check(o, os.path.dirname(p.release))


# Runs inside the ingest container (same Python and urllib as pd_ingest.py): the names (never the values) of the proxy
# variables urllib uses, and whether a GET of the fetcher's address would go through a proxy.
PROXY_PROBE = r'''
import json, sys, urllib.request as u
env = u.getproxies_environment()
names = sorted(k for k in __import__("os").environ if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"))
proxied = "http" in env and not u.proxy_bypass_environment(sys.argv[1], env)
print(json.dumps({"names": names, "proxied": proxied}))
'''


def proxy_check(p):
    """(ok, good, bad): the fetcher's address is read directly, not through a proxy from the ingest container's
    environment (pd_ingest.py reads the fetcher with urllib's default opener). Prints variable names only."""
    try:
        url = json.loads(read(os.path.join(p.cdir, "ingest.json"))).get("fetcher_url") or ""
    except ValueError:
        url = ""
    netloc = urllib.parse.urlsplit(url).netloc
    if not netloc:
        return False, "", "%s 中没有采集进程的地址 fetcher_url" % os.path.join(p.cdir, "ingest.json")
    rc, out = run(["docker", "exec", p.ingest, "python3", "-I", "-c", PROXY_PROBE, netloc], timeout=30)
    try:
        r = json.loads(last(out))
    except ValueError:
        return False, "", "读不到入库容器 %s 的代理设置：%s" % (p.ingest, last(out)[:120])
    names = "、".join(r["names"]) or "无"
    return (not r["proxied"],
            "入库容器 %s 读取采集进程 %s 时直连（代理环境变量：%s）" % (p.ingest, netloc, names),
            "入库容器 %s 有代理环境变量 %s，读取采集进程 %s 会经过代理：在监控机 docker 客户端配置"
            "（/root/.docker/config.json 的 proxies）的 noProxy 中加上 %s（写地址本身，不识别网段写法），再按第 11 步重新启动该集群的容器"
            % (p.ingest, names, netloc, netloc.split(":")[0]))


def same(a, b):
    return os.path.isfile(a) and os.path.isfile(b) and sha256(a) == sha256(b)


def cmd_files(p, o, clusters):
    for n in (".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"):
        o.check(os.path.isfile(os.path.join(p.backup, n)), "已备份 %s" % n, "备份目录 %s 中没有 %s" % (p.backup, n))
    want = {x for x in tree(p.mat) if x == "compose.yaml" or x.startswith("grafana/")
            or any(x.startswith("clusters/%s/" % c) for c in clusters)}
    have = tree(p.prj)
    o.check(have == want | {".env"}, "项目中有 %d 个文件，没有多余或缺少的文件" % len(have),
            "项目中的文件与材料不符：缺少 %s；多出 %s" % ("、".join(sorted(want - have)) or "无",
                                               "、".join(sorted(have - want - {".env"})) or "无"))
    diff = [x for x in sorted(want & have) if not same(os.path.join(p.mat, x), os.path.join(p.prj, x))]
    o.check(not diff, "放入的 %d 个文件与材料逐字节相同" % len(want & have), "这些文件与材料不同：%s" % "、".join(diff))
    o.check(same(os.path.join(p.prj, ".env"), os.path.join(p.backup, ".env")), ".env 与备份相同（未改）", ".env 与备份不同")


def inspect(name):
    rc, out = run(["docker", "inspect", name, "--format",
                   "{{.State.Status}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}"])
    return out.split() if rc == 0 else ["absent", "-", "-"]


def up_checks(p, linked):
    """[(ok, good text, bad text)] for one cluster. linked False: the ingest process may still be waiting for the
    fetcher (not installed or not started yet), retrying every poll interval; linked True: it must have connected."""
    res = []
    st = inspect(p.ch)
    res.append((st[0] == "running" and st[2] == "healthy", "ClickHouse %s 在运行，健康检查通过" % p.ch,
                "ClickHouse %s 状态为 %s，健康检查 %s" % (p.ch, st[0], st[2])))
    st = inspect(p.init)
    _, log = run(["docker", "logs", p.init])
    res.append((st[0] == "exited" and st[1] == "0" and last(log).startswith("RESULT: OK"),
                "建表任务 %s 已完成（退出码 0，RESULT: OK）" % p.init,
                "建表任务 %s 状态 %s、退出码 %s，最后一行：%s" % (p.init, st[0], st[1], last(log)[:150])))
    st = inspect(p.ingest)
    _, log = run(["docker", "logs", p.ingest])
    checked = "核对通过" in log
    res.append((st[0] == "running" and (checked or not linked),
                "入库进程 %s 在运行%s" % (p.ingest, "，已与采集进程核对通过" if checked else ""),
                "入库进程 %s 状态 %s%s，最后一行：%s" % (p.ingest, st[0], "，日志中没有「核对通过」" if linked else "", last(log)[:150])))
    port = env_file(os.path.join(p.cdir, "clickhouse.env")).get("INGEST_STATUS_PORT")    # this cluster's status port
    code = "import urllib.request as u;print(u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:%s/status',timeout=5).read().decode())" % port  # direct connection, no proxy from the container's environment
    rc, out = run(["docker", "exec", p.ingest, "python3", "-I", "-c", code], timeout=30)
    try:
        s = json.loads(last(out))
    except ValueError:
        s = None
    s = s or {}
    waiting = (s.get("fetch_failures") or 0) > 0
    good = bool(s) and s.get("ch_errors") == 0 and not s.get("blocked") and (not waiting or not linked)
    res.append((good, "入库进程状态：ch_errors 0，%s" % (
                    "在等待采集进程（连续 %s 次连接失败，按间隔重试）" % s.get("fetch_failures") if waiting
                    else "已写入请求文档 %s 个" % s.get("docs_request")),
                "入库进程状态接口：%s" % (last(out)[:200] if not s else "ch_errors %s，连续连接失败 %s 次，blocked %s" % (
                    s.get("ch_errors"), s.get("fetch_failures"), s.get("blocked") or "无"))))
    if not linked:
        res.append(proxy_check(p))
    if not linked:     # the data source, provisioned for every cluster of the project at once
        ds, _ = board_names(p)
        g = Grafana()
        code, d = g.call("GET", "/api/datasources/name/%s" % ds)
        if code != 200:
            res.append((False, "", "Grafana 中没有数据源 %s（返回码 %s）：执行 tools/grafana_reload.py" % (ds, code)))
        else:
            code, h = g.call("GET", "/api/datasources/uid/%s/health" % d.get("uid"))
            res.append((code == 200 and (h or {}).get("status") == "OK", "数据源 %s 能连接 ClickHouse" % ds,
                        "数据源 %s 连接 ClickHouse 失败：%s" % (ds, (h or {}).get("message") or code)))
    return res


def cmd_up(p, o, clusters, linked):
    t0 = time.time()
    while True:
        res = [r for c in clusters for r in up_checks(p.of(c), linked)]
        if all(r[0] for r in res) or time.time() - t0 > (120 if linked else 180):
            break
        time.sleep(5)
    for ok, good, bad in res:
        o.check(ok, good, bad)


def board_names(p):
    env_path = os.path.join(p.cdir, "grafana.env")
    if not os.path.isfile(env_path):
        env_path = os.path.join(p.backup, "removed", "clusters", p.cluster, "grafana.env")
    e = env_file(env_path)
    return e.get("GRAFANA_DS_NAME"), e.get("GRAFANA_BOARD_UID")


def cmd_board(p, o):
    ds, uid = board_names(p)
    f = os.path.join(p.cdir, "boards", "%s-request-%s.json" % (p.name, p.cluster))
    if o.check(os.path.isfile(f), "看板文件 %s 已生成" % os.path.basename(f), "没有看板文件 %s" % f):
        mode = os.stat(f).st_mode & 0o777
        o.check(mode == 0o644, "看板文件权限 644", "看板文件权限为 %o，应为 644" % mode)
        try:
            b = json.loads(read(f))
            n = sum(1 for x in b.get("panels", []) if x.get("type") != "row")
            o.check(b.get("uid") == uid and n > 0, "看板文件 UID %s，%d 个 panel" % (uid, n),
                    "看板文件的 UID 为 %s（应为 %s），panel %d 个" % (b.get("uid"), uid, n))
        except ValueError as e:
            o.fail("看板文件不是有效的 JSON：%s" % e)
    g = Grafana()
    code, d = g.call("GET", "/api/datasources/name/" + ds)
    if o.check(code == 200, "Grafana 中有数据源 %s" % ds, "Grafana 中没有数据源 %s（返回码 %s）：执行 tools/grafana_reload.py" % (ds, code)):
        code, h = g.call("GET", "/api/datasources/uid/%s/health" % d.get("uid"))
        o.check(code == 200 and (h or {}).get("status") == "OK", "数据源能连接 ClickHouse",
                "数据源连接 ClickHouse 失败：%s" % ((h or {}).get("message") or code))
    prov = body(os.path.join(p.prj, "grafana", "dashboards.yaml"))
    i = prov.find("name: %s-%s" % (p.name, p.cluster))
    m = re.search(r"folderUid:\s*(\S+)", prov[i:]) if i >= 0 else None
    t0 = time.time()
    while True:      # Grafana reads the board folder every 10 seconds
        code, b = g.call("GET", "/api/dashboards/uid/" + uid)
        if code == 200 or time.time() - t0 > 60:
            break
        time.sleep(5)
    if o.check(code == 200, "Grafana 中有看板 %s" % uid, "Grafana 中没有看板 %s（返回码 %s，已等 60 秒）" % (uid, code)):
        fu = (b.get("meta") or {}).get("folderUid")
        o.check(m and fu == m.group(1), "看板在文件夹 %s 中" % (b.get("meta") or {}).get("folderTitle"),
                "看板所在文件夹的 UID 为 %s，应为 %s" % (fu, m.group(1) if m else "?"))


def data_checks(g, uid, minutes):
    """[(ok, good text, bad text)] for one pass over the board's queries."""
    now = int(time.time() * 1000)

    def query(q):
        code, r = g.call("POST", "/api/ds/query", {"queries": [q], "from": str(now - minutes * 60000), "to": str(now)})
        res = ((r or {}).get("results") or {}).get(q["refId"]) or {}
        err = res.get("error") or (None if code == 200 else (r or {}).get("message") or code)
        rows, first = 0, []
        for fr in res.get("frames") or []:
            cols = (fr.get("data") or {}).get("values") or []
            if cols:
                rows += len(cols[0])
                first = first or [str(x) for x in cols[0]]
        return err, rows, first

    code, b = g.call("GET", "/api/dashboards/uid/" + uid)
    if code != 200:
        return [(False, "", "Grafana 中没有看板 %s（返回码 %s）" % (uid, code))]
    out, d, vals, empty = [], b["dashboard"], {}, []

    def subst(s):
        for k in sorted(vals, key=len, reverse=True):
            many = vals[k] if isinstance(vals[k], list) else [vals[k]]
            s = s.replace("${%s:singlequote}" % k, ",".join("'%s'" % x.replace("'", "\\'") for x in many))
            for form in ("${%s}" % k, "[[%s]]" % k, "$" + k):
                s = s.replace(form, ",".join(many))
        return s

    ds_uid = None
    for v in (d.get("templating") or {}).get("list") or []:
        cur = v.get("current") or {}
        if v.get("type") == "datasource":
            vals[v["name"]] = ds_uid = cur.get("value")
        elif v.get("type") == "query":
            sql = v.get("query") if isinstance(v.get("query"), str) else (v.get("query") or {}).get("rawSql") or ""
            ds = (v.get("datasource") or {}).get("uid") or ds_uid
            err, _, got = query({"refId": "V", "datasource": {"type": PLUGIN, "uid": subst(ds)}, "rawSql": subst(sql),
                                 "format": 1, "queryType": "table", "editorType": "sql"})
            if err:
                out.append((False, "", "看板变量 %s 的查询报错：%s" % (v["name"], str(err)[:200])))
            if not got:
                empty.append(v["name"])
            all_ = cur.get("value") in ("$__all", ["$__all"])
            vals[v["name"]] = got if all_ else (got[:1] if v.get("multi") else (got[0] if got else ""))
        else:
            val = cur.get("value")
            if isinstance(val, list):
                val = val[0] if val else ""
            vals[v["name"]] = "" if val is None else str(val)
    panels = []
    for x in d.get("panels") or []:
        panels += [x] + (x.get("panels") or [])
    n, errs, rows_of, labels_of = 0, 0, {}, {}
    for x in panels:
        for t in x.get("targets") or []:
            if not t.get("rawSql"):
                continue
            ds = dict(t.get("datasource") or x.get("datasource") or {})
            ds["uid"] = subst(ds.get("uid") or "")
            err, rows, first = query(dict(t, rawSql=subst(t["rawSql"]), refId=t.get("refId", "A"), datasource=ds))
            n += 1
            if err:
                errs += 1
                out.append((False, "", "「%s」的查询报错：%s" % (x.get("title"), str(err)[:200])))
            rows_of[x.get("title")] = rows_of.get(x.get("title"), 0) + rows
            if first and x.get("title") not in labels_of:
                labels_of[x.get("title")] = first
    if not errs:
        out.append((True, "看板的 %d 个查询都没有报错（最近 %d 分钟）" % (n, minutes), ""))
    hint = "（看板变量 %s 没有取值）" % "、".join(empty) if empty else ""
    for t in KEY_PANELS:
        out.append((rows_of.get(t, 0) > 0, "「%s」有数据" % t, "「%s」没有数据%s：集群有流量约 1 分钟后再执行本命令" % (t, hint)))
    for t in SUM_TABLES:
        if t in labels_of:
            bad = sum_rows_misplaced(labels_of[t])
            out.append((not bad, "「%s」中%s都在该组最下面" % (t, "、".join(g + "合计" for g in SUM_GROUPS)),
                        "「%s」中这些合计行不在该组最下面：%s" % (t, "、".join(bad))))
        elif t == SUM_TABLES[0]:
            out.append((False, "", "「%s」没有结果，无法核对合计行的位置" % t))
    return out


def sum_rows_misplaced(labels):
    """The group sum rows of a D segment table that are not the last row of their group: the rows between the group's
    title row and its sum row are all segments of the group (drawn with ├ └ │ or the indent), the row after it is not."""
    seg = lambda x: x[:1] in ("├", "└", "│", "\u00a0")
    bad = []
    for g in SUM_GROUPS:
        if g not in labels or g + "合计" not in labels:
            bad.append(g + "合计（没有这一行或组标题）")
            continue
        h, i = labels.index(g), labels.index(g + "合计")
        if not (h + 1 < i and all(seg(x) for x in labels[h + 1:i]) and (i + 1 == len(labels) or not seg(labels[i + 1]))):
            bad.append(g + "合计")
    return bad


def cmd_data(p, o, minutes):
    """Repeats the queries for up to 2 minutes until every key panel has data: the documents of the last requests
    reach ClickHouse a few seconds apart."""
    _, uid = board_names(p)
    g = Grafana()
    t0 = time.time()
    while True:
        res = data_checks(g, uid, minutes)
        if all(r[0] for r in res) or time.time() - t0 > 120:
            break
        time.sleep(10)
    for ok, good, bad in res:
        o.check(ok, good, bad)


def cmd_removed(p, o, clusters):
    rc, out = run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    g = Grafana()
    for c in clusters:
        left = [x for x in out.split() if x.startswith(p.name + "-") and x.endswith("-" + c)]
        o.check(rc == 0 and not left, "没有 %s 的 %s 容器" % (p.name, c), "还有这些容器：%s" % "、".join(left or [out.strip()[:100]]))
        ds, uid = board_names(p.of(c))
        code, _ = g.call("GET", "/api/datasources/name/%s" % ds)
        o.check(code == 404, "Grafana 中已没有数据源 %s" % ds, "Grafana 中还有数据源 %s（返回码 %s）" % (ds, code))
        code, _ = g.call("GET", "/api/dashboards/uid/%s" % uid)
        o.check(code == 404, "Grafana 中已没有看板 %s" % uid, "Grafana 中还有看板 %s（返回码 %s）" % (uid, code))
    want = {".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"}
    have = tree(p.prj)
    o.check(have == want, "项目中只有 .env 和 grafana/ 的两个文件", "项目中的文件：%s" % "、".join(sorted(have)))
    diff = [x for x in sorted(want & have) if not same(os.path.join(p.prj, x), os.path.join(p.backup, x))]
    o.check(not diff, "这三个文件与放入之前的备份相同", "这些文件与备份不同：%s" % "、".join(diff))
    rm = os.path.join(p.backup, "removed")
    o.check(os.path.isfile(os.path.join(rm, "compose.yaml")) and all(os.path.isdir(os.path.join(rm, "clusters", c)) for c in clusters),
            "compose.yaml 和集群目录已移到 %s" % rm, "%s 中没有 compose.yaml 或集群目录" % rm)


def main():
    a = sys.argv[1:]
    cmds = ("before", "release", "owner", "files", "up", "linked", "board", "data", "removed")
    opts = {}
    if "--minutes" in a:
        i = a.index("--minutes")
        opts["--minutes"], a = a[i + 1], a[:i] + a[i + 2:]
    if not a or a[0] not in cmds or len(a) != (2 if a[0] in ("release", "owner") else 3):
        print(__doc__.split("\n\n")[1])
        return 2
    clusters = [c for c in a[2].split(",") if c] if len(a) > 2 else []
    if a[0] in ("board", "data") and len(clusters) != 1:
        print("%s 每次核对一个集群" % a[0])
        return 2
    p = Paths(a[1], clusters[0] if len(clusters) == 1 else None)
    o = Out()
    print("面板二 %s 监控机侧检查 %s：项目 %s%s" % (VERSION, a[0], p.name, "，集群 %s" % "、".join(clusters) if clusters else ""))
    if a[0] == "before":
        cmd_before(p, o, clusters)
    elif a[0] == "release":
        cmd_release(p, o)
    elif a[0] == "owner":
        cmd_owner(p, o)
    elif a[0] == "files":
        cmd_files(p, o, clusters)
    elif a[0] in ("up", "linked"):
        cmd_up(p, o, clusters, a[0] == "linked")
    elif a[0] == "board":
        cmd_board(p, o)
    elif a[0] == "data":
        cmd_data(p, o, int(opts.get("--minutes") or 60))
    else:
        cmd_removed(p, o, clusters)
    return o.finish()


if __name__ == "__main__":
    sys.exit(main())
