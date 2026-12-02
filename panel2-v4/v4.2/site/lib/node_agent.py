"""Container part of pd_diag_site.py: runs inside a vLLM container as root, sent over stdin:

    docker exec -i <容器> python3 -I -S -B - <mode> [args] < node_agent.py     (DATA is filled in by pd_diag_site.py)

  probe <start> <backup>      read only: the touched files (unpatched, installed or other), the Mooncake store library,
                              vLLM processes, the two exports of the start file, /data/pd-diag, free space
  install <kit> <backup> <start>
                              cluster stopped: backup of the touched files, mooncake_connector.py, the Mooncake store
                              library and the start file (the node files: once per /data/pd-diag, next to <backup>); the vLLM and vllm-ascend patches installed by
                              their anchors, the p2d patch replayed on this container's mooncake_connector.py, the own
                              modules copied, the replacement library in place, the node files written, the two exports
                              written before the launch line; every result checked
  exports <backup> <start>    this container's vLLM stopped, installed: the two exports written into the start file,
                              which the backup then holds as well (an install whose start file was left as it was)
  restore <backup>            cluster stopped: every file of the backup put back, the files the installation added removed

Everything is computed in memory and checked before the first file is written; a file is written to a temporary name
and renamed. A second install on an installed container changes nothing. The anchor tool and the replay script run in
this process from DATA (their sources): nothing else is executed. probe reads /proc and file contents only.
Every output line is "key=value". Standard library only; Python 3.9 and later.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import sys
import sysconfig
import types

DATA = None   # {"anchor_tool": source, "replay": source, "own_p2d": [path], "after": {path: sha256},
              #  "base": {path: [sha256, ...]}, "new": [path], "mc": {label: [size, sha16]}, "mc_new": label,
              #  "version": "v4.2"}: filled in by pd_diag_site.py
CONN = "vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake_connector.py"
CONF_DIR = "/data/pd-diag/conf"
NODE_FILES = ("pd_diag_logging.json", "pd_diag_logfilter.py", "segments.json")
EXP_LINES = ("export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag/conf/pd_diag_logging.json",
             "export PYTHONPATH=/data/pd-diag/conf${PYTHONPATH:+:$PYTHONPATH}")
ANCHOR = re.compile(r"(launch_online_dp\.py|run_dp_template\.sh|\bvllm\s+serve\b|vllm\.entrypoints\.openai\.api_server)")
PAT = ("vllm" + " serve", "vllm.entrypoints" + ".openai.api_server")
SPECS = ("vllm", "vllm-ascend")       # <kit>/patch-kit/<part>/anchors.json and files/


def out(k, v):
    print("%s=%s" % (k, v), flush=True)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def lib():
    return sysconfig.get_paths()["purelib"]


def module(name, source):
    """One of the embedded tools loaded from its source as a module (its main() is not run)."""
    if name not in sys.modules:
        m = types.ModuleType(name)
        m.__file__ = name + ".py"
        sys.modules[name] = m
        exec(compile(source, name + ".py", "exec"), m.__dict__)
    return sys.modules[name]


def vllm_procs():
    n = 0
    for p in os.listdir("/proc"):
        if not p.isdigit() or int(p) == os.getpid():
            continue
        try:
            argv = open("/proc/%s/cmdline" % p, "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            continue
        if any(x in argv for x in PAT):
            n += 1
    return n


def mc_path(root):
    return os.path.join(root, "mooncake", "libmooncake_store.so")


def mc_label(root):
    """The Mooncake store library: absent, one of DATA["mc"] or other:<size>:<sha16>."""
    p = mc_path(root)
    if not os.path.isfile(p):
        return "absent"
    size, h = os.path.getsize(p), sha(p)[:16]
    for label, (sz, h16) in sorted(DATA["mc"].items()):
        if size == sz and h == h16:
            return label
    return "other:%d:%s" % (size, h)


def touched():
    """Every file the installation writes, relative to site-packages: edited, replayed and new."""
    return sorted(set(DATA["after"]) | {CONN} | set(DATA["new"]) | set(DATA["own_p2d"]))


def exports_state(text):
    """ok, absent or bad <why>: the two exports of the node files directly before the launch line."""
    lines = text.split("\n")
    have = [i for i, l in enumerate(lines) if "VLLM_LOGGING_CONFIG_PATH" in l or re.search(r"PYTHONPATH=.*pd-diag/conf", l)]
    anchors = [i for i, l in enumerate(lines) if ANCHOR.search(l) and not l.lstrip().startswith("#")]
    if not anchors:
        return "bad no_launch_line"
    if not have:
        return "absent"
    got = [lines[i].strip() for i in have]
    if got == list(EXP_LINES) and have == [have[0], have[0] + 1] and have[1] < anchors[0]:
        return "ok"
    return "bad different_or_after_launch lines=%s" % ",".join(str(i + 1) for i in have)


def with_exports(text):
    """The start file with the two exports inserted directly before its first launch line, indented like it."""
    lines = text.split("\n")
    i = next(i for i, l in enumerate(lines) if ANCHOR.search(l) and not l.lstrip().startswith("#"))
    ind = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
    return "\n".join(lines[:i] + [ind + x for x in EXP_LINES] + lines[i:])


def read_backup(bk):
    """The backup's manifest, or None: {"files": {rel: sha256 or None (absent before)}, "mc": label, "start": ..}."""
    p = os.path.join(bk, "MANIFEST.json")
    if not os.path.isfile(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def write_atomic(path, data, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".pd-diag-tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def copy_atomic(src, dst, mode=None):
    with open(src, "rb") as f:
        data = f.read()
    write_atomic(dst, data, mode if mode is not None else (os.stat(src).st_mode & 0o777))


# --------------------------------------------------------------------------- what the installation would write


def plan(kit, root, start):
    """{abs path: bytes} of every file the installation writes, or raise ValueError with the reason. Nothing is written."""
    tool = module("pd_anchor", DATA["anchor_tool"])
    res = {}
    for part in SPECS:
        spec = json.load(open(os.path.join(kit, "patch-kit", part, "anchors.json"), encoding="utf-8"))
        for entry in spec["files"]:
            rel = entry["path"]
            path = os.path.join(root, rel)
            if not os.path.isfile(path):
                raise ValueError("%s：%s 不存在" % (part, rel))
            text = tool.read(path)
            found, errors = tool.locate(text, entry["edits"], rel)
            if errors:
                raise ValueError("%s：%s 的锚点 %s" % (part, rel, "；".join("%s %s" % e for e in errors[:3])))
            new = tool.splice(text, found)
            compile(new, rel, "exec")
            res[path] = new.encode("utf-8")
        for rel in spec.get("new_files", []):
            res[os.path.join(root, rel)] = open(os.path.join(kit, "patch-kit", part, "files", rel), "rb").read()
    m = module("replay_p2d", DATA["replay"])
    conn = open(os.path.join(root, CONN), encoding="utf-8").read()
    if m.MARKER in conn:
        raise ValueError("mooncake_connector.py 已经带有 p2d 补丁，而容器中没有本版本的备份")
    stops, _ = m.check_facts(m.compute_facts(conn))
    if stops:
        raise ValueError("mooncake_connector.py 的 p2d 结构判据不符：%s" % ",".join(stops))
    try:
        new = m.replay(conn, {}, [])
    except m.ReplayError as e:
        raise ValueError("p2d 重放失败（退出码 %d）：%s" % (e.code, str(e).split("\n")[0][:200]))
    compile(new, CONN, "exec")
    res[os.path.join(root, CONN)] = new.encode("utf-8")
    for rel in DATA["own_p2d"]:
        res[os.path.join(root, rel)] = open(os.path.join(kit, "patch-kit", "p2d", "files", rel), "rb").read()
    if start:
        text = open(start, encoding="utf-8").read()
        st = exports_state(text)
        if st.startswith("bad"):
            raise ValueError("启动文件 %s：%s" % (start, st))
        if st == "absent":
            res[start] = with_exports(text).encode("utf-8")
    return res


def conf_backup(bk):
    """The node files' backup: one per /data/pd-diag (containers that share it through the host share it too)."""
    return os.path.join(os.path.dirname(bk.rstrip("/")), "conf")


def install_conf(kit, bk):
    """The node files: the ones there now backed up once (the first installation on this /data/pd-diag), then the
    kit's. Returns made, kept."""
    cb = conf_backup(bk)
    made = "kept"
    if not os.path.isfile(os.path.join(cb, "MANIFEST.json")):
        man = {}
        for f in NODE_FILES:
            p = os.path.join(CONF_DIR, f)
            if os.path.isfile(p):
                copy_atomic(p, os.path.join(cb, f))
                man[f] = sha(p)
            else:
                man[f] = None
        write_atomic(os.path.join(cb, "MANIFEST.json"), json.dumps(man, indent=1, sort_keys=True).encode("utf-8"))
        made = "made"
    for f in NODE_FILES:
        copy_atomic(os.path.join(kit, "node", f), os.path.join(CONF_DIR, f), 0o644)
    os.chmod(CONF_DIR, 0o755)
    bad = [f for f in NODE_FILES if sha(os.path.join(CONF_DIR, f)) != sha(os.path.join(kit, "node", f))]
    return made, bad


def restore_conf(bk):
    """The node files back from their backup (the same originals whichever container restores them)."""
    cb = conf_backup(bk)
    p = os.path.join(cb, "MANIFEST.json")
    if not os.path.isfile(p):
        return "none", []
    man = json.load(open(p, encoding="utf-8"))
    for f, h in sorted(man.items()):
        dst = os.path.join(CONF_DIR, f)
        if h is None:
            if os.path.isfile(dst):
                os.remove(dst)
        else:
            copy_atomic(os.path.join(cb, f), dst, 0o644)
    bad = [f for f, h in man.items() if (sha(os.path.join(CONF_DIR, f)) if os.path.isfile(os.path.join(CONF_DIR, f))
                                         else None) != h]
    return "restored", bad


# --------------------------------------------------------------------------- modes


def state(root, bk):
    """unpatched, installed (every file equals the backup's installation result), partial or other, with the reasons."""
    man = read_backup(bk)
    if man:
        bad = []
        for path, h in sorted(man["result"].items()):
            cur = sha(path) if os.path.isfile(path) else None
            if cur != h:
                bad.append("%s %s" % (os.path.relpath(path, root) if path.startswith(root) else path,
                                      cur[:16] if cur else "不存在"))
        return ("installed", []) if not bad else ("partial", bad)
    hit = [rel for rel, h in sorted(DATA["after"].items())
           if os.path.isfile(os.path.join(root, rel)) and sha(os.path.join(root, rel)) == h]
    conn = os.path.join(root, CONN)
    marked = os.path.isfile(conn) and module("replay_p2d", DATA["replay"]).MARKER in open(conn, encoding="utf-8").read()
    if hit or marked:
        return "other", ["没有本版本的备份，但 %d 个文件已是本版本补丁的结果%s" % (len(hit), "，p2d 已装" if marked else "")]
    return "unpatched", []


def m_probe(start, bk):
    root = lib()
    out("purelib", root)
    out("vllm_dir", int(os.path.isdir(os.path.join(root, "vllm"))))
    st, why = state(root, bk)
    out("state", st)
    out("why", ";".join(why[:8]) or "none")
    out("mc_lib", mc_label(root))
    p = os.path.join(root, CONN)
    out("conn_sha16", sha(p)[:16] if os.path.isfile(p) else "missing")
    out("vllm_procs", vllm_procs())
    try:
        out("exports", exports_state(open(start, encoding="utf-8").read()) if start else "-")
    except (OSError, UnicodeDecodeError) as e:
        out("exports", "bad unreadable:" + type(e).__name__)
    try:
        s = os.stat("/data/pd-diag")
        out("devino_pd_diag", "%d:%d" % (s.st_dev, s.st_ino))
    except OSError as e:
        out("devino_pd_diag", "missing:" + type(e).__name__)
    for f in NODE_FILES:
        q = os.path.join(CONF_DIR, f)
        out("conf_" + f, sha(q)[:16] if os.path.isfile(q) else "missing")
    for d in ("/data", "/tmp"):
        if os.path.isdir(d):
            out("free_mib_" + d.strip("/"), shutil.disk_usage(d).free >> 20)


def m_install(kit, bk, start):
    root = lib()
    n = vllm_procs()
    if n:
        out("error", "vLLM 仍在运行（%d 个进程）" % n)
        return 1
    st, why = state(root, bk)
    out("state_before", st)
    if st == "installed":
        out("installed", "already %s" % DATA["version"])
        out("mc_after", mc_label(root))
        made, bad = install_conf(kit, bk)
        out("conf", made)
        return 1 if bad else 0
    if st != "unpatched":
        out("error", "现场状态为 %s：%s" % (st, ";".join(why[:6])))
        return 1
    mc = mc_label(root)
    out("mc_before", mc)
    newlib = os.path.join(kit, "mooncake-kit", "lib", "libmooncake_store.so")
    if mc == "absent" or mc.startswith("other"):
        out("error", "Mooncake 库为 %s，不换" % mc)
        return 1
    if (os.path.getsize(newlib), sha(newlib)[:16]) != tuple(DATA["mc"][DATA["mc_new"]]):
        out("error", "包内的替换库与 %s 的特征不符：%s" % (DATA["mc_new"], newlib))
        return 1
    try:
        res = plan(kit, root, start)
    except (ValueError, OSError, SyntaxError) as e:
        out("error", "没有写任何文件：%s" % str(e)[:300])
        return 1
    # the backup: every file about to change, and which of them did not exist
    files = {}
    targets = sorted(res) + [mc_path(root)]
    os.makedirs(os.path.join(bk, "files"), exist_ok=True)
    for path in targets:
        if os.path.isfile(path):
            dst = os.path.join(bk, "files", path.lstrip("/"))
            copy_atomic(path, dst)
            if sha(dst) != sha(path):
                out("error", "备份 %s 与原文件不符" % path)
                return 1
            files[path] = sha(path)
        else:
            files[path] = None
    result = {path: hashlib.sha256(data).hexdigest() for path, data in res.items()}
    mode = os.stat(mc_path(root)).st_mode & 0o777
    result[mc_path(root)] = sha(newlib)
    man = {"version": DATA["version"], "root": root, "files": files, "result": result, "mc": mc}
    write_atomic(os.path.join(bk, "MANIFEST.json"), json.dumps(man, indent=1, sort_keys=True).encode("utf-8"))
    out("backup", "%d %d" % (len(files), sum(1 for h in files.values() if h is None)))
    for path, data in sorted(res.items()):
        keep = (os.stat(path).st_mode & 0o777) if os.path.isfile(path) else 0o644
        write_atomic(path, data, keep)
    copy_atomic(newlib, mc_path(root), mode)
    st2, why2 = state(root, bk)
    out("state_after", st2)
    exact = sum(1 for rel, h in DATA["after"].items() if result.get(os.path.join(root, rel)) == h)
    out("edited_exact", "%d/%d" % (exact, len(DATA["after"])))
    out("placed", len(res))
    out("exports_written", int(start in res) if start else 0)
    out("mc_after", mc_label(root))
    if st2 != "installed":
        out("error", "安装后的文件与计算结果不符：%s" % ";".join(why2[:6]))
        return 1
    made, bad = install_conf(kit, bk)
    out("conf", made)
    if bad:
        out("error", "节点文件与包内的不符：%s" % ",".join(bad))
        return 1
    return 0


def m_exports(bk, start):
    """The two exports into an installed container's start file, the file first added to the backup."""
    root = lib()
    n = vllm_procs()
    if n:
        out("error", "vLLM 仍在运行（%d 个进程）" % n)
        return 1
    st, why = state(root, bk)
    if st != "installed":
        out("error", "文件状态为 %s：%s" % (st, ";".join(why[:6])))
        return 1
    text = open(start, encoding="utf-8").read()
    ex = exports_state(text)
    out("exports_before", ex.split()[0])
    if ex == "ok":
        out("exports_written", 0)
        return 0
    if ex != "absent":
        out("error", "启动文件 %s：%s" % (start, ex))
        return 1
    man = read_backup(bk)
    if start not in man["files"]:
        dst = os.path.join(bk, "files", start.lstrip("/"))
        copy_atomic(start, dst)
        if sha(dst) != sha(start):
            out("error", "备份 %s 与原文件不符" % start)
            return 1
        man["files"][start] = sha(start)
    new = with_exports(text).encode("utf-8")
    man["result"][start] = hashlib.sha256(new).hexdigest()
    write_atomic(os.path.join(bk, "MANIFEST.json"), json.dumps(man, indent=1, sort_keys=True).encode("utf-8"))
    write_atomic(start, new, os.stat(start).st_mode & 0o777)
    out("exports_written", 1)
    st2, why2 = state(root, bk)
    out("state_after", st2)
    if st2 != "installed" or exports_state(open(start, encoding="utf-8").read()) != "ok":
        out("error", "写入后的启动文件与计算结果不符")
        return 1
    return 0


def m_restore(bk):
    root = lib()
    man = read_backup(bk)
    if not man:
        st, why = state(root, bk)
        out("restored", "none no_backup")
        out("state_after", st)
        c, cbad = restore_conf(bk)
        out("conf", c)
        return 0 if st == "unpatched" and not cbad else 1
    n = vllm_procs()
    if n:
        out("error", "vLLM 仍在运行（%d 个进程）" % n)
        return 1
    for path, h in man["files"].items():
        if h is not None and sha(os.path.join(bk, "files", path.lstrip("/"))) != h:
            out("error", "备份中的 %s 与清单不符，没有还原任何文件" % path)
            return 1
    put, removed = 0, 0
    for path, h in sorted(man["files"].items()):
        if h is None:
            if os.path.isfile(path):
                os.remove(path)
                removed += 1
        else:
            copy_atomic(os.path.join(bk, "files", path.lstrip("/")), path)
            put += 1
    bad = [p for p, h in man["files"].items() if (sha(p) if os.path.isfile(p) else None) != h]
    out("restored", put)
    out("removed_new", removed)
    out("mc_after", mc_label(root))
    if bad:
        out("error", "还原后与备份不符：%s" % ";".join(bad[:6]))
        return 1
    done = os.path.join(bk, "MANIFEST.json")
    os.replace(done, done + ".restored")
    st, _ = state(root, bk)
    out("state_after", st)
    c, cbad = restore_conf(bk)
    out("conf", c)
    if cbad:
        out("error", "节点文件还原后与备份不符：%s" % ",".join(cbad))
        return 1
    return 0


def main():
    mode, args = sys.argv[1], sys.argv[2:]
    if mode == "probe":
        return m_probe(args[0] if args else "", args[1] if len(args) > 1 else "")
    if mode == "install":
        return m_install(args[0], args[1], args[2] if len(args) > 2 else "")
    if mode == "exports":
        return m_exports(args[0], args[1])
    if mode == "restore":
        return m_restore(args[0])
    out("error", "unknown mode %s" % mode)
    return 2


if __name__ == "__main__":
    sys.exit(main() or 0)
