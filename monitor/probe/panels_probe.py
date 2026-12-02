#!/usr/bin/env python3
"""监控机面板整理后的只读探测。

用法（root）：python3 -I -S -B panels_probe.py

逐项打印一行「通过　<项目>：<结果>」或「不通过　<项目>：<原因>」，最后一行 RESULT: OK 或 RESULT: FAIL。
只读：不写文件，不启动子进程，不重启、不重新加载，对 Grafana、Prometheus 和 Docker 只发 GET 请求。
读取的内容：
  /data/grafana/panels 下的目录、文件和权限
  /data/grafana/pypto-test 链接、/proc/net/tcp 与 /proc/net/tcp6、root 的定时任务文件
  Docker 接口（/var/run/docker.sock，设置了 DOCKER_HOST 时用它）：容器、镜像
  Grafana 接口（凭据文件 /root/.vllm-pd-grafana.env）：版本、文件夹、看板、数据源
  各 Prometheus 的接口（经主机端口）：就绪状态、已加载的配置、抓取目标
  面板一发布目录中的生成程序和看板模板，在内存中重新生成各集群的文件并与现有文件比较
退出码：0 全部通过；1 有不通过的项。
"""
import glob
import hashlib
import http.client
import importlib.util
import json
import os
import re
import socket
import stat
import sys
import urllib.parse

P = "/data/grafana/panels"
PROJECTS = ("vllm-panel1", "vllm-test-panel1", "vllm-panel2", "vllm-test-panel2", "other-panel1")
PANEL1 = ("vllm-panel1", "vllm-test-panel1")
PANEL2 = ("vllm-panel2", "vllm-test-panel2")
PYPTO_LINK = "/data/grafana/pypto-test"
CRED = "/root/.vllm-pd-grafana.env"
DOCKER_SOCK = "/var/run/docker.sock"
GRAFANA = "vllm-pd-grafana"
OLD_TOOLS = re.compile(r"panel1_cluster|panel1_upgrade|arrange_boards")
TOOLS = ("migrate.py", "panel1_render.py", "grafana_reload.py", "grafana_folders.py", "grafana_export.py",
         "port_check.py", "README.md")
OLD_PANEL2_ROOT = "/data/grafana/vllm-pd-grafana-panel2"
OLD_PANEL2_CLUSTER = "glm53-1"   # 旧面板二只剩这一个集群，内部情况由另外的脚本探测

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
            name = item % a[0] if "%s" in item else item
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


def record_dir():
    dirs = sorted(d for d in glob.glob(os.path.join(P, "backup", "*-migration")) if os.path.isdir(d))
    if not dirs:
        raise Problem("backup/ 中没有整理的记录目录 <日期时间>-migration")
    return dirs[-1]


# ---------------------------------------------------------------- 各项检查

@check("以 root 执行")
def c_root():
    need(os.geteuid() == 0, "当前用户 uid %d；数据源文件只有 root 能读" % os.geteuid())
    return "uid 0"


@check("目录结构")
def c_layout():
    need(os.path.isdir(P), "没有 %s" % P)
    want = ["grafana/compose.yaml", "grafana/.env", "grafana/folders.yaml", "grafana/RECOVERY.md",
            "grafana/provisioning/dashboards/", "grafana/provisioning/datasources/", "grafana/legacy-dashboards/",
            "releases/", "offline/", "backup/"]
    want += ["tools/" + t for t in TOOLS]
    for p in PROJECTS:
        want += ["projects/%s/.env" % p, "projects/%s/grafana/dashboards.yaml" % p, "projects/%s/grafana/datasources.yaml" % p]
    for p in PANEL1:
        want += ["projects/%s/compose.yaml" % p, "projects/%s/clusters/" % p]
        v = read_env(os.path.join(P, "projects", p, ".env")).get("PANEL1_VERSION", "")
        r = "releases/%s/%s/" % (p, v)
        want += [r + "grafana/dashboards/vllm-pd-prefill.json", r + "grafana/dashboards/vllm-pd-decode.json",
                 r + "prometheus/gen_prometheus_yml.py"]
    miss = [w for w in want if not (os.path.isdir if w.endswith("/") else os.path.isfile)(os.path.join(P, w))]
    need(not miss, "缺少 %s" % "、".join(miss))
    return "%d 项都在" % len(want)


@check("离线部署包与校验值")
def c_offline():
    sums = glob.glob(os.path.join(P, "offline", "*.sha256"))
    need(sums, "offline/ 中没有 .sha256 文件")
    done = []
    for s in sums:
        h, name = read(s).split()[:2]
        f = os.path.join(P, "offline", os.path.basename(name.lstrip("*")))
        need(os.path.isfile(f), "缺少 %s" % f)
        with open(f, "rb") as fh:
            need(hashlib.sha256(fh.read()).hexdigest() == h, "%s 的 SHA-256 与 %s 不符" % (f, s))
        done.append(os.path.basename(f))
    return "、".join(done)


@check("属主与权限")
def c_perm():
    wrong, writable = [], []
    for dp, dns, fns in os.walk(P):
        for n in [dp] + [os.path.join(dp, x) for x in fns + dns]:
            st = os.lstat(n)
            if stat.S_ISLNK(st.st_mode):
                continue
            if st.st_uid != 0 or st.st_gid != 0:
                wrong.append(n)
            elif st.st_mode & 0o002:
                writable.append(n)
    need(not wrong, "属主不是 root:root：%s%s" % ("、".join(wrong[:5]), " 等 %d 个" % len(wrong) if len(wrong) > 5 else ""))
    need(not writable, "其他用户可写：%s" % "、".join(writable[:5]))
    modes = []
    for p in PROJECTS:
        f = os.path.join(P, "projects", p, "grafana", "datasources.yaml")
        m = os.stat(f).st_mode & 0o777
        secret = "secureJsonData" in read(f)
        if p in PANEL1 or p == "other-panel1" or secret:
            need(m == 0o640, "%s 的权限是 %o，应为 640" % (f, m))
        else:
            need(not m & 0o004 or not secret, "%s 含口令且其他用户可读" % f)
        modes.append("%s %o" % (p, m))
    rec = record_dir()
    m = os.stat(rec).st_mode & 0o777
    need(m == 0o700, "记录目录 %s 的权限是 %o，应为 700" % (rec, m))
    return "全部 root:root；数据源文件 %s；记录目录 700" % "、".join(modes)


@check("预置文件目录 grafana/provisioning/")
def c_provisioning():
    pv = os.path.join(P, "grafana", "provisioning")
    extra = [e for e in os.listdir(pv) if e not in ("dashboards", "datasources")]
    need(not extra, "除 dashboards/、datasources/ 外还有 %s" % "、".join(extra))
    n = 0
    for k in ("dashboards", "datasources"):
        d = os.path.join(pv, k)
        names = sorted(os.listdir(d))
        want = sorted(p + ".yaml" for p in PROJECTS)
        need(names == want, "%s/ 中应只有 %s，实际 %s" % (k, "、".join(want), "、".join(names)))
        for f in names:
            l = os.path.join(d, f)
            need(os.path.islink(l), "%s 不是链接" % l)
            t = os.readlink(l)
            exp = os.path.join(P, "projects", f[:-5], "grafana", k + ".yaml")
            need(t == exp, "%s 指向 %s，应为 %s" % (l, t, exp))
            need(os.path.isfile(exp), "%s 指向的文件不存在" % l)
            n += 1
    return "只有五个项目的 %d 个链接，都指向项目文件" % n


@check("五个项目的 .env 与预置文件")
def c_projects():
    notes = []
    for p in PROJECTS:
        env = read_env(os.path.join(P, "projects", p, ".env"))
        need(env.get("PORT_BASES"), "%s/.env 没有 PORT_BASES" % p)
        if p in PANEL1:
            need(env.get("PANEL1_VERSION") and env.get("PROMETHEUS_IMAGE"), "%s/.env 缺少 PANEL1_VERSION 或 PROMETHEUS_IMAGE" % p)
        g = os.path.join(P, "projects", p, "grafana")
        prov = provider_entries(os.path.join(g, "dashboards.yaml"))
        ds = datasource_entries(os.path.join(g, "datasources.yaml"))
        if p in PANEL2:
            need(not prov and not ds, "%s 的预置文件应为空，实际提供者 %d 个、数据源 %d 个" % (p, len(prov), len(ds)))
        for e in prov:
            need(os.path.isdir(e.get("path", "")), "%s 的提供者 %s 所指目录 %s 不存在" % (p, e["name"], e.get("path")))
        notes.append("%s 提供者 %d、数据源 %d" % (p, len(prov), len(ds)))
    return "；".join(notes)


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


@check("端口")
def c_ports(containers):
    ranges = {p: port_ranges(read_env(os.path.join(P, "projects", p, ".env")).get("PORT_BASES", "")) for p in PROJECTS}
    flat = [(lo, hi, p) for p, rs in ranges.items() for lo, hi in rs]
    for i, (a1, b1, p1) in enumerate(flat):
        for a2, b2, p2 in flat[i + 1:]:
            need(b1 < a2 or b2 < a1, "%s 与 %s 的端口段重叠" % (p1, p2))
    decl = declared_ports()
    seen = {}
    for port, proj, cname in decl:
        need(port not in seen, "端口 %d 同时由 %s 和 %s 声明" % (port, seen.get(port), cname))
        seen[port] = cname
    bound = {}
    for c in containers:
        for b in (c.get("Ports") or []):
            if b.get("PublicPort"):
                bound.setdefault(b["PublicPort"], set()).add(c["Names"][0].lstrip("/"))
    lis = listening()
    for port, proj, cname in decl:
        owners = bound.get(port, set())
        need(owners == {cname}, "端口 %d 声明给 %s，实际由 %s 发布" % (port, cname, "、".join(sorted(owners)) or "没有容器"))
        need(port in lis, "端口 %d（%s）没有在监听" % (port, cname))
    stray = []
    for lo, hi, p in flat:
        for port in sorted(lis | set(bound)):
            if lo <= port <= hi and port not in seen:
                stray.append("%d（%s 的端口段，%s）" % (port, p, "、".join(sorted(bound.get(port, []))) or "非容器进程"))
    need(not stray, "端口段中有未声明的监听或发布：%s" % "、".join(stray))
    return "五个项目的端口段互不重叠；声明的 %d 个端口各由对应容器发布并在监听；端口段中没有其他占用" % len(decl)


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


@check("Grafana 容器与 compose")
def c_grafana_container():
    gdir = os.path.join(P, "grafana")
    env = read_env(os.path.join(gdir, ".env"))
    svc = compose_services(os.path.join(gdir, "compose.yaml"))["grafana"]
    c = docker("/containers/%s/json" % GRAFANA)
    need(c, "没有容器 %s" % GRAFANA)
    need(c["State"].get("Running"), "容器 %s 没有运行（%s）" % (GRAFANA, c["State"].get("Status")))
    lab = c["Config"].get("Labels") or {}
    need(lab.get("com.docker.compose.project") == "vllm-grafana" and lab.get("com.docker.compose.service") == "grafana",
         "容器不是由 grafana/compose.yaml 建立（compose 项目 %s）" % lab.get("com.docker.compose.project"))
    need(os.path.realpath(lab.get("com.docker.compose.project.working_dir", "")) == os.path.realpath(gdir),
         "compose 工作目录是 %s" % lab.get("com.docker.compose.project.working_dir"))
    image = subst(svc["image"], env)
    need(c["Config"]["Image"] == image, "镜像是 %s，应为 %s" % (c["Config"]["Image"], image))
    img = docker("/images/%s/json" % urllib.parse.quote(image, safe=""))
    need(img and img["Id"] == c["Image"], "本机 %s 的镜像 ID 与容器所用的不同" % image)
    need(c["HostConfig"]["RestartPolicy"]["Name"] == svc.get("restart"), "重启策略是 %s，compose 中为 %s"
         % (c["HostConfig"]["RestartPolicy"]["Name"], svc.get("restart")))
    good, have = same_mounts(c, [volume_spec(v, gdir, env) for v in svc.get("volumes", [])])
    need(good, "挂载与 compose.yaml 不同：%s" % sorted(have))
    want_env = [subst(e, env) for e in svc.get("environment", [])]
    miss = [e.split("=", 1)[0] for e in want_env if e not in (c["Config"].get("Env") or [])]
    need(not miss, "容器缺少 compose.yaml 中的环境变量 %s" % "、".join(miss))
    nets = sorted((c["NetworkSettings"].get("Networks") or {}).keys())
    need(nets == sorted(svc.get("networks", [])), "网络是 %s" % "、".join(nets))
    return "运行中，由 compose 项目 vllm-grafana 管理；镜像 %s、重启策略、挂载、网络、环境变量与 compose.yaml 一致" % image


@check("Grafana 版本")
def c_grafana_version(g):
    env = read_env(os.path.join(P, "grafana", ".env"))
    h = g.get("/api/health")
    tag = env.get("GRAFANA_IMAGE", "").rsplit(":", 1)[-1]
    need(h.get("version") == tag, "Grafana 版本 %s，grafana/.env 中为 %s" % (h.get("version"), tag))
    need(h.get("database") == "ok", "数据库状态 %s" % h.get("database"))
    return "%s，数据库正常" % h["version"]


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


@check("folders.yaml 与 Grafana 文件夹")
def c_folders(g, gf):
    have = {f["uid"]: f for f in gf}
    diff = []
    for f in folders_yaml():
        h = have.get(f["uid"])
        if not h:
            diff.append("缺少 %s（%s）" % (f.get("title"), f["uid"]))
        elif h["title"] != f.get("title") or (h["parent"] or "") != f.get("parent", ""):
            diff.append("%s 的名称或上级不同" % f["uid"])
    need(not diff, "；".join(diff))
    return "folders.yaml 中 %d 个文件夹都在，名称和上级一致" % len(folders_yaml())


@check("与第 0 步记录比较：看板、文件夹和数据源")
def c_vs_record(g, boards, dss, gf):
    rec = record_dir()
    exp = os.path.join(rec, "export")
    b0 = read_tsv(os.path.join(exp, "dashboards.tsv"))
    d0 = read_tsv(os.path.join(exp, "datasources.tsv"))
    f0 = json.load(open(os.path.join(exp, "folders.json"), encoding="utf-8"))
    now = {b["uid"]: b for b in boards}
    diff = []
    for row in b0:
        b = now.get(row[0])
        if not b:
            diff.append("看板 %s 不在了" % row[0])
        elif b.get("title") != row[1] or (b.get("folderUid") or "") != (row[4] if len(row) > 4 else ""):
            diff.append("看板 %s 的标题或文件夹变了" % row[0])
    extra_b = sorted(set(now) - {r[0] for r in b0})
    dnow = {d["uid"]: d for d in dss}
    for row in d0:
        d = dnow.get(row[0])
        if not d:
            diff.append("数据源 %s 不在了" % row[0])
        elif (d["name"], d["type"], d.get("url") or "") != (row[1], row[2], row[4] if len(row) > 4 else ""):
            diff.append("数据源 %s 的名称、类型或地址变了" % row[0])
    extra_d = sorted(set(dnow) - {r[0] for r in d0})
    fu = {f["uid"] for f in gf}
    lost_f = [f["uid"] for f in f0 if f["uid"] not in fu]
    if lost_f:
        diff.append("文件夹 %s 不在了" % "、".join(lost_f))
    need(not diff, "；".join(diff[:6]) + ("；等 %d 处" % len(diff) if len(diff) > 6 else ""))
    tail = []
    if extra_b:
        tail.append("第 0 步之后新增看板 %s" % "、".join(extra_b))
    if extra_d:
        tail.append("新增数据源 %s" % "、".join(extra_d))
    return "第 0 步的看板 %d 张、数据源 %d 个、文件夹 %d 个都在，标题、文件夹、名称和地址不变%s（记录目录 %s）" % (
        len(b0), len(d0), len(f0), "；" + "；".join(tail) if tail else "", os.path.basename(rec))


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


@check("面板一 %s：生成文件与现有文件一致")
def c_render(project, r, store):
    files, clusters, version = expected_files(r, project)
    diff = [os.path.relpath(p, P) for p, text in files if r.read_text(p) != text]
    need(not diff, "与按 %s 生成的结果不同：%s" % (version, "、".join(diff)))
    store[project] = clusters
    return "%d 个集群，%d 个文件与按面板一 %s 生成的结果相同" % (len(clusters), len(files), version)


@check("面板一 %s：各集群的看板、数据源和 Prometheus")
def c_clusters(project, g, dss, containers, store):
    clusters = store.get(project)
    need(clusters is not None, "生成文件检查未通过，本项跳过")
    pdir = os.path.join(P, "projects", project)
    env = read_env(os.path.join(pdir, ".env"))
    svcs = compose_services(os.path.join(pdir, "compose.yaml"))
    names = {s.get("container_name") for s in svcs.values()}
    want_names = {c["PROMETHEUS_CONTAINER"] for _, c in clusters}
    need(names == want_names, "compose.yaml 的容器 %s 与集群 %s 不对应" % (sorted(names), sorted(want_names)))
    dnow = {d["uid"]: d for d in dss}
    lines, issues = [], []
    for n, c in clusters:
        for key in ("BOARD_UID_P", "BOARD_UID_D"):
            b = g.board(c[key])
            f = json.load(open(os.path.join(pdir, "clusters", n, "boards", c[key] + ".json"), encoding="utf-8"))
            if not b:
                issues.append("看板 %s 不在 Grafana 中" % c[key])
            elif not b["meta"].get("provisioned"):
                issues.append("看板 %s 不是预置看板" % c[key])
            elif b["meta"].get("folderUid") != c["FOLDER_UID"]:
                issues.append("看板 %s 不在文件夹 %s" % (c[key], c["FOLDER_UID"]))
            elif b["dashboard"].get("title") != f["title"] or not f["title"].endswith("（%s）" % c["DISPLAY_NAME"]):
                issues.append("看板 %s 的标题与文件或 cluster.env 不一致" % c[key])
        d = dnow.get(c["DATASOURCE_UID"])
        if not d:
            issues.append("数据源 %s 不在" % c["DATASOURCE_UID"])
        elif d["name"] != c["DATASOURCE_NAME"] or not d.get("readOnly"):
            issues.append("数据源 %s 名称不符或不是预置数据源" % c["DATASOURCE_UID"])
        svc = [s for s in svcs.values() if s.get("container_name") == c["PROMETHEUS_CONTAINER"]][0]
        ct = docker("/containers/%s/json" % c["PROMETHEUS_CONTAINER"])
        if not ct or not ct["State"].get("Running"):
            issues.append("容器 %s 没有运行" % c["PROMETHEUS_CONTAINER"])
            continue
        lab = ct["Config"].get("Labels") or {}
        if lab.get("com.docker.compose.project") != project:
            issues.append("容器 %s 不由 %s 的 compose 管理" % (c["PROMETHEUS_CONTAINER"], project))
        if ct["Config"]["Image"] != subst(svc.get("image", ""), env):
            issues.append("容器 %s 的镜像是 %s" % (c["PROMETHEUS_CONTAINER"], ct["Config"]["Image"]))
        good, have = same_mounts(ct, [volume_spec(v, pdir, env) for v in svc.get("volumes", [])])
        if not good:
            issues.append("容器 %s 的挂载与 compose.yaml 不同" % c["PROMETHEUS_CONTAINER"])
        port = int(svc["ports"][0].split(":")[-2])
        cfg_dir = [volume_spec(v, pdir, env)[0] for v in svc.get("volumes", []) if ":/etc/prometheus" in v][0]
        jobs_file = set(re.findall(r"job_name:\s*['\"]?([^'\"\s]+)", read(os.path.join(cfg_dir, "prometheus.yml"))))
        try:
            code, _ = http_get("http://127.0.0.1:%d" % port, "/-/ready", timeout=10)
            code2, body = http_get("http://127.0.0.1:%d" % port, "/api/v1/status/config", timeout=10)
            code3, tb = http_get("http://127.0.0.1:%d" % port, "/api/v1/targets?state=active", timeout=20)
        except OSError as e:
            issues.append("Prometheus %s（端口 %d）连不上：%s" % (n, port, e))
            continue
        if code != 200 or code2 != 200 or code3 != 200:
            issues.append("Prometheus %s 未就绪（HTTP %d/%d/%d）" % (n, code, code2, code3))
            continue
        jobs_live = set(re.findall(r"job_name:\s*['\"]?([^'\"\s]+)", json.loads(body)["data"]["yaml"]))
        if jobs_live != jobs_file:
            issues.append("Prometheus %s 已加载的抓取任务与 %s 不同" % (n, os.path.join(cfg_dir, "prometheus.yml")))
        t = json.loads(tb)["data"]["activeTargets"]
        lines.append((len(t), sum(1 for x in t if x.get("health") == "up")))
    need(not issues, "；".join(issues[:6]) + ("；等 %d 处" % len(issues) if len(issues) > 6 else ""))
    return "%d 个集群的两张看板为预置、文件夹和标题一致，数据源为预置，Prometheus 由 compose 管理、配置已加载；抓取目标 %d 个，在线 %d 个" % (
        len(clusters), sum(x[0] for x in lines), sum(x[1] for x in lines))


@check("面板二项目与 glm53-1 旧面板二的位置")
def c_panel2(dss, containers, boards, store):
    c = OLD_PANEL2_CLUSTER
    names = {x["Names"][0].lstrip("/"): x for x in containers}
    d = {x["uid"]: x for x in dss}.get("vllm-pd-clickhouse-" + c)
    need(d, "没有数据源 vllm-pd-clickhouse-%s" % c)
    need(not d.get("readOnly"), "数据源 %s 已是预置数据源；旧面板二应仍由旧工具管理" % d["uid"])
    state = []
    for cn in ("vllm-pd-clickhouse-" + c, "vllm-pd-vector-" + c):
        ct = names.get(cn)
        need(ct, "没有容器 %s" % cn)
        need(not (ct.get("Labels") or {}).get("com.docker.compose.project"), "容器 %s 已由 compose 管理" % cn)
        state.append("%s %s" % (cn, ct["State"]))
    need(os.path.isdir(os.path.join(OLD_PANEL2_ROOT, c)), "没有旧面板二目录 %s" % os.path.join(OLD_PANEL2_ROOT, c))
    folder = dict(store.get("vllm-panel1") or []).get(c, {}).get("FOLDER_UID")
    own = [b["uid"] for b in boards if folder and b.get("folderUid") == folder and not b["uid"].startswith("vllm-pd-prefill-")
           and not b["uid"].startswith("vllm-pd-decode-")]
    need(own, "%s 的文件夹中没有面板一以外的看板" % c)
    return "vllm-panel2、vllm-test-panel2 的预置文件为空；%s 的旧面板二仍由旧工具管理：数据源 %s，容器 %s，目录 %s，看板 %s 在 %s 的文件夹中" % (
        c, d["uid"], "、".join(state), os.path.join(OLD_PANEL2_ROOT, c), "、".join(own), c)


@check("other-panel1：pypto-test 与原有看板")
def c_other(g, dss):
    od = os.path.join(P, "projects", "other-panel1")
    prov = provider_entries(os.path.join(od, "grafana", "dashboards.yaml"))
    n = 0
    for e in prov:
        for f in sorted(glob.glob(os.path.join(e["path"], "*.json"))):
            uid = json.load(open(f, encoding="utf-8")).get("uid")
            b = g.board(uid)
            need(b, "看板 %s（%s）不在 Grafana 中" % (uid, f))
            need(b["meta"].get("provisioned"), "看板 %s 不是预置看板" % uid)
            need(b["meta"].get("folderUid") == e.get("folderUid"), "看板 %s 不在提供者 %s 的文件夹中" % (uid, e["name"]))
            n += 1
    pypto = [e for e in prov if e["path"] == os.path.join(od, "pypto-test")]
    if os.path.lexists(PYPTO_LINK):
        need(os.path.islink(PYPTO_LINK) and os.readlink(PYPTO_LINK) == os.path.join(od, "pypto-test"),
             "%s 应指向 %s" % (PYPTO_LINK, os.path.join(od, "pypto-test")))
        need(pypto, "%s 存在，但 other-panel1 没有提供 pypto-test 目录的提供者" % PYPTO_LINK)
    dnow = {d["uid"]: d for d in dss}
    mine = datasource_entries(os.path.join(od, "grafana", "datasources.yaml"))
    for e in mine:
        d = dnow.get(e.get("uid"))
        need(d and d.get("readOnly"), "数据源 %s 不在或不是预置数据源" % e.get("uid"))
    return "提供者 %s，看板 %d 张为预置且在原文件夹；链接 %s；数据源 %d 个为预置" % (
        "、".join(e["name"] for e in prov) or "无", n,
        "指向 projects/other-panel1/pypto-test" if os.path.lexists(PYPTO_LINK) else "不存在（第 0 步也没有）", len(mine))


@check("旧的面板一工具已退役")
def c_old_tools():
    files = ["/var/spool/cron/crontabs/root", "/var/spool/cron/root", "/etc/crontab"] + glob.glob("/etc/cron.d/*")
    hits = []
    for f in files:
        try:
            text = read(f)
        except (OSError, UnicodeDecodeError):
            continue
        hits += ["%s：%s" % (f, l.strip()) for l in text.splitlines()
                 if OLD_TOOLS.search(l) and not l.lstrip().startswith("#")]
    need(not hits, "定时任务仍使用旧工具：%s" % "；".join(hits))
    return "定时任务中没有 panel1_cluster.sh、panel1_upgrade.py、arrange_boards.py"


@check("记录目录")
def c_record():
    rec = record_dir()
    want = ["record.json", "export/dashboards.tsv", "export/datasources.tsv", "export/folders.json", "logs/",
            "export-after-panel1/", "legacy-providers/"]
    miss = [w for w in want if not (os.path.isdir if w.endswith("/") else os.path.isfile)(os.path.join(rec, w))]
    need(not miss, "%s 缺少 %s" % (rec, "、".join(miss)))
    json.load(open(os.path.join(rec, "record.json"), encoding="utf-8"))
    logs = os.listdir(os.path.join(rec, "logs"))
    steps = ("record", "prepare", "grafana", "panel1", "old-tools", "legacy")
    lack = [s for s in steps if not any(re.match(r"%s-\d{8}-\d{6}\.txt$" % re.escape(s), l) for l in logs)]
    need(not lack, "logs/ 中没有 %s 的日志" % "、".join(lack))
    return "%s：第 0 步记录、导出、各步日志（%d 个）和移走的原提供者文件都在" % (rec, len(logs))


def main():
    print("面板整理后探测：%s" % P, flush=True)
    c_root()
    if BAD:
        print("RESULT: FAIL：要以 root 执行")
        return 1
    c_layout()
    c_offline()
    c_perm()
    c_provisioning()
    c_projects()
    try:
        containers = docker("/containers/json?all=1")
    except Exception as e:
        bad("Docker 接口", "%s: %s" % (type(e).__name__, e))
        containers = None
    try:
        g = Grafana()
        boards = []
        for b in g.get("/api/search?type=dash-db&limit=5000"):
            boards.append({"uid": b["uid"], "title": b["title"], "folderUid": b.get("folderUid", "")})
        dss = g.get("/api/datasources")
        gf = g.folders()
    except Exception as e:
        bad("Grafana 接口", "%s: %s" % (type(e).__name__, e))
        g = None
    if containers is not None:
        c_ports(containers)
        c_grafana_container()
    if g is not None:
        c_grafana_version(g)
        c_folders(g, gf)
        c_vs_record(g, boards, dss, gf)
    store = {}
    try:
        r = load_render()
    except Exception as e:
        bad("读取 tools/panel1_render.py", "%s: %s" % (type(e).__name__, e))
        r = None
    for p in PANEL1:
        if r is not None:
            c_render(p, r, store)
        if g is not None and containers is not None:
            c_clusters(p, g, dss, containers, store)
    if g is not None and containers is not None:
        c_panel2(dss, containers, boards, store)
    if g is not None:
        c_other(g, dss)
    c_old_tools()
    c_record()
    print("RESULT: OK" if not BAD else "RESULT: FAIL：%d 项不通过" % BAD)
    return 1 if BAD else 0


if __name__ == "__main__":
    sys.exit(main())
