#!/usr/bin/env python3
"""Read-only environment probe for the new panel two (cluster directory /data/pd-diag-new, monitor project vllm-panel2).

    python3 -I -S -B panel2_env_probe.py --conf <集群配置文件> [--conf <集群配置文件> ...]
        [--ssh-user <用户>] [--ssh-option "<ssh 参数>"] [--timeout <秒>]
    python3 -I -S -B panel2_env_probe.py --local --conf <集群配置文件> [--node <本机地址>] [--timeout <秒>]

Run on the monitor host as root, before the new panel two is installed. The cluster config files are the ones of the
cluster-side tool (CLUSTER, node lines, PROXY_MACHINE/PROXY_CONTAINER or FETCHER_MACHINE/FETCHER_CONTAINER).

--local runs on one machine of a cluster instead (for machines the monitor cannot reach over SSH): the same single-
machine checks as over SSH, for this machine's node lines (and the fetcher container when this machine is the fetcher
machine), with the snippet run by this interpreter; no monitor checks and no connect from the monitor. The local
address is --node, or else the one address of the config found among this machine's addresses (/proc/net/fib_trie,
/proc/net/if_inet6); none or several found is a usage error.

Monitor host (local, read-only): the project directory and PORT_BASES, per cluster the cluster directory, the container
names and the ClickHouse data directory of the new project, the two host ports of each cluster (base, base+1), the Docker
network vllm-pd-monitor, and the earlier panel two's containers, ports and directory against the new ones.
Each cluster: one TCP connect from this host to <fetcher machine>:9300 (closed at once, nothing sent). Each machine of
the cluster, over SSH (BatchMode, StrictHostKeyChecking=yes, so known_hosts is never written): a Python snippet read
from stdin that only reads: /data (writable, free space; /data/pd-diag-new is never created), every vLLM container of
that machine in the config (state, the mount behind /data/pd-diag-new, the start file copied out with `docker cp ... -`
to count references to PD_DIAG_* and /data/pd-diag, never printed), and on the fetcher machine the fetcher container,
port 9300 and one TCP connect to every instance port. Nothing is written, started, stopped or sent to vLLM.

One line per item: "OK  <项目>：<结果>" or "FAIL  <项目>：<原因>", "提示" lines carry information only. The last line is
RESULT. Exit code 0 when every item passes, 1 otherwise, 2 for a usage error. Standard library only, Python 3.6+.
"""
import argparse
import concurrent.futures
import errno
import json
import os
import re
import shlex
import socket
import subprocess
import sys

NEW_DIR = "/data/pd-diag-new"
OLD_DIR = "/data/pd-diag"
FETCHER_PORT = 9300
FETCHER_MIN_GIB = 19          # the fetcher's write queue 2 GiB, request summary logs 16 GiB, 1 GiB spare
PANELS_ROOT = "/data/grafana/panels"
PROJECT = "vllm-panel2"
NETWORK = "vllm-pd-monitor"
OLD_PANEL_DIR = "/data/grafana/vllm-pd-grafana-panel2"
OLD_CONTAINER = re.compile(r"^vllm-pd-(clickhouse|vector)-")
STEP = 10                     # one base per cluster: base+0 ClickHouse, base+1 the ingest status port

# ---------------------------------------------------------------- the snippet run on each machine (python3 over SSH)
REMOTE = r'''
import errno, io, json, os, re, shutil, socket, subprocess, sys, tarfile
import concurrent.futures
A = ARGS
NEW, OLD = A["new"], A["old"]
REF = re.compile(r"PD_DIAG_[A-Z0-9_]*|/data/pd-diag[A-Za-z0-9_.\-/]*")

def mount_of(path):
    best = ("", "")
    try:
        for ln in open("/proc/mounts"):
            f = ln.split()
            mp = f[1].replace("\\040", " ")
            if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best[0]):
                best = (mp, f[3])
    except OSError:
        pass
    return best[0], ("ro" if "ro" in best[1].split(",") else "rw")

def place(path):
    """The nearest existing ancestor of path: its free GiB, writable, ro/rw of its mount."""
    p = path
    while p and not os.path.exists(p):
        p = os.path.dirname(p.rstrip("/")) or "/"
        if p == "/":
            break
    try:
        free = shutil.disk_usage(p).free // (1 << 30)
    except OSError:
        free = -1
    mp, mode = mount_of(p)
    return {"path": path, "exists": os.path.exists(path), "base": p, "free_gib": free,
            "writable": os.access(p, os.W_OK) and mode == "rw", "mount": mp, "mode": mode}

def docker(args, timeout=30):
    try:
        p = subprocess.Popen(["docker"] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err.decode("utf-8", "replace").strip()
    except OSError as e:
        return 127, b"", str(e)
    except subprocess.TimeoutExpired:
        p.kill()
        return 124, b"", "timeout"

def under(path, dest):
    dest = dest.rstrip("/") or "/"
    return path == dest or path.startswith(dest + "/") or dest == "/"

def start_refs(name, path, depth=0):
    rc, out, err = docker(["cp", "%s:%s" % (name, path), "-"])
    if rc != 0:
        return {"error": err.splitlines()[-1] if err else "docker cp rc=%d" % rc}
    try:
        with tarfile.open(fileobj=io.BytesIO(out)) as t:
            m = t.next()
            if m is not None and m.issym() and depth == 0:
                tgt = m.linkname if m.linkname.startswith("/") else os.path.join(os.path.dirname(path), m.linkname)
                r = start_refs(name, os.path.normpath(tgt), 1)
                r["link"] = tgt
                return r
            if m is None or not m.isfile():
                return {"error": "不是普通文件"}
            text = t.extractfile(m).read().decode("utf-8", "replace")
    except (tarfile.TarError, OSError) as e:
        return {"error": "读取失败：%s" % e}
    refs = {}
    for ln in text.splitlines():
        if ln.lstrip().startswith("#"):
            continue
        for x in REF.findall(ln):
            refs[x] = refs.get(x, 0) + 1
    return {"refs": refs}

def container(name, start):
    rc, out, err = docker(["inspect", "--type", "container", name])
    if rc != 0:
        return {"name": name, "error": "没有这个容器" if "No such" in err or "no such" in err else err}
    i = json.loads(out.decode("utf-8", "replace"))[0]
    st = i.get("State") or {}
    hit = None
    for m in i.get("Mounts") or []:
        d = m.get("Destination", "")
        if under(NEW, d) and (hit is None or len(d) > len(hit.get("Destination", ""))):
            hit = m
    r = {"name": name, "status": st.get("Status", "?"), "net": (i.get("HostConfig") or {}).get("NetworkMode", "")}
    if hit:
        rest = NEW[len(hit["Destination"].rstrip("/")):]
        src = hit.get("Source", "").rstrip("/") + rest
        r["mount"] = {"dest": hit["Destination"], "type": hit.get("Type", ""), "rw": bool(hit.get("RW")), "src": src,
                      "host": place(src)}
    if start:
        r["start"] = start_refs(name, start)
    return r

def listening(port):
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for ln in list(open(f))[1:]:
                x = ln.split()
                if x[3] == "0A" and int(x[1].rsplit(":", 1)[1], 16) == port:
                    return True
        except OSError:
            pass
    return False

def connect(addr, port, timeout):
    try:
        infos = socket.getaddrinfo(addr, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror:
        return "unresolved"
    s = socket.socket(infos[0][0], socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(infos[0][4])
        return "open"
    except ConnectionRefusedError:
        return "refused"
    except socket.timeout:
        return "timeout"
    except OSError as e:
        return "unreachable" if e.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH) else "timeout" if e.errno == errno.ETIMEDOUT else "error"
    finally:
        s.close()

res = {"host": socket.gethostname(), "python": "%d.%d" % sys.version_info[:2], "data": place("/data"),
       "new": place(NEW), "old": os.path.exists(OLD)}
res["data"]["isdir"] = os.path.isdir("/data")
rc, out, err = docker(["version", "--format", "{{.Server.Version}}"])
res["docker_ok"] = rc == 0
res["docker"] = out.decode().strip() if rc == 0 else ("没有 docker 命令" if rc == 127 else err.splitlines()[-1] if err else "rc=%d" % rc)
res["containers"] = [container(c["name"], c.get("start")) for c in A["containers"]] if rc == 0 else []
if A.get("fetcher_port"):
    res["listen"] = listening(A["fetcher_port"])
if A.get("targets"):
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as ex:
        fs = {(a, p): ex.submit(connect, a, p, A["timeout"]) for a, p in A["targets"]}
        res["targets"] = [[a, p, f.result()] for (a, p), f in fs.items()]
print("PROBE-JSON " + json.dumps(res))
'''


# ---------------------------------------------------------------- monitor side
class Out:
    def __init__(self):
        self.good = self.bad = 0

    def ok(self, item, text):
        print("OK  %s：%s" % (item, text))
        self.good += 1

    def fail(self, item, text):
        print("FAIL  %s：%s" % (item, text))
        self.bad += 1

    def info(self, text):
        print("提示  " + text)

    def head(self, text):
        print("== " + text)


def ports_of(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if not (0 < lo <= hi < 65536):
            raise ValueError(s)
        out += list(range(lo, hi + 1))
    return out


def ports_text(ports):
    ports, out, i = sorted(ports), [], 0
    while i < len(ports):
        j = i
        while j + 1 < len(ports) and ports[j + 1] == ports[j] + 1:
            j += 1
        out.append(str(ports[i]) if i == j else "%d-%d" % (ports[i], ports[j]))
        i = j + 1
    return ",".join(out)


def load_conf(path):
    """The cluster config file of the cluster-side tool: CLUSTER, node lines, PROXY_* or FETCHER_*."""
    conf, nodes = {}, []
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError as e:
        raise SystemExit("读不到集群配置文件 %s：%s" % (path, e.strerror or e))
    for ln in lines:
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if "<" in ln:
            raise SystemExit("%s：还有占位符：%s" % (path, ln))
        if ln.startswith("node "):
            f = ln.split()
            if len(f) != 6 or f[2] not in ("P", "D"):
                raise SystemExit("%s：node 行应为 node <地址> <P 或 D> <容器名> <启动文件> <端口>：%s" % (path, ln))
            try:
                nodes.append({"addr": f[1], "side": f[2], "container": f[3], "start": f[4], "ports": ports_of(f[5])})
            except ValueError:
                raise SystemExit("%s：端口写法不对：%s" % (path, f[5]))
        elif "=" in ln:
            k, _, v = ln.partition("=")
            conf[k.strip()] = v.strip().strip('"').strip("'")
    if not conf.get("CLUSTER"):
        raise SystemExit("%s：没有填 CLUSTER" % path)
    if not nodes:
        raise SystemExit("%s：没有 node 行" % path)
    conf["fm"] = conf.get("FETCHER_MACHINE") or conf.get("PROXY_MACHINE", "")
    conf["fc"] = conf.get("FETCHER_CONTAINER") or conf.get("PROXY_CONTAINER", "")
    if not conf["fm"] or not conf["fc"]:
        raise SystemExit("%s：没有填 PROXY_MACHINE 和 PROXY_CONTAINER（或 FETCHER_MACHINE 和 FETCHER_CONTAINER）" % path)
    conf["nodes"] = nodes
    return conf


def run(cmd, timeout=60, stdin=None):
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate(stdin, timeout=timeout)
        return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
    except OSError as e:
        return 127, "", str(e)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return 124, "", "超时（%d s）" % timeout


def listening_ports():
    ports = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            for ln in list(open(f))[1:]:
                x = ln.split()
                if x[3] == "0A":
                    ports.add(int(x[1].rsplit(":", 1)[1], 16))
        except OSError:
            pass
    return ports


def docker_containers():
    """{name: set of host ports bound or declared}, or None when docker cannot be read."""
    rc, out, _ = run(["docker", "ps", "-aq", "--no-trunc"])
    if rc != 0:
        return None
    ids = out.split()
    if not ids:
        return {}
    rc, out, _ = run(["docker", "inspect", "--type", "container"] + ids, timeout=120)
    if rc != 0:
        return None
    res = {}
    for i in json.loads(out):
        ports = set()
        for src in ((i.get("HostConfig") or {}).get("PortBindings") or {}, (i.get("NetworkSettings") or {}).get("Ports") or {}):
            for binds in src.values():
                for b in binds or []:
                    if (b.get("HostPort") or "").isdigit():
                        ports.add(int(b["HostPort"]))
        res[i.get("Name", "").lstrip("/")] = ports
    return res


def tcp(addr, port, timeout):
    try:
        infos = socket.getaddrinfo(addr, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as e:
        return "unresolved", str(e)
    s = socket.socket(infos[0][0], socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(infos[0][4])
        return "open", ""
    except ConnectionRefusedError:
        return "refused", ""
    except socket.timeout:
        return "timeout", ""
    except OSError as e:
        if e.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH):
            return "unreachable", e.strerror or ""
        if e.errno == errno.ETIMEDOUT:
            return "timeout", ""
        return "error", e.strerror or str(e)
    finally:
        s.close()


TCP_TEXT = {"open": "已连通，端口上有程序在监听", "refused": "连接被拒绝（路径通，端口上没有程序监听）",
            "timeout": "连接超时：路径上的防火墙或网络策略丢弃了连接，或该地址没有机器",
            "unreachable": "主机或网络不可达", "unresolved": "地址无法解析", "error": "连接出错"}


def ssh_reason(rc, err):
    e = err.lower()
    for key, text in (("host key verification failed", "主机密钥未登记在监控机的 known_hosts 中或已变化：先在监控机上手动 ssh 登录一次核对指纹"),
                      ("permission denied", "认证失败：监控机的 SSH 密钥未加入该机器的 authorized_keys，或用户不对"),
                      ("could not resolve", "地址无法解析"), ("no route to host", "主机不可达"),
                      ("connection refused", "22 端口（或指定端口）上没有 sshd"),
                      ("timed out", "连接超时：路径上的防火墙丢弃了连接，或该地址没有机器"),
                      ("python3: command not found", "该机器上没有 python3（集群侧脚本也需要 Python 3.6 及以上）"),
                      ("python3: not found", "该机器上没有 python3（集群侧脚本也需要 Python 3.6 及以上）")):
        if key in e:
            return text
    if rc == 127:
        return "该机器上没有 python3（集群侧脚本也需要 Python 3.6 及以上）"
    return "rc=%d %s" % (rc, (err.strip().splitlines() or [""])[-1][:200])


def remote(args, addr, payload):
    who = "%s@%s" % (args.ssh_user, addr) if args.ssh_user else addr
    cmd = ["ssh", "-T"]
    for o in args.ssh_option or []:            # before the defaults: for -o the first value given wins
        cmd += shlex.split(o)
    cmd += ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=yes", "-o", "LogLevel=ERROR",
            who, "python3 -I -S -B -"]
    rc, out, err = run(cmd, timeout=wait_of(payload, args), stdin=snippet(payload))
    res = probe_json(rc, out)
    if res is not None:
        return res, ""
    return None, ssh_reason(rc, err + out)


def gib(n):
    return "%d GiB" % n if n >= 0 else "未知"


# ---------------------------------------------------------------- checks
def check_monitor(o, clusters, args):
    o.head("监控机：新面板二项目 %s" % PROJECT)
    prj = os.path.join(PANELS_ROOT, "projects", PROJECT)
    env = os.path.join(prj, ".env")
    bases = None
    if not os.path.isdir(prj):
        o.fail("项目目录", "%s 不存在（面板整理后应已建立，空项目）" % prj)
    else:
        txt = open(env, encoding="utf-8").read() if os.path.isfile(env) else ""
        m = re.search(r"^PORT_BASES=(\d+)-(\d+)\s*$", txt, re.M)
        if not m:
            o.fail("项目目录", "%s 中没有 PORT_BASES=<起>-<止>" % env)
        else:
            lo, hi = int(m.group(1)), int(m.group(2))
            bases = list(range(lo, hi + 1, STEP))
            if len(bases) < len(clusters):
                o.fail("项目目录", "端口段 %d-%d 只有 %d 个基址，少于 %d 个集群" % (lo, hi, len(bases), len(clusters)))
                bases = None
            else:
                o.ok("项目目录", "%s，端口段 %d-%d" % (prj, lo, hi))
    have = docker_containers()
    if have is None:
        o.fail("Docker", "监控机上 docker ps / docker inspect 执行失败")
        have = {}
    listen = listening_ports()
    new_ports = {}
    for i, c in enumerate(clusters):
        name = c["CLUSTER"]
        cdir = os.path.join(prj, "clusters", name)
        if os.path.exists(cdir):
            o.fail("%s 集群目录" % name, "%s 已存在；新面板二应从零安装" % cdir)
        else:
            o.ok("%s 集群目录" % name, "%s 不存在" % cdir)
        names = ["%s-%s-%s" % (PROJECT, k, name) for k in ("clickhouse", "init", "ingest")]
        data = "/data/%s-clickhouse-%s" % (PROJECT, name)
        used = [n for n in names if n in have]
        if os.path.isdir(data) and os.listdir(data):
            used.append(data + "（非空）")
        if used:
            o.fail("%s 容器名与数据目录" % name, "已被占用：%s" % "、".join(used))
        else:
            o.ok("%s 容器名与数据目录" % name, "%s，%s 均未占用" % ("、".join(names), data))
        if bases:
            b = bases[i]
            busy = []
            for p in (b, b + 1):
                who = [n for n, ps in have.items() if p in ps]
                if p in listen:
                    busy.append("%d 正在监听" % p)
                if who:
                    busy.append("%d 被容器 %s 绑定" % (p, "、".join(sorted(who))))
            new_ports[name] = (b, b + 1)
            if busy:
                o.fail("%s 主机端口" % name, "基址 %d：%s" % (b, "；".join(busy)))
            else:
                o.ok("%s 主机端口" % name, "基址 %d：ClickHouse %d、入库进程状态 %d 均空闲" % (b, b, b + 1))
    rc, _, err = run(["docker", "network", "inspect", NETWORK])
    if rc == 0:
        o.ok("Docker 网络", "%s 已存在" % NETWORK)
    else:
        o.fail("Docker 网络", "%s 不存在（新面板二的 compose 使用这个外部网络）" % NETWORK)
    old = {n: ps for n, ps in have.items() if OLD_CONTAINER.match(n)}
    if not old and not os.path.isdir(OLD_PANEL_DIR):
        o.ok("与旧面板二", "监控机上没有旧面板二的容器和目录 %s" % OLD_PANEL_DIR)
    else:
        mine = {p for ps in new_ports.values() for p in ps}
        clash = sorted(p for ps in old.values() for p in ps if p in mine)
        desc = "、".join("%s（%s）" % (n, ports_text(ps) or "无主机端口") for n, ps in sorted(old.items())) or "无"
        if clash:
            o.fail("与旧面板二", "端口重叠 %s；旧面板二容器 %s" % (ports_text(clash), desc))
        else:
            o.ok("与旧面板二", "容器名、端口、目录均不重叠；旧面板二容器 %s，目录 %s%s"
                 % (desc, OLD_PANEL_DIR, "" if os.path.isdir(OLD_PANEL_DIR) else "（不存在）"))


def machines_of(c):
    """{address: [node lines of that machine]}, the fetcher machine included (possibly with no node line)."""
    machines = {}
    for n in c["nodes"]:
        machines.setdefault(n["addr"], []).append(n)
    machines.setdefault(c["fm"], [])
    return machines


def payload_of(c, addr, ns, args):
    conts = [{"name": n["container"], "start": n["start"]} for n in ns]
    if addr == c["fm"] and c["fc"] not in [x["name"] for x in conts]:
        conts.append({"name": c["fc"]})
    payload = {"new": NEW_DIR, "old": OLD_DIR, "containers": conts, "timeout": args.timeout}
    if addr == c["fm"]:
        payload.update(fetcher_port=FETCHER_PORT, targets=[[n["addr"], p] for n in c["nodes"] for p in n["ports"]])
    return payload


def snippet(payload):
    return ("import json\nARGS = json.loads(%r)\n" % json.dumps(payload) + REMOTE).encode("utf-8")


def wait_of(payload, args):
    return int(60 + len(payload.get("targets", [])) * args.timeout / 32 + len(payload["containers"]) * 10)


def probe_json(rc, out):
    for ln in out.splitlines():
        if ln.startswith("PROBE-JSON "):
            return json.loads(ln[len("PROBE-JSON "):])
    return None


def local(args, payload):
    rc, out, err = run([sys.executable or "python3", "-I", "-S", "-B", "-"], timeout=wait_of(payload, args),
                       stdin=snippet(payload))
    res = probe_json(rc, out)
    if res is not None:
        return res, ""
    return None, "本机运行检查片段失败：rc=%d %s" % (rc, ((err + out).strip().splitlines() or [""])[-1][:200])


def local_addrs():
    """This machine's addresses, from /proc (nothing is run)."""
    addrs = set()
    try:
        lines = open("/proc/net/fib_trie").read().splitlines()
        for i, ln in enumerate(lines):
            if ln.strip() == "/32 host LOCAL" and i > 0:
                addrs.add(lines[i - 1].split()[-1])
    except OSError:
        pass
    try:
        for ln in open("/proc/net/if_inet6"):
            h = ln.split()[0]
            addrs.add(socket.inet_ntop(socket.AF_INET6, bytes.fromhex(h)))
    except (OSError, ValueError):
        pass
    return {a for a in addrs if not a.startswith("127.") and a != "::1"}


def this_machine(c, node, path):
    """The address of this machine in config c: --node, or the one config address among the local addresses."""
    machines = machines_of(c)
    if node:
        if node not in machines:
            raise SystemExit("%s：--node %s 不是配置文件中任何一台机器的地址（node 行或 %s）" % (
                path, node, "FETCHER_MACHINE" if c.get("FETCHER_MACHINE") else "PROXY_MACHINE"))
        return node
    mine = sorted(a for a in machines if a in local_addrs())
    if len(mine) == 1:
        return mine[0]
    if not mine:
        raise SystemExit("%s：本机的地址都不在配置文件中，用 --node <本机地址> 指定" % path)
    raise SystemExit("%s：本机有多个地址在配置文件中（%s），用 --node <本机地址> 指定" % (path, "、".join(mine)))


def check_cluster(o, c, args):
    name = c["CLUSTER"]
    o.head("集群 %s：%d 台机器，采集进程所在机器 %s（容器 %s）" % (name, len({n["addr"] for n in c["nodes"]} | {c["fm"]}), c["fm"], c["fc"]))
    state, detail = tcp(c["fm"], FETCHER_PORT, args.timeout)
    item = "%s 监控机 → %s:%d" % (name, c["fm"], FETCHER_PORT)
    if state == "refused":
        o.ok(item, "网络路径通，端口空闲（新采集进程安装后在此端口监听）")
    elif state == "open":
        o.fail(item, "端口上已有程序在监听，与新采集进程的端口冲突")
    else:
        o.fail(item, "%s%s" % (TCP_TEXT[state], "（%s）" % detail if detail else ""))
    machines = machines_of(c)
    jobs = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for addr, ns in machines.items():
            jobs[addr] = ex.submit(remote, args, addr, payload_of(c, addr, ns, args))
    for addr, ns in machines.items():
        res, why = jobs[addr].result()
        report_machine(o, c, addr, ns, res, why, "SSH", "已登录，")


def check_local(o, c, addr, args):
    name = c["CLUSTER"]
    ns = machines_of(c)[addr]
    o.head("集群 %s：本机 %s，本地检查（采集进程所在机器 %s，容器 %s）" % (name, addr, c["fm"], c["fc"]))
    o.info("本地检查不核对监控机一侧，也不核对监控机 → %s:%d 的路径；这两部分在监控机上核对" % (c["fm"], FETCHER_PORT))
    res, why = local(args, payload_of(c, addr, ns, args))
    report_machine(o, c, addr, ns, res, why, "本机", "")


def report_machine(o, c, addr, ns, res, why, how, logged):
    name = c["CLUSTER"]
    targets = [[n["addr"], p] for n in c["nodes"] for p in n["ports"]]
    sides = "、".join(sorted({n["side"] for n in ns})) or "-"
    tag = "%s %s（%s%s）" % (name, addr, sides, "，采集进程所在机器" if addr == c["fm"] else "")
    if res is None:
        o.fail(tag + " " + how, why)
        return
    o.ok(tag + " " + how, "%s主机名 %s，Python %s" % (logged, res["host"], res["python"]))
    if res["docker_ok"]:
        o.ok(tag + " Docker", "服务端版本 %s" % res["docker"])
    else:
        o.fail(tag + " Docker", "docker 不可用：%s；容器各项未检查" % res["docker"])
    d, nd = res["data"], res["new"]
    if not d["isdir"]:
        o.fail(tag + " /data", "宿主机上没有 /data 目录")
    elif nd["exists"]:
        (o.ok if nd["writable"] else o.fail)(tag + " /data", "%s 已存在%s，剩余 %s" % (NEW_DIR, "，可写" if nd["writable"] else "，不可写", gib(nd["free_gib"])))
    else:
        (o.ok if d["writable"] else o.fail)(tag + " /data", "%s（挂载点 %s，%s），剩余 %s；%s 尚不存在，未创建"
                                              % ("可写" if d["writable"] else "不可写", d["mount"], d["mode"],
                                                 gib(d["free_gib"]), NEW_DIR))
    if res["old"]:
        o.info("%s：宿主机上有旧目录 %s（旧面板二或此前版本使用），新版本不读不写" % (tag, OLD_DIR))
    for r in res["containers"]:
        is_fetcher = addr == c["fm"] and r["name"] == c["fc"]
        item = "%s 容器 %s" % (tag, r["name"])
        if "error" in r:
            o.fail(item, r["error"])
            continue
        m = r.get("mount")
        if m is None:
            where, okm = "%s 不在任何挂载上，写在容器自身的文件系统中" % NEW_DIR, True
        else:
            h = m["host"]
            okm = m["rw"] and h["writable"]
            where = "%s 经挂载 %s（%s，%s）对应宿主机 %s，%s，剩余 %s" % (
                NEW_DIR, m["dest"], m["type"], "读写" if m["rw"] else "只读", m["src"],
                "可写" if h["writable"] else "不可写", gib(h["free_gib"]))
            if is_fetcher and h["free_gib"] < FETCHER_MIN_GIB:
                okm = False
                where += "（采集进程需要至少 %d GiB）" % FETCHER_MIN_GIB
        text = "状态 %s，网络 %s；%s" % (r["status"], r["net"], where)
        bad = not okm
        if is_fetcher and r["net"] != "host":
            bad, text = True, text + "；采集进程所在容器应使用宿主机网络"
        (o.fail if bad else o.ok)(item, text)
        s = r.get("start")
        if s is not None:
            n = next(x for x in ns if x["container"] == r["name"])
            link = "（符号链接，指向 %s）" % s["link"] if s.get("link") else ""
            if "error" in s:
                o.fail(item + " 启动文件", "%s%s 读不到：%s" % (n["start"], link, s["error"]))
            elif s["refs"]:
                o.ok(item + " 启动文件", "%s%s 可读" % (n["start"], link))
                o.info("%s 启动文件中引用的旧变量和路径（不含注释行）：%s" % (item, "、".join(
                    "%s ×%d" % (k, v) for k, v in sorted(s["refs"].items()))))
            else:
                o.ok(item + " 启动文件", "%s%s 可读，没有引用 PD_DIAG_* 和 %s" % (n["start"], link, OLD_DIR))
    if addr == c["fm"]:
        if res.get("listen"):
            o.fail(tag + " 端口 %d" % FETCHER_PORT, "已有程序在监听，与新采集进程冲突")
        else:
            o.ok(tag + " 端口 %d" % FETCHER_PORT, "空闲")
        failed = {}
        for a, p, st in res.get("targets", []):
            if st != "open":
                failed.setdefault((a, st), []).append(p)
        item = "%s 采集进程所在机器 → 各实例端口（%d 个）" % (name, len(targets))
        if failed:
            o.fail(item, "%d 个连不通" % sum(len(v) for v in failed.values()))
            for (a, st), ps in sorted(failed.items()):
                o.info("    %s:%s：%s" % (a, ports_text(ps), TCP_TEXT[st] + ("（端口写错或实例未启动）" if st == "refused" else "")))
        else:
            o.ok(item, "全部已连通")


def main():
    ap = argparse.ArgumentParser(description="新面板二环境探测：在监控机上以 root 执行（--local 时在集群的一台机器上执行），"
                                             "只读，不创建目录，不写文件。")
    ap.add_argument("--conf", action="append", required=True, metavar="集群配置文件", help="每个集群一份，可写多次")
    ap.add_argument("--local", action="store_true", help="只在本机检查本机的 node 行和采集进程所在容器，不经 SSH，不检查监控机")
    ap.add_argument("--node", default="", metavar="本机地址", help="与 --local 一起用：本机在配置文件中的地址，缺省按本机网卡地址查找")
    ap.add_argument("--ssh-user", default="", help="登录各机器的用户，缺省与当前用户相同")
    ap.add_argument("--ssh-option", action="append", metavar="ssh 参数", help='附加的 ssh 参数，例如 "-p 2222" 或 "-i /root/.ssh/密钥"，可写多次')
    ap.add_argument("--timeout", type=float, default=3.0, help="每个 TCP 连接的超时秒数，缺省 3")
    args = ap.parse_args()
    try:
        clusters = [load_conf(p) for p in args.conf]
    except SystemExit as e:
        print(e.code, file=sys.stderr)
        return 2
    seen = [c["CLUSTER"] for c in clusters]
    if len(set(seen)) != len(seen):
        print("集群名重复：%s" % "、".join(seen), file=sys.stderr)
        return 2
    if args.node and not args.local:
        print("--node 只与 --local 一起使用", file=sys.stderr)
        return 2
    o = Out()
    if args.local:
        try:
            mine = [this_machine(c, args.node, p) for c, p in zip(clusters, args.conf)]
        except SystemExit as e:
            print(e.code, file=sys.stderr)
            return 2
        print("新面板二环境探测（本地检查）：集群 %s；本机 %s；集群侧目录 %s；只读" % (
            "、".join(seen), "、".join(sorted(set(mine))), NEW_DIR))
        for c, addr in zip(clusters, mine):
            check_local(o, c, addr, args)
    else:
        print("新面板二环境探测：集群 %s；集群侧目录 %s，监控端项目 %s；只读" % ("、".join(seen), NEW_DIR, PROJECT))
        check_monitor(o, clusters, args)
        for c in clusters:
            check_cluster(o, c, args)
    if o.bad:
        print("RESULT: FAIL（不通过 %d 项，通过 %d 项）" % (o.bad, o.good))
        return 1
    print("RESULT: OK（%d 项通过）" % o.good)
    return 0


if __name__ == "__main__":
    sys.exit(main())
