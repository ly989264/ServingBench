#!/usr/bin/env python3
"""面板二 v4.2.1 监控机侧检查脚本：部署操作单第 11–17 步和附录 A 的检查，以及 v4.2 → v4.2.1 增量更新的检查。
只读：不写文件，不启动或停止容器。放在材料目录 /root/panel2-v4.2.1/（与 panel2-v4.2.1.tar 同一目录），以 root 执行。
每项检查打印一行「通过」或「不通过：原因」，最后一行为 RESULT。

  python3 panel2_check.py before  <项目目录> <集群> --proxy <proxy 所在机器的地址>   第 11 步：前提
  python3 panel2_check.py release <项目目录>                                          第 12 步：运行镜像和发布目录
  python3 panel2_check.py files   <项目目录> <集群>                                   第 13 步：备份和放入的文件
  python3 panel2_check.py up      <项目目录> <集群>                                   第 15 步：容器、建表、入库（最多等 3 分钟）
  python3 panel2_check.py board   <项目目录> <集群>                                   第 16 步：看板文件、Grafana 中的数据源和看板
  python3 panel2_check.py data    <项目目录> <集群> [--minutes <分钟，默认 60>]       第 17 步：看板的全部查询（最多等 2 分钟）
  python3 panel2_check.py removed <项目目录> <集群>                                   附录 A：回退的结果
  python3 panel2_check.py update-before <项目目录> <集群>                             增量更新：前提（项目在 v4.2，集群侧已更新）
  python3 panel2_check.py updated <项目目录> <集群> <v4.2.1 或 v4.2>                  增量更新或其回退的结果（最多等 2 分钟）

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
import urllib.request

# Direct connections only: a forward proxy set on the host (http_proxy and the like) is not used for the cluster's,
# Grafana's or the fetcher's addresses, which are all reachable directly.
urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "v4.2.1"
PREVIOUS = "v4.2"      # the version the incremental update starts from
RELEASE_TAR = "panel2-%s.tar" % VERSION
PYTHON_IMAGE = "python:3.12.16-slim"
PYTHON_TAR = "python-3.12.16-slim-arm64.tar"
PYTHON_VERSION = "Python 3.12.16"
CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:26.8.36.3"
PLUGIN = "grafana-clickhouse-datasource"
FETCHER_PORT = 9300
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
KEY_PANELS = ("请求数", "P 侧分段时延分布", "D 侧分段时延分布", "Top-100 最慢请求")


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
    def __init__(self, prj, cluster=None):
        self.prj = os.path.abspath(prj)
        self.name = os.path.basename(self.prj)
        self.root = os.path.dirname(os.path.dirname(self.prj))
        self.cluster = cluster
        self.mat = os.path.join(HERE, self.name)                     # the project's files in the material
        self.release = os.path.join(self.root, "releases", self.name, VERSION)
        if cluster:
            self.backup = os.path.join(self.root, "backup", "%s-%s-%s" % (VERSION, self.name, cluster))
            self.cdir = os.path.join(self.prj, "clusters", cluster)
            self.ch, self.init, self.ingest = ("%s-%s-%s" % (self.name, k, cluster) for k in ("clickhouse", "init", "ingest"))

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
def cmd_before(p, o, proxy):
    sums_check(o, "发布包", RELEASE_TAR)
    sums_check(o, "运行镜像", PYTHON_TAR)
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
    m = re.search(r"<(.+?) 文件夹的 UID>", read(os.path.join(p.mat, "grafana", "dashboards.yaml")))
    title = m.group(1) if m else "?"
    uid = p.folder_uid(title)
    g = Grafana()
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
    rc, out = run(["docker", "image", "inspect", CLICKHOUSE_IMAGE, "--format", "{{.Architecture}}"])
    o.check(rc == 0 and out.strip() == host_arch(), "ClickHouse 镜像 %s 在本机（%s）" % (CLICKHOUSE_IMAGE, out.strip()),
            "ClickHouse 镜像 %s 不在本机或架构不是 %s：%s" % (CLICKHOUSE_IMAGE, host_arch(), last(out)[:120]))
    code, _ = g.call("GET", "/api/plugins/%s/settings" % PLUGIN)
    o.check(code == 200, "Grafana 中有插件 %s" % PLUGIN, "Grafana 中没有插件 %s（返回码 %s）" % (PLUGIN, code))
    url = "http://%s:%d/pd_diag/v1/status" % (proxy, FETCHER_PORT)
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except (urllib.error.URLError, OSError) as e:
        code = str(getattr(e, "reason", e))
    o.check(code == 200, "能连到采集进程 %s" % url, "连不到采集进程 %s（%s）：采集进程未启动或网络不通" % (url, code))


def cmd_release(p, o):
    rc, out = run(["docker", "image", "inspect", PYTHON_IMAGE, "--format", "{{.Architecture}}"])
    o.check(rc == 0 and out.strip() == host_arch(), "运行镜像 %s 已导入（%s）" % (PYTHON_IMAGE, out.strip()),
            "运行镜像 %s 未导入或架构不是 %s：%s" % (PYTHON_IMAGE, host_arch(), last(out)[:120]))
    rc, out = run(["docker", "run", "--rm", "--network", "none", PYTHON_IMAGE, "python3", "-V"])
    o.check(last(out) == PYTHON_VERSION, "运行镜像能运行（%s）" % PYTHON_VERSION, "运行镜像不能运行：%s" % last(out)[:120])
    off = os.path.join(p.root, "offline", PYTHON_TAR)
    o.check(os.path.isfile(off), "镜像包已在 offline/ 中", "offline/ 中没有 %s" % PYTHON_TAR)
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


def same(a, b):
    return os.path.isfile(a) and os.path.isfile(b) and sha256(a) == sha256(b)


def cmd_files(p, o):
    for n in (".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"):
        o.check(os.path.isfile(os.path.join(p.backup, n)), "已备份 %s" % n, "备份目录 %s 中没有 %s" % (p.backup, n))
    want = {x for x in tree(p.mat) if x == "compose.yaml" or x.startswith("grafana/")
            or x.startswith("clusters/%s/" % p.cluster)}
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


def up_checks(p):
    """[(ok, good text, bad text)]"""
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
    res.append((st[0] == "running" and "核对通过" in log, "入库进程 %s 在运行，已核对通过" % p.ingest,
                "入库进程 %s 状态 %s，日志中没有「核对通过」，最后一行：%s" % (p.ingest, st[0], last(log)[:150])))
    ports = re.findall(r'"\d+:(\d+)"', read(os.path.join(p.prj, "compose.yaml")))
    port = [x for x in ports if x != "8123"][:1] or ["18191"]
    code = "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:%s/status',timeout=5).read().decode())" % port[0]
    rc, out = run(["docker", "exec", p.ingest, "python3", "-I", "-c", code], timeout=30)
    try:
        s = json.loads(last(out))
    except ValueError:
        s = None
    good = s is not None and s.get("fetch_errors") == 0 and s.get("ch_errors") == 0 and not s.get("blocked")
    res.append((good, "入库进程状态：fetch_errors 0，ch_errors 0，已写入请求文档 %s 个" % (s or {}).get("docs_request"),
                "入库进程状态接口：%s" % (last(out)[:200] if s is None else "fetch_errors %s，ch_errors %s，blocked %s" % (
                    s.get("fetch_errors"), s.get("ch_errors"), s.get("blocked") or "无"))))
    return res


def cmd_up(p, o):
    t0 = time.time()
    while True:
        res = up_checks(p)
        if all(r[0] for r in res) or time.time() - t0 > 180:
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
    m = re.search(r"folderUid:\s*(\S+)", body(os.path.join(p.prj, "grafana", "dashboards.yaml")))
    code, b = g.call("GET", "/api/dashboards/uid/" + uid)
    if o.check(code == 200, "Grafana 中有看板 %s" % uid, "Grafana 中没有看板 %s（返回码 %s）：等 10 秒后再执行本命令" % (uid, code)):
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
    n, errs, rows_of = 0, 0, {}
    for x in panels:
        for t in x.get("targets") or []:
            if not t.get("rawSql"):
                continue
            ds = dict(t.get("datasource") or x.get("datasource") or {})
            ds["uid"] = subst(ds.get("uid") or "")
            err, rows, _ = query(dict(t, rawSql=subst(t["rawSql"]), refId=t.get("refId", "A"), datasource=ds))
            n += 1
            if err:
                errs += 1
                out.append((False, "", "「%s」的查询报错：%s" % (x.get("title"), str(err)[:200])))
            rows_of[x.get("title")] = rows_of.get(x.get("title"), 0) + rows
    if not errs:
        out.append((True, "看板的 %d 个查询都没有报错（最近 %d 分钟）" % (n, minutes), ""))
    hint = "（看板变量 %s 没有取值）" % "、".join(empty) if empty else ""
    for t in KEY_PANELS:
        out.append((rows_of.get(t, 0) > 0, "「%s」有数据" % t, "「%s」没有数据%s：集群有流量约 1 分钟后再执行本命令" % (t, hint)))
    return out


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


def cmd_removed(p, o):
    rc, out = run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    left = [x for x in out.split() if x.startswith(p.name + "-") and x.endswith("-" + p.cluster)]
    o.check(rc == 0 and not left, "没有 %s 的 %s 容器" % (p.name, p.cluster), "还有这些容器：%s" % "、".join(left or [out.strip()[:100]]))
    ds, uid = board_names(p)
    g = Grafana()
    code, _ = g.call("GET", "/api/datasources/name/" + ds)
    o.check(code == 404, "Grafana 中已没有数据源 %s" % ds, "Grafana 中还有数据源 %s（返回码 %s）" % (ds, code))
    code, _ = g.call("GET", "/api/dashboards/uid/" + uid)
    o.check(code == 404, "Grafana 中已没有看板 %s" % uid, "Grafana 中还有看板 %s（返回码 %s）" % (uid, code))
    want = {".env", "grafana/dashboards.yaml", "grafana/datasources.yaml"}
    have = tree(p.prj)
    o.check(have == want, "项目中只有 .env 和 grafana/ 的两个文件", "项目中的文件：%s" % "、".join(sorted(have)))
    diff = [x for x in sorted(want & have) if not same(os.path.join(p.prj, x), os.path.join(p.backup, x))]
    o.check(not diff, "这三个文件与第 13 步之前的备份相同", "这些文件与备份不同：%s" % "、".join(diff))
    rm = os.path.join(p.backup, "removed")
    o.check(os.path.isfile(os.path.join(rm, "compose.yaml")) and os.path.isdir(os.path.join(rm, "clusters", p.cluster)),
            "compose.yaml 和集群目录已移到 %s" % rm, "%s 中没有 compose.yaml 或集群目录" % rm)


# ---- the incremental update v4.2 -> v4.2.1 ---------------------------------------------------------------------------
STATUS_TITLES = ("采集状态", "最近文档距今秒数", "段定义变化")
SUM_ROWS = ("第一步合计", "第二步起 · 每步合计")


def seg_version(path):
    """The segment definition version of a segments.json as the filter and the fetcher name it."""
    with open(path, "rb") as f:
        b = f.read()
    return "%s@%s" % (json.loads(b.decode("utf-8")).get("config_id", "?"), hashlib.sha1(b).hexdigest()[:8])


def release_dir(p, ver):
    return os.path.join(p.root, "releases", p.name, ver)


def board_features(b):
    """What tells the two versions' boards apart: v4.2.1 has no status row and no document panel, the row title
    「最慢请求」, the two sum rows of D and 2 decimals for 命中率."""
    panels = []
    for x in b.get("panels") or []:
        panels += [x] + (x.get("panels") or [])
    titles = [x.get("title") or "" for x in panels]
    sql = "\n".join(t.get("rawSql") or "" for x in panels for t in x.get("targets") or [])
    dec = None
    for x in panels:
        for ov in (x.get("fieldConfig") or {}).get("overrides") or []:
            if (ov.get("matcher") or {}).get("options") == "命中率":
                dec = next((q.get("value") for q in ov.get("properties") or [] if q.get("id") == "decimals"), dec)
    return {"状态行": any(t in STATUS_TITLES for t in titles), "请求文档": "请求文档" in titles,
            "行标题「最慢请求」": "最慢请求" in titles, "D 侧两行合计": all(r in sql for r in SUM_ROWS), "命中率小数位": dec}


def features_want(ver):
    new = ver != PREVIOUS
    return {"状态行": not new, "请求文档": not new, "行标题「最慢请求」": new, "D 侧两行合计": new, "命中率小数位": 2 if new else 0}


def features_text(f):
    yes = lambda v: "有" if v is True else "无" if v is False else str(v)
    return "，".join("%s %s" % (k, yes(v)) for k, v in f.items())


def fetcher_url(p):
    try:
        return json.loads(read(os.path.join(p.cdir, "ingest.json"))).get("fetcher_url", "").rstrip("/")
    except (OSError, ValueError):
        return ""


def fetcher_status(p):
    try:
        with urllib.request.urlopen(fetcher_url(p) + "/pd_diag/v1/status", timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"_error": str(getattr(e, "reason", e))[:120]}


def ch_count(g, p, sql):
    """One count through the cluster's Grafana data source (the read-only account)."""
    ds = env_file(os.path.join(p.cdir, "grafana.env")).get("GRAFANA_DS_UID")
    q = {"refId": "A", "datasource": {"type": PLUGIN, "uid": ds}, "rawSql": sql, "format": 1, "queryType": "table", "editorType": "sql"}
    now = int(time.time() * 1000)
    code, r = g.call("POST", "/api/ds/query", {"queries": [q], "from": str(now - 3600000), "to": str(now)})
    res = ((r or {}).get("results") or {}).get("A") or {}
    if res.get("error") or code != 200:
        return None, str(res.get("error") or (r or {}).get("message") or code)[:150]
    for fr in res.get("frames") or []:
        cols = (fr.get("data") or {}).get("values") or []
        if cols and cols[0]:
            return int(cols[0][0] or 0), None
    return 0, None


def app_mount(container):
    rc, out = run(["docker", "inspect", container, "--format", '{{range .Mounts}}{{if eq .Destination "/app"}}{{.Source}}{{end}}{{end}}'])
    return out.strip() if rc == 0 else ""


def cmd_update_before(p, o):
    sums_check(o, "发布包", RELEASE_TAR)
    e = env_file(os.path.join(p.prj, ".env"))
    o.check(e.get("PANEL2_VERSION") == PREVIOUS, "项目 .env 中 PANEL2_VERSION=%s" % PREVIOUS,
            "项目 .env 中 PANEL2_VERSION=%s，应为 %s" % (e.get("PANEL2_VERSION"), PREVIOUS))
    old = release_dir(p, PREVIOUS)
    o.check(os.path.isfile(os.path.join(old, "VERSION")) and read(os.path.join(old, "VERSION")).strip() == PREVIOUS,
            "发布目录 %s 在" % old, "没有发布目录 %s" % old)
    bk = os.path.join(p.backup, ".env")
    o.check(not os.path.exists(bk) or same(bk, os.path.join(p.prj, ".env")), "备份目录中没有 .env，或与现在的 .env 相同（可以备份）",
            "备份目录 %s 中已有不同的 .env：先确认它的来历" % p.backup)
    st = inspect(p.ingest)
    o.check(st[0] == "running", "入库进程 %s 在运行" % p.ingest, "入库进程 %s 状态为 %s" % (p.ingest, st[0]))
    # the cluster side is updated first: the fetcher runs on v4.2.1's segment definition, the ingest has written it
    want = None
    with_tar = os.path.join(HERE, RELEASE_TAR)
    if os.path.isfile(with_tar):
        import tarfile
        with tarfile.open(with_tar) as t:
            b = t.extractfile("%s/cluster/node/segments.json" % VERSION).read()
        want = "%s@%s" % (json.loads(b.decode("utf-8")).get("config_id", "?"), hashlib.sha1(b).hexdigest()[:8])
    s = fetcher_status(p)
    o.check(want and s.get("config_version") == want, "采集进程的段定义版本为 %s（集群侧已更新）" % want,
            "采集进程的段定义版本为 %s，应为 %s：先完成集群侧的更新%s" % (s.get("config_version"), want,
                                                       "（%s）" % s["_error"] if "_error" in s else ""))
    g = Grafana()
    t0 = time.time()
    while True:
        k, err = ch_count(g, p, "SELECT count() FROM vllm_pd.segment_def FINAL WHERE config_version = '%s'" % (want or "").replace("'", ""))
        if (k or 0) > 0 or err or time.time() - t0 > 120:
            break
        time.sleep(10)
    o.check((k or 0) > 0, "ClickHouse 段定义表中已有 %s（%d 段）" % (want, k or 0),
            "ClickHouse 段定义表中还没有 %s：%s" % (want, err or "入库进程还没有取得新的段定义"))


def cmd_updated(p, o, ver):
    if ver not in (VERSION, PREVIOUS):
        o.fail("版本应为 %s 或 %s" % (VERSION, PREVIOUS))
        return
    e = env_file(os.path.join(p.prj, ".env"))
    bk = os.path.join(p.backup, ".env")
    if o.check(os.path.isfile(bk), "备份目录中有 .env", "备份目录 %s 中没有 .env" % p.backup):
        b = env_file(bk)
        rest = {k: v for k, v in e.items() if k != "PANEL2_VERSION"} == {k: v for k, v in b.items() if k != "PANEL2_VERSION"}
        o.check(e.get("PANEL2_VERSION") == ver and rest, "项目 .env 中 PANEL2_VERSION=%s，其余各行与备份相同" % ver,
                "项目 .env 中 PANEL2_VERSION=%s（应为 %s）%s" % (e.get("PANEL2_VERSION"), ver, "" if rest else "，其余各行与备份不同"))
    seg = os.path.join(release_dir(p, ver), "cluster", "node", "segments.json")
    want = seg_version(seg) if os.path.isfile(seg) else None
    o.check(want is not None, "发布目录 %s 在" % release_dir(p, ver), "没有发布目录 %s" % release_dir(p, ver))
    s = fetcher_status(p)
    mism = (s.get("fetcher") or {}).get("config_mismatch")
    o.check(s.get("config_version") == want and mism == [], "采集进程的段定义版本为 %s，各实例相同" % want,
            "采集进程的段定义版本为 %s（应为 %s），与采集进程不同的实例：%s%s" % (
                s.get("config_version"), want, "、".join(mism or []) or "无", "（%s）" % s["_error"] if "_error" in s else ""))
    mount = app_mount(p.ingest)
    okm = mount == release_dir(p, PREVIOUS) or (ver == VERSION and mount == release_dir(p, VERSION))
    o.check(okm, "入库进程挂载的发布目录为 %s" % mount, "入库进程挂载的发布目录为 %s，应为 %s" % (mount or "（读不到）", release_dir(p, PREVIOUS)))
    _, uid = board_names(p)
    wantf = features_want(ver)
    f = os.path.join(p.cdir, "boards", "%s-request-%s.json" % (p.name, p.cluster))
    try:
        got = board_features(json.loads(read(f)))
        o.check(got == wantf and (os.stat(f).st_mode & 0o777) == 0o644, "看板文件为 %s 的看板（%s），权限 644" % (ver, features_text(got)),
                "看板文件不是 %s 的看板：%s；权限 %o" % (ver, features_text(got), os.stat(f).st_mode & 0o777))
    except (OSError, ValueError) as ex:
        o.fail("读不到看板文件 %s：%s" % (f, ex))
    g = Grafana()
    t0 = time.time()
    while True:
        code, b = g.call("GET", "/api/dashboards/uid/" + uid)
        got = board_features((b or {}).get("dashboard") or {}) if code == 200 else None
        if got == wantf or time.time() - t0 > 120:
            break
        time.sleep(10)
    o.check(got == wantf, "Grafana 中的看板 %s 已是 %s 的看板" % (uid, ver),
            "Grafana 中的看板 %s：%s" % (uid, features_text(got) if got else "返回码 %s" % code))


def main():
    a = sys.argv[1:]
    cmds = ("before", "release", "files", "up", "board", "data", "removed", "update-before", "updated")
    if not a or a[0] not in cmds or len(a) < (2 if a[0] == "release" else 4 if a[0] == "updated" else 3):
        print(__doc__.split("\n\n")[1])
        return 2
    opts = {}
    for k in ("--proxy", "--minutes"):
        if k in a:
            i = a.index(k)
            opts[k], a = a[i + 1], a[:i] + a[i + 2:]
    if a[0] == "before" and "--proxy" not in opts:
        print("before 要加 --proxy <proxy 所在机器的地址>")
        return 2
    p = Paths(a[1], a[2] if len(a) > 2 else None)
    o = Out()
    print("面板二 %s 监控机侧检查 %s：项目 %s%s" % (VERSION, a[0], p.name, "，集群 %s" % p.cluster if p.cluster else ""))
    if a[0] == "before":
        cmd_before(p, o, opts["--proxy"])
    elif a[0] == "release":
        cmd_release(p, o)
    elif a[0] == "files":
        cmd_files(p, o)
    elif a[0] == "up":
        cmd_up(p, o)
    elif a[0] == "board":
        cmd_board(p, o)
    elif a[0] == "data":
        cmd_data(p, o, int(opts.get("--minutes") or 60))
    elif a[0] == "update-before":
        cmd_update_before(p, o)
    elif a[0] == "updated":
        cmd_updated(p, o, a[3])
    else:
        cmd_removed(p, o)
    return o.finish()


if __name__ == "__main__":
    sys.exit(main())
