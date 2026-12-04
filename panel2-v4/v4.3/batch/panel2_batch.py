#!/usr/bin/env python3
"""Batch tool for panel two v4.3: copy files to every machine of a cluster, or run one host command on every machine.

    python3 -I -S -B panel2_batch.py push --conf <集群配置文件> --dest <远端目录> <本地文件> [<本地文件> ...]
        [--only p|d|proxy] [--node <地址>] [--parallel N] [--ssh-user <用户>] [--ssh-option "<ssh 参数>"]
    python3 -I -S -B panel2_batch.py run --conf <集群配置文件> "<宿主机命令>"
        [--only p|d|proxy] [--node <地址>] [--per-container] [--parallel N] [--timeout <秒>] [--log-dir <目录>]
        [--ssh-user <用户>] [--ssh-option "<ssh 参数>"]

Runs on the monitor host. The cluster config file is the one of the cluster-side tool (CLUSTER, node lines,
PROXY_MACHINE/PROXY_CONTAINER or FETCHER_MACHINE/FETCHER_CONTAINER). The machines are the addresses of the node lines and
of the proxy line, each once: machines with a P instance first, then those with a D instance, then the proxy machine.
--only (may be given more than once) and --node (may be given more than once) narrow the list.
SSH: BatchMode=yes, StrictHostKeyChecking=yes (known_hosts is never written), ConnectTimeout=5; --ssh-option values come
first, so for -o they win.

push: every file goes to <远端目录>/<文件名> on every machine. The directory is created when missing. An existing file
with the same content is left as it is; an existing file with other content is not overwritten and the machine fails.
A new file is written to a temporary name in the same directory, checked against the local SHA-256 and then linked to
its name. Afterwards the SHA-256 of every file is read again on the machine and compared with the local one.
Needs python3 (3.6 or later) on each machine.

run: the command is run by the login shell of each machine, "{node}" replaced by that machine's address. One machine at
a time unless --parallel N. The full output of each machine goes to <日志目录>/<地址>.log on the monitor host (stdout
first, then stderr in its own section: over ssh the two are not ordered against each other). The screen gets, per
machine, the exit code and the last non-empty line of stdout (the RESULT line of the cluster-side tools; the last line
of stderr when stdout is empty). A machine passes when the command exits with 0.
With --per-container the command is run once per node line of the machine (with --only p or d, only the lines of that
side), "{container}" and "{start}" replaced by that line's container name and start file; the commands of one machine
are joined with && in one ssh session, so the first one that fails stops the rest. Machines without node lines (a proxy
machine that is not a P or D machine) are left out. The tool does not look at what the
command does, and retries nothing.

Each machine prints one line "OK  ..." or "FAIL  ...". The last line is RESULT; on failure it lists the machines that
failed. Exit code 0 when every machine passes, 1 otherwise, 2 for a usage error. Standard library only, Python 3.6+.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import shlex
import subprocess
import sys
import threading
import time

PUT_TIMEOUT_PER_MIB = 2          # seconds per MiB on top of 60 s, for one file
QUERY_TIMEOUT = 120

# ---------------------------------------------------------------- snippets run on each machine (python3 -c)
QUERY = r'''
import hashlib, json, os, sys
res = []
for p in sys.argv[1:]:
    if not os.path.lexists(p):
        res.append([p, "absent", ""])
    elif not os.path.isfile(p) or os.path.islink(p):
        res.append([p, "notfile", ""])
    else:
        try:
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            res.append([p, "file", h.hexdigest()])
        except OSError as e:
            res.append([p, "error", e.strerror or str(e)])
print("BATCH-JSON " + json.dumps(res))
'''

PUT = r'''
import errno, hashlib, json, os, sys
dest, want, mode = sys.argv[1], sys.argv[2], int(sys.argv[3], 8)
d = os.path.dirname(dest)
def out(state, text=""):
    print("BATCH-JSON " + json.dumps([state, text]))
    sys.exit(0)
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
try:
    if not os.path.isdir(d):
        os.makedirs(d, 0o755)
        made = True
    else:
        made = False
except OSError as e:
    out("error", "建目录 %s 失败：%s" % (d, e.strerror or e))
tmp = os.path.join(d, ".%s.panel2-batch.%d" % (os.path.basename(dest), os.getpid()))
h = hashlib.sha256()
try:
    with open(tmp, "xb") as f:
        src = sys.stdin.buffer
        for b in iter(lambda: src.read(1 << 20), b""):
            h.update(b)
            f.write(b)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, mode)
except OSError as e:
    try:
        os.unlink(tmp)
    except OSError:
        pass
    out("error", "写临时文件 %s 失败：%s" % (tmp, e.strerror or e))
if h.hexdigest() != want:
    os.unlink(tmp)
    out("mismatch", h.hexdigest())
state, text = "error", ""
try:
    os.link(tmp, dest)
    state = "made-dir" if made else "written"
except OSError as e:
    if e.errno == errno.EEXIST:
        state = "same" if os.path.isfile(dest) and sha(dest) == want else "differs"
    elif not os.path.lexists(dest):
        try:
            os.rename(tmp, dest)
            state = "made-dir" if made else "written"
        except OSError as e2:
            text = "改名为 %s 失败：%s" % (dest, e2.strerror or e2)
    else:
        text = "链接为 %s 失败：%s" % (dest, e.strerror or e)
if os.path.lexists(tmp):
    os.unlink(tmp)
out(state, text)
'''


# ---------------------------------------------------------------- monitor side
def ports_of(s):
    out = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b) + 1)) if b else [int(a)]
    return out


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
                ports_of(f[5])
            except ValueError:
                raise SystemExit("%s：端口写法不对：%s" % (path, f[5]))
            nodes.append({"addr": f[1], "side": f[2], "container": f[3], "start": f[4]})
        elif "=" in ln:
            k, _, v = ln.partition("=")
            conf[k.strip()] = v.strip().strip('"').strip("'")
    if not conf.get("CLUSTER"):
        raise SystemExit("%s：没有填 CLUSTER" % path)
    if not nodes:
        raise SystemExit("%s：没有 node 行" % path)
    conf["fm"] = conf.get("FETCHER_MACHINE") or conf.get("PROXY_MACHINE", "")
    if not conf["fm"]:
        raise SystemExit("%s：没有填 PROXY_MACHINE（或 FETCHER_MACHINE）" % path)
    conf["nodes"] = nodes
    return conf


def machines(conf):
    """[(address, roles)] each address once: machines with P first, then D, then the proxy machine."""
    roles, order = {}, []
    for side in ("P", "D"):
        for n in conf["nodes"]:
            if n["side"] == side:
                if n["addr"] not in roles:
                    roles[n["addr"]] = []
                    order.append(n["addr"])
                if side not in roles[n["addr"]]:
                    roles[n["addr"]].append(side)
    if conf["fm"] not in roles:
        roles[conf["fm"]] = []
        order.append(conf["fm"])
    roles[conf["fm"]].append("proxy")
    return [(a, roles[a]) for a in order]


def select(all_machines, only, picked):
    want = {"p": "P", "d": "D", "proxy": "proxy"}
    res = all_machines
    if only:
        res = [m for m in res if any(want[o] in m[1] for o in only)]
    if picked:
        known = {a for a, _ in all_machines}
        bad = [a for a in picked if a not in known]
        if bad:
            raise SystemExit("--node %s 不在集群配置文件中" % "、".join(bad))
        res = [m for m in res if m[0] in picked]
    if not res:
        raise SystemExit("按 --only、--node 限定后没有机器")
    return res


def ssh_cmd(args, addr, remote):
    who = "%s@%s" % (args.ssh_user, addr) if args.ssh_user else addr
    cmd = ["ssh", "-T"]
    for o in args.ssh_option or []:            # before the defaults: for -o the first value given wins
        cmd += shlex.split(o)
    return cmd + ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=yes",
                  "-o", "LogLevel=ERROR", who, remote]


SSH_ERRORS = (("host key verification failed", "主机密钥未登记在监控机的 known_hosts 中或已变化：先在监控机上手动 ssh 登录一次核对指纹"),
              ("permission denied", "认证失败：监控机的 SSH 密钥未加入该机器的 authorized_keys，或用户不对"),
              ("could not resolve", "地址无法解析"), ("no route to host", "主机不可达"),
              ("connection refused", "22 端口（或指定端口）上没有 sshd"),
              ("timed out", "连接超时：路径上的防火墙丢弃了连接，或该地址没有机器"),
              ("connection closed", "连接被对方关闭"))


def ssh_failure(rc, text):
    """The reason when ssh itself failed (exit code 255), else None."""
    if rc != 255:
        return None
    low = text.lower()
    for key, reason in SSH_ERRORS:
        if key in low:
            return reason
    last = [ln for ln in text.splitlines() if ln.strip()]
    return "ssh 退出码 255：%s" % (last[-1][:200] if last else "没有输出")


def call(cmd, timeout, stdin=subprocess.DEVNULL):
    try:
        p = subprocess.Popen(cmd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as e:
        return 127, "", str(e)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()
        return 124, "", "超时（%d 秒）" % timeout
    return p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def reply(rc, out, err):
    for ln in out.splitlines():
        if ln.startswith("BATCH-JSON "):
            return json.loads(ln[len("BATCH-JSON "):]), ""
    reason = ssh_failure(rc, err + out)
    if reason:
        return None, "SSH 不通：" + reason
    text = (err + out).lower()
    if rc == 127 or "python3: command not found" in text or "python3: not found" in text:
        return None, "该机器上没有 python3"
    if rc == 124:
        return None, err.strip()
    last = [ln for ln in (err + out).splitlines() if ln.strip()]
    return None, "退出码 %d：%s" % (rc, last[-1][:200] if last else "没有输出")


def remote_python(snippet, argv):
    return " ".join(["python3", "-I", "-S", "-B", "-c", shlex.quote(snippet)] + [shlex.quote(a) for a in argv])


class Printer:
    def __init__(self):
        self.lock = threading.Lock()

    def __call__(self, text):
        with self.lock:
            print(text, flush=True)


def label(addr, roles):
    return "%s（%s）" % (addr, "、".join(roles))


# ---------------------------------------------------------------- push
def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def push_one(args, addr, files):
    """(ok, text) for one machine. files: [(local, remote, sha, size, mode)]."""
    rc, out, err = call(ssh_cmd(args, addr, remote_python(QUERY, [f[1] for f in files])), QUERY_TIMEOUT)
    got, why = reply(rc, out, err)
    if got is None:
        return False, why
    have = {p: (state, x) for p, state, x in got}
    bad, new, same = [], 0, 0
    for local, dest, sha, size, mode in files:
        state, x = have[dest]
        if state == "file":
            if x == sha:
                same += 1
            else:
                bad.append("%s 已存在且内容不同（SHA-256 %s…），未覆盖" % (dest, x[:12]))
            continue
        if state != "absent":
            bad.append("%s %s" % (dest, "已存在但不是普通文件，未覆盖" if state == "notfile" else "读取失败：" + x))
            continue
        with open(local, "rb") as src:
            rc, out, err = call(ssh_cmd(args, addr, remote_python(PUT, [dest, sha, "%o" % mode])),
                                60 + PUT_TIMEOUT_PER_MIB * (size >> 20), stdin=src)
        r, why = reply(rc, out, err)
        if r is None:
            bad.append("%s 传送失败：%s" % (dest, why))
        elif r[0] in ("written", "made-dir"):
            new += 1
        elif r[0] == "same":
            same += 1
        elif r[0] == "differs":
            bad.append("%s 传送期间出现了内容不同的同名文件，未覆盖" % dest)
        elif r[0] == "mismatch":
            bad.append("%s 收到的内容与本地不一致（SHA-256 %s…），已删除临时文件" % (dest, r[1][:12]))
        else:
            bad.append("%s %s" % (dest, r[1] or "写入失败"))
    if bad:
        return False, "；".join(bad)
    rc, out, err = call(ssh_cmd(args, addr, remote_python(QUERY, [f[1] for f in files])), QUERY_TIMEOUT)
    got, why = reply(rc, out, err)
    if got is None:
        return False, "放置后核对 SHA-256 时失败：" + why
    have = {p: (state, x) for p, state, x in got}
    wrong = [dest for _, dest, sha, _, _ in files if have[dest] != ("file", sha)]
    if wrong:
        return False, "放置后核对 SHA-256 不一致：" + "、".join(wrong)
    return True, "%d 个文件的 SHA-256 与本地一致（新放置 %d 个，原已存在且一致 %d 个）" % (len(files), new, same)


def cmd_push(args, conf, targets, say):
    if not args.dest.startswith("/"):
        raise SystemExit("--dest 应为绝对路径：%s" % args.dest)
    files, names = [], {}
    for p in args.files:
        if not os.path.isfile(p):
            raise SystemExit("本地文件不存在或不是普通文件：%s" % p)
        n = os.path.basename(p)
        if n in names:
            raise SystemExit("两个本地文件同名：%s、%s" % (names[n], p))
        names[n] = p
        st = os.stat(p)
        files.append((p, args.dest.rstrip("/") + "/" + n, sha_file(p), st.st_size, st.st_mode & 0o755))
    say("集群 %s：分发 %d 个文件到 %s，%d 台机器" % (conf["CLUSTER"], len(files), args.dest, len(targets)))
    for local, _, sha, size, _ in files:
        say("  %s  %s  %d 字节" % (sha, os.path.basename(local), size))

    def one(m):
        ok, text = push_one(args, m[0], files)
        say("%s  %s：%s" % ("OK" if ok else "FAIL", label(*m), text))
        return ok
    return run_all(args, targets, one)


# ---------------------------------------------------------------- run
def last_line(data):
    lines = [ln for ln in data[-65536:].decode("utf-8", "replace").splitlines() if ln.strip()]
    return lines[-1].strip() if lines else ""


def per_container(command, addr, lines):
    return " && ".join(command.replace("{node}", addr).replace("{container}", n["container"]).replace("{start}", n["start"])
                       for n in lines)


def run_one(args, addr, roles, text, log_dir):
    """stdout goes to the log as it comes; stderr is kept apart (over ssh the two streams are not ordered against each
    other) and appended as its own section, so the screen line is the last line of stdout."""
    path = os.path.join(log_dir, "%s.log" % addr)
    t0 = time.time()
    err = b""
    with open(path, "wb") as log:
        log.write(("# 机器 %s\n# 命令 %s\n# 开始 %s\n# 标准输出\n" % (label(addr, roles), text,
                                                                time.strftime("%Y-%m-%d %H:%M:%S"))).encode("utf-8"))
        log.flush()
        start = log.tell()
        try:
            p = subprocess.Popen(ssh_cmd(args, addr, text), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.PIPE)
            try:
                _, err = p.communicate(timeout=args.timeout)
                rc = p.returncode
            except subprocess.TimeoutExpired:
                p.kill()
                _, err = p.communicate()
                rc = None
        except OSError as e:
            err, rc = ("%s\n" % e).encode("utf-8"), 127
        log.flush()
        end = log.tell()
        if err:
            log.write("# 标准错误输出\n".encode("utf-8") + err + (b"" if err.endswith(b"\n") else b"\n"))
        log.write(("# 结束 %s，用时 %d 秒，%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), time.time() - t0,
                   "超时（%d 秒），已结束 ssh" % args.timeout if rc is None else "退出码 %d" % rc)).encode("utf-8"))
    with open(path, "rb") as f:
        f.seek(start)
        out = f.read(end - start)
    last = last_line(out) or last_line(err)
    if rc is None:
        return False, "超时（%d 秒），已结束本机的 ssh，远端命令可能仍在运行。最后一行：%s" % (args.timeout, last or "没有输出")
    if rc == 255:
        low = err[-4096:].decode("utf-8", "replace").lower()
        hit = [reason for key, reason in SSH_ERRORS if key in low]
        if hit or not (out.strip() or err.strip()):
            return False, "SSH 不通：%s" % (hit[0] if hit else "ssh 退出码 255，没有输出")
    return rc == 0, "退出码 %d：%s" % (rc, last or "没有输出")


def lines_of(conf, addr, only):
    sides = {"p": "P", "d": "D"}
    want = {sides[o] for o in only or [] if o in sides} or {"P", "D"}
    return [n for n in conf["nodes"] if n["addr"] == addr and n["side"] in want]


def cmd_run(args, conf, targets, say):
    if args.per_container:
        targets = [m for m in targets if lines_of(conf, m[0], args.only)]
        if not targets:
            raise SystemExit("--per-container：所选机器上没有 node 行")
    parent = os.path.expanduser(args.log_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_dir = os.path.join(parent, "%s_%s_run" % (conf["CLUSTER"], stamp))
    n = 1
    while os.path.exists(log_dir):
        n += 1
        log_dir = os.path.join(parent, "%s_%s_run_%d" % (conf["CLUSTER"], stamp, n))
    try:
        os.makedirs(log_dir)
    except OSError as e:
        raise SystemExit("建日志目录 %s 失败：%s" % (log_dir, e.strerror or e))
    say("集群 %s：%d 台机器，%s，每台的完整输出在 %s/<地址>.log" % (
        conf["CLUSTER"], len(targets), "逐台执行" if args.parallel == 1 else "并行 %d 台" % args.parallel, log_dir))
    say("命令：%s%s" % (args.command, "（每个容器各执行一次）" if args.per_container else ""))

    def one(m):
        if args.per_container:
            cmd = per_container(args.command, m[0], lines_of(conf, m[0], args.only))
        else:
            cmd = args.command.replace("{node}", m[0])
        ok, text = run_one(args, m[0], m[1], cmd, log_dir)
        say("%s  %s %s" % ("OK" if ok else "FAIL", label(*m), text))
        return ok
    return run_all(args, targets, one)


# ---------------------------------------------------------------- common
def run_all(args, targets, one):
    if args.parallel == 1:
        results = [one(m) for m in targets]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.parallel) as ex:
            results = list(ex.map(one, targets))
    failed = [m[0] for m, ok in zip(targets, results) if not ok]
    if failed:
        print("RESULT: FAIL（不通过 %d 台：%s；通过 %d 台）" % (len(failed), "、".join(failed), len(targets) - len(failed)))
        return 1
    print("RESULT: OK（%d 台通过）" % len(targets))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="panel2_batch.py", description="面板二 v4.3 批量分发与批量执行（在监控机上运行）")
    sub = ap.add_subparsers(dest="sub")

    def common(p):
        p.add_argument("--conf", required=True, metavar="集群配置文件")
        p.add_argument("--only", action="append", choices=("p", "d", "proxy"),
                       help="只对有 P 实例（p）、有 D 实例（d）或 proxy 所在（proxy）的机器执行，可写多次")
        p.add_argument("--node", action="append", metavar="地址", help="只对这台机器执行，可写多次")
        p.add_argument("--parallel", type=int, default=1, metavar="N", help="同时处理的机器数，缺省 1（逐台）")
        p.add_argument("--ssh-user", default="", help="登录各机器的用户，缺省与当前用户相同")
        p.add_argument("--ssh-option", action="append", metavar="ssh 参数",
                       help='附加的 ssh 参数，例如 "-p 2222" 或 "-i /root/.ssh/密钥"，可写多次')
    p = sub.add_parser("push", help="把本地文件分发到各机器的同一目录，并核对 SHA-256")
    common(p)
    p.add_argument("--dest", required=True, metavar="远端目录")
    p.add_argument("files", nargs="+", metavar="本地文件")
    p = sub.add_parser("run", help="在各机器上执行同一条宿主机命令，{node} 替换为该机器的地址")
    common(p)
    p.add_argument("--per-container", action="store_true",
                   help="对机器上每个 node 行各执行一次，{container}、{start} 替换为该行的容器名和启动文件")
    p.add_argument("--timeout", type=int, default=3600, metavar="秒", help="每台机器的最长执行时间，缺省 3600")
    p.add_argument("--log-dir", default="~/panel2-batch-logs", metavar="目录",
                   help="日志的上级目录，缺省 ~/panel2-batch-logs；每次执行在其中新建 <集群>_<时间>_run 目录")
    p.add_argument("command", metavar="宿主机命令")
    args = ap.parse_args()
    if not args.sub:
        ap.print_usage()
        return 2
    if args.parallel < 1:
        ap.error("--parallel 应不小于 1")
    try:
        conf = load_conf(args.conf)
        targets = select(machines(conf), args.only, args.node)
        say = Printer()
        return cmd_push(args, conf, targets, say) if args.sub == "push" else cmd_run(args, conf, targets, say)
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code, file=sys.stderr)
            print("RESULT: FAIL（%s）" % e.code)
            return 2
        raise


if __name__ == "__main__":
    sys.exit(main())
