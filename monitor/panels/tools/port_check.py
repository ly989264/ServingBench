#!/usr/bin/env python3
"""只读检查监控机上各面板项目的主机端口：声明、占用、冲突和端口段余量。

不改动任何文件、容器或系统设置，只读取以下内容：
  <根目录>/grafana/compose.yaml、<根目录>/projects/*/compose.yaml
      （经 docker compose config 展开，取各服务发布到主机的端口）
  各项目 .env 中的 PORT_BASES（本项目新集群使用的端口基址范围，步长 10）
  docker inspect（全部容器的端口绑定，含不属于任何项目的容器）
  /proc/net/tcp、/proc/net/tcp6（正在监听的 TCP 端口）
  ss -ltnpH（如可用，用来显示监听进程的名称）
  /proc/sys/net/ipv4/ip_local_port_range、ip_local_reserved_ports

用法：
  port_check.py                      检查全部项目
  port_check.py 18202 23000-23990    另外检查指定的端口或端口范围（规划新集群、换端口段时用）

退出码：0 没有冲突；1 发现冲突或端口段已用满；2 读取出错。
"""
import argparse
import json
import os
import re
import subprocess
import sys

STEP = 10  # 每个集群占用一个基址：基址+0 ClickHouse，+1 入库进程状态端口，+2 Prometheus


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    return p.returncode, p.stdout, p.stderr


def parse_ranges(text):
    """'18200-18990,23000' -> [(18200, 18990), (23000, 23000)]"""
    out = []
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError("无法解析端口范围：" + part)
        lo = int(m.group(1))
        hi = int(m.group(2) or lo)
        if lo > hi or hi > 65535:
            raise ValueError("端口范围不正确：" + part)
        out.append((lo, hi))
    return out


def read_env_value(path, key):
    if not os.path.isfile(path):
        return None
    with open(path) as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line.startswith(key + "="):
                return line[len(key) + 1:].strip().strip('"').strip("'")
    return None


def compose_projects(root):
    dirs = [os.path.join(root, "grafana")]
    pdir = os.path.join(root, "projects")
    if os.path.isdir(pdir):
        dirs += [os.path.join(pdir, d) for d in sorted(os.listdir(pdir))]
    return [d for d in dirs if os.path.isfile(os.path.join(d, "compose.yaml"))
            or os.path.isfile(os.path.join(d, ".env"))]


def declared_ports(d, errors):
    """返回 (项目名, [(主机端口, 服务, 容器名)])；没有 compose.yaml 的项目没有容器。"""
    if not os.path.isfile(os.path.join(d, "compose.yaml")):
        return os.path.basename(d), []
    rc, out, err = run(["docker", "compose", "--project-directory", d,
                        "-f", os.path.join(d, "compose.yaml"), "config", "--format", "json"])
    if rc != 0:
        errors.append("{}：docker compose config 失败：{}".format(d, err.strip().splitlines()[-1:] or ""))
        return os.path.basename(d), []
    cfg = json.loads(out)
    name = cfg.get("name") or os.path.basename(d)
    items = []
    for svc, s in sorted((cfg.get("services") or {}).items()):
        cname = s.get("container_name") or "{}-{}-1".format(name, svc)
        for p in s.get("ports") or []:
            if (p.get("protocol") or "tcp") != "tcp":
                continue
            pub = str(p.get("published") or "")
            if not pub:
                continue  # 未指定主机端口（随机分配），不在检查范围内
            for lo, hi in parse_ranges(pub):
                for port in range(lo, hi + 1):
                    items.append((port, svc, cname))
    return name, items


def docker_bindings(errors):
    """返回 {端口: [(容器名, 是否运行中)]}，来自全部容器的端口绑定设置。"""
    rc, out, err = run(["docker", "ps", "-aq", "--no-trunc"])
    if rc != 0:
        errors.append("docker ps 失败：" + err.strip())
        return {}
    ids = out.split()
    if not ids:
        return {}
    rc, out, err = run(["docker", "inspect"] + ids)
    if rc != 0:
        errors.append("docker inspect 失败：" + err.strip())
        return {}
    res = {}
    for c in json.loads(out):
        name = c.get("Name", "").lstrip("/")
        running = bool((c.get("State") or {}).get("Running"))
        for key, binds in ((c.get("HostConfig") or {}).get("PortBindings") or {}).items():
            if not key.endswith("/tcp"):
                continue
            for b in binds or []:
                hp = b.get("HostPort")
                if hp and hp.isdigit():
                    res.setdefault(int(hp), []).append((name, running))
    return res


def listening_ports():
    """返回 {端口: 监听地址集合}，读 /proc/net/tcp 和 tcp6 中状态为 LISTEN 的行。"""
    res = {}
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        if not os.path.isfile(fn):
            continue
        with open(fn) as f:
            next(f, None)
            for line in f:
                cols = line.split()
                if len(cols) < 4 or cols[3] != "0A":
                    continue
                addr, port = cols[1].rsplit(":", 1)
                res.setdefault(int(port, 16), set()).add(addr)
    return res


def listening_processes():
    """返回 {端口: 进程名集合}；没有 ss 或无权限时为空。"""
    try:
        rc, out, _ = run(["ss", "-ltnpH"])
    except OSError:
        return {}
    if rc != 0:
        return {}
    res = {}
    for line in out.splitlines():
        cols = line.split()
        if len(cols) < 4:
            continue
        m = re.search(r":(\d+)$", cols[3])
        if not m:
            continue
        names = re.findall(r'\("([^"]+)"', line)
        res.setdefault(int(m.group(1)), set()).update(names)
    return res


def read_proc(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def main():
    ap = argparse.ArgumentParser(
        description="只读检查各面板项目的主机端口：声明、占用、冲突和端口段余量。不改动任何内容。")
    ap.add_argument("ports", nargs="*", metavar="端口或范围",
                    help="另外要检查的端口，例如 18202 或 23000-23990")
    ap.add_argument("--root", default="/data/grafana/panels",
                    help="面板目录的根，缺省 /data/grafana/panels")
    a = ap.parse_args()

    errors, problems = [], []
    try:
        extra = parse_ranges(",".join(a.ports))
    except ValueError as e:
        print("参数错误：" + str(e))
        return 2

    projects = []  # (项目名, 目录, [(端口, 服务, 容器)], [(基址下限, 基址上限)])
    for d in compose_projects(a.root):
        name, items = declared_ports(d, errors)
        bases_text = read_env_value(os.path.join(d, ".env"), "PORT_BASES")
        try:
            bases = parse_ranges(bases_text) if bases_text else []
        except ValueError as e:
            errors.append("{}/.env：{}".format(d, e))
            bases = []
        projects.append((name, d, items, bases))
    if not projects:
        errors.append("{} 下没有找到任何项目（compose.yaml 或 .env）".format(a.root))

    bound = docker_bindings(errors)
    listen = listening_ports()
    procs = listening_processes()
    eph_text = read_proc("/proc/sys/net/ipv4/ip_local_port_range").split()
    eph = (int(eph_text[0]), int(eph_text[1])) if len(eph_text) == 2 else None
    reserved = read_proc("/proc/sys/net/ipv4/ip_local_reserved_ports")

    declared_by = {}
    for name, d, items, _ in projects:
        for port, svc, cname in items:
            declared_by.setdefault(port, []).append((name, svc, cname))

    def occupant(port, own=None):
        """端口当前由谁占用；own 为声明它的容器名。返回 (是否被他人占用, 说明)。"""
        holders = [c for c, r in bound.get(port, []) if r]
        if own and own in holders:
            return False, "正常：由本容器占用"
        if holders:
            return True, "被容器 {} 占用".format("、".join(holders))
        if port in listen:
            who = "、".join(sorted(procs.get(port, [])))
            return True, "被进程 {} 监听".format(who) if who else "被未知进程监听"
        stopped = [c for c, r in bound.get(port, []) if not r and c != own]
        if stopped:
            return False, "未占用，但已停止的容器 {} 设置了该端口，它启动时会冲突".format("、".join(stopped))
        return False, "空闲"

    def in_ephemeral(port):
        return eph and eph[0] <= port <= eph[1]

    print("== 1. 各项目声明的端口")
    for name, d, items, _ in projects:
        print("项目 {}（{}）".format(name, d))
        if not items:
            print("  没有发布到主机的端口")
        for port, svc, cname in items:
            taken, why = occupant(port, cname)
            running = any(r for c, r in bound.get(port, []) if c == cname)
            if taken:
                state = "冲突：" + why + ("；本服务启动或重建时会失败" if not running else "")
                problems.append("{} {}/{}：{}".format(port, name, svc, why))
            elif why == "空闲":
                state = "未占用：容器 {} 未运行".format(cname)
            elif why.startswith("未占用，但"):
                state = why
                problems.append("{} {}/{}：{}".format(port, name, svc, why))
            else:
                state = why
            if in_ephemeral(port):
                state += "；注意：在系统临时端口范围内"
            print("  {:>5}  {:<28} {}".format(port, svc, state))

    print("\n== 2. 重复声明")
    dups = {p: v for p, v in declared_by.items() if len(v) > 1}
    if not dups:
        print("  无")
    for port, v in sorted(dups.items()):
        who = "、".join("{}/{}".format(n, s) for n, s, _ in v)
        print("  {:>5}  {}".format(port, who))
        problems.append("{} 被重复声明：{}".format(port, who))

    print("\n== 3. 新集群端口段（各项目 .env 中的 PORT_BASES，步长 {}）".format(STEP))
    used_any = set(declared_by) | set(listen) | {p for p, v in bound.items() if v}
    spans = []
    for name, d, items, bases in projects:
        if not bases:
            continue
        all_b = [b for lo, hi in bases for b in range(lo - lo % STEP, hi + 1, STEP)]
        used = [b for b in all_b if any(b + i in used_any for i in range(STEP))]
        free = [b for b in all_b if b not in used]
        rng = ",".join("{}-{}".format(lo, hi) for lo, hi in bases)
        print("项目 {}  PORT_BASES={}：共 {} 个基址，已用 {} 个，空闲 {} 个{}".format(
            name, rng, len(all_b), len(used), len(free),
            "，第一个空闲基址 {}".format(free[0]) if free else ""))
        if not free:
            problems.append("{} 的端口段已用满".format(name))
            print("  端口段已用满：新集群需另选一段，写入 PORT_BASES，再执行本脚本确认")
        outside = sorted({p for p in used_any for b in used if b <= p < b + STEP}
                         - set(p for p, _, _ in items))
        for p in outside:
            if p in declared_by:
                who = "项目 " + "、".join(n for n, _, _ in declared_by[p])
            else:
                who = occupant(p)[1]
            print("  段内端口 {} 不属于本项目：{}".format(p, who))
        for lo, hi in bases:
            spans.append((lo, hi + STEP - 1, name))
            if eph and not (hi + STEP - 1 < eph[0] or lo > eph[1]):
                problems.append("{} 的端口段与系统临时端口范围 {}-{} 重叠".format(name, eph[0], eph[1]))
                print("  与系统临时端口范围 {}-{} 重叠".format(eph[0], eph[1]))
    if not spans:
        print("  没有项目设置 PORT_BASES")
    for i, (lo1, hi1, n1) in enumerate(spans):
        for lo2, hi2, n2 in spans[i + 1:]:
            if n1 != n2 and not (hi1 < lo2 or hi2 < lo1):
                problems.append("{} 与 {} 的端口段重叠".format(n1, n2))
                print("  {} 与 {} 的端口段重叠".format(n1, n2))

    if extra:
        print("\n== 4. 指定的端口")
        for lo, hi in extra:
            for port in range(lo, hi + 1):
                notes = []
                if port in declared_by:
                    notes.append("已在 " + "、".join("{}/{}".format(n, s) for n, s, _ in declared_by[port]) + " 中声明")
                taken, why = occupant(port)
                if taken or why != "空闲" or not notes:
                    notes.append(why)
                if in_ephemeral(port):
                    notes.append("在系统临时端口范围内")
                if hi - lo < 50 or notes != ["空闲"]:
                    print("  {:>5}  {}".format(port, "；".join(notes)))
            if hi - lo >= 50:
                print("  {}-{} 中其余端口空闲".format(lo, hi))

    print("\n== 系统设置")
    print("  临时端口范围 ip_local_port_range：{}".format("{}-{}".format(*eph) if eph else "未读取到"))
    print("  保留端口 ip_local_reserved_ports：{}".format(reserved or "无"))
    if not procs:
        print("  未取得监听进程名：没有 ss 命令，或不是以 root 执行")

    for e in errors:
        print("ERROR: " + e)
    if errors:
        print("RESULT: ERROR，读取出错 {} 处".format(len(errors)))
        return 2
    if problems:
        print("RESULT: 发现 {} 处问题".format(len(problems)))
        for p in problems:
            print("  - " + p)
        return 1
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
