#!/usr/bin/env python3
"""监控机 Grafana 面板操作的只读检查。

用法（root）：python3 -I -S -B /data/grafana/panels/tools/panels_check.py <子命令> [参数]

  folders                         folders.yaml 与 Grafana 文件夹一致；各提供者和 cluster.env 引用的文件夹都在 folders.yaml 中
  folder-empty <文件夹 UID>         删除文件夹之前：文件夹中没有看板和下级文件夹，也没有提供者或 cluster.env 引用它
  panel1-new <项目> <集群>          面板一加集群：启动前核对 cluster.env、inventory.json、compose.yaml 和端口
  panel1 <项目> [<集群>]            面板一：生成文件与发布目录一致；看板、数据源、Prometheus 正常
  panel1-mount <项目> <集群>        面板一改挂载前后：运行中的 Prometheus 读哪个目录；面板二标记段与项目目录中的文件一致；告警规则已加载
  panel1-removed <项目> <集群>      面板一删集群之后：容器、看板、数据源、提供者都已删除
  panel2-removed <项目> <集群>      面板二删集群之后：容器、看板、数据源、提供者都已删除
  panel2-ch <项目> <集群>           面板二 ClickHouse：容器与主机端口、内存上限、保留天数、口令副本与登录、入库进程、Grafana 数据源
  panel2-passwords <项目> <集群>    面板二：五个文件中的口令副本一致（只比较摘要），运行中的容器与文件一致，三个账号能登录
  panel2-datadir <项目> <集群>      删除数据目录之前：目录已改名为 .removed，没有容器挂载它；列出文件数和大小
  datasource <项目> <数据源 UID>     Grafana 数据源：文件中的定义唯一、Grafana 中为预置且与文件一致、连接测试通过
  datasource-unused <数据源 UID>    删除数据源之前：Grafana 中没有看板引用它
  datasource-removed <项目> <UID>   删除数据源之后：文件中已删除，Grafana 中已没有
  boards <看板目录>                 自定义看板：目录中的看板文件合法、UID 不重复，Grafana 中为预置看板且在提供者的文件夹中
  board-removed <看板 UID>          自定义看板删除之后：Grafana 中和各看板目录中都没有这个 UID

逐项打印一行「通过　<项目>：<结果>」或「不通过　<项目>：<原因>」，最后一行 RESULT: OK 或 RESULT: FAIL。
只读：不写文件，不启动子进程，不重新加载；对 Grafana、Prometheus、ClickHouse 和 Docker 只发 GET 请求。
需要等待 Grafana 读取看板文件的项（约 10 秒生效）最多重查 30 秒。
退出码：0 全部通过；1 有不通过的项；2 参数错误。
"""
import glob
import http.client
import importlib.util
import json
import os
import re
import socket
import sys
import time
import urllib.parse

P = "/data/grafana/panels"
PANEL1 = ("vllm-panel1", "vllm-test-panel1")
PANEL2 = ("vllm-panel2", "vllm-test-panel2")
PROJECTS = PANEL1 + PANEL2 + ("other-panel1",)
CRED = "/root/.vllm-pd-grafana.env"
DOCKER_SOCK = "/var/run/docker.sock"

BAD = 0


def ok(item, text):
    print("通过　%s：%s" % (item, text), flush=True)


def bad(item, text):
    global BAD
    BAD += 1
    print("不通过　%s：%s" % (item, text), flush=True)


def check(item):
    """装饰器：函数返回通过时的结果文字；抛出 Problem 或其他异常即为不通过。"""
    def wrap(fn):
        def run(*a):
            name = item % tuple(a[:item.count("%s")])
            try:
                ok(name, fn(*a))
            except Problem as e:
                bad(name, str(e))
            except Exception as e:  # 读取出错也算不通过，写明原因
                bad(name, "检查出错：%s: %s" % (type(e).__name__, e))
        return run
    return wrap


class Problem(Exception):
    pass


def need(cond, text):
    if not cond:
        raise Problem(text)


# ---------------------------------------------------------------- 读取

def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_env(path):
    out = {}
    for raw in read(path).splitlines():
        line = raw.split("#", 1)[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k.strip()] = v
    return out


def read_tsv(path):
    rows = [l.split("\t") for l in read(path).splitlines() if l.strip()]
    return rows[1:] if rows and rows[0][0].upper() in ("UID", "#UID") else rows


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=20)
        self.sock_path = path

    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(20)
        s.connect(self.sock_path)
        self.sock = s


def docker(path):
    host = os.environ.get("DOCKER_HOST", "")  # 与 docker 命令相同：未设置时用本机套接字
    if host.startswith("tcp://"):
        u = urllib.parse.urlsplit(host)
        c = http.client.HTTPConnection(u.hostname, u.port or 2375, timeout=20)
    else:
        c = UnixHTTP(host[len("unix://"):] if host.startswith("unix://") else DOCKER_SOCK)
    c.request("GET", path)
    r = c.getresponse()
    body = r.read()
    c.close()
    if r.status == 404:
        return None
    if r.status != 200:
        raise Problem("Docker 接口 GET %s：HTTP %d" % (path, r.status))
    return json.loads(body.decode("utf-8"))


def http_get(base, path, headers=None, timeout=20):
    u = urllib.parse.urlsplit(base)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    c = cls(u.hostname, u.port or (443 if u.scheme == "https" else 80), timeout=timeout)
    c.request("GET", (u.path.rstrip("/") + path), headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body.decode("utf-8", "replace")


class Grafana:
    def __init__(self):
        v = read_env(CRED)
        self.url = v.get("GRAFANA_URL", "").rstrip("/")
        if v.get("GRAFANA_TOKEN"):
            self.h = {"Authorization": "Bearer " + v["GRAFANA_TOKEN"]}
        else:
            import base64
            tok = base64.b64encode(("%s:%s" % (v.get("GRAFANA_USER", "admin"), v.get("GRAFANA_PASSWORD", ""))).encode())
            self.h = {"Authorization": "Basic " + tok.decode()}
        self.h["Accept"] = "application/json"
        self._boards = {}

    def get(self, path, allow404=False):
        code, body = http_get(self.url, path, self.h)
        if code == 404 and allow404:
            return None
        if code != 200:
            raise Problem("Grafana GET %s：HTTP %d %s" % (path, code, body[:120]))
        return json.loads(body)

    def board(self, uid):
        if uid not in self._boards:
            self._boards[uid] = self.get("/api/dashboards/uid/" + urllib.parse.quote(uid), allow404=True)
        return self._boards[uid]

    def folders(self):
        out, todo = [], [None]
        while todo:
            parent = todo.pop()
            q = "/api/folders?limit=1000" + ("&parentUid=" + urllib.parse.quote(parent) if parent else "")
            for f in self.get(q):
                out.append({"uid": f["uid"], "title": f["title"], "parent": parent})
                todo.append(f["uid"])
        return out


def compose_services(path):
    """面板 compose.yaml 中的服务：{服务名: {container_name, ports, volumes, image, restart, environment}}。
    只认整理包模板的写法（锚点 x-prometheus 中的公共项、行内列表的 ports）。"""
    text = read(path)
    common, svcs, cur, key, base = {}, {}, None, None, None
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ind = len(line) - len(line.lstrip())
        s = line.strip()
        if ind == 0:
            base = s.split(":", 1)[0]
            cur = common if base.startswith("x-") else None
            continue
        if base == "services" and ind == 2:
            cur = svcs.setdefault(s.rstrip(":"), {})
            for k, v in common.items():
                cur.setdefault(k, list(v) if isinstance(v, list) else v)
            continue
        if cur is None:
            continue
        if s.startswith("- "):
            if key:
                cur.setdefault(key, []).append(s[2:].strip().strip('"'))
            continue
        k, _, v = s.partition(":")
        key = k.strip()
        v = v.strip()
        if key == "<<":
            continue
        if v.startswith("["):
            cur[key] = [x.strip().strip('"') for x in v.strip("[]").split(",") if x.strip()]
        elif v:
            cur[key] = v.strip('"')
        else:
            cur[key] = []
    return svcs


def subst(v, env):
    return re.sub(r"\$\{(\w+)\}", lambda m: env.get(m.group(1), m.group(0)), v)


def listening():
    ports = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = read(f).splitlines()[1:]
        except OSError:
            continue
        for l in lines:
            parts = l.split()
            if len(parts) > 3 and parts[3] == "0A":
                ports.add(int(parts[1].rsplit(":", 1)[1], 16))
    return ports


def provider_entries(path):
    """看板提供者文件中的条目：[{name, folderUid, path}]。"""
    out, item = [], None
    for raw in read(path).splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        m = re.match(r"^\s*-\s+name:\s*(.*)$", line)
        if m:
            item = {"name": m.group(1).strip().strip("\"'")}
            out.append(item)
            continue
        m = re.match(r"^\s+(folderUid|path):\s*(.*)$", line)
        if m and item is not None:
            item[m.group(1)] = m.group(2).strip().strip("\"'")
    return out


def datasource_entries(path):
    """数据源预置文件中 datasources 下的条目：[{name, uid}]；deleteDatasources 不计。"""
    out, sec, item = [], None, None
    for raw in read(path).splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\w+):", line)
        if m:
            sec = m.group(1)
            continue
        if sec != "datasources":
            continue
        m = re.match(r"^\s*-\s+(?:\{)?(\w+):\s*(.*)$", line)
        if m:
            item = {}
            out.append(item)
        else:
            m = re.match(r"^\s{4}(\w+):\s*(.*)$", line)
        if m and item is not None and m.group(1) in ("name", "uid"):
            item[m.group(1)] = m.group(2).split(",")[0].strip().strip("}").strip().strip("\"'")
    return out


def port_ranges(text):
    out = []
    for part in text.replace(" ", "").split(","):
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if m:
            out.append((int(m.group(1)), int(m.group(2) or m.group(1)) + 9))
    return out


def declared_ports():
    """[(端口, 项目, 容器名)]：grafana 与两个面板一项目 compose.yaml 中发布到主机的端口。"""
    out = []
    files = [("vllm-grafana", os.path.join(P, "grafana", "compose.yaml"))]
    files += [(p, os.path.join(P, "projects", p, "compose.yaml")) for p in PANEL1]
    for proj, f in files:
        for name, s in compose_services(f).items():
            for port in s.get("ports", []):
                out.append((int(port.split(":")[-2]), proj, s.get("container_name", name)))
    return out


def same_mounts(c, want):
    """want：[(来源, 容器内路径, 只读)]，来源为绝对路径或数据卷名。"""
    have = set()
    for m in c.get("Mounts") or []:
        src = m.get("Name") if m.get("Type") == "volume" else m.get("Source")
        have.add((src, m.get("Destination"), not m.get("RW", True)))
    return have == set(want), have


def volume_spec(v, base, env):
    parts = subst(v, env).split(":")
    src, dst, ro = parts[0], parts[1], len(parts) > 2 and "ro" in parts[2].split(",")
    if src.startswith("./") or src.startswith("/"):
        src = os.path.normpath(os.path.join(base, src))
    return src, dst, ro


def folders_yaml():
    out = []
    item = re.compile(r"^\s*-\s*\{(.*)\}\s*$")
    for raw in read(os.path.join(P, "grafana", "folders.yaml")).splitlines():
        m = item.match(raw.split("#", 1)[0])
        if m:
            d = {}
            for part in m.group(1).split(","):
                k, _, v = part.partition(":")
                d[k.strip()] = v.strip().strip("\"'")
            out.append(d)
    return out


def load_render():
    path = os.path.join(P, "tools", "panel1_render.py")
    spec = importlib.util.spec_from_file_location("panel1_render_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def expected_files(r, project):
    """按 panel1_render.py 的规则在内存中生成本项目的文件：[(路径, 内容)]，以及集群列表。"""
    pdir = os.path.join(P, "projects", project)
    version = r.read_env(os.path.join(pdir, ".env"))["PANEL1_VERSION"]
    release = os.path.join(P, "releases", project, version)
    gen = r.load_generator(release)
    titles = r.folder_titles()
    cdir = os.path.join(pdir, "clusters")
    names = sorted(n for n in os.listdir(cdir) if os.path.isfile(os.path.join(cdir, n, "cluster.env")))
    clusters, intervals, files = [], {}, []
    for n in names:
        c = r.read_env(os.path.join(cdir, n, "cluster.env"))
        miss = [k for k in r.CLUSTER_KEYS if not c.get(k) or "<" in c[k]]
        need(not miss, "集群 %s 的 cluster.env 缺少 %s" % (n, "、".join(miss)))
        need(c["FOLDER_UID"] in titles, "集群 %s 的 FOLDER_UID 不在 folders.yaml 中" % n)
        inv = json.load(open(os.path.join(cdir, n, "inventory.json"), encoding="utf-8"))
        intervals[n] = inv.get("scrape_interval", "15s")
        clusters.append((n, c))
        ypath = os.path.join(cdir, n, "prometheus", "prometheus.yml")
        old = r.read_text(ypath)
        files.append((ypath, r.prometheus_yml(gen, inv, version, old)))
        for key, tmpl in r.TEMPLATES:
            files.append((os.path.join(cdir, n, "boards", "%s.json" % c[key]),
                          r.board(os.path.join(release, "grafana", "dashboards", tmpl), c, key)))
        extra = [f for f in os.listdir(os.path.join(cdir, n, "boards"))
                 if f.endswith(".json") and f not in ("%s.json" % c["BOARD_UID_P"], "%s.json" % c["BOARD_UID_D"])]
        need(not extra, "集群 %s 的 boards/ 中多了 %s" % (n, "、".join(extra)))
    g = os.path.join(pdir, "grafana")
    files.append((os.path.join(g, "dashboards.yaml"), r.dashboards_yaml(project, clusters, titles)))
    files.append((os.path.join(g, "datasources.yaml"), r.datasources_yaml(clusters, intervals, os.path.join(g, "datasources.yaml"))))
    return files, clusters, version




# ---------------------------------------------------------------- 本脚本的公共读取

def compose_volumes(path):
    """compose.yaml 顶层 volumes 下声明的数据卷名。"""
    out, top = set(), None
    for raw in read(path).splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ind = len(line) - len(line.lstrip())
        if ind == 0:
            top = line.split(":", 1)[0]
        elif top == "volumes" and ind == 2:
            out.add(line.strip().split(":", 1)[0])
    return out


def all_declared_ports():
    """[(端口, 项目, 服务, 容器名)]：Grafana 与各项目 compose.yaml 中发布到主机的端口。"""
    files = [("vllm-grafana", os.path.join(P, "grafana", "compose.yaml"))]
    files += [(p, os.path.join(P, "projects", p, "compose.yaml")) for p in PROJECTS]
    out = []
    for proj, f in files:
        if not os.path.isfile(f):
            continue
        for name, s in compose_services(f).items():
            for port in s.get("ports", []):
                out.append((int(port.split(":")[-2]), proj, name, s.get("container_name", name)))
    return out


def all_providers():
    """[(项目, 提供者条目)]：各项目 grafana/dashboards.yaml 中的看板提供者。"""
    out = []
    for p in PROJECTS:
        f = os.path.join(P, "projects", p, "grafana", "dashboards.yaml")
        if os.path.isfile(f):
            out += [(p, e) for e in provider_entries(f)]
    return out


def published(containers):
    bound = {}
    for c in containers:
        for b in (c.get("Ports") or []):
            if b.get("PublicPort"):
                bound.setdefault(b["PublicPort"], set()).add(c["Names"][0].lstrip("/"))
    return bound


def wait_for(fn, seconds=30):
    """重复执行 fn 直到它不再抛出 Problem，最多 seconds 秒；返回 fn 的结果。"""
    end = time.time() + seconds
    while True:
        try:
            return fn()
        except Problem:
            if time.time() >= end:
                raise
            time.sleep(3)


def project_dir(project, allowed):
    if project not in allowed:
        raise SystemExit("项目应为 %s 之一，而不是 %s" % ("、".join(allowed), project))
    return os.path.join(P, "projects", project)


# ---------------------------------------------------------------- folders

@check("folders.yaml 的写法")
def c_folders_yaml():
    fs = folders_yaml()
    need(fs, "grafana/folders.yaml 中没有文件夹")
    uids = [f.get("uid", "") for f in fs]
    dup = sorted({u for u in uids if uids.count(u) > 1})
    need(not dup, "UID 重复：%s" % "、".join(dup))
    bad_uid = [u for u in uids if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", u)]
    need(not bad_uid, "UID 只能由字母、数字、- 和 _ 组成，最长 40 个字符：%s" % "、".join(bad_uid))
    need(all(f.get("title") for f in fs), "有文件夹没有 title")
    known = set(uids)
    orphan = ["%s（上级 %s）" % (f["uid"], f["parent"]) for f in fs if f.get("parent") and f["parent"] not in known]
    need(not orphan, "上级不在 folders.yaml 中：%s" % "、".join(orphan))
    return "%d 个文件夹，UID 不重复，上级都在文件中" % len(fs)


@check("folders.yaml 与 Grafana 文件夹")
def c_folders_grafana(g):
    have = {f["uid"]: f for f in g.folders()}
    want = {f["uid"]: f for f in folders_yaml()}
    diff = []
    for u, f in want.items():
        h = have.get(u)
        if not h:
            diff.append("Grafana 中缺少 %s（%s）" % (f.get("title"), u))
        elif h["title"] != f.get("title") or (h["parent"] or "") != f.get("parent", ""):
            diff.append("%s 的名称或上级与 folders.yaml 不同" % u)
    extra = ["%s（%s）" % (h["title"], u) for u, h in have.items() if u not in want]
    if extra:
        diff.append("Grafana 中有 folders.yaml 之外的文件夹：%s" % "、".join(sorted(extra)))
    need(not diff, "；".join(diff))
    return "%d 个文件夹，名称和上级一致，没有多余的文件夹" % len(want)


@check("看板引用的文件夹")
def c_folders_used():
    known = {f["uid"] for f in folders_yaml()}
    miss = []
    for p, e in all_providers():
        if e.get("folderUid") and e["folderUid"] not in known:
            miss.append("%s 的提供者 %s 引用 %s" % (p, e["name"], e["folderUid"]))
    for p in PANEL1:
        for f in sorted(glob.glob(os.path.join(P, "projects", p, "clusters", "*", "cluster.env"))):
            u = read_env(f).get("FOLDER_UID", "")
            if u not in known:
                miss.append("%s 引用 %s" % (os.path.relpath(f, P), u))
    need(not miss, "不在 folders.yaml 中：%s" % "；".join(miss))
    return "各看板提供者和 cluster.env 引用的文件夹都在 folders.yaml 中"


def cmd_folders(args):
    c_folders_yaml()
    c_folders_grafana(Grafana())
    c_folders_used()


@check("文件夹 %s 可以删除")
def c_folder_empty(uid):
    g = Grafana()
    f = g.get("/api/folders/" + urllib.parse.quote(uid), allow404=True)
    need(f, "Grafana 中没有文件夹 %s" % uid)
    boards = g.get("/api/search?type=dash-db&limit=5000&folderUIDs=" + urllib.parse.quote(uid))
    need(not boards, "文件夹中还有看板：%s" % "、".join(b["uid"] for b in boards))
    subs = g.get("/api/folders?limit=1000&parentUid=" + urllib.parse.quote(uid))
    need(not subs, "文件夹中还有下级文件夹：%s" % "、".join(x["title"] for x in subs))
    refs = ["%s 的提供者 %s" % (p, e["name"]) for p, e in all_providers() if e.get("folderUid") == uid]
    for p in PANEL1:
        for ce in glob.glob(os.path.join(P, "projects", p, "clusters", "*", "cluster.env")):
            if read_env(ce).get("FOLDER_UID") == uid:
                refs.append(os.path.relpath(ce, P))
    need(not refs, "仍被引用：%s" % "、".join(refs))
    return "「%s」中没有看板和下级文件夹，没有提供者或 cluster.env 引用它" % f["title"]


def cmd_folder_empty(args):
    c_folder_empty(args[0])


# ---------------------------------------------------------------- 面板一

def cluster_env(pdir, cluster):
    f = os.path.join(pdir, "clusters", cluster, "cluster.env")
    need(os.path.isfile(f), "没有 %s" % f)
    c = read_env(f)
    keys = ("DISPLAY_NAME", "FOLDER_UID", "BOARD_UID_P", "BOARD_UID_D", "DATASOURCE_NAME", "DATASOURCE_UID",
            "PROMETHEUS_CONTAINER")
    miss = [k for k in keys if not c.get(k) or "<" in c[k]]
    need(not miss, "%s 中缺少或未填：%s" % (f, "、".join(miss)))
    return c


@check("面板一 %s：cluster.env")
def c_p1_env(project, cluster, g):
    pdir = project_dir(project, PANEL1)
    c = cluster_env(pdir, cluster)
    titles = {f["uid"]: f.get("title") for f in folders_yaml()}
    need(c["FOLDER_UID"] in titles, "FOLDER_UID %s 不在 folders.yaml 中" % c["FOLDER_UID"])
    need(g.get("/api/folders/" + urllib.parse.quote(c["FOLDER_UID"]), allow404=True),
         "Grafana 中还没有文件夹 %s：先执行 grafana_folders.py" % c["FOLDER_UID"])
    clash = []
    for p in PANEL1:
        for f in glob.glob(os.path.join(P, "projects", p, "clusters", "*", "cluster.env")):
            n = os.path.basename(os.path.dirname(f))
            if p == project and n == cluster:
                continue
            o = read_env(f)
            for k in ("BOARD_UID_P", "BOARD_UID_D", "DATASOURCE_NAME", "DATASOURCE_UID", "PROMETHEUS_CONTAINER"):
                if o.get(k) == c[k]:
                    clash.append("%s 与 %s/%s 相同" % (k, p, n))
    need(not clash, "；".join(clash))
    for k in ("BOARD_UID_P", "BOARD_UID_D"):
        b = g.get("/api/dashboards/uid/" + urllib.parse.quote(c[k]), allow404=True)
        need(not b, "Grafana 中已有看板 %s（%s）" % (c[k], b and b["dashboard"].get("title")))
    for d in g.get("/api/datasources"):
        need(d["uid"] != c["DATASOURCE_UID"] and d["name"] != c["DATASOURCE_NAME"],
             "Grafana 中已有数据源 %s（%s）" % (d["name"], d["uid"]))
    return "各项已填；文件夹 %s（%s）已在 Grafana 中；看板 UID、数据源、容器名与其他集群和 Grafana 中已有的不重复" % (
        titles[c["FOLDER_UID"]], c["FOLDER_UID"])


@check("面板一 %s：inventory.json")
def c_p1_inventory(project, cluster):
    pdir = project_dir(project, PANEL1)
    f = os.path.join(pdir, "clusters", cluster, "inventory.json")
    need(os.path.isfile(f), "没有 %s" % f)
    try:
        inv = json.load(open(f, encoding="utf-8"))
    except ValueError as e:
        raise Problem("%s 不是合法的 JSON：%s" % (f, e))
    r = load_render()
    version = r.read_env(os.path.join(pdir, ".env"))["PANEL1_VERSION"]
    gen = r.load_generator(os.path.join(P, "releases", project, version))
    try:
        text = r.prometheus_yml(gen, inv, version, None)
    except SystemExit as e:
        raise Problem("按面板一 %s 生成抓取配置出错：%s" % (version, e))
    jobs = re.findall(r"job_name:\s*['\"]?([^'\"\s]+)", text)
    return "按面板一 %s 能生成抓取配置：抓取任务 %d 个（%s）" % (version, len(jobs), "、".join(jobs))


@check("面板一 %s：compose.yaml 与端口")
def c_p1_compose(project, cluster, containers):
    pdir = project_dir(project, PANEL1)
    c = cluster_env(pdir, cluster)
    env = read_env(os.path.join(pdir, ".env"))
    svcs = compose_services(os.path.join(pdir, "compose.yaml"))
    name = "prometheus-" + cluster
    need(name in svcs, "compose.yaml 中没有服务 %s" % name)
    s = svcs[name]
    need(s.get("container_name") == c["PROMETHEUS_CONTAINER"],
         "服务 %s 的 container_name 应为 %s（cluster.env 中的 PROMETHEUS_CONTAINER）" % (name, c["PROMETHEUS_CONTAINER"]))
    ports = s.get("ports", [])
    need(len(ports) == 1 and ports[0].endswith(":9090"), "服务 %s 的 ports 应为一项「<主机端口>:9090」" % name)
    port = int(ports[0].split(":")[-2])
    ranges = port_ranges(env.get("PORT_BASES", ""))
    need(any(lo <= port <= hi for lo, hi in ranges), "端口 %d 不在 %s 的端口段 %s 中" % (port, project, env.get("PORT_BASES")))
    need(port % 10 == 2, "端口 %d 应为基址（10 的整数倍）加 2" % port)
    others = [(pp, n) for pt, pp, sv, n in all_declared_ports() if pt == port and n != c["PROMETHEUS_CONTAINER"]]
    need(not others, "端口 %d 已由 %s 声明" % (port, "、".join("%s/%s" % x for x in others)))
    owners = published(containers).get(port, set()) - {c["PROMETHEUS_CONTAINER"]}
    need(not owners, "端口 %d 已被容器 %s 发布" % (port, "、".join(sorted(owners))))
    mine = docker("/containers/%s/json" % c["PROMETHEUS_CONTAINER"])
    need(mine or port not in listening(), "端口 %d 已被本机其他进程监听" % port)
    vols = [volume_spec(v, pdir, env) for v in s.get("volumes", [])]
    cfg = (os.path.join(pdir, "clusters", cluster, "prometheus"), "/etc/prometheus", True)
    need(cfg in vols, "服务 %s 应挂载 ./clusters/%s/prometheus:/etc/prometheus:ro" % (name, cluster))
    data = [v for v in vols if v[1] == "/prometheus"]
    need(len(data) == 1 and not data[0][0].startswith("/"), "服务 %s 应把一个数据卷挂载到 /prometheus" % name)
    need(data[0][0] in compose_volumes(os.path.join(pdir, "compose.yaml")),
         "数据卷 %s 没有写在 compose.yaml 顶层的 volumes 下" % data[0][0])
    return "服务 %s：容器 %s，主机端口 %d（基址 %d），数据卷 %s；端口未被其他服务、容器或进程占用" % (
        name, c["PROMETHEUS_CONTAINER"], port, port - 2, data[0][0])


def cmd_panel1_new(args):
    g = Grafana()
    c_p1_env(args[0], args[1], g)
    c_p1_inventory(args[0], args[1])
    c_p1_compose(args[0], args[1], docker("/containers/json?all=1"))


@check("面板一 %s：生成文件与发布目录一致")
def c_p1_render(project, cluster, store):
    project_dir(project, PANEL1)
    r = load_render()
    files, clusters, version = expected_files(r, project)
    if cluster:
        need(any(n == cluster for n, _ in clusters), "项目中没有集群 %s" % cluster)
    diff = [os.path.relpath(p, P) for p, text in files if r.read_text(p) != text]
    need(not diff, "与按面板一 %s 生成的结果不同（先执行 panel1_render.py）：%s" % (version, "、".join(diff)))
    store["clusters"] = [(n, c) for n, c in clusters if not cluster or n == cluster]
    return "%d 个集群，%d 个文件与按面板一 %s 生成的结果相同" % (len(clusters), len(files), version)


@check("面板一 %s：看板、数据源和 Prometheus")
def c_p1_live(project, cluster, store):
    clusters = store.get("clusters")
    need(clusters is not None, "生成文件检查未通过，本项跳过")
    pdir = os.path.join(P, "projects", project)
    env = read_env(os.path.join(pdir, ".env"))
    svcs = compose_services(os.path.join(pdir, "compose.yaml"))
    g = Grafana()

    def grafana_side():
        dnow = {d["uid"]: d for d in g.get("/api/datasources")}
        issues = []
        for n, c in clusters:
            for key in ("BOARD_UID_P", "BOARD_UID_D"):
                b = g.get("/api/dashboards/uid/" + urllib.parse.quote(c[key]), allow404=True)
                f = json.load(open(os.path.join(pdir, "clusters", n, "boards", c[key] + ".json"), encoding="utf-8"))
                if not b:
                    issues.append("看板 %s 不在 Grafana 中" % c[key])
                elif not b["meta"].get("provisioned"):
                    issues.append("看板 %s 不是预置看板" % c[key])
                elif b["meta"].get("folderUid") != c["FOLDER_UID"]:
                    issues.append("看板 %s 不在文件夹 %s 中" % (c[key], c["FOLDER_UID"]))
                elif b["dashboard"].get("title") != f["title"] or b["dashboard"].get("version") is None:
                    issues.append("看板 %s 的标题与文件不同（Grafana 尚未读取新文件）" % c[key])
            d = dnow.get(c["DATASOURCE_UID"])
            if not d:
                issues.append("数据源 %s 不在 Grafana 中（执行 grafana_reload.py）" % c["DATASOURCE_UID"])
            elif d["name"] != c["DATASOURCE_NAME"] or not d.get("readOnly"):
                issues.append("数据源 %s 的名称不符或不是预置数据源" % c["DATASOURCE_UID"])
        need(not issues, "；".join(issues[:6]))

    wait_for(grafana_side)
    issues, tot, up = [], 0, 0
    for n, c in clusters:
        svc = [s for s in svcs.values() if s.get("container_name") == c["PROMETHEUS_CONTAINER"]]
        if not svc:
            issues.append("compose.yaml 中没有容器 %s" % c["PROMETHEUS_CONTAINER"])
            continue
        svc = svc[0]
        ct = docker("/containers/%s/json" % c["PROMETHEUS_CONTAINER"])
        if not ct or not ct["State"].get("Running"):
            issues.append("容器 %s 没有运行" % c["PROMETHEUS_CONTAINER"])
            continue
        if (ct["Config"].get("Labels") or {}).get("com.docker.compose.project") != project:
            issues.append("容器 %s 不由 %s 的 compose 管理" % (c["PROMETHEUS_CONTAINER"], project))
        if ct["Config"]["Image"] != subst(svc.get("image", ""), env):
            issues.append("容器 %s 的镜像是 %s" % (c["PROMETHEUS_CONTAINER"], ct["Config"]["Image"]))
        good, _ = same_mounts(ct, [volume_spec(v, pdir, env) for v in svc.get("volumes", [])])
        if not good:
            issues.append("容器 %s 的挂载与 compose.yaml 不同" % c["PROMETHEUS_CONTAINER"])
        port = int(svc["ports"][0].split(":")[-2])
        cfg_dir = [volume_spec(v, pdir, env)[0] for v in svc.get("volumes", []) if ":/etc/prometheus" in v][0]
        cfg_text = read(os.path.join(cfg_dir, "prometheus.yml"))
        jobs_file = set(re.findall(r"job_name:\s*['\"]?([^'\"\s]+)", cfg_text))

        def prom():
            try:
                code, _ = http_get("http://127.0.0.1:%d" % port, "/-/ready", timeout=10)
                code2, body = http_get("http://127.0.0.1:%d" % port, "/api/v1/status/config", timeout=10)
                code3, tb = http_get("http://127.0.0.1:%d" % port, "/api/v1/targets?state=active", timeout=20)
            except OSError as e:
                raise Problem("Prometheus %s（端口 %d）连不上：%s" % (n, port, e))
            need(code == code2 == code3 == 200, "Prometheus %s 未就绪（HTTP %d/%d/%d）" % (n, code, code2, code3))
            live = set(re.findall(r"job_name:\s*['\"]?([^'\"\s]+)", json.loads(body)["data"]["yaml"]))
            need(live == jobs_file, "Prometheus %s 已加载的抓取任务与 prometheus.yml 不同（执行 SIGHUP）" % n)
            return json.loads(tb)["data"]["activeTargets"]
        try:
            t = wait_for(prom)
        except Problem as e:
            issues.append(str(e))
            continue
        tot += len(t)
        up += sum(1 for x in t if x.get("health") == "up")
    need(not issues, "；".join(issues[:6]))
    return "%d 个集群：两张看板为预置，文件夹和标题与文件一致；数据源为预置；Prometheus 由 compose 管理，配置已加载；抓取目标 %d 个，在线 %d 个" % (
        len(clusters), tot, up)


def cmd_panel1(args):
    store = {}
    cluster = args[1] if len(args) > 1 else None
    c_p1_render(args[0], cluster, store)
    c_p1_live(args[0], cluster, store)


@check("面板一 %s：抓取配置的挂载与面板二标记段")
def c_p1_mount(project, cluster):
    pdir = project_dir(project, PANEL1)
    c = cluster_env(pdir, cluster)
    r = load_render()
    proj_dir = os.path.join(pdir, "clusters", cluster, "prometheus")
    ct = docker("/containers/%s/json" % c["PROMETHEUS_CONTAINER"])
    need(ct and ct["State"].get("Running"), "容器 %s 没有运行" % c["PROMETHEUS_CONTAINER"])
    src = [m["Source"] for m in ct.get("Mounts", []) if m.get("Destination") == "/etc/prometheus"]
    need(src, "容器 %s 没有挂载 /etc/prometheus" % c["PROMETHEUS_CONTAINER"])
    src = src[0]
    where = "项目目录" if os.path.realpath(src) == os.path.realpath(proj_dir) else "整理前目录 %s" % src
    live_blocks = r.PANEL2_BLOCK.findall(read(os.path.join(src, "prometheus.yml")))
    proj_blocks = r.PANEL2_BLOCK.findall(read(os.path.join(proj_dir, "prometheus.yml")))
    need(live_blocks == proj_blocks, "运行中读取的 prometheus.yml 有面板二标记段 %d 段，项目目录中的文件有 %d 段，内容不同（先把运行中读取的文件复制到项目目录，再执行 panel1_render.py）" % (
        len(live_blocks), len(proj_blocks)))
    rules = ""
    if any("rule_files" in b for b in live_blocks):
        port = int([p for p in ct["HostConfig"]["PortBindings"].get("9090/tcp") or [{}]][0].get("HostPort") or 0)
        need(port, "容器 %s 没有发布 9090 端口" % c["PROMETHEUS_CONTAINER"])

        def groups():
            code, body = http_get("http://127.0.0.1:%d" % port, "/api/v1/rules", timeout=10)
            need(code == 200, "Prometheus 规则接口 HTTP %d" % code)
            g = json.loads(body)["data"]["groups"]
            need(g, "标记段引用了规则文件，但 Prometheus 没有加载任何规则组")
            return g
        rules = "；Prometheus 已加载规则组 %d 个" % len(wait_for(groups))
    return "运行中的容器读取%s；面板二标记段 %d 段，与项目目录中的文件相同%s" % (where, len(live_blocks), rules)


def cmd_panel1_mount(args):
    store = {}
    c_p1_render(args[0], args[1], store)
    c_p1_mount(args[0], args[1])


@check("面板一 %s：集群已删除")
def c_p1_removed(project, cluster):
    pdir = project_dir(project, PANEL1)
    saved = os.path.join(P, "backup", "panel1-remove-%s" % cluster, "cluster", "cluster.env")
    need(os.path.isfile(saved), "没有备份的 %s（删除步骤中移到备份目录的集群目录）" % saved)
    c = read_env(saved)
    need(not os.path.exists(os.path.join(pdir, "clusters", cluster)), "%s 仍在" % os.path.join(pdir, "clusters", cluster))
    svcs = compose_services(os.path.join(pdir, "compose.yaml"))
    need("prometheus-" + cluster not in svcs and all(s.get("container_name") != c["PROMETHEUS_CONTAINER"] for s in svcs.values()),
         "compose.yaml 中仍有服务 prometheus-%s" % cluster)
    need(not docker("/containers/%s/json" % c["PROMETHEUS_CONTAINER"]), "容器 %s 仍在" % c["PROMETHEUS_CONTAINER"])
    prov = [e["name"] for p, e in all_providers() if e.get("path", "").endswith("/clusters/%s/boards" % cluster) and p == project]
    need(not prov, "看板提供者中仍有 %s" % "、".join(prov))
    g = Grafana()

    def gone():
        for k in ("BOARD_UID_P", "BOARD_UID_D"):
            need(not g.get("/api/dashboards/uid/" + urllib.parse.quote(c[k]), allow404=True), "Grafana 中仍有看板 %s" % c[k])
        for d in g.get("/api/datasources"):
            need(d["uid"] != c["DATASOURCE_UID"], "Grafana 中仍有数据源 %s（执行 grafana_reload.py）" % c["DATASOURCE_UID"])
    wait_for(gone)
    return "集群目录、compose 服务、容器 %s、看板 %s 和 %s、数据源 %s 都已删除" % (
        c["PROMETHEUS_CONTAINER"], c["BOARD_UID_P"], c["BOARD_UID_D"], c["DATASOURCE_UID"])


def cmd_panel1_removed(args):
    c_p1_removed(args[0], args[1])


# ---------------------------------------------------------------- 面板二

@check("面板二 %s：集群已删除")
def c_p2_removed(project, cluster):
    pdir = project_dir(project, PANEL2)
    saved = os.path.join(P, "backup", "panel2-remove-%s" % cluster, "cluster")
    need(os.path.isdir(saved), "没有备份的集群目录 %s" % saved)
    need(not os.path.exists(os.path.join(pdir, "clusters", cluster)), "%s 仍在" % os.path.join(pdir, "clusters", cluster))
    svcs = compose_services(os.path.join(pdir, "compose.yaml")) if os.path.isfile(os.path.join(pdir, "compose.yaml")) else {}
    left = [s for s in svcs if s.endswith("-" + cluster)]
    need(not left, "compose.yaml 中仍有服务 %s" % "、".join(left))
    names = [c["Names"][0].lstrip("/") for c in docker("/containers/json?all=1")]
    pre = "%s-" % project
    left = [n for n in names if n.startswith(pre) and n.endswith("-" + cluster)]
    need(not left, "容器仍在：%s" % "、".join(left))
    prov = [e["name"] for p, e in all_providers() if p == project and "/clusters/%s/" % cluster in e.get("path", "") + "/"]
    need(not prov, "看板提供者中仍有 %s" % "、".join(prov))
    dsf = os.path.join(pdir, "grafana", "datasources.yaml")
    ds_name = "%s-clickhouse-%s" % (project, cluster)
    need(all(e.get("uid") != ds_name and e.get("name") != ds_name for e in datasource_entries(dsf)),
         "%s 中仍定义了数据源 %s" % (dsf, ds_name))
    uids = []
    for f in glob.glob(os.path.join(saved, "boards", "*.json")):
        try:
            uids.append(json.load(open(f, encoding="utf-8"))["uid"])
        except (ValueError, KeyError):
            pass
    g = Grafana()

    def gone():
        for u in uids:
            need(not g.get("/api/dashboards/uid/" + urllib.parse.quote(u), allow404=True), "Grafana 中仍有看板 %s" % u)
        for d in g.get("/api/datasources"):
            need(d["name"] != ds_name and d["uid"] != ds_name, "Grafana 中仍有数据源 %s（执行 grafana_reload.py）" % ds_name)
    wait_for(gone)
    return "集群目录、compose 服务、容器、看板（%d 张）、数据源 %s 都已删除" % (len(uids), ds_name)


def cmd_panel2_removed(args):
    c_p2_removed(args[0], args[1])


# ---------------------------------------------------------------- 面板二 ClickHouse

CH_ACCOUNTS = (("CH_ADMIN_PASSWORD", "default", "管理员"), ("CH_WRITER_PASSWORD", "vllm_writer", "写入"),
               ("CH_READER_PASSWORD", "vllm_reader", "只读"))
CH_TABLES = ("request_doc", "status_doc")


def datasource_blocks(path):
    """数据源预置文件中 datasources 下的条目原文：[(名称, 行列表)]。"""
    out, sec, cur = [], None, None
    for raw in read(path).splitlines():
        if re.match(r"^\w+:", raw):
            sec = raw.split(":", 1)[0]
            cur = None
            continue
        if sec != "datasources":
            continue
        m = re.match(r"^\s*-\s+name:\s*(.*)$", raw)
        if m:
            cur = [raw]
            out.append((m.group(1).strip().strip("\"'"), cur))
        elif cur is not None:
            cur.append(raw)
    return out


def ds_fields(lines):
    """条目中第一层的标量字段：{键: 值}。"""
    out = {}
    for raw in lines:
        m = re.match(r"^\s*(?:-\s+)?(\w+):\s*(.+?)\s*$", raw.split(" #", 1)[0])
        if m and not m.group(2).startswith("{"):
            out.setdefault(m.group(1), m.group(2).strip("\"'"))
    return out


def digest(s):
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


class P2:
    """面板二一个集群的文件和容器。"""

    def __init__(self, project, cluster):
        self.project, self.cluster = project, cluster
        self.pdir = project_dir(project, PANEL2)
        self.cdir = os.path.join(self.pdir, "clusters", cluster)
        need(os.path.isdir(self.cdir), "没有集群目录 %s" % self.cdir)
        self.ch_env_path = os.path.join(self.cdir, "clickhouse.env")
        self.ch_env = read_env(self.ch_env_path)
        self.svc = "clickhouse-%s" % cluster
        self.container = "%s-clickhouse-%s" % (project, cluster)
        self.ingest = "%s-ingest-%s" % (project, cluster)
        self.ds = "%s-clickhouse-%s" % (project, cluster)
        self.ds_file = os.path.join(self.pdir, "grafana", "datasources.yaml")

    def inspect(self, name):
        c = docker("/containers/%s/json" % urllib.parse.quote(name))
        need(c is not None, "没有容器 %s" % name)
        return c

    def host_port(self):
        b = (self.inspect(self.container)["HostConfig"].get("PortBindings") or {}).get("8123/tcp") or []
        need(b and b[0].get("HostPort"), "容器 %s 没有把 8123 发布到主机" % self.container)
        return int(b[0]["HostPort"])

    def query(self, sql, user="default", password=None):
        """经主机端口以 GET 查询（只读）；password 缺省为运行中容器的管理员口令。"""
        if password is None:
            password = self.running_admin()
        import base64
        h = {"Authorization": "Basic " + base64.b64encode(("%s:%s" % (user, password)).encode()).decode()}
        try:
            code, body = http_get("http://127.0.0.1:%d" % self.host_port(), "/?query=" + urllib.parse.quote(sql), h)
        except OSError as e:
            raise Problem("连不上 ClickHouse：%s" % e)
        if code != 200:
            raise Problem("ClickHouse 以账号 %s 查询失败：HTTP %d %s" % (user, code, body.strip()[:160]))
        return body

    def running_admin(self):
        env = dict(e.split("=", 1) for e in self.inspect(self.container)["Config"].get("Env") or [] if "=" in e)
        return env.get("CLICKHOUSE_PASSWORD", "")

    def copies(self):
        """[(位置, 账号键, 口令)]：五个文件中的口令副本。"""
        out = []
        for k, _, _ in CH_ACCOUNTS:
            out.append(("clickhouse.env 的 %s" % k, k, self.ch_env.get(k, "")))
        g = read_env(os.path.join(self.cdir, "grafana.env"))
        out.append(("grafana.env 的 CH_READER_PASSWORD", "CH_READER_PASSWORD", g.get("CH_READER_PASSWORD", "")))
        s = read_env(os.path.join(self.cdir, "clickhouse", "server.env"))
        out.append(("clickhouse/server.env 的 CLICKHOUSE_PASSWORD", "CH_ADMIN_PASSWORD", s.get("CLICKHOUSE_PASSWORD", "")))
        sql = read(os.path.join(self.cdir, "clickhouse", "initdb", "02-users.sql"))
        for user, k in (("vllm_writer", "CH_WRITER_PASSWORD"), ("vllm_reader", "CH_READER_PASSWORD")):
            m = re.findall(r"ALTER USER %s IDENTIFIED WITH \w+ BY '([^']*)'" % user, sql)
            out.append(("clickhouse/initdb/02-users.sql 的 %s" % user, k, m[0] if len(m) == 1 else ""))
        pw = ""
        for name, lines in datasource_blocks(self.ds_file):
            if name == self.ds:
                m = re.search(r"password:\s*\"?([^\"}\s,]*)", "\n".join(lines))
                pw = m.group(1) if m else ""
        out.append(("grafana/datasources.yaml 中 %s 的口令" % self.ds, "CH_READER_PASSWORD", pw))
        return out


@check("面板二 %s/%s：ClickHouse 容器与主机端口")
def c_p2_container(project, cluster):
    p = P2(project, cluster)

    def up():
        c = p.inspect(p.container)
        need(c["State"].get("Running"), "容器 %s 没有运行" % p.container)
        health = (c["State"].get("Health") or {}).get("Status")
        need(health == "healthy", "容器 %s 的健康状态为 %s" % (p.container, health))
        return c
    c = wait_for(up, 90)
    need(c["Config"]["Labels"].get("com.docker.compose.project") == project, "容器 %s 不由 compose 项目 %s 管理" % (p.container, project))
    port = p.host_port()
    svcs = compose_services(os.path.join(p.pdir, "compose.yaml"))
    want = [x for x in svcs.get(p.svc, {}).get("ports", []) if x.endswith(":8123")]
    need(want, "compose.yaml 中服务 %s 没有发布 8123 的端口" % p.svc)
    need(int(want[0].split(":")[-2]) == port, "compose.yaml 中为 %s，运行中的容器为 %d（执行 docker compose up -d %s）" % (want[0], port, p.svc))
    for f in ("clickhouse.env", "grafana.env"):
        v = read_env(os.path.join(p.cdir, f)).get("CLICKHOUSE_HTTP_PORT")
        need(v == str(port), "%s 的 CLICKHOUSE_HTTP_PORT 为 %s，与容器的主机端口 %d 不同" % (f, v, port))
    others = [n for n in published(docker("/containers/json")).get(port, set()) if n != p.container]
    need(not others, "主机端口 %d 同时由 %s 发布" % (port, "、".join(sorted(others))))
    need(port in listening(), "主机端口 %d 没有在监听" % port)
    wait_for(lambda: p.query("SELECT 1"))
    return "容器 %s 运行且健康，由 compose 项目 %s 管理；主机端口 %d 与 compose.yaml、clickhouse.env、grafana.env 一致，可以查询" % (
        p.container, project, port)


@check("面板二 %s/%s：内存上限")
def c_p2_memory(project, cluster):
    p = P2(project, cluster)
    xml = read(os.path.join(p.cdir, "clickhouse", "config.d", "vllm_pd_memory.xml"))
    m = re.findall(r"<max_server_memory_usage>\s*(\d+)\s*</max_server_memory_usage>", xml)
    need(len(m) <= 1, "vllm_pd_memory.xml 中有 %d 个 max_server_memory_usage" % len(m))
    if m:
        need(int(m[0]) % 1048576 == 0, "vllm_pd_memory.xml 中的值 %s 不是 1048576（1 MiB）的整数倍" % m[0])

    def live():
        v = int(p.query("SELECT value FROM system.server_settings WHERE name = 'max_server_memory_usage'").strip())
        if m:
            need(v == int(m[0]), "ClickHouse 尚未读取新的上限：运行中为 %d 字节（约 10 秒内读取配置）" % v)
        return v
    v = wait_for(live)
    if m:
        return "上限 %d MiB，ClickHouse 已生效" % (v // 1048576)
    return "未设上限（vllm_pd_memory.xml 为空），ClickHouse 按机器内存的比例取值，现为 %d MiB" % (v // 1048576)


@check("面板二 %s/%s：保留天数")
def c_p2_ttl(project, cluster):
    p = P2(project, cluster)
    days = p.ch_env.get("SUMMARY_TTL_DAYS", "")
    need(days.isdigit() and int(days) > 0, "clickhouse.env 的 SUMMARY_TTL_DAYS 应为正整数，现为「%s」" % days)
    for t in CH_TABLES:
        q = p.query("SELECT engine_full FROM system.tables WHERE database = 'vllm_pd' AND name = '%s'" % t)
        need(q.strip(), "没有表 vllm_pd.%s" % t)
        got = re.findall(r"toIntervalDay\((\d+)\)", q)
        need(got == [days], "vllm_pd.%s 的保留天数为 %s，clickhouse.env 为 %s（执行建表任务）" % (t, "、".join(got) or "未设", days))
    return "%s 天，vllm_pd.%s 与 clickhouse.env 一致" % (days, "、".join(CH_TABLES))


@check("面板二 %s/%s：口令副本与登录")
def c_p2_passwords(project, cluster):
    p = P2(project, cluster)
    rows = p.copies()
    for where, k, v in rows:
        need(v and "{" not in v and "<" not in v, "%s 未填写" % where)
    for k, user, label in CH_ACCOUNTS:
        ds = {digest(v) for where, kk, v in rows if kk == k}
        need(len(ds) == 1, "%s口令的各副本不一致：%s" % (label, "；".join(
            "%s 摘要 %s" % (where, digest(v)[:8]) for where, kk, v in rows if kk == k)))
    admin = p.ch_env["CH_ADMIN_PASSWORD"]
    need(p.running_admin() == admin, "运行中的 ClickHouse 容器的管理员口令与文件不同（执行 docker compose up -d %s）" % p.svc)
    for k, user, label in CH_ACCOUNTS:
        p.query("SELECT 1", user, p.ch_env[k])
    n = len(rows)
    return "%d 处副本中三个口令各自一致，运行中的容器与文件一致，三个账号都能登录" % n


@check("面板二 %s/%s：入库进程")
def c_p2_ingest(project, cluster):
    p = P2(project, cluster)
    c = p.inspect(p.ingest)
    need(c["State"].get("Running"), "入库进程容器 %s 没有运行" % p.ingest)
    started = c["State"].get("StartedAt", "")
    import datetime
    t = datetime.datetime.strptime(started[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc).timestamp()
    need(t >= os.stat(p.ch_env_path).st_mtime - 1,
         "入库进程在 clickhouse.env 最近一次修改之前启动，尚未读取新的设置（执行 docker compose restart ingest-%s）" % cluster)
    return "%s 运行中，启动于 clickhouse.env 最近一次修改之后" % p.ingest


@check("面板二 %s/%s：Grafana 数据源")
def c_p2_ds(project, cluster):
    p = P2(project, cluster)
    g = Grafana()
    d = g.get("/api/datasources/uid/" + urllib.parse.quote(p.ds), allow404=True)
    need(d, "Grafana 中没有数据源 %s" % p.ds)
    need(d.get("readOnly"), "数据源 %s 不是预置数据源" % p.ds)

    def health():
        code, body = http_get(g.url, "/api/datasources/uid/%s/health" % urllib.parse.quote(p.ds), g.h, timeout=40)
        need(code == 200, "数据源 %s 的连接测试失败：HTTP %d %s（口令改动后执行 grafana_reload.py）" % (p.ds, code, body.strip()[:160]))
    wait_for(health)
    return "%s 为预置数据源，连接测试通过" % p.ds


def cmd_panel2_ch(args):
    c_p2_container(*args)
    c_p2_memory(*args)
    c_p2_ttl(*args)
    c_p2_passwords(*args)
    c_p2_ingest(*args)
    c_p2_ds(*args)


def cmd_panel2_passwords(args):
    c_p2_passwords(*args)


@check("面板二 %s/%s：改名保留的数据目录")
def c_p2_datadir(project, cluster):
    project_dir(project, PANEL2)
    orig = "/data/%s-clickhouse-%s" % (project, cluster)
    kept = orig + ".removed"
    need(not os.path.exists(orig), "%s 仍在：先执行改名" % orig)
    need(os.path.isdir(kept) and not os.path.islink(kept), "没有目录 %s" % kept)
    users = []
    for c in docker("/containers/json?all=1"):
        for m in c.get("Mounts") or []:
            src = m.get("Source") or ""
            if src == orig or src.startswith(orig + "/") or src == kept or src.startswith(kept + "/"):
                users.append("%s（%s）" % (c["Names"][0].lstrip("/"), src))
    need(not users, "仍有容器挂载这个目录：%s" % "、".join(users))
    size, files = 0, 0
    for root, dirs, fs in os.walk(kept):
        for f in fs:
            try:
                size += os.lstat(os.path.join(root, f)).st_size
                files += 1
            except OSError:
                pass
    return "%s：%d 个文件，共 %.1f GiB；没有容器挂载它或原目录" % (kept, files, size / 1073741824.0)


def cmd_panel2_datadir(args):
    c_p2_datadir(*args)


# ---------------------------------------------------------------- Grafana 数据源

def ds_file(project):
    return os.path.join(project_dir(project, PROJECTS), "grafana", "datasources.yaml")


def ds_deleted_names(path):
    out, sec = [], None
    for raw in read(path).splitlines():
        if re.match(r"^\w+:", raw):
            sec = raw.split(":", 1)[0]
            continue
        m = re.match(r"^\s*-\s+name:\s*(.*)$", raw)
        if sec == "deleteDatasources" and m:
            out.append(m.group(1).strip().strip("\"'"))
    return out


def file_mode_ok(path):
    st = os.stat(path)
    need(st.st_uid == 0 and st.st_gid == 0, "%s 的属主不是 root:root" % path)
    need(st.st_mode & 0o777 == 0o640, "%s 的权限为 %o，应为 640" % (path, st.st_mode & 0o777))


@check("数据源 %s/%s")
def c_datasource(project, uid):
    f = ds_file(project)
    file_mode_ok(f)
    found = [(n, l) for n, l in datasource_blocks(f) if ds_fields(l).get("uid") == uid]
    need(len(found) == 1, "%s 中 uid 为 %s 的数据源有 %d 个" % (f, uid, len(found)))
    fields = ds_fields(found[0][1])
    name = found[0][0]
    need(name not in ds_deleted_names(f), "%s 同时写在 deleteDatasources 中" % name)
    for p in PROJECTS:
        if p == project:
            continue
        o = ds_file(p)
        if os.path.isfile(o):
            dup = [n for n, l in datasource_blocks(o) if n == name or ds_fields(l).get("uid") == uid]
            need(not dup, "项目 %s 中已有同名或同 UID 的数据源 %s" % (p, "、".join(dup)))
    g = Grafana()

    def live():
        d = g.get("/api/datasources/uid/" + urllib.parse.quote(uid), allow404=True)
        need(d, "Grafana 中没有数据源 %s（执行 grafana_reload.py）" % uid)
        need(d.get("readOnly"), "数据源 %s 不是预置数据源" % uid)
        for k in ("name", "type", "url"):
            if k in fields:
                need(str(d.get(k, "")) == fields[k], "数据源 %s 的 %s 为 %s，文件中为 %s（执行 grafana_reload.py）" % (uid, k, d.get(k), fields[k]))
        return d
    d = wait_for(live)
    code, body = http_get(g.url, "/api/datasources/uid/%s/health" % urllib.parse.quote(uid), g.h, timeout=40)
    need(code == 200, "数据源 %s 的连接测试失败：HTTP %d %s" % (uid, code, body.strip()[:160]))
    return "名称 %s，类型 %s，%s；为预置数据源，与文件一致，连接测试通过" % (d["name"], d["type"], d.get("url") or "无地址")


def cmd_datasource(args):
    c_datasource(*args)


@check("数据源 %s 没有被看板引用")
def c_ds_unused(uid):
    g = Grafana()
    refs = []
    for b in g.get("/api/search?type=dash-db&limit=5000"):
        doc = g.get("/api/dashboards/uid/" + urllib.parse.quote(b["uid"]), allow404=True)
        if doc and ('"uid": "%s"' % uid in json.dumps(doc["dashboard"]) or '"%s"' % uid == json.dumps(doc["dashboard"].get("datasource"))):
            refs.append("%s（%s）" % (b["uid"], b.get("title")))
    need(not refs, "以下看板引用它：%s" % "、".join(refs))
    return "Grafana 中没有看板引用这个 UID"


def cmd_ds_unused(args):
    c_ds_unused(args[0])


@check("数据源 %s/%s 已删除")
def c_ds_removed(project, uid):
    f = ds_file(project)
    file_mode_ok(f)
    need(all(ds_fields(l).get("uid") != uid for n, l in datasource_blocks(f)), "%s 中仍定义了 uid 为 %s 的数据源" % (f, uid))
    g = Grafana()
    wait_for(lambda: need(not g.get("/api/datasources/uid/" + urllib.parse.quote(uid), allow404=True),
                          "Grafana 中仍有数据源 %s（名称是否写进 deleteDatasources，是否执行 grafana_reload.py）" % uid))
    return "%s 中已删除，Grafana 中已没有" % os.path.relpath(f, P)


def cmd_ds_removed(args):
    c_ds_removed(*args)


# ---------------------------------------------------------------- 自定义看板

def board_files(d):
    out = {}
    for f in sorted(glob.glob(os.path.join(d, "*.json"))):
        try:
            b = json.load(open(f, encoding="utf-8"))
        except ValueError as e:
            raise Problem("%s 不是合法的 JSON：%s" % (f, e))
        need(isinstance(b, dict) and b.get("uid") and b.get("title"), "%s 中没有 uid 或 title" % f)
        out[f] = b
    return out


@check("看板目录 %s")
def c_boards(d):
    d = os.path.realpath(d)
    prov = [(p, e) for p, e in all_providers() if os.path.realpath(e.get("path", "")) == d]
    need(prov, "没有哪个项目的看板提供者指向 %s" % d)
    p, e = prov[0]
    files = board_files(d)
    need(files, "%s 中没有看板文件" % d)
    seen = {}
    for pp, ee in all_providers():
        pd = os.path.realpath(ee.get("path", ""))
        if not os.path.isdir(pd):
            continue
        for f in glob.glob(os.path.join(pd, "*.json")):
            try:
                u = json.load(open(f, encoding="utf-8")).get("uid")
            except ValueError:
                continue
            seen.setdefault(u, []).append(f)
    dup = ["%s（%s）" % (b["uid"], "、".join(seen[b["uid"]])) for b in files.values() if len(seen.get(b["uid"], [])) > 1]
    need(not dup, "看板 UID 重复：%s" % "；".join(dup))
    g = Grafana()

    def live():
        for f, b in files.items():
            gb = g.get("/api/dashboards/uid/" + urllib.parse.quote(b["uid"]), allow404=True)
            need(gb, "看板 %s 不在 Grafana 中" % b["uid"])
            need(gb["meta"].get("provisioned"), "看板 %s 不是预置看板" % b["uid"])
            need(gb["meta"].get("folderUid") == e.get("folderUid"), "看板 %s 不在提供者 %s 的文件夹 %s 中" % (
                b["uid"], e["name"], e.get("folderUid")))
            need(gb["dashboard"].get("title") == b["title"], "看板 %s 的标题与文件不同（Grafana 尚未读取新文件）" % b["uid"])
    wait_for(live)
    return "提供者 %s/%s，文件夹 %s；看板 %d 张（%s）为预置，标题与文件一致，UID 不重复" % (
        p, e["name"], e.get("folderUid"), len(files), "、".join(b["uid"] for b in files.values()))


def cmd_boards(args):
    c_boards(args[0])


@check("看板 %s 已删除")
def c_board_removed(uid):
    for p, e in all_providers():
        d = e.get("path", "")
        for f in glob.glob(os.path.join(d, "*.json")):
            try:
                need(json.load(open(f, encoding="utf-8")).get("uid") != uid, "看板文件 %s 中仍是这个 UID" % f)
            except ValueError:
                continue
    g = Grafana()
    wait_for(lambda: need(not g.get("/api/dashboards/uid/" + urllib.parse.quote(uid), allow404=True),
                          "Grafana 中仍有看板 %s" % uid))
    return "Grafana 中和各看板目录中都没有这个 UID"


def cmd_board_removed(args):
    c_board_removed(args[0])


COMMANDS = {
    "folders": (cmd_folders, 0, 0),
    "folder-empty": (cmd_folder_empty, 1, 1),
    "panel1-new": (cmd_panel1_new, 2, 2),
    "panel1": (cmd_panel1, 1, 2),
    "panel1-mount": (cmd_panel1_mount, 2, 2),
    "panel1-removed": (cmd_panel1_removed, 2, 2),
    "panel2-removed": (cmd_panel2_removed, 2, 2),
    "panel2-ch": (cmd_panel2_ch, 2, 2),
    "panel2-passwords": (cmd_panel2_passwords, 2, 2),
    "panel2-datadir": (cmd_panel2_datadir, 2, 2),
    "datasource": (cmd_datasource, 2, 2),
    "datasource-unused": (cmd_ds_unused, 1, 1),
    "datasource-removed": (cmd_ds_removed, 2, 2),
    "boards": (cmd_boards, 1, 1),
    "board-removed": (cmd_board_removed, 1, 1),
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS or sys.argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 2
    fn, lo, hi = COMMANDS[sys.argv[1]]
    args = sys.argv[2:]
    if not lo <= len(args) <= hi:
        print(__doc__.strip())
        return 2
    if os.geteuid() != 0:
        print("RESULT: FAIL：要以 root 执行")
        return 1
    try:
        fn(args)
    except SystemExit as e:
        print("RESULT: FAIL：%s" % e)
        return 2
    print("RESULT: OK" if not BAD else "RESULT: FAIL：%d 项不通过" % BAD)
    return 0 if not BAD else 1


if __name__ == "__main__":
    sys.exit(main())
