#!/usr/bin/env python3
"""集群侧安装脚本：在集群的每台机器上本地执行，安装、核对和回退这台机器上的诊断补丁与采集进程。
只操作本机：经 docker exec 进入本机的容器，不连接监控机，也不经 SSH 连接其他机器。

  python3 -I -S -B pd_diag_node.py check-package <发布包>
        只读：发布包与同目录 <发布包>.sha256 中的 SHA-256 一致，解开的集群侧材料与 SHA256SUMS 一致
  python3 -I -S -B pd_diag_node.py check-conf <配置文件>
        只读：配置文件没有未填写的占位符，各项齐全、格式正确
  python3 -I -S -B pd_diag_node.py precheck <配置文件> --node <本机地址>
        只读：材料的 SHA256SUMS；本机各 vLLM 容器的诊断补丁预检、Mooncake 库、启动文件；
        本机为采集进程所在机器时，采集进程所在容器的 Python、/data 剩余空间、9300 端口；各实例端口只作提示
        （新容器的 vLLM 启动之前连不上属正常，切换之后由 start-fetcher 和 check 核对）
  python3 -I -S -B pd_diag_node.py shared <配置文件> --node <本机地址> [--stopped]
        只读：本机各 vLLM 容器的节点文件目录 /data/pd-diag/conf 和启动文件是否与其他容器共用（按 Docker 记录的挂载
        换算宿主机路径）；共用节点文件目录的运行中容器里，有没有进程在使用它（命令行、环境变量、工作目录、打开的文件）；
        共用启动文件的容器里有没有 vLLM 在运行。--stopped（切换时用）：另核对本机各实例端口都没有程序在监听，
        共用启动文件的其他容器中有 vLLM 在运行时不通过
  python3 pd_diag_node.py install <配置文件> --node <本机地址>
        本机各 vLLM 容器的 vLLM 停止时：先按 shared 核对，共用节点文件目录的其他容器中有进程在使用它时不做任何改动；
        再备份，安装诊断补丁、换 Mooncake 库、写节点文件和启动文件的两行 export。启动文件与其他容器共用、那个容器的
        vLLM 还在运行时，启动文件不改，等那个容器的 vLLM 停止后再执行一次 install 写入两行 export；已安装的容器再执行
        install 不改其他文件。本机为采集进程所在机器时，在采集进程所在容器中安装采集进程
  python3 pd_diag_node.py start-fetcher <配置文件> --node <本机地址>    集群启动后，在采集进程所在机器上启动采集进程
  python3 pd_diag_node.py stop-fetcher <配置文件> --node <本机地址>     停止采集进程
  python3 -I -S -B pd_diag_node.py check <配置文件> --node <本机地址>
        只读：本机各 vLLM 容器的补丁状态和节点文件；采集进程所在机器上另核对采集进程读取各实例的情况
  python3 pd_diag_node.py rollback <配置文件> --node <本机地址> --yes
        本机各 vLLM 容器的 vLLM 停止时：按备份还原本机各 vLLM 容器（含启动文件），节点文件按备份还原或删除；
        采集进程所在机器上先停止采集进程
  python3 pd_diag_node.py update-segments <配置文件> --node <本机地址> [--from <材料目录>]
        集群照常服务、不停机：只更新段定义。本机各 vLLM 容器中的节点文件 segments.json 换成材料目录中的一份
        （日志过滤器自动重读，不重启 vLLM）；采集进程所在机器上停止采集进程，装入材料目录中的采集进程和段定义，
        再启动，等到各实例与采集进程的段定义版本一致。--from 缺省为本脚本所在的目录；回到 v4.2 时写 v4.2 的材料目录

precheck、shared 和 check 只读：不写文件，不发信号，不启动或停止任何进程；在容器中运行的检查都用 python3 -I -S -B。
其余子命令的全部输出同时写进本机 /root/pd-diag-v4.2/logs/ 下的日志文件。每个子命令最后打印「结果」一段。
以 root 执行；标准库，Python 3.6 及以上。
"""
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# v4.2.1 changes only the segment definition and the fetcher (update-segments); what install puts into the containers,
# the backup, the kit and the logs keep the v4.2 paths and names, so check and rollback work on a v4.2 installation.
# v4.2.2 changes only the two read-only status queries (here and fetcher_check.py) to connect directly.
RELEASE = "v4.2.3"
VERSION = "v4.2"
# segments.json of the releases (sha256): update-segments replaces only one of these in a container
SEGMENTS_KNOWN = {"3e989a948dc6b6f1b12a0532df7ca7a37999d0f830de004e72662bf3f29345f8": "v4.2"}
FETCHER_PORT = 9300
FETCHER_DIR = "/data/pd-diag/fetcher"
KIT_DIR = "/data/pd-diag/kit-" + VERSION                # in each vLLM container
FETCHER_KIT = "/data/pd-diag/kit-%s-fetcher" % VERSION  # in the fetcher's container
BACKUP = "/data/pd-diag/backup-" + VERSION               # in each vLLM container: <容器名>/, and conf/ for the node files
NODE_HOME = "/root/pd-diag-" + VERSION                   # on this machine: logs/, backup/<容器名>/
CONF_DIR = "/data/pd-diag/conf"
PATCH_KIT = os.path.join(HERE, "patch-kit")
MC_KIT = os.path.join(HERE, "mooncake-kit")
READ_ONLY = ("precheck", "shared", "check", "check-package", "check-conf")
NO_NODE = ("check-package", "check-conf")
KIT_ITEMS = ("patch-kit/vllm", "patch-kit/vllm-ascend", "patch-kit/p2d", "mooncake-kit/lib", "node")
MC_NAME = {"orig": "现场原库", "v1": "替换库 v1", "v2": "替换库 v2", "v3": "替换库 v3", "v4": "替换库 v4",
           "absent": "没有 Mooncake 库"}
MC_NEW = "v4"
# the earlier replacement libraries (size, sha256 first 16): only named here; the package replaces the site's original only
MC_EARLIER = {"v1": [15402248, "3131784385846064"], "v2": [15402392, "37a3aaf8acb53c6a"], "v3": [15402288, "39854f25629a3cac"]}
STATE_NAME = {"unpatched": "未安装", "installed": "已安装", "partial": "部分文件与安装结果不符", "other": "未知状态"}
CONF_NAME = {"made": "原文件已备份，换上新版", "kept": "换上新版（原文件的备份已有）", "restored": "已还原", "none": "没有备份，未改"}


# ---- output ----------------------------------------------------------------------------------------------------------
class Out:
    """Screen lines, the log file (not for the read-only subcommands) and the result block."""

    def __init__(self, cmd):
        self.cmd, self.log, self.res, self.bad = cmd, None, [], 0
        if cmd not in READ_ONLY:
            d = os.path.join(NODE_HOME, "logs")
            os.makedirs(d, exist_ok=True)
            self.path = os.path.join(d, "%s-%s.log" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"), cmd))
            self.log = open(self.path, "a", encoding="utf-8")

    def say(self, s):
        print(s, flush=True)
        if self.log:
            self.log.write(s + "\n")
            self.log.flush()

    def detail(self, s):
        """Only in the log file."""
        if self.log:
            self.log.write(s.rstrip("\n") + "\n")
            self.log.flush()

    def ok(self, s):
        self.say("通过    " + s)
        self.res.append("OK " + s)

    def info(self, s):
        self.say("INFO  " + s)

    def fail(self, s):
        self.bad += 1
        self.say("不通过：" + s)
        self.res.append("不通过：" + s)

    def finish(self, extra=()):
        self.say("")
        self.say("==== 结果（%s）====" % self.cmd)
        for x in list(extra) + [r for r in self.res if not r.startswith("OK ")]:
            self.say(x)
        n_ok = sum(1 for r in self.res if r.startswith("OK "))
        if self.log:
            self.say("日志：%s" % self.path)
        self.say("RESULT: %s" % ("OK（%d 项通过）" % n_ok if not self.bad else "不通过 %d 项，通过 %d 项" % (self.bad, n_ok)))
        return 0 if not self.bad else 1


# ---- configuration ---------------------------------------------------------------------------------------------------
def ports_of(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return out


def load_conf(path):
    conf, nodes, allow = {}, [], []
    for ln in open(path, encoding="utf-8"):
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if ln.startswith("node "):
            f = ln.split()
            if len(f) != 6 or f[2] not in ("P", "D"):
                raise SystemExit("配置文件的 node 行应为：node <地址> <P 或 D> <容器名> <启动文件> <端口>：%s" % ln)
            nodes.append({"addr": f[1], "side": f[2], "container": f[3], "start": f[4], "ports": ports_of(f[5])})
        elif "=" in ln:
            k, _, v = ln.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "ALLOW_FACT":
                allow += [x.strip() for x in v.split(",") if x.strip()]
            else:
                conf[k] = v
    for k in list(conf):
        if "<" in conf[k]:
            conf[k] = ""
    if not conf.get("CLUSTER"):
        raise SystemExit("配置文件缺 CLUSTER")
    conf["FETCHER_MACHINE"] = conf.get("FETCHER_MACHINE") or conf.get("PROXY_MACHINE", "")
    conf["FETCHER_CONTAINER"] = conf.get("FETCHER_CONTAINER") or conf.get("PROXY_CONTAINER", "")
    if not any(n["side"] == "P" for n in nodes) or not any(n["side"] == "D" for n in nodes):
        raise SystemExit("配置文件里 P、D 都至少要有一行 node")
    if not (conf["FETCHER_MACHINE"] and conf["FETCHER_CONTAINER"]):
        raise SystemExit("配置文件里没有采集进程的安装位置（PROXY_MACHINE、PROXY_CONTAINER 或 FETCHER_MACHINE、FETCHER_CONTAINER）")
    conf["nodes"], conf["allow"] = nodes, allow
    return conf


def instances(conf):
    """The fetcher's instance list: P0, P1, … and D0, D1, … in the order of the node lines and their ports."""
    out = []
    for side, role in (("P", "prefill"), ("D", "decode")):
        k = 0
        for n in conf["nodes"]:
            if n["side"] == side:
                for p in n["ports"]:
                    out.append({"name": "%s%d" % (side, k), "role": role, "url": "http://%s:%d" % (n["addr"], p)})
                    k += 1
    return out


def local_nodes(conf, addr):
    return [n for n in conf["nodes"] if n["addr"] == addr]


def is_fetcher_machine(conf, addr):
    return conf["FETCHER_MACHINE"] == addr


# ---- running commands ------------------------------------------------------------------------------------------------
def run(cmd, timeout=120, stdin=None):
    try:
        p = subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                           timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "超时（%d 秒）" % timeout
    except OSError as e:
        return 127, "", str(e)


def dexec(container, args, timeout=120, stdin=None):
    return run(["docker", "exec"] + (["-i"] if stdin is not None else []) + [container] + list(args), timeout, stdin)


def last_line(*texts):
    ls = [x for t in texts for x in (t or "").splitlines() if x.strip()]
    return ls[-1][:160] if ls else ""


def kv(text):
    d = {}
    for ln in (text or "").splitlines():
        k, eq, v = ln.partition("=")
        if eq and k and " " not in k:
            d[k] = v
    return d


def tag(n):
    return "%s 容器 %s" % (n["side"], n["container"])


def container_running(name):
    rc, out, err = run(["docker", "inspect", "-f", "{{.State.Running}}", name], 30)
    return (out.strip() == "true") if rc == 0 else None


# ---- the material ----------------------------------------------------------------------------------------------------
_SRC = {}


def mc_precheck_path():
    d = os.path.join(MC_KIT, "precheck", "dist")
    names = sorted(x for x in os.listdir(d) if x.endswith(".py")) if os.path.isdir(d) else []
    return os.path.join(d, names[0]) if len(names) == 1 else None


def mc_labels():
    """The Mooncake store libraries by (size, sha256 first 16): the earlier replacements, the site's original as the
    Mooncake precheck has it, and the package's library as v4."""
    import ast
    import base64
    import gzip
    lab = {k: list(v) for k, v in MC_EARLIER.items()}
    src = open(mc_precheck_path(), encoding="utf-8").read()
    m = re.search(r"^DATA_B64 = (\(.*?\n\))", src, re.S | re.M)
    data = json.loads(gzip.decompress(base64.b64decode(ast.literal_eval(m.group(1)))).decode())
    lab["orig"] = [data["site_f1"]["size"], data["site_f1"]["sha16"]]
    for u in data.get("upgrade_from", []):
        lab[u["label"]] = [u["size"], u["sha16"]]
    p = os.path.join(MC_KIT, "lib", "libmooncake_store.so")
    lab[MC_NEW] = [os.path.getsize(p), hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]]
    return lab


def agent_data():
    """What node_agent.py needs besides the kit in the container: the two tools' sources, file lists, library labels."""
    if "data" not in _SRC:
        after, new = {}, []
        for part in ("vllm", "vllm-ascend"):
            spec = json.load(open(os.path.join(PATCH_KIT, part, "anchors.json"), encoding="utf-8"))
            for e in spec["files"]:
                after[e["path"]] = e["after_sha256"]
            new += spec.get("new_files", [])
        own = [x.strip() for x in open(os.path.join(PATCH_KIT, "p2d", "NEW_FILES.txt"), encoding="utf-8")
               if x.strip() and not x.startswith("#")]
        _SRC["data"] = {"anchor_tool": open(os.path.join(PATCH_KIT, "tool", "pd_anchor.py"), encoding="utf-8").read(),
                        "replay": open(os.path.join(PATCH_KIT, "p2d", "replay_p2d.py"), encoding="utf-8").read(),
                        "own_p2d": own, "after": after, "new": new, "mc": mc_labels(), "mc_new": MC_NEW,
                        "version": VERSION}
    return _SRC["data"]


def agent_src():
    if "agent" not in _SRC:
        src = open(os.path.join(HERE, "lib", "node_agent.py"), encoding="utf-8").read()
        assert src.count("DATA = None") == 1
        _SRC["agent"] = src.replace("DATA = None", "DATA = %r" % (agent_data(),), 1)
    return _SRC["agent"]


def agent(n, mode, *args, timeout=300):
    rc, out, err = dexec(n["container"], ["python3", "-I", "-S", "-B", "-", mode] + list(args), timeout, agent_src())
    return rc, kv(out), out + err


def bk_of(n):
    return "%s/%s" % (BACKUP, n["container"])


def check_sums(o):
    sums = os.path.join(HERE, "SHA256SUMS")
    if not os.path.exists(sums):
        o.fail("材料目录里没有 SHA256SUMS")
        return
    bad = []
    for ln in open(sums, encoding="utf-8"):
        if not ln.strip():
            continue
        h, name = ln.split(None, 1)
        p = os.path.join(HERE, name.strip())
        if not os.path.isfile(p) or hashlib.sha256(open(p, "rb").read()).hexdigest() != h:
            bad.append(name.strip())
    if bad:
        o.fail("材料与 SHA256SUMS 不一致：%s" % "、".join(bad[:5]))
    else:
        o.ok("材料与 SHA256SUMS 一致")


# ---- one vLLM container ----------------------------------------------------------------------------------------------
def precheck_lines(n, conf):
    """pd_diag_precheck.py in the container: (exit code, its lines)."""
    args = ["python3", "-I", "-S", "-B", "-"] + (["--allow", ",".join(conf["allow"])] if conf["allow"] else [])
    src = open(os.path.join(PATCH_KIT, "precheck", "pd_diag_precheck.py"), encoding="utf-8").read()
    rc, out, err = dexec(n["container"], args, 300, src)
    return rc, [x for x in (out + err).splitlines() if x.strip()]


def mc_check(n, o, label):
    """Before the swap: the Mooncake precheck (read only, from stdin) for a library that is not v4 yet."""
    if label == MC_NEW:
        o.ok("%s：Mooncake 库已是替换库 v4（已经换过）" % tag(n))
        return
    if label == "absent":
        o.fail("%s：容器里没有 mooncake/libmooncake_store.so，不能换库：停止" % tag(n))
        return
    if label in MC_EARLIER:
        o.fail("%s：Mooncake 库为%s；本版只把现场原库换成替换库 v4，不从更早的替换库升级：停止" % (tag(n), MC_NAME[label]))
        return
    if label.startswith("other"):
        o.fail("%s：Mooncake 库不是已知的任何一个版本（字节数:sha256 前 16 位 %s）：停止" % (tag(n), label[len("other:"):]))
        return
    rc, out, err = dexec(n["container"], ["python3", "-I", "-S", "-B", "-"], 600,
                         open(mc_precheck_path(), encoding="utf-8").read())
    o.detail("$ mooncake_precheck.py %s\n%s%s" % (tag(n), out, err))
    res = next((x.split("=", 1)[1] for x in out.splitlines()[::-1] if x.startswith("mc_pre result=")), "")
    if res in ("ok_replace", "ok_upgrade"):
        o.ok("%s：Mooncake 库为%s，换库前的核对结果 %s" % (tag(n), MC_NAME.get(label, label), res))
    else:
        for x in (out + err).splitlines()[-21:]:
            o.say("      " + x)
        o.fail("%s：Mooncake 库为%s，换库前的核对结果 %s：停止，带回上面的核对输出"
               % (tag(n), MC_NAME.get(label, label), res or last_line(out, err)))


# ---- other containers that share this container's files ----------------------------------------------------------------
READERS = """import os,sys
top=sys.argv[1].rstrip('/');me=os.getpid();out=[]
def under(t):
 return t==top or t.startswith(top+'/')
for p in os.listdir('/proc'):
 if not p.isdigit() or int(p)==me:
  continue
 why=''
 try:
  c=open('/proc/%s/cmdline'%p,'rb').read().replace(b'\\0',b' ').decode('utf-8','replace').strip()
 except OSError:
  continue
 if 'READERS_DONE' in c:
  continue
 if top in c:
  why='cmdline'
 if not why:
  try:
   if top.encode() in open('/proc/%s/environ'%p,'rb').read():
    why='environ'
  except OSError:
   pass
 if not why:
  try:
   if under(os.readlink('/proc/%s/cwd'%p)):
    why='cwd'
  except OSError:
   pass
 if not why:
  try:
   for fd in os.listdir('/proc/%s/fd'%p):
    try:
     if under(os.readlink('/proc/%s/fd/%s'%(p,fd))):
      why='fd'
      break
    except OSError:
     pass
  except OSError:
   pass
 if why:
  out.append('%s %s %s'%(p,why,c[:60].encode('ascii','replace').decode()))
print('\\n'.join(out))
print('READERS_DONE')"""


def inspect_all():
    """{name: docker inspect of the container} for every container on this machine, running or not."""
    rc, out, err = run(["docker", "ps", "-aq"], 60)
    ids = out.split()
    if rc != 0 or not ids:
        return {}
    rc, out, err = run(["docker", "inspect"] + ids, 120)
    try:
        return {c["Name"].lstrip("/"): c for c in json.loads(out)}
    except (ValueError, KeyError):
        return {}


def host_path(info, path):
    """The path on this machine of a path inside the container (by its mounts), or None (the container's own files)."""
    best = None
    for m in info.get("Mounts") or []:
        d = (m.get("Destination") or "").rstrip("/") or "/"
        if path == d or path.startswith(d.rstrip("/") + "/"):
            if best is None or len(d) > len(best[0]):
                best = (d, m.get("Source") or "")
    if not best or not best[1]:
        return None
    return best[1].rstrip("/") + path[len(best[0].rstrip("/")):]


def seen_at(info, hp):
    """Where a container sees the path hp of this machine (by its mounts), or None."""
    best = None
    for m in info.get("Mounts") or []:
        src = (m.get("Source") or "").rstrip("/")
        if src and (hp == src or hp.startswith(src + "/")):
            if best is None or len(src) > len(best[0]):
                best = (src, (m.get("Destination") or "").rstrip("/"))
    return None if not best else best[1] + hp[len(best[0]):]


def is_running(info):
    return bool((info.get("State") or {}).get("Running"))


def vllm_in(name):
    """The vLLM processes of a running container, from Docker's process list (nothing is run inside the container)."""
    rc, out, err = run(["docker", "top", name], 60)
    if rc != 0:
        return None
    lines = out.splitlines()
    head = lines[0].split() if lines else []
    k = head.index("CMD") if "CMD" in head else (head.index("COMMAND") if "COMMAND" in head else len(head) - 1)
    cmds = [x.split(None, k)[-1] for x in lines[1:] if len(x.split(None, k)) > k]
    return [c for c in cmds if "vllm" + " serve" in c or "vllm.entrypoints" + ".openai.api_server" in c]


def readers_in(name, path):
    """(processes of a running container that use path, or None when it cannot be checked; how it was checked)."""
    rc, out, err = dexec(name, ["python3", "-I", "-S", "-B", "-c", READERS, path], 60)
    if "READERS_DONE" in out:
        why = {"cmdline": "命令行", "environ": "环境变量", "cwd": "工作目录", "fd": "打开的文件"}
        return ["进程 %s（%s：%s）" % (f[0], why.get(f[1], f[1]), f[2] if len(f) > 2 else "")
                for f in (x.split(None, 2) for x in out.splitlines() if x.strip() and x != "READERS_DONE")], \
            "进程的命令行、环境变量、工作目录和打开的文件"
    rc, out, err = run(["docker", "top", name], 60)
    if rc != 0:
        return None, ""
    return [x.strip()[:120] for x in out.splitlines()[1:] if path in x], "进程的命令行（容器中没有 python3）"


def shared_report(n, conf, o, all_info=None, stopped=False):
    """The node files' folder and the start file of n against the other containers of this machine. Fails when a
    running container that shares the folder has a process using it. Returns {"defer": names}: the containers that
    share the start file and run vLLM now (the two exports wait until they stop). stopped: also fails when such a
    container runs vLLM."""
    all_info = inspect_all() if all_info is None else all_info
    me = all_info.get(n["container"])
    res = {"defer": [], "readers": False}
    if me is None:
        o.fail("%s：本机没有这个容器" % tag(n))
        res["readers"] = True
        return res
    ours = {x["container"] for x in conf["nodes"]} | {conf["FETCHER_CONTAINER"]}
    hp = host_path(me, CONF_DIR)
    if hp is None:
        o.ok("%s：节点文件目录 %s 在容器自身的文件系统中，不与其他容器共用" % (tag(n), CONF_DIR))
    else:
        others = sorted((name, seen_at(i, hp), is_running(i)) for name, i in all_info.items()
                        if name != n["container"] and seen_at(i, hp))
        bad, fine = [], []
        for name, path, up in others:
            if not up:
                fine.append("%s（已停止）" % name)
                continue
            users, how = readers_in(name, path)
            if users is None:
                bad.append("%s：读不到它的进程" % name)
            elif users:
                bad.append("%s 中%s" % (name, "、".join(users[:3])))
            else:
                fine.append("%s（运行中，%s都不涉及它%s）" % (name, how, "；本集群的容器" if name in ours else ""))
        if bad:
            res["readers"] = True
            o.fail("%s：节点文件目录 %s（本机 %s）还有其他容器在使用：%s。先停止这些容器中的 vLLM 等进程"
                   % (tag(n), CONF_DIR, hp, "；".join(bad)))
        else:
            o.ok("%s：节点文件目录 %s（本机 %s）%s" % (tag(n), CONF_DIR, hp, "与其他容器共用：%s；没有其他容器的进程在使用它"
                                                  % "、".join(fine) if fine else "不与其他容器共用"))
    hs = host_path(me, n["start"])
    if hs is None:
        o.ok("%s：启动文件 %s 在容器自身的文件系统中，写入两行 export 只影响本容器" % (tag(n), n["start"]))
    else:
        sharers = sorted((name, is_running(i)) for name, i in all_info.items() if name != n["container"] and seen_at(i, hs))
        if not sharers:
            o.ok("%s：启动文件 %s（本机 %s）不与其他容器共用" % (tag(n), n["start"], hs))
        else:
            for name, up in sharers:
                v = vllm_in(name) if up else []
                if v:
                    res["defer"].append(name)
            if stopped and res["defer"]:
                o.fail("%s：共用启动文件 %s 的容器 %s 中还有 vLLM 在运行：先停止它们的 vLLM" % (tag(n), n["start"], "、".join(res["defer"])))
            o.ok("%s：启动文件 %s（本机 %s）与容器 %s 共用；%s" % (
                tag(n), n["start"], hs, "、".join("%s（%s）" % (x, "运行中" if u else "已停止") for x, u in sharers),
                "其中 %s 的 vLLM 还在运行，install 不改启动文件，停止它的 vLLM 之后再执行一次 install 写入两行 export"
                % "、".join(res["defer"]) if res["defer"] else "这些容器中没有 vLLM 在运行；rollback 时启动文件按备份还原，两行 export 随之去掉"))
    return res


def container_precheck(n, conf, o):
    running = container_running(n["container"])
    if running is None:
        o.fail("%s：本机没有这个容器（--node 是否为本机地址，容器名是否正确）" % tag(n))
        return
    if not running:
        o.fail("%s：容器未运行" % tag(n))
        return
    rc, k, raw = agent(n, "probe", n["start"], bk_of(n))
    if "state" not in k:
        o.fail("%s：容器内的检查没有运行：%s" % (tag(n), last_line(raw)))
        return
    st = k["state"]
    if st == "unpatched":
        o.ok("%s：诊断补丁未安装" % tag(n))
    elif st == "installed":
        o.ok("%s：诊断补丁 %s 已安装（备份在容器的 %s）" % (tag(n), VERSION, bk_of(n)))
    else:
        o.fail("%s：文件状态为%s，停止：%s" % (tag(n), STATE_NAME.get(st, st), k.get("why", "")[:300]))
    if st != "installed":
        prc, lines = precheck_lines(n, conf)
        for x in lines[1:-1]:
            o.say("      " + x[:200])
        res = lines[-1] if lines else "没有输出"
        if prc in (0, 1):
            o.ok("%s：预检 %s" % (tag(n), res))
        else:
            o.fail("%s：预检 %s：停止，按操作单附录导出涉及的函数" % (tag(n), res))
    ex = k.get("exports", "")
    if ex in ("ok", "absent"):
        o.ok("%s：启动文件 %s %s" % (tag(n), n["start"], "已有节点文件的两行 export" if ex == "ok"
                                    else "有启动行，没有节点文件的两行 export（install 时写入）"))
    else:
        o.fail("%s：启动文件 %s：%s" % (tag(n), n["start"], ex))
    o.info("%s：vLLM 进程 %s 个；/data 剩余 %s MiB；mooncake_connector.py sha256 前 16 位 %s"
           % (tag(n), k.get("vllm_procs"), k.get("free_mib_data", "?"), k.get("conn_sha16")))
    mc_check(n, o, k.get("mc_lib", ""))


def copy_kit(n, o):
    """The kit (patches, own modules, replacement library, node files) into the container through docker exec."""
    cmd = "tar -C %s -cf - %s | docker exec -i %s sh -c %s" % (
        shlex.quote(HERE), " ".join(KIT_ITEMS), shlex.quote(n["container"]),
        shlex.quote("rm -rf -- %s && mkdir -p %s && tar -C %s -xf -" % (KIT_DIR, KIT_DIR, KIT_DIR)))
    rc, out, err = run(["sh", "-c", cmd], 900)
    if rc != 0:
        o.fail("%s：把安装文件送进容器：%s" % (tag(n), last_line(out, err)))
    return rc == 0


def backup_to_host(n):
    """A copy of the container's backup on this machine (the container can be recreated; the copy stays)."""
    dest = os.path.join(NODE_HOME, "backup", n["container"])
    os.makedirs(dest, exist_ok=True)
    inner = "tar -C %s -cf - %s conf" % (BACKUP, shlex.quote(n["container"]))
    rc, out, err = run(["sh", "-c", "docker exec %s sh -c %s | tar -C %s -xf -" % (
        shlex.quote(n["container"]), shlex.quote(inner), shlex.quote(dest))], 600)
    return rc == 0, dest


def readable(n):
    """What vLLM reads at its start: both json files parse and the filter compiles (nothing is written)."""
    code = ("import json\nd='%s'\njson.load(open(d+'/pd_diag_logging.json'));json.load(open(d+'/segments.json'))\n"
            "compile(open(d+'/pd_diag_logfilter.py').read(),d+'/pd_diag_logfilter.py','exec')\nprint('conf_ok=1')") % CONF_DIR
    rc, out, err = dexec(n["container"], ["python3", "-I", "-S", "-B", "-c", code], 60)
    return "conf_ok=1" in out


def backup_text(v):
    try:
        n, absent = (int(x) for x in v.split())
        return "%d 个文件（其中 %d 个原先不存在）" % (n, absent)
    except ValueError:
        return v


def container_install(n, conf, o):
    rc, k, raw = agent(n, "probe", n["start"], bk_of(n))
    if "state" not in k:
        o.fail("%s：容器内的检查没有运行：%s" % (tag(n), last_line(raw)))
        return False
    if k.get("vllm_procs") not in ("0", None):
        o.fail("%s：还有 %s 个 vLLM 进程在运行：先整集群停机" % (tag(n), k["vllm_procs"]))
        return False
    if k["state"] not in ("unpatched", "installed"):
        o.fail("%s：文件状态为%s：%s" % (tag(n), STATE_NAME.get(k["state"], k["state"]), k.get("why", "")[:300]))
        return False
    mc = k.get("mc_lib", "")
    if mc == "absent" or mc.startswith("other") or mc in MC_EARLIER:
        o.fail("%s：Mooncake 库为 %s：停止（先看预检的结果）" % (tag(n), MC_NAME.get(mc, mc)))
        return False
    if k["state"] == "unpatched":
        prc, lines = precheck_lines(n, conf)
        if prc not in (0, 1):
            for x in lines[1:]:
                o.say("      " + x[:200])
            o.fail("%s：预检没有通过，没有改任何文件" % tag(n))
            return False
    sh = shared_report(n, conf, o)
    if sh["readers"]:
        o.fail("%s：没有改任何文件" % tag(n))
        return False
    defer = sh["defer"]
    if not copy_kit(n, o):
        return False
    rc, k, raw = agent(n, "install", KIT_DIR, bk_of(n), "" if defer else n["start"], timeout=900)
    o.detail("$ node_agent install %s\n%s" % (tag(n), raw))
    if rc != 0 or k.get("state_after", "installed" if k.get("installed") else "") != "installed":
        o.fail("%s：安装没有完成：%s" % (tag(n), k.get("error") or last_line(raw)))
        return False
    ok, dest = backup_to_host(n)
    if not ok:
        o.fail("%s：备份拷到本机 %s 没有完成" % (tag(n), dest))
        return False
    if k.get("installed"):
        o.ok("%s：诊断补丁 %s 已安装过，没有改动（备份在容器的 %s 和本机的 %s）" % (tag(n), VERSION, bk_of(n), dest))
    else:
        o.ok("%s：备份 %s，在容器的 %s 和本机的 %s；写入 %s 个文件，其中按锚点改动的上游文件 %s 与包内结果逐字节相同；"
             "启动文件%s；节点文件%s" % (tag(n), backup_text(k.get("backup", "")), bk_of(n), dest, k.get("placed"),
                                 k.get("edited_exact"), "写入两行 export" if k.get("exports_written") == "1"
                                 else "暂不改动" if defer else "已有两行 export，未改", CONF_NAME.get(k.get("conf"), k.get("conf"))))
        b = MC_NAME.get(k.get("mc_before"), k.get("mc_before") or "")
        o.ok("%s：Mooncake 库由%s%s换成替换库 v4" % (tag(n), b, " " if b[-1:] and ord(b[-1]) < 128 else ""))
    if defer:
        o.info("%s：启动文件 %s 与容器 %s 共用，那里的 vLLM 还在运行：两行 export 暂不写入。停止它的 vLLM 之后再执行一次 install"
               % (tag(n), n["start"], "、".join(defer)))
    elif k.get("installed"):
        rc, k2, raw = agent(n, "exports", bk_of(n), n["start"], timeout=120)
        o.detail("$ node_agent exports %s\n%s" % (tag(n), raw))
        if rc != 0:
            o.fail("%s：启动文件写入两行 export 没有完成：%s" % (tag(n), k2.get("error") or last_line(raw)))
            return False
        if k2.get("exports_written") == "1":
            ok2, dest = backup_to_host(n)
            o.ok("%s：启动文件 %s 写入两行 export（原文件已加入容器的 %s 和本机的 %s 中的备份）" % (tag(n), n["start"], bk_of(n), dest))
    (o.ok if readable(n) else o.fail)("%s：容器中能读到节点文件（两个 json 能解析，过滤器能编译）" % tag(n))
    return o.bad == 0


# ---- the fetcher -----------------------------------------------------------------------------------------------------
PROBE_PORTS = ("import socket,sys\nres=[]\nfor t in sys.argv[1:]:\n h,p=t.rsplit(':',1)\n s=socket.socket();s.settimeout(3)\n"
               " try:\n  s.connect((h,int(p)));res.append(t+' open')\n except ConnectionRefusedError:\n  res.append(t+' refused')\n"
               " except OSError as e:\n  res.append(t+' '+type(e).__name__)\n finally:\n  s.close()\nprint('\\n'.join(res))")
# direct connection: a proxy set in the container's environment (http_proxy and the like) is not used for 127.0.0.1
STATUS = ("import json,sys,urllib.request\n"
          "urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))\n"
          "try:\n with urllib.request.urlopen('http://127.0.0.1:%d/pd_diag/v1/status',timeout=5) as r:\n"
          "  print(json.dumps(json.loads(r.read().decode('utf-8'))))\nexcept Exception as e:\n print('ERR '+type(e).__name__+' '+str(e)[:120])"
          % FETCHER_PORT)


def fetcher_status(pc):
    """The fetcher's status from inside its container (127.0.0.1:9300), or None."""
    rc, out, err = dexec(pc, ["python3", "-I", "-S", "-B", "-c", STATUS], 30)
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def fetcher_precheck(conf, o):
    pc = conf["FETCHER_CONTAINER"]
    running = container_running(pc)
    if not running:
        o.fail("采集进程所在容器 %s %s" % (pc, "未运行" if running is False else "在本机不存在"))
        return
    probe = ("import sys,os,shutil;v=sys.version_info;u=shutil.disk_usage('/data') if os.path.isdir('/data') else None;"
             "print('%d.%d' % (v[0], v[1]), os.path.isdir('/data'), u.free // (1 << 30) if u else -1)")
    rc, out, err = dexec(pc, ["python3", "-I", "-S", "-B", "-c", probe], 30)
    if rc != 0:
        o.fail("采集进程所在容器 %s 中不能运行 python3：%s" % (pc, last_line(out, err)))
        return
    v, data, free = out.split()
    okv = tuple(int(x) for x in v.split(".")) >= (3, 9)
    if okv and data == "True" and int(free) >= 19:
        o.ok("采集进程所在容器 %s：Python %s，能看到 /data，剩余 %s GiB" % (pc, v, free))
    else:
        o.fail("采集进程所在容器 %s：Python %s（应为 3.9 及以上），/data %s，剩余 %s GiB（应至少 19 GiB：写出队列 2 GiB 加请求摘要日志 16 GiB，另留 1 GiB）"
               % (pc, v, "可见" if data == "True" else "不可见", free))
    s = fetcher_status(pc)
    if s is not None:
        o.info("容器 %s 的 %d 端口已有采集进程在运行（集群 %s）" % (pc, FETCHER_PORT, s.get("cluster")))
    else:
        rc, out, err = dexec(pc, ["python3", "-I", "-S", "-B", "-c", PROBE_PORTS, "127.0.0.1:%d" % FETCHER_PORT], 30)
        if out.strip().endswith("refused"):
            o.ok("容器 %s 中 %d 端口空闲" % (pc, FETCHER_PORT))
        else:
            o.fail("容器 %s 中 %d 端口已被别的程序占用：%s" % (pc, FETCHER_PORT, (out + err).strip()[:120]))
    targets = [x["url"][len("http://"):] for x in instances(conf)]
    rc, out, err = dexec(pc, ["python3", "-I", "-S", "-B", "-c", PROBE_PORTS] + targets, 30 + 3 * len(targets))
    bad = [x for x in out.splitlines() if x.strip() and not x.endswith(" open")]
    if rc == 0 and not bad and len(out.splitlines()) == len(targets):
        o.ok("容器 %s 能连到全部 %d 个实例的 API server 端口" % (pc, len(targets)))
    else:
        o.info("容器 %s 现在连不到部分实例的 API server 端口：%s。新容器的 vLLM 启动之前属正常；切换之后由 start-fetcher"
               "（各实例都已读到）和 check 核对" % (pc, "；".join(bad[:5]) or last_line(out, err)))


def fetcher_install(conf, o, src=HERE):
    pc = conf["FETCHER_CONTAINER"]
    inv = {"cluster": conf["CLUSTER"], "proxy_host": conf["FETCHER_MACHINE"], "instances": instances(conf)}
    cmd = "tar -C %s -cf - fetcher node/segments.json | docker exec -i %s sh -c %s" % (
        shlex.quote(src), shlex.quote(pc),
        shlex.quote("rm -rf -- %s && mkdir -p %s && tar -C %s -xf -" % (FETCHER_KIT, FETCHER_KIT, FETCHER_KIT)))
    rc, out, err = run(["sh", "-c", cmd], 300)
    if rc != 0:
        o.fail("把采集进程送进容器 %s：%s" % (pc, last_line(out, err)))
        return
    rc, out, err = dexec(pc, ["sh", "-c", "cat > %s/cluster.json" % FETCHER_KIT], 60,
                         json.dumps(inv, ensure_ascii=False, indent=1))
    rc, out, err = dexec(pc, ["python3", "-I", FETCHER_KIT + "/fetcher/install.py", "--inventory", FETCHER_KIT + "/cluster.json",
                              "--segments", FETCHER_KIT + "/node/segments.json", "--dest", FETCHER_DIR], 120)
    o.detail("$ install.py\n" + out + err)
    if rc != 0:
        o.fail("在容器 %s 中安装采集进程：%s" % (pc, last_line(out, err)))
        return
    model = conf.get("MODEL") or ""
    if model:
        set_model = ("import json,sys,os;p=sys.argv[1];c=json.load(open(p));c['model']=sys.argv[2];"
                     "open(p+'.tmp','w').write(json.dumps(c,indent=1,ensure_ascii=False));os.replace(p+'.tmp',p)")
        rc, out, err = dexec(pc, ["python3", "-I", "-c", set_model, FETCHER_DIR + "/fetcher.json", model], 30)
        if rc != 0:
            o.fail("写 fetcher.json 的 model：%s" % last_line(out, err))
            return
    o.ok("采集进程和 fetcher.json 已装在容器 %s 的 %s（集群 %s，实例 %d 个，模型名 %s）"
         % (pc, FETCHER_DIR, conf["CLUSTER"], len(inv["instances"]), model or conf["CLUSTER"]))
    o.info("proxy 文件没有替换：没有 proxy 记录时 proxy 的各段为空，其余各段照常")


STOP_FETCHER = """import os, signal, sys, time
want = sys.argv[1]
def pids():
    out = []
    for p in os.listdir('/proc'):
        if p.isdigit() and int(p) != os.getpid():
            try:
                a = open('/proc/%s/cmdline' % p, 'rb').read().split(b'\\0')
            except OSError:
                continue
            if any(x.decode('utf-8', 'replace') == want for x in a):
                out.append(int(p))
    return out
ps = pids()
for p in ps:
    os.kill(p, signal.SIGTERM)
for _ in range(20):
    if not pids():
        break
    time.sleep(0.5)
for p in pids():
    os.kill(p, signal.SIGKILL)
print('stopped=%d' % len(ps))
"""


def stop_fetcher(conf, o):
    pc = conf["FETCHER_CONTAINER"]
    rc, out, err = dexec(pc, ["python3", "-I", "-S", "-B", "-c", STOP_FETCHER, FETCHER_DIR + "/pd_fetcher.py"], 60)
    if rc == 0:
        o.ok("采集进程已停止（%s 个）" % kv(out).get("stopped", "?"))
    else:
        o.info("没有在容器 %s 中执行停止采集进程（%s）：容器未运行时采集进程也不在运行" % (pc, last_line(out, err)))


def instance_reads(s):
    inst = [x for x in s.get("sources", []) if x.get("kind") == "instance"]
    return inst, [x["name"] for x in inst if x.get("last_ok_seconds") is None or x["last_ok_seconds"] > 10]


# ---- the segment definition (update-segments) --------------------------------------------------------------------------
def seg_bytes(src):
    return open(os.path.join(src, "node", "segments.json"), "rb").read()


def seg_sha(src):
    return hashlib.sha256(seg_bytes(src)).hexdigest()


def seg_version(src):
    """The segment definition version as the filter and the fetcher name it: config_id@sha1 first 8."""
    b = seg_bytes(src)
    return "%s@%s" % (json.loads(b.decode("utf-8")).get("config_id", "?"), hashlib.sha1(b).hexdigest()[:8])


def seg_name(sha):
    if sha == seg_sha(HERE):
        return RELEASE
    return SEGMENTS_KNOWN.get(sha) or ("未知版本（sha256 前 16 位 %s）" % sha[:16] if sha else "读不到")


SEG_READ = "import hashlib,sys\ntry:\n print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())\nexcept OSError:\n print('')"
SEG_WRITE = """import hashlib, os, sys
p, want, allowed = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
data = sys.stdin.buffer.read()
if hashlib.sha256(data).hexdigest() != want:
    print("result=input_damaged")
    sys.exit(1)
cur = hashlib.sha256(open(p, "rb").read()).hexdigest()
print("before=" + cur)
if cur == want:
    print("result=same")
    sys.exit(0)
if cur not in allowed:
    print("result=unknown")
    sys.exit(1)
st = os.stat(p)
tmp = os.path.join(os.path.dirname(p), ".segments.json.tmp")
with open(tmp, "wb") as f:
    f.write(data)
    f.flush()
    os.fsync(f.fileno())
os.chmod(tmp, st.st_mode & 0o7777)
os.chown(tmp, st.st_uid, st.st_gid)
os.replace(tmp, p)
print("after=" + hashlib.sha256(open(p, "rb").read()).hexdigest())
print("result=written")
"""


def container_segments(n):
    rc, out, err = dexec(n["container"], ["python3", "-I", "-S", "-B", "-c", SEG_READ, CONF_DIR + "/segments.json"], 30)
    return out.strip() if rc == 0 else ""


def material_ok(src, o):
    """The fetcher and node/segments.json of a material directory match its SHA256SUMS."""
    sums = os.path.join(src, "SHA256SUMS")
    if not os.path.isfile(sums):
        o.fail("材料目录 %s 中没有 SHA256SUMS" % src)
        return False
    bad, n = [], 0
    for ln in open(sums, encoding="utf-8"):
        if not ln.strip():
            continue
        h, name = ln.split(None, 1)
        name = name.strip()
        if name == "node/segments.json" or name.startswith("fetcher/"):
            n += 1
            p = os.path.join(src, name)
            if not os.path.isfile(p) or hashlib.sha256(open(p, "rb").read()).hexdigest() != h:
                bad.append(name)
    if bad or not n:
        o.fail("材料目录 %s 中的采集进程和段定义与 SHA256SUMS 不一致：%s" % (src, "、".join(bad[:5]) or "SHA256SUMS 中没有这些文件"))
        return False
    o.ok("材料目录 %s：采集进程和段定义与 SHA256SUMS 一致（%d 个文件），段定义版本 %s" % (src, n, seg_version(src)))
    return True


def container_update_segments(n, src, o):
    rc, k, raw = agent(n, "probe", n["start"], bk_of(n))
    if k.get("state") != "installed":
        o.fail("%s：文件状态为%s，应为已安装：没有改动" % (tag(n), STATE_NAME.get(k.get("state"), k.get("state") or last_line(raw))))
        return False
    data, want = seg_bytes(src), seg_sha(src)
    allowed = sorted(set(SEGMENTS_KNOWN) | {seg_sha(HERE), want})
    rc, out, err = dexec(n["container"], ["python3", "-I", "-S", "-B", "-c", SEG_WRITE, CONF_DIR + "/segments.json", want,
                                          ",".join(allowed)], 60, data.decode("utf-8"))
    r = kv(out)
    o.detail("$ segments.json %s\n%s" % (tag(n), out + err))
    if r.get("result") == "unknown":
        o.fail("%s：容器中的 segments.json 为 %s，不是 v4.2 或 %s 的：没有改动" % (tag(n), seg_name(r.get("before", "")), RELEASE))
        return False
    if r.get("result") not in ("same", "written"):
        o.fail("%s：写 segments.json 没有完成：%s" % (tag(n), r.get("result") or last_line(out, err)))
        return False
    now = container_segments(n)
    if now != want or not readable(n):
        o.fail("%s：写入后 segments.json 为 %s，或节点文件不能读取" % (tag(n), seg_name(now)))
        return False
    if r["result"] == "same":
        o.ok("%s：节点文件 segments.json 已是 %s，没有改动" % (tag(n), seg_name(want)))
    else:
        o.ok("%s：节点文件 segments.json 由 %s 换成 %s；能解析，过滤器能编译；日志过滤器 2 秒内自动重读，vLLM 不重启"
             % (tag(n), seg_name(r.get("before", "")), seg_name(want)))
    return True


def fetcher_wait(conf, o, want, limit):
    """After a start: the fetcher answers, reads every instance, runs on the version `want`, and every instance that
    has reported runs on it too (an instance reports in its next record or self-check, at most 60 s)."""
    pc, t0, s = conf["FETCHER_CONTAINER"], time.time(), None
    while time.time() - t0 < limit:
        s = fetcher_status(pc)
        if s is not None:
            inst, late = instance_reads(s)
            mism = (s.get("fetcher") or {}).get("config_mismatch") or []
            if inst and not late and s.get("config_version") == want and not mism:
                break
        time.sleep(3)
    if s is None:
        o.fail("采集进程启动后 %d 秒内状态接口仍连不上；看容器 %s 中 %s/fetcher.log" % (limit, pc, FETCHER_DIR))
        return
    inst, late = instance_reads(s)
    mism = (s.get("fetcher") or {}).get("config_mismatch") or []
    if late:
        o.fail("采集进程已启动，%d 个实例还读不到：%s" % (len(late), "、".join(late[:8])))
    else:
        o.ok("采集进程已启动，%d 个实例都已读到" % len(inst))
    (o.ok if s.get("config_version") == want else o.fail)("采集进程的段定义版本为 %s（应为 %s）" % (s.get("config_version"), want))
    if mism:
        o.fail("%d 个实例的段定义版本与采集进程不同：%s（其他机器还没有执行本命令时属正常：执行后在本机重新执行本命令）"
               % (len(mism), "、".join(mism[:8])))
    else:
        o.ok("各实例的段定义版本与采集进程相同")


def cmd_update_segments(conf, addr, o, args):
    src = HERE
    if "--from" in args:
        i = args.index("--from")
        if i + 1 >= len(args):
            o.fail("--from 后面要写材料目录")
            return o.finish()
        src = os.path.abspath(args[i + 1])
    if not material_ok(src, o):
        return o.finish()
    o.info("本命令不停机：vLLM 照常服务；采集进程所在机器上，采集进程停止到重新启动的十几秒内看板没有新数据，"
           "启动后从停止处接着读")
    for n in local_nodes(conf, addr):
        if not container_update_segments(n, src, o):
            return o.finish()
    if is_fetcher_machine(conf, addr):
        stop_fetcher(conf, o)
        fetcher_install(conf, o, src)
        if o.bad:
            return o.finish()
        pc = conf["FETCHER_CONTAINER"]
        inner = "exec python3 %s/pd_fetcher.py --config %s/fetcher.json >> %s/fetcher.log 2>&1" % (FETCHER_DIR, FETCHER_DIR, FETCHER_DIR)
        rc, out, err = run(["docker", "exec", "-d", pc, "sh", "-c", inner], 30)
        if rc != 0:
            o.fail("在容器 %s 中启动采集进程：%s" % (pc, last_line(out, err)))
            return o.finish()
        fetcher_wait(conf, o, seg_version(src), 150)
    return o.finish()


# ---- subcommands -----------------------------------------------------------------------------------------------------
def cmd_precheck(conf, addr, o, args):
    check_sums(o)
    for n in local_nodes(conf, addr):
        container_precheck(n, conf, o)
    if is_fetcher_machine(conf, addr):
        fetcher_precheck(conf, o)
    return o.finish()


def cmd_shared(conf, addr, o, args):
    all_info = inspect_all()
    stopped = "--stopped" in args
    for n in local_nodes(conf, addr):
        shared_report(n, conf, o, all_info, stopped)
        if stopped:
            targets = ["%s:%d" % (n["addr"], p) for p in n["ports"]]
            rc, out, err = run([sys.executable, "-I", "-S", "-B", "-c", PROBE_PORTS] + targets, 30 + 3 * len(targets))
            busy = [x.split()[0] for x in out.splitlines() if x.endswith(" open")]
            if rc == 0 and len(out.splitlines()) == len(targets) and not busy:
                o.ok("%s：%d 个实例端口都没有程序在监听（旧容器的 vLLM 已停止）" % (tag(n), len(targets)))
            else:
                o.fail("%s：实例端口 %s 仍有程序在监听：先停止旧容器的 vLLM" % (tag(n), "、".join(busy[:8]) or last_line(out, err)))
    if not local_nodes(conf, addr):
        o.info("本机没有 vLLM 容器（只有采集进程所在容器 %s）：没有要核对的项" % conf["FETCHER_CONTAINER"])
    return o.finish()


def cmd_install(conf, addr, o, args):
    for n in local_nodes(conf, addr):
        if not container_install(n, conf, o):
            return o.finish()
    if is_fetcher_machine(conf, addr):
        fetcher_install(conf, o)
    return o.finish()


def cmd_start_fetcher(conf, addr, o, args):
    if not is_fetcher_machine(conf, addr):
        o.fail("本机 %s 不是采集进程所在机器（配置文件中为 %s）" % (addr, conf["FETCHER_MACHINE"]))
        return o.finish()
    pc = conf["FETCHER_CONTAINER"]
    # The fetcher takes fetcher.lock and exits at once when another one runs, so a second start does no harm.
    inner = "exec python3 %s/pd_fetcher.py --config %s/fetcher.json >> %s/fetcher.log 2>&1" % (FETCHER_DIR, FETCHER_DIR, FETCHER_DIR)
    rc, out, err = run(["docker", "exec", "-d", pc, "sh", "-c", inner], 30)
    if rc != 0:
        o.fail("在容器 %s 中启动采集进程：%s" % (pc, last_line(out, err)))
        return o.finish()
    t0, s = time.time(), None
    while time.time() - t0 < 90:
        s = fetcher_status(pc)
        if s is not None:
            inst, late = instance_reads(s)
            if inst and not late:
                break
        time.sleep(3)
    if s is None:
        o.fail("采集进程启动后 90 秒内状态接口仍连不上；看容器 %s 中 %s/fetcher.log" % (pc, FETCHER_DIR))
        return o.finish()
    inst, late = instance_reads(s)
    if late:
        o.fail("采集进程已启动，%d 个实例还读不到：%s（集群是否已全部启动）" % (len(late), "、".join(late[:8])))
    else:
        o.ok("采集进程已启动，%d 个实例都已读到" % len(inst))
    o.info("容器 %s 重启后要再执行一次本命令" % pc)
    return o.finish()


def cmd_stop_fetcher(conf, addr, o, args):
    if not is_fetcher_machine(conf, addr):
        o.fail("本机 %s 不是采集进程所在机器（配置文件中为 %s）" % (addr, conf["FETCHER_MACHINE"]))
        return o.finish()
    stop_fetcher(conf, o)
    return o.finish()


def cmd_check(conf, addr, o, args):
    for n in local_nodes(conf, addr):
        rc, k, raw = agent(n, "probe", n["start"], bk_of(n))
        st = k.get("state")
        (o.ok if st == "installed" else o.fail)("%s：文件状态为%s" % (tag(n), STATE_NAME.get(st, st or last_line(raw))))
        if k.get("exports") == "ok":
            o.ok("%s：启动文件 %s 的两行 export：ok" % (tag(n), n["start"]))
        else:
            q = Out("shared")
            q.say = lambda s: None
            defer = shared_report(n, conf, q)["defer"] if k.get("exports") == "absent" else []
            if defer:
                o.info("%s：启动文件 %s 还没有两行 export：与容器 %s 共用，那里的 vLLM 还在运行；停止它的 vLLM 之后执行 install 写入"
                       % (tag(n), n["start"], "、".join(defer)))
            else:
                o.fail("%s：启动文件 %s 的两行 export：%s" % (tag(n), n["start"], k.get("exports")))
        (o.ok if readable(n) else o.fail)("%s：容器中能读到节点文件" % tag(n))
        (o.ok if k.get("mc_lib") == MC_NEW else o.fail)("%s：Mooncake 库为%s" % (tag(n), MC_NAME.get(k.get("mc_lib"), k.get("mc_lib"))))
        cur = container_segments(n)
        (o.ok if cur == seg_sha(HERE) else o.fail)("%s：节点文件 segments.json 为 %s" % (tag(n), seg_name(cur)))
        o.info("%s：vLLM 进程 %s 个" % (tag(n), k.get("vllm_procs")))
    if is_fetcher_machine(conf, addr):
        s = fetcher_status(conf["FETCHER_CONTAINER"])
        if s is None:
            o.fail("采集进程的状态接口（容器 %s 中的 127.0.0.1:%d）连不上：采集进程没有运行" % (conf["FETCHER_CONTAINER"], FETCHER_PORT))
        else:
            inst, late = instance_reads(s)
            if late:
                o.fail("采集进程有 %d 个实例超过 10 秒没有读到：%s" % (len(late), "、".join(late[:8])))
            else:
                o.ok("采集进程在读全部 %d 个实例，最近一次读取都在 10 秒内" % len(inst))
            want = seg_version(HERE)
            mism = (s.get("fetcher") or {}).get("config_mismatch") or []
            (o.ok if s.get("config_version") == want else o.fail)("采集进程的段定义版本为 %s（本包为 %s）" % (s.get("config_version"), want))
            (o.ok if not mism else o.fail)("各实例的段定义版本与采集进程%s" % ("相同" if not mism else "不同：%s" % "、".join(mism[:8])))
            px = [x for x in s.get("sources", []) if x.get("kind") == "proxy" and not x.get("gone")]
            o.info("proxy 来源 %d 个%s" % (len(px), "" if px else "（没有 proxy 数据，属正常：proxy 文件未替换）"))
            f = s.get("fetcher") or {}
            o.info("采集进程：已写出 %s 份请求文档，在途 %s 个，丢弃 %s 份" % (f.get("docs_written"), s.get("open_requests"), f.get("log_dropped")))
    return o.finish()


def cmd_rollback(conf, addr, o, args):
    if "--yes" not in args:
        o.fail("会按备份还原本机各 vLLM 容器的文件、Mooncake 库、启动文件与节点文件。确认后加 --yes")
        return o.finish()
    if is_fetcher_machine(conf, addr):
        stop_fetcher(conf, o)
    for n in local_nodes(conf, addr):
        rc, k, raw = agent(n, "restore", bk_of(n), timeout=900)
        o.detail("$ node_agent restore %s\n%s" % (tag(n), raw))
        if rc != 0:
            o.fail("%s：还原没有完成：%s" % (tag(n), k.get("error") or last_line(raw)))
        elif k.get("restored", "").startswith("none"):
            o.ok("%s：没有安装过，不用还原；文件状态为%s" % (tag(n), STATE_NAME.get(k.get("state_after"), k.get("state_after"))))
        else:
            o.ok("%s：还原 %s 个文件、删除 %s 个新增文件，文件状态为%s；Mooncake 库为%s；节点文件%s"
                 % (tag(n), k.get("restored"), k.get("removed_new"), STATE_NAME.get(k.get("state_after"), k.get("state_after")),
                    MC_NAME.get(k.get("mc_after", ""), k.get("mc_after")), CONF_NAME.get(k.get("conf"), k.get("conf"))))
    if is_fetcher_machine(conf, addr):
        o.info("采集进程的目录 %s 留在容器 %s 中，不再运行" % (FETCHER_DIR, conf["FETCHER_CONTAINER"]))
    return o.finish()


def cmd_check_package(path, o):
    sums = path + ".sha256"
    if not os.path.isfile(path) or not os.path.isfile(sums):
        o.fail("没有 %s 或 %s" % (path, sums))
    else:
        want = open(sums, encoding="utf-8").read().split()[:1]
        got = hashlib.sha256(open(path, "rb").read()).hexdigest()
        if want and want[0] == got:
            o.ok("发布包 %s 与 %s 一致" % (os.path.basename(path), os.path.basename(sums)))
        else:
            o.fail("发布包 %s 的 SHA-256 与 %s 不一致：拷贝中损坏，重新拷贝" % (os.path.basename(path), os.path.basename(sums)))
    check_sums(o)
    return o.finish()


def cmd_check_conf(path, o):
    if not os.path.isfile(path):
        o.fail("没有配置文件 %s" % path)
        return o.finish()
    left = 0
    for i, ln in enumerate(open(path, encoding="utf-8"), 1):
        if "<" in ln.split("#", 1)[0]:
            o.fail("第 %d 行还有未填写的占位符：%s" % (i, ln.strip()))
            left += 1
    if not left:
        o.ok("没有未填写的占位符")
    try:
        conf = load_conf(path)
    except SystemExit as e:
        o.fail(str(e))
        return o.finish()
    o.ok("集群名 %s" % conf["CLUSTER"])
    seen = {}
    for n in conf["nodes"]:
        if not n["start"].startswith("/"):
            o.fail("node 行 %s %s 的启动文件应为容器内的完整路径：%s" % (n["addr"], n["container"], n["start"]))
        for port in n["ports"]:
            if (n["addr"], port) in seen:
                o.fail("机器 %s 的端口 %d 写了两次" % (n["addr"], port))
            seen[(n["addr"], port)] = 1
    for side in ("P", "D"):
        ns = [n for n in conf["nodes"] if n["side"] == side]
        o.ok("%s：%d 个容器，%d 个实例（%s）" % (side, len(ns), sum(len(n["ports"]) for n in ns),
                                          "；".join("%s %s" % (n["addr"], n["container"]) for n in ns)))
    o.ok("采集进程装在机器 %s 的容器 %s 中" % (conf["FETCHER_MACHINE"], conf["FETCHER_CONTAINER"]))
    o.ok("模型名 %s" % (conf.get("MODEL") or "未填写，用集群名 %s" % conf["CLUSTER"]))
    return o.finish()


CMDS = {"precheck": cmd_precheck, "shared": cmd_shared, "install": cmd_install, "start-fetcher": cmd_start_fetcher,
        "stop-fetcher": cmd_stop_fetcher, "check": cmd_check, "rollback": cmd_rollback, "update-segments": cmd_update_segments,
        "check-package": cmd_check_package, "check-conf": cmd_check_conf}


def main():
    argv = sys.argv[1:]
    if len(argv) < 2 or argv[0] not in CMDS:
        print(__doc__.split("\n\n")[1])
        return 2
    cmd, conf_path, rest = argv[0], argv[1], argv[2:]
    if cmd in READ_ONLY and not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        print("只读的子命令要用 python3 -I -S -B 运行")
        return 3
    if cmd in NO_NODE:
        o = Out(cmd)
        o.say("面板二 %s 集群侧脚本 %s：%s" % (RELEASE, cmd, conf_path))
        return (cmd_check_package if cmd == "check-package" else cmd_check_conf)(conf_path, o)
    if "--node" not in rest or rest.index("--node") + 1 >= len(rest):
        print("缺 --node <本机地址>：与配置文件 node 行或 PROXY_MACHINE 中写的本机地址相同")
        return 2
    i = rest.index("--node")
    addr, rest = rest[i + 1], rest[:i] + rest[i + 2:]
    conf = load_conf(conf_path)
    if not local_nodes(conf, addr) and not is_fetcher_machine(conf, addr):
        print("配置文件中没有地址为 %s 的机器（node 行和 PROXY_MACHINE / FETCHER_MACHINE）" % addr)
        return 2
    o = Out(cmd)
    roles = ["%s %s" % (n["side"], n["container"]) for n in local_nodes(conf, addr)]
    if is_fetcher_machine(conf, addr):
        roles.append("采集进程所在容器 %s" % conf["FETCHER_CONTAINER"])
    o.say("面板二 %s 集群侧脚本 %s：集群 %s，本机 %s（%s），%s" % (
        RELEASE, cmd, conf["CLUSTER"], addr, "、".join(roles),
        datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")))
    return CMDS[cmd](conf, addr, o, rest)


if __name__ == "__main__":
    sys.exit(main())
