#!/usr/bin/env python3
"""Read-only link probe for panel two: can this machine open a TCP connection to the ports panel two depends on.

    python3 -I -S -B panel2_link_probe.py monitor <cluster>=<fetcher address>[:port] ...   on the monitor host
    python3 -I -S -B panel2_link_probe.py monitor --conf <cluster config> ...              (the same, from config files)
    python3 -I -S -B panel2_link_probe.py node <address>:<ports> ...                         on the proxy machine host
    python3 -I -S -B panel2_link_probe.py node --conf <cluster config>                       (the same, from the file)

monitor: the monitor's ingest process reads each cluster's fetcher on <proxy machine>:9300. node: the fetcher, in the
proxy container on the host network, reads every instance's API server port. Each target gets one TCP connect, which
is closed at once: nothing is sent to it (no HTTP request), nothing is written, nothing is changed. A refused
connection means the path is open and no program listens on the port; a timeout means something on the path drops the
packets.
Also, read only, on the monitor: whether the proxy settings of the docker client (and of the cluster's ingest
container, when it exists, through the Docker API's read-only container inspect) send the fetcher's address through
a proxy (variable names printed, never values).
Standard library only, Python 3.6 or later. Exit code 0 when every item passes, 1 otherwise, 2 for a usage error.
"""
import argparse
import concurrent.futures
import errno
import http.client
import json
import os
import socket
import sys
import urllib.parse
import urllib.request

FETCHER_PORT = 9300
PROJECT = "vllm-panel2"


def ports_of(s):
    """9900, 9100-9163 or 9000,9002,9010-9011, the same as the cluster config file."""
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b or a)
        if not (0 < lo <= hi < 65536):
            raise ValueError(s)
        out += list(range(lo, hi + 1))
    return out


def ports_text(ports):
    """Ports back as ranges: 9100-9163, 9200."""
    out, i = [], 0
    while i < len(ports):
        j = i
        while j + 1 < len(ports) and ports[j + 1] == ports[j] + 1:
            j += 1
        out.append(str(ports[i]) if i == j else "%d-%d" % (ports[i], ports[j]))
        i = j + 1
    return ",".join(out)


def load_conf(path):
    """The cluster config file of pd_diag_node.py: CLUSTER, the node lines, PROXY_MACHINE or FETCHER_MACHINE."""
    conf, nodes, placeholders = {}, [], []
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError as e:
        raise SystemExit("读不到配置文件 %s：%s" % (path, e.strerror or e))
    for ln in lines:
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if ln.startswith("node "):
            f = ln.split()
            if len(f) != 6 or f[2] not in ("P", "D"):
                raise SystemExit("%s：node 行应为 node <地址> <P 或 D> <容器名> <启动文件> <端口>：%s" % (path, ln))
            if "<" in ln:
                placeholders.append(ln)
                continue
            try:
                nodes.append({"addr": f[1], "side": f[2], "ports": ports_of(f[5])})
            except ValueError:
                raise SystemExit("%s：端口写法不对：%s" % (path, f[5]))
        elif "=" in ln:
            k, _, v = ln.partition("=")
            conf[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(conf):
        if "<" in conf[k]:
            conf[k] = ""
    conf["CLUSTER"] = conf.get("CLUSTER") or path
    conf["FETCHER_MACHINE"] = conf.get("FETCHER_MACHINE") or conf.get("PROXY_MACHINE", "")
    conf["nodes"], conf["placeholders"] = nodes, placeholders
    return conf


def connect(addr, port, timeout):
    """One TCP connect, closed at once. Returns one of open, refused, timeout, unreachable, unresolved, error."""
    try:
        infos = socket.getaddrinfo(addr, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as e:
        return "unresolved", str(e)
    family, kind, proto, _, sockaddr = infos[0]
    s = socket.socket(family, kind, proto)
    s.settimeout(timeout)
    try:
        s.connect(sockaddr)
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
        return "error", "%s %s" % (type(e).__name__, e.strerror or e)
    finally:
        s.close()


def reason(state, detail, timeout):
    return {
        "open": "已连通，端口上有程序在监听",
        "refused": "连接被拒绝：网络路径通，端口上没有程序监听",
        "timeout": "连接超时（%g s）：路径上的防火墙或网络策略丢弃了连接，或该地址没有机器" % timeout,
        "unreachable": "主机或网络不可达（%s）：没有路由，或路径上的防火墙以拒绝方式拦截" % detail,
        "unresolved": "地址无法解析（%s）" % detail,
        "error": "连接出错（%s）" % detail,
    }[state]


def run_all(targets, timeout):
    """targets: [(addr, port)] -> {(addr, port): (state, detail)}, at most 32 connects at a time."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as ex:
        futs = {t: ex.submit(connect, t[0], t[1], timeout) for t in set(targets)}
        return {t: f.result() for t, f in futs.items()}


def split_target(s, default_port):
    """<address>[:<ports>] -> (address, ports)."""
    addr, sep, p = s.rpartition(":")
    if not sep:
        addr, p = s, ""
    if not addr or "<" in s:
        raise ValueError(s)
    return addr, (ports_of(p) if p else [default_port])


# ---- read-only extras ----------------------------------------------------------------------------------------------
class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        http.client.HTTPConnection.__init__(self, "localhost", timeout=10)
        self.path_ = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(10)
        self.sock.connect(self.path_)


def docker_get(path):
    """GET on the Docker API (read only, as `docker inspect`): (status, json or None)."""
    host = os.environ.get("DOCKER_HOST", "")
    try:
        if host.startswith("tcp://"):
            u = urllib.parse.urlsplit(host)
            c = http.client.HTTPConnection(u.hostname, u.port or 2375, timeout=10)
        else:
            c = _UnixHTTP(host[len("unix://"):] if host.startswith("unix://") else "/var/run/docker.sock")
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
    except OSError as e:
        return 0, str(e)
    try:
        return r.status, json.loads(body.decode("utf-8") or "null")
    except ValueError:
        return r.status, None


def docker_proxies():
    """(path, {name: value}) of the proxies the docker client gives new containers; ({} when none)."""
    path = os.path.join(os.environ.get("DOCKER_CONFIG") or os.path.expanduser("~/.docker"), "config.json")
    try:
        d = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return path, {}
    return path, {k: v for k, v in ((d.get("proxies") or {}).get("default") or {}).items() if v}


def proxied(addr, port, http_proxy, no_proxy):
    """Whether urllib (the ingest process) sends a GET of http://addr:port through http_proxy."""
    return bool(http_proxy) and not urllib.request.proxy_bypass_environment("%s:%d" % (addr, port), {"no": no_proxy or ""})


def proxy_items(items, project):
    """[(ok, text)]: per cluster, the docker client's proxy settings and, when it exists, the ingest container's."""
    path, cfg = docker_proxies()
    out = []
    for label, addr, port in items:
        names = sorted(cfg)
        bad = proxied(addr, port, cfg.get("httpProxy"), cfg.get("noProxy"))
        out.append((not bad, "%s 代理设置：docker 客户端配置 %s %s，读取采集进程 %s:%d %s" % (
            label, path, "中有 %s" % "、".join(names) if names else "中没有代理设置", addr, port,
            "会经过代理：在 noProxy 中加上 %s（写地址本身，不识别网段写法）" % addr if bad else "时直连")))
        name = "%s-ingest-%s" % (project, label)
        code, info = docker_get("/containers/%s/json" % urllib.parse.quote(name))
        if code == 200 and isinstance(info, dict):
            env = dict(x.split("=", 1) for x in ((info.get("Config") or {}).get("Env") or []) if "=" in x)
            have = sorted(k for k in env if k.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy") and env[k])
            low = {k.lower(): env[k] for k in have if k != k.lower()}
            low.update((k, env[k]) for k in have if k == k.lower())
            bad = proxied(addr, port, low.get("http_proxy"), low.get("no_proxy"))
            out.append((not bad, "%s 代理设置：入库容器 %s 的代理环境变量 %s，读取采集进程 %s:%d %s" % (
                label, name, "、".join(have) or "无", addr, port, "会经过代理" if bad else "时直连")))
    return out


def monitor(args):
    items = []          # (label, addr, port)
    for path in args.conf or []:
        c = load_conf(path)
        if not c["FETCHER_MACHINE"]:
            raise SystemExit("%s：没有填 PROXY_MACHINE（或 FETCHER_MACHINE）" % path)
        items.append((c["CLUSTER"], c["FETCHER_MACHINE"], FETCHER_PORT))
    for t in args.target:
        label, eq, rest = t.rpartition("=")
        try:
            addr, ports = split_target(rest, FETCHER_PORT)
        except ValueError:
            raise SystemExit("目标应写成 <集群名>=<地址> 或 <集群名>=<地址>:<端口>：%s" % t)
        items += [(label if eq else addr, addr, p) for p in ports]
    if not items:
        raise SystemExit("没有要探测的目标：命令行给出 <集群名>=<地址>，或用 --conf 给出集群配置文件")
    print("面板二链路探测（监控机侧）：本机 → 各集群采集进程端口，%d 项，超时 %g s%s"
          % (len(items), args.timeout, "，要求端口上已有程序监听" if args.listening else ""))
    res = run_all([(a, p) for _, a, p in items], args.timeout)
    good = bad = 0
    for label, addr, port in items:
        state, detail = res[(addr, port)]
        ok = state == "open" or (state == "refused" and not args.listening)
        text = reason(state, detail, args.timeout)
        if state == "refused" and args.listening:
            text += "，采集进程没有在运行"
        print("%s：%s 采集进程 %s:%d：%s" % ("通过" if ok else "不通过", label, addr, port, text))
        good, bad = good + ok, bad + (not ok)
    for ok, text in proxy_items(items, args.project):
        print("%s：%s" % ("通过" if ok else "不通过", text))
        good, bad = good + ok, bad + (not ok)
    return finish(good, bad)


def node(args):
    groups = []         # (label, addr, ports)
    if args.conf:
        c = load_conf(args.conf)
        if c["placeholders"]:
            raise SystemExit("%s：node 行还有占位符：%s" % (args.conf, c["placeholders"][0]))
        if not c["nodes"]:
            raise SystemExit("%s 中没有 node 行" % args.conf)
        groups = [("%s %s" % (n["side"], n["addr"]), n["addr"], n["ports"]) for n in c["nodes"]]
    for t in args.target:
        try:
            addr, ports = split_target(t, 0)
        except ValueError:
            raise SystemExit("目标应写成 <地址>:<端口>，端口写 9900、9100-9163 或 9000,9002：%s" % t)
        if ports == [0]:
            raise SystemExit("目标没有写端口：%s" % t)
        groups.append((addr, addr, ports))
    if not groups:
        raise SystemExit("没有要探测的目标：命令行给出 <地址>:<端口>，或用 --conf 给出集群配置文件")
    n = sum(len(g[2]) for g in groups)
    print("面板二链路探测（集群侧）：本机 → 各实例 API server 端口，%d 台机器的 %d 个端口，超时 %g s" % (len(groups), n, args.timeout))
    res = run_all([(a, p) for _, a, ps in groups for p in ps], args.timeout)
    good = bad = 0
    for label, addr, ports in groups:
        failed = {}
        for p in ports:
            state, detail = res[(addr, p)]
            if state != "open":
                text = reason(state, detail, args.timeout)
                if state == "refused":
                    text += "（端口写错或实例未启动）"
                failed.setdefault(text, []).append(p)
        head = "%s 端口 %s（%d 个）" % (label, ports_text(ports), len(ports))
        if not failed:
            print("通过：%s：全部已连通" % head)
            good += 1
        else:
            print("不通过：%s：%d 个连不通" % (head, sum(len(v) for v in failed.values())))
            for text, ps in failed.items():
                print("    %s：%s" % (ports_text(ps), text))
            bad += 1
    return finish(good, bad)


def finish(good, bad):
    print("RESULT: %s" % ("OK（%d 项通过）" % good if not bad else "不通过 %d 项，通过 %d 项" % (bad, good)))
    return 0 if not bad else 1


def main():
    ap = argparse.ArgumentParser(description="面板二链路探测：只做 TCP 连接，不发送任何数据，不写文件，不改配置。")
    sub = ap.add_subparsers(dest="cmd")
    m = sub.add_parser("monitor", help="在监控机宿主机执行：本机到各集群采集进程端口（缺省 9300）")
    m.add_argument("target", nargs="*", help="<集群名>=<proxy 所在机器的地址>[:端口]")
    m.add_argument("--conf", nargs="+", metavar="集群配置文件", help="从集群配置文件读取集群名和 PROXY_MACHINE（或 FETCHER_MACHINE）")
    m.add_argument("--listening", action="store_true", help="采集进程启动之后使用：连接被拒绝也判为不通过")
    m.add_argument("--timeout", type=float, default=3.0, help="每个连接的超时秒数，缺省 3")
    m.add_argument("--project", default=PROJECT, help="面板二项目名，用于入库容器名 <项目>-ingest-<集群>，缺省 %s" % PROJECT)
    n = sub.add_parser("node", help="在 proxy 所在机器的宿主机执行：本机到各实例的 API server 端口")
    n.add_argument("target", nargs="*", help="<机器地址>:<端口>，端口写 9900、9100-9163 或 9000,9002")
    n.add_argument("--conf", metavar="集群配置文件", help="从集群配置文件的 node 行读取各机器地址和端口")
    n.add_argument("--timeout", type=float, default=3.0, help="每个连接的超时秒数，缺省 3")
    args = ap.parse_args()
    if args.cmd is None:
        ap.print_help()
        return 2
    try:
        return monitor(args) if args.cmd == "monitor" else node(args)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
