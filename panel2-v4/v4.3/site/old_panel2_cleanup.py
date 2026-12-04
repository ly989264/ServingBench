#!/usr/bin/env python3
"""glm53-1 旧面板二的卸载核对与残留清理。

  python3 -I -S -B old_panel2_cleanup.py monitor check     监控机，root：只读，逐项列出旧面板二还剩什么
  python3 -I -S -B old_panel2_cleanup.py monitor remove    监控机，root：卸载仍在运行的部分，残留目录移到备份目录，再核对一次
  python3 -I -S -B old_panel2_cleanup.py node check        glm53-1 每台机器，root：只读，只看本机
  python3 -I -S -B old_panel2_cleanup.py node remove       glm53-1 每台机器，root：旧节点文件和诊断日志目录移到备份目录
  python3 -I -S -B old_panel2_cleanup.py node restore      glm53-1 每台机器，root：回退时把 node remove 移走的目录按移动记录移回

每项一行：「已清理」表示该项不存在，「待清理」表示该项还在、remove 会处理，「保留」表示按方案不动，「仅列出」表示不在本脚本的
处理范围内，只报告现状。最后一行为 RESULT：没有待清理项时为 OK。

monitor remove 的处理：
  1. 旧面板二仍有容器、拉取程序、看板、数据源或告警标记段时，执行它自带的卸载脚本 bin/monitor_down.sh（不带 --purge）：
     停止拉取程序，删除看板、数据源、告警标记段和规则文件，停止并删除采集器和 ClickHouse 容器；保留数据目录和 Grafana 的
     ClickHouse 插件，不重启 Grafana。
  2. 卸载脚本不在或没有删干净时，按名称逐项处理剩下的：停止拉取程序，停止并删除两个容器（不删数据卷），从 Grafana 按 UID
     删除看板和数据源，停止拉取程序留下的 SSH 连接复用进程，从 prometheus.yml 删除告警标记段（原文件先复制到备份目录）、删除规则文件并让 Prometheus 重新读取配置。
  3. 旧面板二的集群目录、拉取程序目录、重装留下的残留目录、旧 test-glm53 面板二的目录移到
     /data/grafana/panels/backup/<日期时间>-old-panel2/ 下（保留原绝对路径的层次），不删除；ClickHouse 数据目录
     /data/clickhouse-glm53-1 保留不动。被容器挂载或被进程使用的目录、与备份目录不在同一文件系统的目录不移动，报告原因。
  4. 再执行一次 check。
不删除 Grafana 插件，不重启 Grafana，不删除数据卷和镜像，不改注册表、vars.sh 和面板一的文件。
备份目录中的「移动记录.txt」逐行写明「原路径 → 新路径」，回退时按它原样移回。

node remove 的处理：停止旧面板二的 mock 写入程序（只在 mock 模式下存在），然后把 /data/pd-diag/conf、/data/pd-diag/logs 和
旧面板二的节点目录 /root/vllm-timing-node 移到 /data/pd-diag-old-panel2-<日期时间>/；与它不在同一文件系统的目录（/root 与 /data
分属两个文件系统时的 /root/vllm-timing-node）移到所在目录下同名的 pd-diag-old-panel2-<日期时间>/，同样写进移动记录。有进程仍在使用这些目录（命令行、
环境变量、工作目录或打开的文件）或有容器直接挂载这些目录（或其中的路径）时不移动；/data/pd-diag 下有新面板二仍在使用的安装
（backup-*/<容器名>/MANIFEST.json，回退后改名为 MANIFEST.json.restored）时不处理。

node restore 的处理：读取最近一个 /data/pd-diag-old-panel2-<日期时间>/移动记录.txt，逐行把目录移回原路径。原路径上已有目录
（新面板二运行期间写入的 /data/pd-diag/logs 等）时，先把它移到同一备份目录下的 new-panel2-<日期时间>/，再移回旧目录，
不删除任何文件；原路径或备份中的目录仍被使用时不移动。移回之后核对一次，各目录都回到原路径时为 RESULT: OK。
标准库，Python 3.6 及以上；不打印口令。
"""
import base64
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

CLUSTER = "glm53-1"
ROOT = "/data/grafana"
PANELS = ROOT + "/panels"
CDIR = ROOT + "/vllm-pd-grafana-panel2/" + CLUSTER
TIMING = ROOT + "/vllm-timing/" + CLUSTER
CH_DATA = "/data/clickhouse-" + CLUSTER
LEFTOVER = ROOT + "/vllm-pd-grafana-panel2/glm53-1.leftover-20261127-172638"
OLD_TEST = ("/data/grafana/vllm-pd-grafana-panel2/test-glm53", "/data/clickhouse-test-glm53", "/data/grafana/vllm-timing/test-glm53",
            "/data/grafana/vllm-pd-prometheus-test-glm53")
PROM_YMLS = (ROOT + "/vllm-pd-grafana-panel1/" + CLUSTER + "/prometheus/prometheus.yml",
             PANELS + "/projects/vllm-panel1/clusters/" + CLUSTER + "/prometheus/prometheus.yml")
CH, VEC, PROM = "vllm-pd-clickhouse-" + CLUSTER, "vllm-pd-vector-" + CLUSTER, "vllm-pd-prometheus-" + CLUSTER
PORT_CH, PORT_PULLER = 18100, 18101
UIDS = (("数据源", "datasources", "vllm-pd-clickhouse-" + CLUSTER), ("看板", "dashboards", "vllm-pd-request-" + CLUSTER),
        ("旧 test-glm53 数据源", "datasources", "vllm-pd-clickhouse-test-glm53"),
        ("旧 test-glm53 看板", "dashboards", "vllm-pd-request-test-glm53"))
PLUGIN = "grafana-clickhouse-datasource"
MARK = "vllm-timing (面板二 %s)" % CLUSTER
BLOCKS = (("# BEGIN " + MARK, "# END " + MARK),
          ("# BEGIN vllm-timing rules (面板二 %s)" % CLUSTER, "# END vllm-timing rules (面板二 %s)" % CLUSTER))
RULES_FILE = "/prometheus/vllm-timing-rules-%s.yml" % CLUSTER
RULES_GROUP = "vllm-timing-" + CLUSTER
SSH_MUX = "/tmp/vllm-ssh-%s-" % CLUSTER                               # the puller's SSH control sockets
CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
VEC_IMAGE = "timberio/vector:0.61.0-debian"
REPORT_ONLY = (("注册表", "/root/.vllm-pd-clusters.json"), ("面板一手册的变量文件", "/root/vllm-pd-boards/vars.sh"))
NODE_DIR = "/data/pd-diag"
NODE_MOVE = (NODE_DIR + "/conf", NODE_DIR + "/logs", "/root/vllm-timing-node")
NODE_NEW = re.compile(r"^backup-.*$")   # an installation of the new panel: backup-<版本>/<容器名>/MANIFEST.json
MOCK = re.compile(r"pd032_mock|vllm-timing-node/|node_mock\.sh")


class Out:
    def __init__(self):
        self.todo = 0
        self.err = 0

    def line(self, kind, s):
        if kind == "待清理":
            self.todo += 1
        if kind == "出错":
            self.err += 1
        print("%-4s  %s" % (kind, s), flush=True)

    def finish(self):
        if not self.todo and not self.err:
            print("RESULT: OK（没有待清理的项）")
            return 0
        print("RESULT: 待清理 %d 项%s" % (self.todo, "，出错 %d 项" % self.err if self.err else ""))
        return 1


# ---- helpers ---------------------------------------------------------------------------------------------------------
def run(args, timeout=120):
    try:
        r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, "", str(e)


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def env_file(path):
    out = {}
    for x in read(path).splitlines():
        x = x.strip()
        if "=" in x and not x.startswith("#"):
            k, v = x.split("=", 1)
            out[k.strip()] = v.split(" #", 1)[0].strip().strip("'").strip('"')
    return out


def under(path, top):
    path, top = os.path.realpath(path), os.path.realpath(top)
    return path == top or path.startswith(top.rstrip("/") + "/")


def containers():
    rc, out, _ = run(["docker", "ps", "-aq"])
    ids = out.split()
    if rc != 0 or not ids:
        return {}
    rc, out, _ = run(["docker", "inspect"] + ids)
    try:
        return {c["Name"].lstrip("/"): c for c in json.loads(out)}
    except (ValueError, KeyError):
        return {}


def mount_sources(c):
    return [m.get("Source") or "" for m in c.get("Mounts") or []]


def procs():
    """pid -> cmdline (str)."""
    out = {}
    for d in os.listdir("/proc"):
        if d.isdigit() and int(d) != os.getpid():
            try:
                with open("/proc/%s/cmdline" % d, "rb") as f:
                    out[int(d)] = f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
            except OSError:
                pass
    return out


def users_of(path, cmd=None, env=False):
    """Processes that use path: in the command line, (env) in the environment, as working directory or as an open file."""
    real = os.path.realpath(path)
    cmd = procs() if cmd is None else cmd
    hit = []
    for p, c in cmd.items():
        why = None
        if path in c or real in c:
            why = "命令行"
        if not why and env:
            try:
                with open("/proc/%d/environ" % p, "rb") as f:
                    if path.encode() in f.read():
                        why = "环境变量"
            except OSError:
                pass
        if not why:
            try:
                if under(os.readlink("/proc/%d/cwd" % p), real):
                    why = "工作目录"
            except OSError:
                pass
        if not why:
            try:
                for fd in os.listdir("/proc/%d/fd" % p):
                    try:
                        t = os.readlink("/proc/%d/fd/%s" % (p, fd))
                    except OSError:
                        continue
                    if t.startswith("/") and under(t, real):
                        why = "打开的文件"
                        break
            except OSError:
                pass
        if why:
            hit.append("进程 %d（%s：%s）" % (p, why, c[:60]))
    return hit


def alive(p):
    """True while the process exists and is not a zombie (a zombie has exited and waits for its parent)."""
    try:
        return read("/proc/%d/stat" % p).rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def stop_pids(pids, wait=10):
    """SIGTERM, up to `wait` seconds, then SIGKILL. Returns the pids still alive."""
    for p in pids:
        try:
            os.kill(p, signal.SIGTERM)
        except OSError:
            pass
    end = time.time() + wait
    while time.time() < end and any(alive(p) for p in pids):
        time.sleep(0.5)
    for p in pids:
        if alive(p):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
    time.sleep(1)
    return [p for p in pids if alive(p)]


def move(src, dest_root, rec):
    """Moves src to dest_root + src (same file system only). Returns None or the reason it was not moved."""
    dst = dest_root + src
    try:
        if os.stat(dest_root).st_dev != os.stat(src).st_dev:
            return "与 %s 不在同一文件系统，没有移动" % dest_root
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.rename(src, dst)
    except OSError as e:
        return "移动失败：%s" % e
    with open(rec, "a", encoding="utf-8") as f:
        f.write("%s → %s\n" % (src, dst))
    return None


def credentials():
    vals = {k: os.environ.get(k, "") for k in GRAFANA_KEYS}
    if vals["GRAFANA_URL"] and (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        return vals
    if not os.path.isfile(CREDENTIALS_FILE):
        return None
    script = 'set -a; . "$1" >/dev/null 2>&1; shift; for k in "$@"; do printf "%s=%s\\0" "$k" "${!k}"; done'
    p = subprocess.run(["bash", "-c", script, "_", CREDENTIALS_FILE] + list(GRAFANA_KEYS), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for item in p.stdout.decode("utf-8", "replace").split("\0"):
        if "=" in item:
            k, v = item.split("=", 1)
            vals[k] = vals.get(k) or v
    return vals if vals.get("GRAFANA_URL") and (vals.get("GRAFANA_PASSWORD") or vals.get("GRAFANA_TOKEN")) else None


# direct connection: a proxy set in the environment (http_proxy and the like) is not used
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http(method, url, auth=None, timeout=30):
    req = urllib.request.Request(url, method=method, headers={"Authorization": auth} if auth else {})
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, OSError, ValueError) as e:
        return 0, str(e).encode()


class Grafana:
    def __init__(self, v):
        self.url = v["GRAFANA_URL"].rstrip("/")
        if v.get("GRAFANA_TOKEN"):
            self.auth = "Bearer " + v["GRAFANA_TOKEN"]
        else:
            raw = "%s:%s" % (v.get("GRAFANA_USER") or "admin", v["GRAFANA_PASSWORD"])
            self.auth = "Basic " + base64.b64encode(raw.encode("utf-8")).decode("ascii")

    def call(self, method, path):
        code, body = http(method, self.url + path, self.auth)
        try:
            return code, json.loads(body or b"null")
        except ValueError:
            return code, None


def grafana():
    v = credentials()
    return Grafana(v) if v else None


def prometheus_url(conts):
    c = conts.get(PROM)
    if not c:
        return ""
    hp = [b.get("HostPort") for b in ((c.get("NetworkSettings") or {}).get("Ports") or {}).get("9090/tcp") or [] if b.get("HostPort")]
    return "http://127.0.0.1:%s" % hp[0] if hp else ""


# ---- monitor: state --------------------------------------------------------------------------------------------------
def state():
    """Everything of the old panel two that is still there."""
    conts = containers()
    cmd = procs()
    s = {"conts": conts, "cmd": cmd}
    s["containers"] = [n for n in (CH, VEC) if n in conts]
    s["pullers"] = sorted(p for p, c in cmd.items() if (CDIR + "/scripts/puller.py") in c or (CDIR + "/bin/puller.sh") in c)
    # SSH connection sharing of the puller (ControlMaster): it outlives bin/puller.sh stop
    s["ssh"] = sorted(p for p, c in cmd.items() if SSH_MUX in c)
    g = grafana()
    s["grafana"] = g
    s["objects"] = []
    if g:
        for what, kind, uid in UIDS:
            code, _ = g.call("GET", "/api/%s/uid/%s" % (kind, uid))
            if code == 200:
                s["objects"].append((what, kind, uid))
    s["marks"] = [f for f in PROM_YMLS if os.path.isfile(f) and any(b in read(f) for b, _ in BLOCKS)]
    purl = prometheus_url(conts)
    s["prom_url"] = purl
    code, raw = http("GET", purl + "/api/v1/rules", timeout=10) if purl else (0, b"")
    try:
        s["rule_group"] = RULES_GROUP in [x["name"] for x in json.loads(raw)["data"]["groups"]]
    except (ValueError, KeyError, TypeError):
        s["rule_group"] = None
    rc, _, _ = run(["docker", "exec", PROM, "test", "-e", RULES_FILE]) if PROM in conts else (1, "", "")
    s["rules_file"] = rc == 0
    denv = os.path.join(CDIR, "deploy.env")
    s["pull_dir"] = None
    if os.path.isfile(denv):
        e = env_file(denv)
        p = e.get("PULL_DIR") or (CH_DATA + "/pull" if e.get("CLICKHOUSE_DATA_DIR") else TIMING + "/pull")
        if not under(p, CH_DATA) and not under(p, TIMING):
            s["pull_dir"] = p
    s["dirs"] = [d for d in (CDIR, TIMING, LEFTOVER) + OLD_TEST + ((s["pull_dir"],) if s["pull_dir"] else ()) if os.path.isdir(d)]
    return s


def running(s):
    return bool(s["containers"] or s["pullers"] or s["objects"] or s["marks"] or s["rule_group"] or s["rules_file"])


def cmd_monitor_check(o):
    s = state()
    for n in (CH, VEC):
        o.line("待清理" if n in s["containers"] else "已清理", "容器 %s：%s" % (n, "还在（%s）" % s["conts"][n]["State"].get("Status") if n in s["containers"] else "不存在"))
    o.line("待清理" if s["pullers"] else "已清理", "拉取程序：%s" % ("进程 %s 在运行" % s["pullers"] if s["pullers"] else "没有在运行"))
    o.line("待清理" if s["ssh"] else "已清理", "拉取程序的 SSH 连接复用进程（%s*）：%s" % (SSH_MUX, "进程 %s 在运行" % s["ssh"] if s["ssh"] else "没有在运行"))
    for port in (PORT_CH, PORT_PULLER):
        holders = [n for n, c in s["conts"].items()
                   if any(str(port) == (b or {}).get("HostPort") for bs in ((c.get("HostConfig") or {}).get("PortBindings") or {}).values() for b in bs or [])]
        o.line("待清理" if any(h in (CH, VEC) for h in holders) else "已清理",
               "端口 %d：%s" % (port, "由容器 %s 发布" % "、".join(holders) if holders else "没有容器发布"))
    g = s["grafana"]
    if not g:
        o.line("出错", "没有 Grafana 账号（%s 不存在或不全），Grafana 中的各项没有核对" % CREDENTIALS_FILE)
    else:
        found = {uid for _, _, uid in s["objects"]}
        for what, kind, uid in UIDS:
            o.line("待清理" if uid in found else "已清理", "Grafana %s %s：%s" % (what, uid, "还在" if uid in found else "不存在"))
        code, pl = g.call("GET", "/api/plugins/%s/settings" % PLUGIN)
        ver = ((pl or {}).get("info") or {}).get("version")
        o.line("保留" if code == 200 else "出错", "Grafana 的 ClickHouse 插件 %s：%s" % (PLUGIN, "已安装，版本 %s，保留" % ver if code == 200 else "接口返回 %s，不存在" % code))
        code, dss = g.call("GET", "/api/datasources")
        ch = [d for d in dss or [] if isinstance(d, dict) and d.get("type") == PLUGIN and d.get("uid") not in found]
        for d in ch:
            hc, h = g.call("GET", "/api/datasources/uid/%s/health" % d.get("uid"))
            o.line("保留" if hc == 200 else "出错", "其他 ClickHouse 数据源 %s（%s）：%s" % (d.get("uid"), d.get("name"),
                   "连接正常" if hc == 200 else "健康检查返回 %s：%s" % (hc, ((h or {}).get("message") or "")[:80])))
        if not ch:
            o.line("仅列出", "Grafana 中没有其他 ClickHouse 数据源")
    for f in PROM_YMLS:
        if os.path.isfile(f):
            o.line("待清理" if f in s["marks"] else "已清理", "告警标记段：%s %s" % (f, "中还有" if f in s["marks"] else "中没有"))
    if s["prom_url"]:
        o.line("待清理" if s["rule_group"] else "已清理", "Prometheus %s 的规则组 %s：%s" % (PROM, RULES_GROUP, "已加载" if s["rule_group"] else "没有加载"))
    o.line("待清理" if s["rules_file"] else "已清理", "规则文件 %s:%s：%s" % (PROM, RULES_FILE, "还在" if s["rules_file"] else "不存在"))
    for d in (CDIR, TIMING, LEFTOVER) + OLD_TEST + ((s["pull_dir"],) if s["pull_dir"] else ()):
        o.line("待清理" if d in s["dirs"] else "已清理", "目录 %s：%s" % (d, "还在，remove 移到备份目录" if d in s["dirs"] else "不存在"))
    o.line("保留", "ClickHouse 数据目录 %s：%s" % (CH_DATA, "存在，不动" if os.path.isdir(CH_DATA) else "不存在"))
    users = sorted(n for n, c in s["conts"].items() if c["Config"].get("Image") == VEC_IMAGE)
    rc, _, _ = run(["docker", "image", "inspect", VEC_IMAGE])
    o.line("仅列出", "镜像 %s：%s" % (VEC_IMAGE, ("在本机，使用它的容器 %s" % ("、".join(users) if users else "无")) if rc == 0 else "不在本机"))
    for what, f in REPORT_ONLY:
        o.line("仅列出", "%s %s：%s" % (what, f, "存在" if os.path.exists(f) else "不存在"))
    bk = os.path.join(PANELS, "backup")
    olds = sorted(x for x in os.listdir(bk) if x.endswith("-old-panel2")) if os.path.isdir(bk) else []
    if olds:
        o.line("仅列出", "已有的备份目录：%s" % "、".join(os.path.join(bk, x) for x in olds))


# ---- monitor: remove -------------------------------------------------------------------------------------------------
def cmd_monitor_remove(o):
    s = state()
    if s["grafana"] is None and running(s):
        print("错误：没有 Grafana 账号（%s 不存在或不全），没有做任何改动" % CREDENTIALS_FILE)
        return 2
    if not os.path.isdir(PANELS):
        print("错误：%s 不存在，没有做任何改动" % PANELS)
        return 2
    ts = time.strftime("%Y%m%d-%H%M%S")
    bk = os.path.join(PANELS, "backup", "%s-old-panel2" % ts)
    rec = os.path.join(bk, "移动记录.txt")
    made = [False]

    def mkbk():
        if not made[0]:
            os.makedirs(bk, exist_ok=True)
            made[0] = True
            print("备份目录 %s" % bk, flush=True)

    anything = running(s) or bool(s["ssh"] or s["dirs"])
    gr = s["conts"].get("vllm-pd-grafana")
    g_started = (gr or {}).get("State", {}).get("StartedAt")

    # 1. the old panel two's own uninstall script
    down = os.path.join(CDIR, "bin", "monitor_down.sh")
    if running(s) and os.path.isfile(down):
        e = env_file(os.path.join(CDIR, "deploy.env")) if os.path.isfile(os.path.join(CDIR, "deploy.env")) else {}
        if e.get("CLUSTER") != CLUSTER:
            print("错误：%s/deploy.env 的 CLUSTER 为 %s（预期 %s），没有做任何改动" % (CDIR, e.get("CLUSTER"), CLUSTER))
            return 2
        mkbk()
        rc, out, err = run(["bash", down], timeout=900)
        with open(os.path.join(bk, "monitor_down.txt"), "w", encoding="utf-8") as f:
            f.write(out + err)
        last = (out.strip().splitlines() or err.strip().splitlines() or ["无输出"])[-1]
        print("执行 %s（不带 --purge）：退出码 %d，%s" % (down, rc, last), flush=True)
        s = state()

    # 2. what is left, by name
    if s["pullers"]:
        left = stop_pids(sorted(p for p in s["pullers"] if "while true" in s["cmd"].get(p, "")) +
                         sorted(p for p in s["pullers"] if "while true" not in s["cmd"].get(p, "")))
        print("停止拉取程序 %s：%s" % (s["pullers"], "还有进程 %s 没有停止" % left if left else "已停止"), flush=True)
    if s["ssh"]:
        left = stop_pids(s["ssh"])
        print("停止 SSH 连接复用进程 %s：%s" % (s["ssh"], "还有进程 %s 没有停止" % left if left else "已停止"), flush=True)
    if VEC in s["containers"]:
        run(["docker", "stop", "-t", "60", VEC], timeout=120)
    if s["containers"]:
        rc, _, err = run(["docker", "rm", "-f"] + s["containers"], timeout=120)
        print("删除容器 %s：%s" % ("、".join(s["containers"]), "完成" if rc == 0 else err.strip()[:120]), flush=True)
    for what, kind, uid in s["objects"]:
        code, _ = s["grafana"].call("DELETE", "/api/%s/uid/%s" % (kind, uid))
        print("从 Grafana 删除%s %s：%s" % (what, uid, "完成" if code == 200 else "接口返回 %s" % code), flush=True)
    for f in s["marks"]:
        mkbk()
        text = read(f)
        keep = os.path.join(bk, "prometheus.yml." + ("project" if f.startswith(PANELS) else "panel1"))
        with open(keep, "w", encoding="utf-8") as x:
            x.write(text)
        for b, e in BLOCKS:
            text = re.sub(r"\n?^%s$.*?^%s$\n?" % (re.escape(b), re.escape(e)), "\n", text, flags=re.M | re.S)
        # written in place: the file keeps its inode, owner and mode (a container may mount the file itself)
        with open(f, "w", encoding="utf-8") as x:
            x.write(text)
        print("从 %s 删除告警标记段（原文件复制为 %s）" % (f, keep), flush=True)
    if s["rules_file"]:
        rc, _, err = run(["docker", "exec", "-u", "root", PROM, "rm", "-f", RULES_FILE])
        print("删除规则文件 %s:%s：%s" % (PROM, RULES_FILE, "完成" if rc == 0 else err.strip()[:120]), flush=True)
    if (s["marks"] or s["rules_file"] or s["rule_group"]) and s["prom_url"]:
        code, _ = http("POST", s["prom_url"] + "/-/reload", timeout=15)
        print("Prometheus %s 重新读取配置：%s" % (PROM, "完成" if code == 200 else "接口返回 %s，执行 docker restart %s" % (code, PROM)), flush=True)

    # 3. directories to the backup folder
    s = state()
    for d in s["dirs"]:
        users = ["容器 %s" % n for n, c in s["conts"].items() if any(under(m, d) for m in mount_sources(c))]
        users += users_of(d, s["cmd"])
        if users:
            o.line("出错", "目录 %s 仍被使用，没有移动：%s" % (d, "、".join(users[:3])))
            continue
        mkbk()
        why = move(d, bk, rec)
        print("目录 %s：%s" % (d, why or "已移到 %s%s" % (bk, d)), flush=True)
        if why:
            o.line("出错", "目录 %s %s" % (d, why))
    if not anything:
        print("没有需要处理的项，没有做任何改动")
    elif os.path.isfile(rec):
        print("移动记录 %s" % rec)
    gr = containers().get("vllm-pd-grafana")
    if g_started and gr and gr["State"].get("StartedAt") != g_started:
        o.line("出错", "Grafana 容器 vllm-pd-grafana 在处理期间重新启动过")
    print("---- 处理后核对 ----", flush=True)
    cmd_monitor_check(o)


# ---- node ------------------------------------------------------------------------------------------------------------
def node_users(d, cmd, conts):
    """Containers that mount d or a path inside it, then processes that use it."""
    return ["容器 %s 挂载" % n for n, c in conts.items() if any(under(m, d) for m in mount_sources(c))] + users_of(d, cmd, env=True)


def node_state():
    """Processes, the old panel's mock writers, and the new panel's installations still in place (a container's backup
    with its MANIFEST.json; a rollback renames it to MANIFEST.json.restored; conf/ holds the node files' record)."""
    cmd = procs()
    mock = sorted(p for p, c in cmd.items() if MOCK.search(c))
    new = []
    for b in sorted(os.listdir(NODE_DIR)) if os.path.isdir(NODE_DIR) else []:
        if NODE_NEW.match(b) and os.path.isdir(os.path.join(NODE_DIR, b)):
            new += ["%s/%s" % (b, c) for c in sorted(os.listdir(os.path.join(NODE_DIR, b)))
                    if c != "conf" and os.path.isfile(os.path.join(NODE_DIR, b, c, "MANIFEST.json"))]
    return cmd, mock, new


def dir_size(d):
    n = size = 0
    for r, _, names in os.walk(d):
        for x in names:
            try:
                size += os.lstat(os.path.join(r, x)).st_size
                n += 1
            except OSError:
                pass
    return n, size


def cmd_node_check(o):
    cmd, mock, new = node_state()
    conts = containers()
    o.line("待清理" if mock else "已清理", "旧面板二的 mock 写入程序：%s" % ("进程 %s 在运行" % mock if mock else "没有在运行"))
    for d in NODE_MOVE:
        if not os.path.isdir(d):
            o.line("已清理", "目录 %s：不存在" % d)
            continue
        n, size = dir_size(d)
        users = [u for u in node_users(d, cmd, conts) if not any(("进程 %d（" % p) in u for p in mock)]
        o.line("待清理", "目录 %s：%d 个文件，%.1f GB%s" % (d, n, size / 2 ** 30, "；仍被使用：%s" % "、".join(users[:3]) if users else ""))
    if new:
        o.line("仅列出", "%s 下有新面板二仍在使用的安装 %s：node remove 不处理本机" % (NODE_DIR, "、".join(new)))
    olds = ["%s/%s" % (top, x) for top in ("/data", "/root") if os.path.isdir(top)
            for x in sorted(os.listdir(top)) if x.startswith("pd-diag-old-panel2-")]
    if olds:
        o.line("仅列出", "已有的备份目录：%s" % "、".join(olds))


def cmd_node_remove(o):
    cmd, mock, new = node_state()
    if new:
        print("错误：%s 下有新面板二仍在使用的安装 %s，没有做任何改动" % (NODE_DIR, "、".join(new)))
        return 2
    if mock:
        left = stop_pids(mock)
        print("停止 mock 写入程序 %s：%s" % (mock, "还有进程 %s 没有停止" % left if left else "已停止"), flush=True)
        cmd = procs()
    todo = [d for d in NODE_MOVE if os.path.isdir(d)]
    conts = containers()
    bk = "/data/pd-diag-old-panel2-" + time.strftime("%Y%m%d-%H%M%S")
    rec = os.path.join(bk, "移动记录.txt")
    for d in todo:
        users = node_users(d, cmd, conts)
        if users:
            o.line("出错", "目录 %s 仍被使用，没有移动：%s" % (d, "、".join(users[:3])))
            continue
        os.makedirs(bk, exist_ok=True)
        root = bk
        try:
            if os.stat(bk).st_dev != os.stat(d).st_dev:   # e.g. /root on another file system than /data
                root = os.path.join(os.path.dirname(d), os.path.basename(bk))
                os.makedirs(root, exist_ok=True)
                if os.stat(root).st_dev != os.stat(d).st_dev:
                    o.line("出错", "目录 %s 与 %s 不在同一文件系统，没有移动" % (d, root))
                    continue
            dst = os.path.join(root, os.path.basename(d))
            os.rename(d, dst)
        except OSError as e:
            o.line("出错", "目录 %s 移动失败：%s" % (d, e))
            continue
        with open(rec, "a", encoding="utf-8") as f:
            f.write("%s → %s\n" % (d, dst))
        print("目录 %s：已移到 %s" % (d, dst), flush=True)
    if not todo and not mock:
        print("没有需要处理的项，没有做任何改动")
    elif os.path.isfile(rec):
        print("移动记录 %s" % rec)
    print("---- 处理后核对 ----", flush=True)
    cmd_node_check(o)


def cmd_node_restore(o):
    olds = sorted(x for x in os.listdir("/data") if x.startswith("pd-diag-old-panel2-")) if os.path.isdir("/data") else []
    recs = [os.path.join("/data", x, "移动记录.txt") for x in olds if os.path.isfile(os.path.join("/data", x, "移动记录.txt"))]
    if not recs:
        print("没有 /data/pd-diag-old-panel2-*/移动记录.txt：node remove 没有移动过目录，没有做任何改动")
        return 0
    rec = recs[-1]
    bk = os.path.dirname(rec)
    print("移动记录 %s" % rec, flush=True)
    pairs = []
    for x in read(rec).splitlines():
        if " → " in x and not x.startswith("#"):
            src, dst = x.split(" → ", 1)
            pairs.append((src.strip(), dst.strip()))
    cmd, conts = procs(), containers()
    aside = os.path.join(bk, "new-panel2-" + time.strftime("%Y%m%d-%H%M%S"))
    for src, dst in pairs:
        if not os.path.isdir(dst):
            if os.path.isdir(src):
                print("目录 %s：已在原路径，备份中没有 %s，不用移回" % (src, dst), flush=True)
            else:
                o.line("出错", "目录 %s：备份中的 %s 不存在" % (src, dst))
            continue
        users = node_users(dst, cmd, conts) + (node_users(src, cmd, conts) if os.path.isdir(src) else [])
        if users:
            o.line("出错", "目录 %s 仍被使用，没有移回：%s" % (src, "、".join(users[:3])))
            continue
        try:
            if os.path.lexists(src):
                os.makedirs(aside, exist_ok=True)
                os.rename(src, os.path.join(aside, os.path.basename(src)))
                with open(rec, "a", encoding="utf-8") as f:
                    f.write("# 移回时：%s → %s\n" % (src, os.path.join(aside, os.path.basename(src))))
                print("目录 %s：原路径上已有的内容移到 %s" % (src, os.path.join(aside, os.path.basename(src))), flush=True)
            os.makedirs(os.path.dirname(src), exist_ok=True)
            os.rename(dst, src)
        except OSError as e:
            o.line("出错", "目录 %s 移回失败：%s" % (src, e))
            continue
        with open(rec, "a", encoding="utf-8") as f:
            f.write("# 移回时：%s → %s\n" % (dst, src))
        print("目录 %s：已从 %s 移回" % (src, dst), flush=True)
    print("---- 移回后核对 ----", flush=True)
    for src, dst in pairs:
        if os.path.isdir(src) and not os.path.isdir(dst):
            n, size = dir_size(src)
            print("%-4s  目录 %s：已在原路径（%d 个文件，%.1f GB）" % ("通过", src, n, size / 2 ** 30))
        else:
            o.line("出错", "目录 %s：没有回到原路径" % src)
    if o.err:
        print("RESULT: 出错 %d 项" % o.err)
        return 1
    print("RESULT: OK（%d 个目录已移回原路径）" % len(pairs))
    return 0


def main():
    a = sys.argv[1:]
    if len(a) != 2 or a[0] not in ("monitor", "node") or a[1] not in ("check", "remove", "restore") or a == ["monitor", "restore"]:
        print(__doc__.split("\n\n")[1])
        return 2
    if sys.flags.isolated != 1 or sys.flags.no_site != 1 or sys.flags.dont_write_bytecode != 1:
        print("请用 python3 -I -S -B 执行")
        return 2
    if os.geteuid() != 0:
        print("请以 root 执行")
        return 2
    o = Out()
    rc = {"monitor check": cmd_monitor_check, "monitor remove": cmd_monitor_remove,
          "node check": cmd_node_check, "node remove": cmd_node_remove, "node restore": cmd_node_restore}[" ".join(a)](o)
    if a == ["node", "restore"]:
        return rc
    return rc if rc else o.finish()


if __name__ == "__main__":
    sys.exit(main())
