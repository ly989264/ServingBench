#!/usr/bin/env python3
"""监控机面板整理脚本，按整理操作单 MIGRATION.zh-CN.md 的步骤分为子命令。

用法（以 root 执行）：
  migrate.py record                    第 0 步：只读记录现有容器、挂载、看板、数据源和文件夹
  migrate.py prepare                   第 1 步：建立 /data/grafana/panels/ 和五个项目，填写 compose.yaml 中的端口
  migrate.py grafana                   第 2 步：Grafana 改由 compose 管理
  migrate.py grafana-rollback          第 2 步的回退：按第 0 步的记录重建原 Grafana 容器
  migrate.py panel1 [项目]             第 3 步：两个面板一项目（或指定的一个）的集群改由项目文件管理
  migrate.py panel1-rollback <项目>    第 3 步的回退：该项目的看板和数据源经接口导入，容器按原参数重建
  migrate.py old-tools                 第 4 步：查找定时执行旧面板一工具的任务
  migrate.py legacy                    第 5 步：原有看板和 pypto-test 看板转入 other-panel1
  migrate.py legacy-rollback           第 5 步的回退

第 0 步的记录写在 /data/grafana/panels/backup/<日期时间>-migration/，以后各步从中读取现场的值。
每项工作在屏幕上打印一行说明和一行结果；各工具的完整输出写到记录目录的 logs/ 下。
最后一行为 RESULT: OK 或 RESULT: FAIL：原因。退出码 0 为成功，1 为失败。
"""
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

TOOLS = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.dirname(TOOLS)            # 整理包中的 panels/，或已建立的 /data/grafana/panels/
P = "/data/grafana/panels"
GRAFANA = "vllm-pd-grafana"
PROM = "vllm-pd-prometheus-"
PANEL1_VERSION = "v1.2"
PANEL1_TAR = "vllm-pd-grafana-panel1-v1.2.tar.gz"
PROJECTS = ("vllm-panel1", "vllm-test-panel1", "vllm-panel2", "vllm-test-panel2", "other-panel1")
PANEL1_PROJECTS = ("vllm-panel1", "vllm-test-panel1")
PYPTO_LINK = "/data/grafana/pypto-test"
LEGACY_PROVIDERS = ("vllm-pd.yaml", "pypto-test.yaml")
WAIT_RELOAD = 15
SECRET_WORDS = ("PASSWORD", "SECRET", "TOKEN")


class Fail(Exception):
    def __init__(self, msg, shown=False):
        super().__init__(msg)
        self.shown = shown        # 已在屏幕上打印过「不通过」行


# ---------------------------------------------------------------- 输出与命令

class Out:
    """屏幕上每项只打印一行：「通过　<项目>：<结果>」或「不通过　<项目>：<原因>」；详细内容写入日志文件。"""

    def __init__(self, sub, rec_dir):
        os.makedirs(os.path.join(rec_dir, "logs"), exist_ok=True)
        self.path = os.path.join(rec_dir, "logs", "%s-%s.txt" % (sub, time.strftime("%Y%m%d-%H%M%S")))
        self.f = open(self.path, "w", encoding="utf-8")
        self.cur = ""
        self.bad_count = 0

    def item(self, text):
        self.cur = text
        self.log("== " + text)

    def res(self, text):
        print("通过　%s：%s" % (self.cur, text), flush=True)
        self.log("-> 通过：" + text)

    def bad(self, text):
        print("不通过　%s：%s" % (self.cur, text), flush=True)
        self.log("-> 不通过：" + text)
        self.bad_count += 1

    def log(self, text):
        self.f.write(text.rstrip("\n") + "\n")
        self.f.flush()


OUT = None


def run(cmd, check=True, cwd=None, quiet=False):
    """执行命令，输出写入日志；check 时失败即停止，原因带上最后几行输出。"""
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    text = p.stdout.decode("utf-8", "replace")
    if OUT and not quiet:
        OUT.log("$ " + " ".join(mask(cmd)) + ("    （在 %s 中）" % cwd if cwd else ""))
        OUT.log(text)
    if check and p.returncode != 0:
        tail = " / ".join(l for l in text.strip().splitlines()[-3:])
        raise Fail("%s 失败（退出码 %d）：%s" % (" ".join(mask(cmd[:3])), p.returncode, tail))
    return p.returncode, text


def mask(cmd):
    return [re.sub(r"((?:%s)[A-Z_]*=).*" % "|".join(SECRET_WORDS), r"\1***", c) for c in cmd]


def last_line(text):
    lines = [l for l in text.strip().splitlines() if l.strip()]
    return lines[-1] if lines else ""


def tool(name, *args, check_result=True):
    """执行 tools/ 中的另一个脚本，返回其最后一行。"""
    code, text = run([sys.executable, os.path.join(tooldir(), name)] + list(args), check=False)
    line = last_line(text)
    if check_result and (code != 0 or not line.startswith("RESULT: OK")):
        raise Fail("%s %s：%s" % (name, " ".join(args), line or "退出码 %d" % code))
    return line


def tooldir():
    """已建立 /data/grafana/panels/tools/ 时用其中的脚本（它们按自身位置找面板根目录），否则用本脚本所在目录。"""
    d = os.path.join(P, "tools")
    return d if os.path.isfile(os.path.join(d, "grafana_reload.py")) else TOOLS


def docker_json(*args):
    code, text = run(["docker"] + list(args), check=False, quiet=True)
    if code != 0:
        return None
    return json.loads(text)


def inspect(name):
    d = docker_json("inspect", name)
    return d[0] if d else None


def wait_grafana(limit=120):
    sys.path.insert(0, tooldir())
    from grafana_reload import Grafana, Stop
    g = Grafana()
    t0 = time.time()
    while time.time() - t0 < limit:
        try:
            code, _ = g.call("GET", "/api/health")
            if code == 200:
                return time.time() - t0
        except Stop:
            pass
        time.sleep(0.5)
    raise Fail("Grafana 在 %d 秒内没有就绪；用 docker logs %s 查看原因" % (limit, GRAFANA))


def grafana_api():
    sys.path.insert(0, tooldir())
    from grafana_reload import Grafana
    return Grafana()


# ---------------------------------------------------------------- 记录目录

def record_dir():
    dirs = sorted(d for d in glob.glob(os.path.join(P, "backup", "*-migration")) if os.path.isdir(d))
    if not dirs:
        raise Fail("没有第 0 步的记录：先执行 migrate.py record")
    return dirs[-1]


def load_record(rec):
    path = os.path.join(rec, "record.json")
    if not os.path.isfile(path):
        raise Fail("%s 不存在：第 0 步没有完成，重新执行 migrate.py record" % path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_tsv(path):
    with open(path, encoding="utf-8") as f:
        rows = [l.rstrip("\n").split("\t") for l in f if l.strip()]
    return rows[1:]


def export(rec, name):
    out = os.path.join(rec, name)
    line = tool("grafana_export.py", "--out", out)
    return out, line


def cols(rows, idx):
    return sorted(tuple(r[i] if i < len(r) else "" for i in idx) for r in rows)


def cluster_board(uid, clusters):
    m = re.match(r"^vllm-pd-(prefill|decode)-(.+)$", uid)
    return bool(m and m.group(2) in clusters)


def project_of(cluster):
    return "vllm-test-panel1" if cluster.startswith("test-") else "vllm-panel1"


# ---------------------------------------------------------------- 按记录重建原容器

def docker_run_args(c):
    """由 docker inspect 的结果拼出原容器的 docker run 参数。"""
    img = (docker_json("image", "inspect", c["Image"]) or [{}])[0].get("Config", {})
    cfg, hc = c["Config"], c["HostConfig"]
    args = ["docker", "run", "-d", "--name", c["Name"].lstrip("/")]
    rp = hc.get("RestartPolicy") or {}
    if rp.get("Name") and rp["Name"] != "no":
        args += ["--restart", rp["Name"] + (":%d" % rp["MaximumRetryCount"] if rp["Name"] == "on-failure" and rp.get("MaximumRetryCount") else "")]
    for cport, binds in sorted((hc.get("PortBindings") or {}).items()):
        for b in binds or []:
            args += ["-p", "%s%s:%s" % (b["HostIp"] + ":" if b.get("HostIp") else "", b["HostPort"], cport)]
    base_env = set(img.get("Env") or [])
    for e in cfg.get("Env") or []:
        if e not in base_env:
            args += ["-e", e]
    for m in c.get("Mounts") or []:
        if m["Type"] == "bind":
            src = m["Source"]
        elif m["Type"] == "volume" and not re.fullmatch(r"[0-9a-f]{64}", m.get("Name", "")):
            src = m["Name"]
        else:
            continue
        args += ["-v", "%s:%s%s" % (src, m["Destination"], "" if m.get("RW", True) else ":ro")]
    nets = list((c.get("NetworkSettings") or {}).get("Networks") or {})
    if nets:
        args += ["--network", nets[0]]
    if cfg.get("User") and cfg.get("User") != img.get("User"):
        args += ["--user", cfg["User"]]
    if (cfg.get("Entrypoint") or None) != (img.get("Entrypoint") or None):
        raise Fail("容器 %s 的入口命令与镜像不同，不能按记录自动重建" % c["Name"])
    args.append(cfg["Image"])
    if (cfg.get("Cmd") or None) != (img.get("Cmd") or None):
        args += cfg.get("Cmd") or []
    return args


def restore_container(rec, name):
    path = os.path.join(rec, "inspect-%s.json" % name)
    with open(path, encoding="utf-8") as f:
        c = json.load(f)[0]
    args = docker_run_args(c)
    run(["docker", "rm", "-f", name], check=False)
    run(args)
    with open(os.path.join(rec, "logs", "docker-run-%s.txt" % name), "w", encoding="utf-8") as f:
        f.write(" ".join(mask(args)) + "\n")
    return c


def same_mounts(rec, name):
    with open(os.path.join(rec, "inspect-%s.json" % name), encoding="utf-8") as f:
        old = json.load(f)[0]
    new = inspect(name)
    key = lambda c: sorted((m.get("Name") or m["Source"], m["Destination"]) for m in c.get("Mounts") or [])
    return new is not None and key(old) == key(new) and not (new["Config"].get("Labels") or {}).get("com.docker.compose.project")


# ---------------------------------------------------------------- 第 0 步

def cmd_record():
    global OUT
    existing = sorted(glob.glob(os.path.join(P, "backup", "*-migration")))
    if existing:
        raise Fail("已有第 0 步的记录 %s；要重新记录时先把该目录移到别处" % existing[-1])
    rec = os.path.join(P, "backup", time.strftime("%Y%m%d-%H%M") + "-migration")
    os.makedirs(rec)
    os.chmod(rec, 0o700)
    OUT = Out("record", rec)
    expect = template_clusters()

    OUT.item("docker compose")
    code, text = run(["docker", "compose", "version"], check=False)
    open(os.path.join(rec, "compose-version.txt"), "w").write(text)
    m = re.search(r"version v?(\d+)\.", text)
    if code != 0 or not m:
        OUT.bad("没有 docker compose 命令")
    elif int(m.group(1)) < 2:
        OUT.bad("版本低于 v2：%s" % last_line(text))
    else:
        OUT.res(last_line(text))

    OUT.item("记录全部容器")
    _, text = run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"])
    open(os.path.join(rec, "containers.txt"), "w").write("".join(sorted(text.splitlines(True))))
    names = sorted(l.split("\t")[0] for l in text.splitlines() if l.strip())
    mounts = []
    for n in names:
        c = docker_json("inspect", n)
        with open(os.path.join(rec, "inspect-%s.json" % n), "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False, indent=2)
        mounts.append("%s %s" % (n, " ".join("%s:%s" % (m.get("Source"), m["Destination"]) for m in c[0].get("Mounts") or [])))
    open(os.path.join(rec, "mounts.txt"), "w").write("\n".join(mounts) + "\n")
    OUT.res("%d 个" % len(names))

    OUT.item("预期的容器都在")
    want = [GRAFANA] + [PROM + c for c in sorted(expect)] + ["vllm-pd-clickhouse-glm53-1", "vllm-pd-vector-glm53-1"]
    missing = [n for n in want if n not in names]
    extra = [n for n in names if n.startswith(PROM) and n[len(PROM):] not in expect]
    if missing:
        OUT.bad("缺少容器 %s" % "、".join(missing))
    if extra:
        OUT.bad("容器 %s 不在两个面板一项目的 compose.yaml 中" % "、".join(extra))
    if not missing and not extra:
        OUT.res("Grafana、%d 个 Prometheus、glm53-1 旧面板二的两个容器" % len(expect))
    if GRAFANA not in names:
        raise Fail("没有容器 %s" % GRAFANA, shown=True)

    g = inspect(GRAFANA)
    img = (docker_json("image", "inspect", g["Image"]) or [{}])[0]
    base = set(img.get("Config", {}).get("Env") or [])
    env = [e for e in g["Config"].get("Env") or [] if e not in base]
    restart = g["HostConfig"]["RestartPolicy"]["Name"]
    user = g["Config"].get("User") or "-"
    with open(os.path.join(rec, "grafana-env.txt"), "w", encoding="utf-8") as f:
        f.write("".join(e + "\n" for e in env))
        f.write("# restart=%s user=%s image=%s %s\n" % (restart, user, g["Config"]["Image"], g["Image"]))

    OUT.item("Grafana 版本为 12.4.2")
    _, ver = run(["docker", "exec", GRAFANA, "grafana", "--version"], check=False)
    open(os.path.join(rec, "grafana-version.txt"), "w").write(ver)
    if re.search(r"\b12\.4\.2\b", ver):
        OUT.res(last_line(ver))
    else:
        OUT.bad("实际为 %s；整理只适用于 12.4.2" % (last_line(ver) or "未取得"))

    OUT.item("Grafana 镜像标签仍指向原容器所用的镜像")
    cur = (docker_json("image", "inspect", g["Config"]["Image"]) or [{}])[0].get("Id")
    tagged = (docker_json("image", "inspect", "grafana/grafana:12.4.2") or [{}])[0].get("Id")
    if cur != g["Image"]:
        OUT.bad("%s 现在的镜像 ID 与原容器不同，原镜像已被替换" % g["Config"]["Image"])
    elif tagged and tagged != g["Image"]:
        OUT.bad("本机已有的 grafana/grafana:12.4.2 与原容器的镜像 ID 不同")
    else:
        OUT.res("%s，镜像 ID 相同" % g["Config"]["Image"])

    OUT.item("Grafana 容器的设置都能写进 compose.yaml")
    problems = grafana_problems(env, g)
    for x in problems:
        OUT.bad(x)
    if not problems:
        OUT.res("挂载、端口、网络、数据卷一致；环境变量 %s；重启策略 %s" % (
            "、".join(e.split("=", 1)[0] for e in env) or "无", restart))

    mounts = {m["Destination"]: m for m in g.get("Mounts") or []}
    prov = mounts.get("/etc/grafana/provisioning", {}).get("Source", "")
    dash = mounts.get("/etc/grafana/dashboards", {}).get("Source", "")
    open(os.path.join(rec, "grafana-mounts.txt"), "w").write("PROV=%s\nDASH=%s\n" % (prov, dash))
    _, text = run(["ls", "-laR"] + [d for d in (prov, dash) if d], check=False)
    open(os.path.join(rec, "provisioning-list.txt"), "w").write(text)

    OUT.item("Grafana 预置文件目录中只有原有提供者文件和 pypto-test 看板目录")
    pdash = os.path.join(prov, "dashboards")
    providers = sorted(f for f in os.listdir(pdash)) if prov and os.path.isdir(pdash) else []
    pds = os.path.join(prov, "datasources")
    dsfiles = sorted(os.listdir(pds)) if prov and os.path.isdir(pds) else []
    pypto_files = sorted(f for f in os.listdir(os.path.join(prov, "pypto-test")) if f.endswith(".json")) \
        if prov and os.path.isdir(os.path.join(prov, "pypto-test")) else []
    odd = [f for f in providers if f not in LEGACY_PROVIDERS]
    if not prov:
        OUT.bad("Grafana 没有挂载 /etc/grafana/provisioning")
    elif odd or dsfiles:
        OUT.bad("还有 %s；整理方案未包括" % "、".join(["dashboards/" + f for f in odd] + ["datasources/" + f for f in dsfiles]))
    else:
        OUT.res("提供者文件 %s；pypto-test 看板文件 %d 个" % ("、".join(providers) or "无", len(pypto_files)))

    OUT.item("链接 %s 指向预置文件目录中的 pypto-test" % PYPTO_LINK)
    link = os.readlink(PYPTO_LINK) if os.path.islink(PYPTO_LINK) else ""
    open(os.path.join(rec, "pypto-link.txt"), "w").write(link + "\n")
    if not pypto_files and not link:
        OUT.res("现场没有 pypto-test")
    elif link.rstrip("/") == os.path.join(prov, "pypto-test"):
        OUT.res(link)
    else:
        OUT.bad("链接指向 %s" % (link or "（不存在）"))

    OUT.item("面板一 Prometheus 的端口、配置文件和数据卷")
    clusters = {}
    bad_c = []
    for cl in sorted(expect):
        c = inspect(PROM + cl)
        if not c:
            continue
        port = ((c["HostConfig"].get("PortBindings") or {}).get("9090/tcp") or [{}])[0].get("HostPort", "")
        src, single = "", True
        for m in c.get("Mounts") or []:
            if m["Destination"] == "/etc/prometheus/prometheus.yml":
                src = m["Source"]
            elif m["Destination"] == "/etc/prometheus":
                src, single = m["Source"] + "/prometheus.yml", False
        vol = [m.get("Name") for m in c.get("Mounts") or [] if m["Destination"] == "/prometheus"]
        clusters[cl] = {"project": expect[cl], "port": port, "config": src, "single_file": single,
                        "volume": vol[0] if vol else ""}
        if not port:
            bad_c.append("%s 没有发布 9090 端口" % cl)
        if not src or not os.path.isfile(src) or not os.path.isfile(os.path.join(os.path.dirname(src), "inventory.json")):
            bad_c.append("%s 的 prometheus.yml 或同目录的 inventory.json 不存在" % cl)
        if vol != ["vllm-pd-prometheus-data-" + cl]:
            bad_c.append("%s 的数据卷不是 vllm-pd-prometheus-data-%s" % (cl, cl))
    for x in bad_c:
        OUT.bad(x)
    if not bad_c:
        OUT.res("、".join("%s %s" % (c, v["port"]) for c, v in sorted(clusters.items())))

    OUT.item("旧面板二的告警标记段只在 glm53-1")
    blocks = sorted(f.split("/")[-3] for f in glob.glob("/data/grafana/vllm-pd-grafana-panel1/*/prometheus/prometheus.yml")
                    if re.search(r"BEGIN vllm-timing|^rule_files", open(f, encoding="utf-8", errors="replace").read(), re.M))
    open(os.path.join(rec, "panel2-blocks.txt"), "w").write("".join(b + "\n" for b in blocks))
    other = [b for b in blocks if b not in ("glm53-1", "test-glm53")]
    if other:
        OUT.bad("%s 的 prometheus.yml 中也有标记段" % "、".join(other))
    else:
        OUT.res("glm53-1%s" % ("；test-glm53 的残留在第 3 步重新生成时去掉" if "test-glm53" in blocks else ""))

    _, cron = run(["bash", "-c", "crontab -l 2>&1"], check=False)
    open(os.path.join(rec, "crontab.txt"), "w").write(cron)
    _, dirs = run(["bash", "-c", "ls -d /data/grafana/vllm-pd-grafana-panel2/* /data/clickhouse-* /data/grafana/vllm-timing/* "
                   "/data/grafana/vllm-pd-prometheus-* /data/grafana/tools/* /root/vllm-pd-boards 2>&1"], check=False)
    open(os.path.join(rec, "old-dirs.txt"), "w").write(dirs)
    _, vols = run(["docker", "volume", "ls", "--format", "{{.Name}}"], check=False)
    open(os.path.join(rec, "volumes.txt"), "w").write("".join(sorted(vols.splitlines(True))))

    OUT.item("导出 Grafana 中的全部看板、数据源和文件夹")
    out, line = export(rec, "export")
    OUT.res(line.replace("RESULT: OK。", "").split("，已写入")[0])
    rows = read_tsv(os.path.join(out, "dashboards.tsv"))
    by_uid = {x[0]: x for x in rows}
    dss = json.load(open(os.path.join(out, "datasources.json"), encoding="utf-8"))
    ds_by_uid = {d["uid"]: d for d in dss}

    OUT.item("每个集群的两张看板和数据源都是经接口导入的")
    bad_b = []
    for cl in sorted(clusters):
        for kind in ("prefill", "decode"):
            u = "vllm-pd-%s-%s" % (kind, cl)
            if u not in by_uid:
                bad_b.append("缺少看板 %s" % u)
            elif by_uid[u][2] != "否":
                bad_b.append("看板 %s 已是预置看板（%s）" % (u, by_uid[u][2]))
            elif not by_uid[u][4]:
                bad_b.append("看板 %s 不在文件夹中" % u)
        d = ds_by_uid.get("prometheus-" + cl)
        if not d:
            bad_b.append("缺少数据源 prometheus-%s" % cl)
        elif d.get("readOnly"):
            bad_b.append("数据源 prometheus-%s 已是预置数据源" % cl)
        elif d.get("name") != "Prometheus（%s）" % cl:
            bad_b.append("数据源 prometheus-%s 的名称是 %s" % (cl, d.get("name")))
    for x in bad_b:
        OUT.bad(x)
    if not bad_b:
        OUT.res("看板 %d 张、数据源 %d 个" % (2 * len(clusters), len(clusters)))

    OUT.item("原有提供者提供的看板")
    legacy = [x for x in rows if not cluster_board(x[0], clusters) and x[2].startswith("预置")]
    pypto_boards = [x[0] for x in legacy if x[2].split(":", 1)[1] in pypto_files]
    OUT.res("pypto-test：%s；原有看板：%s" % ("、".join(pypto_boards) or "无",
                                         "、".join(x[0] for x in legacy if x[0] not in pypto_boards) or "无（原看板目录中的文件不移动）"))

    OUT.item("pypto-test 看板用到的数据源")
    used = set()
    for u in pypto_boards:
        used |= datasource_uids(json.load(open(os.path.join(out, "dashboards", u + ".json"), encoding="utf-8")))
    missing = sorted(u for u in used if u not in ds_by_uid)
    api = grafana_api()
    extra = []
    for u in sorted(used & set(ds_by_uid)):
        ds = ds_by_uid[u]
        if ds.get("readOnly"):
            continue
        code, body = api.call("GET", "/api/datasources/uid/%s" % u)
        full = json.loads(body) if code == 200 else ds
        keys = sorted(k for k, v in (full.get("secureJsonFields") or {}).items() if v)
        extra.append({"uid": u, "name": ds["name"], "secure": keys, "def": full})
    if missing:
        OUT.bad("看板引用的数据源 %s 在 Grafana 中不存在" % "、".join(missing))
    else:
        OUT.res("、".join("%s（%s）" % (e["name"], "有口令，第 5 步要填入" if e["secure"] else "无口令") for e in extra)
                or "没有需要接管的数据源")

    if OUT.bad_count:
        raise Fail("第 0 步有 %d 项不通过，见上面以「不通过」开头的行；处理后把 %s 移到别处，再执行本命令" % (OUT.bad_count, rec), shown=True)
    record = {"grafana": {"image": g["Config"]["Image"], "image_id": g["Image"], "env": env, "restart": restart,
                          "user": user, "prov": prov, "dash": dash, "providers": providers,
                          "pypto_files": pypto_files, "pypto_link": link},
              "clusters": clusters, "extra_datasources": extra,
              "legacy_boards": [x[0] for x in legacy],
              "legacy_files": {x[0]: x[2].split(":", 1)[1] for x in legacy}}
    with open(os.path.join(rec, "record.json"), "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 第 1 步

def fill_compose(project, clusters):
    """由整理包中的模板写出项目的 compose.yaml：填端口，删去现场没有的集群。"""
    with open(os.path.join(SOURCE, "projects", project, "compose.yaml"), encoding="utf-8") as f:
        s = f.read()
    have = {c: v for c, v in clusters.items() if v["project"] == project}
    tmpl = re.findall(r"^  prometheus-(\S+):$", s, re.M)
    missing = sorted(set(have) - set(tmpl))
    if missing:
        raise Fail("集群 %s 不在 %s 的 compose.yaml 模板中" % ("、".join(missing), project))
    for c in tmpl:
        if c in have:
            s = s.replace("<%s 的端口>" % c, have[c]["port"])
        else:
            s = re.sub(r"^  prometheus-%s:\n(?:    .*\n)+" % re.escape(c), "", s, flags=re.M)
            s = s.replace("  vllm-pd-prometheus-data-%s: {external: true}\n" % c, "")
    with open(os.path.join(P, "projects", project, "compose.yaml"), "w", encoding="utf-8") as f:
        f.write(s)
    return sorted(have)


def cmd_prepare():
    rec = record_dir()
    global OUT
    OUT = Out("prepare", rec)
    r = load_record(rec)
    if os.path.abspath(SOURCE) == P:
        raise Fail("第 1 步要用整理包中的脚本执行：python3 /root/panels-migration/panels/tools/migrate.py prepare")

    OUT.item("复制整理包内容到 %s，属主改为 root:root" % P)
    run(["cp", "-an", SOURCE + "/.", P + "/"])
    run(["chown", "-R", "root:root", P])
    OUT.res("完成（已有的文件不覆盖）")

    OUT.item("校验并解出面板一 %s 部署包到两个发布目录" % PANEL1_VERSION)
    tar = os.path.join(P, "offline", PANEL1_TAR)
    want = open(tar + ".sha256").read().split()[0]
    got = hashlib.sha256(open(tar, "rb").read()).hexdigest()
    if got != want:
        raise Fail("%s 的 SHA-256 与校验文件不符" % PANEL1_TAR)
    for p in PANEL1_PROJECTS:
        d = os.path.join(P, "releases", p, PANEL1_VERSION)
        os.makedirs(d, exist_ok=True)
        run(["tar", "-xzf", tar, "-C", d, "--strip-components", "1"])
        if not os.path.isfile(os.path.join(d, "prometheus", "gen_prometheus_yml.py")):
            raise Fail("%s 中没有 prometheus/gen_prometheus_yml.py" % d)
    OUT.res("SHA-256 一致；releases/vllm-panel1/%s、releases/vllm-test-panel1/%s" % (PANEL1_VERSION, PANEL1_VERSION))

    OUT.item("由导出的文件夹写 grafana/folders.yaml，与 Grafana 核对")
    shutil.copy(os.path.join(rec, "export", "folders.yaml"), os.path.join(P, "grafana", "folders.yaml"))
    tool("grafana_folders.py", "--check")
    OUT.res("Grafana 中的文件夹与 folders.yaml 一致")

    OUT.item("预置文件目录中的十个链接")
    n = 0
    for p in PROJECTS:
        for k in ("dashboards", "datasources"):
            d = os.path.join(P, "grafana", "provisioning", k)
            os.makedirs(d, exist_ok=True)
            link = os.path.join(d, p + ".yaml")
            if os.path.lexists(link):
                os.remove(link)
            os.symlink(os.path.join(P, "projects", p, "grafana", k + ".yaml"), link)
            n += 1
    OUT.res("%d 个" % n)

    OUT.item("按第 0 步记录的端口填写两个面板一项目的 compose.yaml")
    for p in PANEL1_PROJECTS:
        cl = fill_compose(p, r["clusters"])
        cfg = compose_json(os.path.join(P, "projects", p))
        bad = []
        for c in cl:
            svc = cfg["services"].get("prometheus-" + c, {})
            ports = [str(x.get("published")) for x in svc.get("ports") or []]
            vols = [v.get("source") for v in svc.get("volumes") or [] if v.get("target") == "/prometheus"]
            if svc.get("container_name") != PROM + c or ports != [r["clusters"][c]["port"]] \
                    or vols != ["vllm-pd-prometheus-data-" + c]:
                bad.append(c)
        if bad:
            raise Fail("%s 的 compose.yaml 中 %s 的容器名、端口或数据卷与第 0 步记录不同" % (p, "、".join(bad)))
        OUT.res("%s：%s，容器名、端口、数据卷与原容器相同" % (p, "、".join(cl)))

    OUT.item("端口核对")
    tool("port_check.py")
    OUT.res("各项目声明的端口没有冲突")


# ---------------------------------------------------------------- 第 2 步

def secret_vars(env):
    return [e.split("=", 1)[0] for e in env if any(w in e.split("=", 1)[0] for w in SECRET_WORDS)
            and not e.startswith("GF_SECURITY_ADMIN_PASSWORD=")]


def grafana_problems(env, old):
    """原 Grafana 容器中 compose.yaml 写不进去的设置。"""
    bad = []
    secret = secret_vars(env)
    if secret:
        bad.append("环境变量 %s 含口令，要先确定口令的存放方式" % "、".join(secret))
    dests = sorted(m["Destination"] for m in old.get("Mounts") or [])
    extra = [d for d in dests if d not in ("/var/lib/grafana", "/etc/grafana/provisioning", "/etc/grafana/dashboards")]
    ports = old["HostConfig"].get("PortBindings") or {}
    nets = list(old["NetworkSettings"]["Networks"])
    vol = [m.get("Name") for m in old.get("Mounts") or [] if m["Destination"] == "/var/lib/grafana"]
    if extra:
        bad.append("原容器还挂载了 %s，compose.yaml 中没有" % "、".join(extra))
    if list(ports) != ["3000/tcp"] or sorted({b["HostPort"] for b in ports["3000/tcp"]}) != ["3000"]:
        bad.append("原容器的端口不是 3000:3000")
    if nets != ["vllm-pd-monitor"]:
        bad.append("原容器的网络是 %s，不是 vllm-pd-monitor" % "、".join(nets))
    if vol != ["vllm-pd-grafana-data"]:
        bad.append("原容器的数据卷不是 vllm-pd-grafana-data")
    if (old["Config"].get("Entrypoint") or None) is not None and old["Config"]["Entrypoint"] != ["/run.sh"]:
        bad.append("原容器的入口命令不是镜像自带的")
    return bad


def template_clusters():
    """两个面板一项目 compose.yaml 模板中的集群，即现场应有的集群。"""
    out = {}
    for p in PANEL1_PROJECTS:
        with open(os.path.join(SOURCE, "projects", p, "compose.yaml"), encoding="utf-8") as f:
            for c in re.findall(r"^  prometheus-(\S+):$", f.read(), re.M):
                out[c] = p
    return out


def datasource_uids(obj):
    """看板 JSON 中引用的数据源 UID。"""
    found = set()
    if isinstance(obj, dict):
        ds = obj.get("datasource")
        if isinstance(ds, dict) and ds.get("uid") and not str(ds["uid"]).startswith("$"):
            found.add(ds["uid"])
        for v in obj.values():
            found |= datasource_uids(v)
    elif isinstance(obj, list):
        for v in obj:
            found |= datasource_uids(v)
    return found


def cmd_grafana():
    rec = record_dir()
    global OUT
    OUT = Out("grafana", rec)
    r = load_record(rec)
    gr = r["grafana"]
    gdir = os.path.join(P, "grafana")

    OUT.item("原容器的设置与 compose.yaml 一致")
    problems = grafana_problems(gr["env"], json.load(open(os.path.join(rec, "inspect-%s.json" % GRAFANA), encoding="utf-8"))[0])
    if problems:
        raise Fail("；".join(problems))
    OUT.res("挂载、端口 3000、网络 vllm-pd-monitor、数据卷 vllm-pd-grafana-data 一致，没有口令类环境变量")

    OUT.item("给原镜像加版本标签 grafana/grafana:12.4.2")
    tagged = (docker_json("image", "inspect", "grafana/grafana:12.4.2") or [{}])[0].get("Id")
    if tagged and tagged != gr["image_id"]:
        raise Fail("本机已有的 grafana/grafana:12.4.2 与原容器的镜像 ID 不同")
    if not tagged:
        cur = (docker_json("image", "inspect", gr["image"]) or [{}])[0].get("Id")
        if cur != gr["image_id"]:
            raise Fail("%s 现在的镜像 ID 与原容器的不同：原容器所用的镜像已被替换" % gr["image"])
        run(["docker", "tag", gr["image"], "grafana/grafana:12.4.2"])
    OUT.res("镜像 ID 与原容器相同")

    OUT.item("复制原预置文件目录和看板目录到 grafana/provisioning/ 和 grafana/legacy-dashboards/")
    os.makedirs(os.path.join(gdir, "legacy-dashboards"), exist_ok=True)
    run(["cp", "-a", gr["prov"] + "/.", os.path.join(gdir, "provisioning") + "/"])
    if gr["dash"]:
        run(["cp", "-a", gr["dash"] + "/.", os.path.join(gdir, "legacy-dashboards") + "/"])
    OUT.res("完成；原目录不变")

    OUT.item("按第 0 步的记录写 grafana/compose.yaml 的环境变量、重启策略和用户")
    path = os.path.join(gdir, "compose.yaml")
    s = open(path, encoding="utf-8").read()
    env = [e for e in gr["env"] if not e.startswith("GF_SECURITY_ADMIN_PASSWORD=")]
    block = "".join("      - %s\n" % json.dumps(e, ensure_ascii=False) for e in env) or "      []\n"
    s = re.sub(r"(    environment:[^\n]*\n)(?:      .*\n)*", lambda m: m.group(1) + block, s, count=1)
    s = re.sub(r"^    restart: \S+", "    restart: %s" % gr["restart"], s, count=1, flags=re.M)
    s = re.sub(r"^    user: .*\n", "", s, flags=re.M)
    if gr["user"] not in ("-", "472"):
        s = s.replace("    container_name: %s\n" % GRAFANA, "    container_name: %s\n    user: \"%s\"\n" % (GRAFANA, gr["user"]))
    open(path, "w", encoding="utf-8").write(s)
    svc = compose_json(gdir)["services"]["grafana"]
    want_env = dict(e.split("=", 1) for e in env)
    bad = []
    if svc.get("container_name") != GRAFANA:
        bad.append("容器名")
    if [str(x.get("published")) for x in svc.get("ports") or []] != ["3000"]:
        bad.append("端口")
    if (svc.get("environment") or {}) != want_env:
        bad.append("环境变量")
    if svc.get("restart") != gr["restart"]:
        bad.append("重启策略")
    if sorted(v.get("target") for v in svc.get("volumes") or []) != sorted(
            ["/var/lib/grafana", "/etc/grafana/provisioning", "/etc/grafana/dashboards", P + "/projects"]):
        bad.append("挂载")
    if bad:
        raise Fail("compose.yaml 的%s与原容器不同" % "、".join(bad))
    OUT.res("容器名、端口、环境变量 %d 个（不含 GF_SECURITY_ADMIN_PASSWORD）、重启策略、挂载与原容器相同" % len(env))

    OUT.item("删除原容器，由 docker compose 重建")
    t0 = time.time()
    run(["docker", "rm", "-f", GRAFANA])
    run(["docker", "compose", "up", "-d"], cwd=gdir)
    wait_grafana()
    OUT.res("Grafana 就绪，中断 %.1f 秒" % (time.time() - t0))

    link_from = gr["pypto_link"]
    if link_from:
        OUT.item("链接 %s 改指向 grafana/provisioning/ 中的副本" % PYPTO_LINK)
        if not link_from.startswith(gr["prov"] + "/"):
            raise Fail("原链接指向 %s，不在原预置文件目录中，需要人工处理" % link_from)
        target = os.path.join(gdir, "provisioning", link_from[len(gr["prov"]) + 1:])
        run(["ln", "-sfn", target, PYPTO_LINK])
        OUT.res("指向 %s" % target)

    OUT.item("重新加载，导出，与第 0 步比较")
    tool("grafana_reload.py")
    check_same_as_record(rec, "export-after-grafana", (0, 2, 4), datasources=True)


def compose_json(d):
    _, text = run(["docker", "compose", "config", "--format", "json"], cwd=d)
    return json.loads(text[text.index("{"):])


def counts(exp):
    folders = json.load(open(os.path.join(exp, "folders.json"), encoding="utf-8"))
    return (len(folders), len(read_tsv(os.path.join(exp, "dashboards.tsv"))), len(read_tsv(os.path.join(exp, "datasources.tsv"))))


def same_counts(rec, out):
    a, b = counts(os.path.join(rec, "export")), counts(out)
    if a != b:
        raise Fail("导出的数量与第 0 步不同：第 0 步文件夹 %d 个、看板 %d 张、数据源 %d 个，现在 %d、%d、%d" % (a + b))
    return "文件夹 %d 个、看板 %d 张、数据源 %d 个，与第 0 步相同" % b


def check_same_as_record(rec, name, idx, datasources=False, only=None):
    out, line = export(rec, name)
    base = read_tsv(os.path.join(rec, "export", "dashboards.tsv"))
    now = read_tsv(os.path.join(out, "dashboards.tsv"))
    if only is not None:
        base, now = [x for x in base if only(x[0])], [x for x in now if only(x[0])]
    diff = sorted(set(cols(base, idx)) ^ set(cols(now, idx)))
    msg = [same_counts(rec, out)]
    if diff:
        raise Fail("看板与第 0 步不同：%s；完整内容见 %s/dashboards.tsv" % ("、".join(d[0] for d in diff[:6]), out))
    msg.append("看板与第 0 步相同")
    if datasources:
        b = read_tsv(os.path.join(rec, "export", "datasources.tsv"))
        n = read_tsv(os.path.join(out, "datasources.tsv"))
        if cols(b, (0, 1, 3)) != cols(n, (0, 1, 3)):
            raise Fail("数据源与第 0 步不同；完整内容见 %s/datasources.tsv" % out)
        msg.append("数据源与第 0 步相同")
    OUT.res("；".join(msg))
    return out


def cmd_grafana_rollback():
    rec = record_dir()
    global OUT
    OUT = Out("grafana-rollback", rec)
    r = load_record(rec)
    OUT.item("停止由 compose 管理的 Grafana（数据卷保留）")
    t0 = time.time()
    run(["docker", "compose", "down"], cwd=os.path.join(P, "grafana"))
    OUT.res("完成")
    OUT.item("按第 0 步的记录重建原容器")
    restore_container(rec, GRAFANA)
    wait_grafana()
    if not same_mounts(rec, GRAFANA):
        raise Fail("重建的容器挂载与第 0 步的记录不同")
    OUT.res("Grafana 就绪，中断 %.1f 秒；挂载与第 0 步相同；docker run 参数见 logs/docker-run-%s.txt" % (time.time() - t0, GRAFANA))
    if r["grafana"]["pypto_link"]:
        OUT.item("链接 %s 改回原指向" % PYPTO_LINK)
        run(["ln", "-sfn", r["grafana"]["pypto_link"], PYPTO_LINK])
        OUT.res("指向 %s" % r["grafana"]["pypto_link"])
    OUT.item("导出，与第 0 步比较")
    check_same_as_record(rec, "export-after-grafana-rollback", (0, 2, 4), datasources=True)


# ---------------------------------------------------------------- 第 3 步

def kv_lines(d):
    return "".join("%s=%s\n" % kv for kv in d.items())


def cmd_panel1(only):
    rec = record_dir()
    global OUT
    OUT = Out("panel1", rec)
    r = load_record(rec)
    clusters = r["clusters"]
    projects = [only] if only else [p for p in PANEL1_PROJECTS if any(v["project"] == p for v in clusters.values())]
    mine = {c: v for c, v in clusters.items() if v["project"] in projects}
    if not mine:
        raise Fail("第 0 步的记录中没有 %s 的集群" % "、".join(projects))
    rows = read_tsv(os.path.join(rec, "export", "dashboards.tsv"))
    by_uid = {x[0]: x for x in rows}

    OUT.item("集群看板在第 0 步都是经接口导入的")
    prov = [x[0] for x in rows if cluster_board(x[0], mine) and x[2] != "否"]
    if prov:
        raise Fail("集群看板 %s 已是预置看板：先做第 5 步，再做本步" % "、".join(prov))
    OUT.res("%d 张都是经接口导入的" % sum(cluster_board(x[0], mine) for x in rows))

    OUT.item("按现有名称写 cluster.env，复制原清单 inventory.json")
    shown = []
    for c, v in sorted(mine.items()):
        d = os.path.join(P, "projects", v["project"], "clusters", c)
        os.makedirs(d, exist_ok=True)
        fu = by_uid.get("vllm-pd-prefill-" + c, ["", "", "", "", ""])[4]
        if not fu:
            raise Fail("导出中没有看板 vllm-pd-prefill-%s 或它不在文件夹中" % c)
        # the display name is the 「（…）」 at the end of the existing titles: arrange_boards.py may have replaced
        # the cluster name there with the display name of boards_layout.txt
        names = set()
        for uid in ("vllm-pd-prefill-" + c, "vllm-pd-decode-" + c):
            m = re.search(r"（([^（）]+)）$", by_uid.get(uid, ["", ""])[1])
            if not m:
                raise Fail("看板 %s 的标题不以「（名称）」结尾，无法确定显示名称" % uid)
            names.add(m.group(1))
        if len(names) != 1:
            raise Fail("集群 %s 的两张看板标题结尾的名称不同：%s" % (c, "、".join(sorted(names))))
        name = names.pop()
        if name != c:
            shown.append("%s 显示为 %s" % (c, name))
        open(os.path.join(d, "cluster.env"), "w", encoding="utf-8").write(kv_lines({
            "DISPLAY_NAME": name, "FOLDER_UID": fu, "BOARD_UID_P": "vllm-pd-prefill-" + c,
            "BOARD_UID_D": "vllm-pd-decode-" + c, "DATASOURCE_NAME": "Prometheus（%s）" % c,
            "DATASOURCE_UID": "prometheus-" + c, "PROMETHEUS_CONTAINER": PROM + c}))
        shutil.copy(os.path.join(os.path.dirname(v["config"]), "inventory.json"), os.path.join(d, "inventory.json"))
    OUT.res("%d 个集群：%s；显示名称取自现有看板标题%s" % (
        len(mine), "、".join(sorted(mine)), "（%s）" % "，".join(shown) if shown else "，均与集群名相同"))

    OUT.item("生成看板、抓取配置和预置文件")
    for p in projects:
        tool("panel1_render.py", p, "--check", check_result=False)
        tool("panel1_render.py", p, check_result=False)
    OUT.res("完成，输出见日志")

    OUT.item("与第 0 步导出的看板和原有的 prometheus.yml 比较")
    block = re.compile(r"^# BEGIN vllm-timing.*?^# END vllm-timing[^\n]*\n", re.S | re.M)
    strip = lambda s: [l for l in block.sub("", s).splitlines() if not l.startswith("#")]
    diff = []
    nb = 0
    for c, v in sorted(mine.items()):
        d = os.path.join(P, "projects", v["project"], "clusters", c)
        for f in sorted(glob.glob(os.path.join(d, "boards", "*.json"))):
            a = json.load(open(f, encoding="utf-8"))
            b = json.load(open(os.path.join(rec, "export", "dashboards", os.path.basename(f)), encoding="utf-8"))
            for x in (a, b):
                x.pop("id", None)
                x.pop("version", None)
            nb += 1
            if a != b:
                diff.append("看板 %s（%s）" % (os.path.basename(f), ",".join(k for k in set(a) | set(b) if a.get(k) != b.get(k))))
        new = open(os.path.join(d, "prometheus", "prometheus.yml"), encoding="utf-8").read()
        old = open(v["config"], encoding="utf-8").read()
        if strip(new) != strip(old):
            diff.append("抓取配置 %s（与 %s 比较）" % (c, v["config"]))
    if diff:
        raise Fail("与现有的不同：%s。title 不同为显示名称不符，templating 不同多为数据源名称或 UID 不符；"
                   "查明原因前不要继续" % "；".join(diff))
    OUT.res("看板 %d 张相同；抓取配置 %d 个相同（旧面板二的标记段和注释行不比较）" % (nb, len(mine)))

    OUT.item("重新加载：看板和数据源以相同 UID 改由文件管理")
    tool("grafana_reload.py")
    time.sleep(WAIT_RELOAD)
    out, line = export(rec, "export-after-panel1")
    now = {x[0]: x for x in read_tsv(os.path.join(out, "dashboards.tsv"))}
    ds = {x[0]: x for x in read_tsv(os.path.join(out, "datasources.tsv"))}
    bad = [u for u in by_uid if cluster_board(u, mine) and (u not in now or not now[u][2].startswith("预置")
                                                             or now[u][4] != by_uid[u][4])]
    bad += ["prometheus-" + c for c in mine if ds.get("prometheus-" + c, ["", "", "", ""])[3] != "预置"]
    if bad:
        raise Fail("没有接管或文件夹变了：%s；见 %s" % ("、".join(bad), out))
    OUT.res("集群看板 %d 张、数据源 %d 个为预置，文件夹不变；%s" % (
        sum(cluster_board(u, mine) for u in by_uid), len(mine), same_counts(rec, out)))

    OUT.item("逐个集群删除原 Prometheus 容器，由 docker compose 重建（数据卷不变）")
    for c, v in sorted(mine.items()):
        pdir = os.path.join(P, "projects", v["project"])
        c0 = inspect(PROM + c)
        if c0 and (c0["Config"].get("Labels") or {}).get("com.docker.compose.project") == v["project"]:
            run(["docker", "compose", "up", "-d", "prometheus-" + c], cwd=pdir)
            continue
        run(["docker", "rm", "-f", PROM + c], check=False)
        run(["docker", "compose", "up", "-d", "prometheus-" + c], cwd=pdir)
    time.sleep(20)
    down = [c for c in mine if not (inspect(PROM + c) or {}).get("State", {}).get("Running")]
    if down:
        raise Fail("Prometheus 没有运行：%s；用 docker logs %s<集群> 查看" % ("、".join(down), PROM))
    OUT.res("%d 个运行中" % len(mine))

    OUT.item("端口核对，生成结果与文件一致")
    tool("port_check.py")
    OUT.res("各项目声明的端口没有冲突")
    for p in projects:
        line = tool("panel1_render.py", p, "--check", check_result=False)
        if line != "RESULT: 没有差异":
            raise Fail("panel1_render.py %s --check：%s" % (p, line))
    OUT.res("panel1_render.py --check：%s 没有差异" % "、".join(projects))


def cmd_panel1_rollback(project):
    rec = record_dir()
    global OUT
    OUT = Out("panel1-rollback", rec)
    r = load_record(rec)
    mine = {c: v for c, v in r["clusters"].items() if v["project"] == project}
    if not mine:
        raise Fail("第 0 步的记录中没有 %s 的集群" % project)
    pdir = os.path.join(P, "projects", project)

    OUT.item("集群目录移到 backup/，重新生成：该项目的看板和数据源随重新加载删除")
    b = os.path.join(P, "backup", time.strftime("%Y%m%d-%H%M%S") + "-rollback-" + project)
    os.makedirs(b)
    for c in mine:
        if os.path.isdir(os.path.join(pdir, "clusters", c)):
            shutil.move(os.path.join(pdir, "clusters", c), b)
    tool("panel1_render.py", project, check_result=False)
    tool("grafana_reload.py")
    time.sleep(WAIT_RELOAD)
    with open(os.path.join(pdir, "grafana", "dashboards.yaml"), "w") as f:
        f.write("apiVersion: 1\nproviders: []\n")
    with open(os.path.join(pdir, "grafana", "datasources.yaml"), "w") as f:
        f.write("apiVersion: 1\ndatasources: []\n")
    os.chmod(os.path.join(pdir, "grafana", "datasources.yaml"), 0o640)
    tool("grafana_reload.py")
    OUT.res("集群目录在 %s" % b)

    OUT.item("用第 0 步导出的文件经接口导入数据源和看板")
    api = grafana_api()
    exp = os.path.join(rec, "export")
    dss = {d["uid"]: d for d in json.load(open(os.path.join(exp, "datasources.json"), encoding="utf-8"))}
    folder = {x[0]: x[4] for x in read_tsv(os.path.join(exp, "dashboards.tsv"))}
    n = 0
    for c in sorted(mine):
        d = dss["prometheus-" + c]
        code, body = api.call("POST", "/api/datasources",
                              {k: d[k] for k in ("name", "uid", "type", "access", "url", "isDefault", "jsonData") if k in d})
        if code != 200:
            raise Fail("导入数据源 prometheus-%s：%d %s" % (c, code, body[:200]))
        for kind in ("prefill", "decode"):
            uid = "vllm-pd-%s-%s" % (kind, c)
            dash = json.load(open(os.path.join(exp, "dashboards", uid + ".json"), encoding="utf-8"))
            dash.pop("id", None)
            code, body = api.call("POST", "/api/dashboards/db", {"dashboard": dash, "folderUid": folder[uid], "overwrite": True})
            if code != 200:
                raise Fail("导入看板 %s：%d %s" % (uid, code, body[:200]))
            n += 1
    OUT.res("数据源 %d 个、看板 %d 张" % (len(mine), n))

    OUT.item("按第 0 步的记录重建原 Prometheus 容器")
    for c in sorted(mine):
        restore_container(rec, PROM + c)
    time.sleep(5)
    bad = [c for c in mine if not same_mounts(rec, PROM + c) or not inspect(PROM + c)["State"]["Running"]]
    if bad:
        raise Fail("容器与第 0 步的记录不同或没有运行：%s" % "、".join(bad))
    OUT.res("%d 个运行中，挂载与第 0 步相同" % len(mine))

    OUT.item("导出，与第 0 步比较")
    out = check_same_as_record(rec, "export-after-panel1-rollback-" + project, (0, 2, 4),
                               only=lambda u: cluster_board(u, mine))
    ds = {x[0]: x for x in read_tsv(os.path.join(out, "datasources.tsv"))}
    bad = [c for c in mine if ds.get("prometheus-" + c, ["", "", "", "缺少"])[3] != "否"]
    if bad:
        raise Fail("数据源没有回到经接口导入的状态：%s" % "、".join("prometheus-" + c for c in bad))
    OUT.res("数据源 %d 个回到经接口导入的状态" % len(mine))


# ---------------------------------------------------------------- 第 4 步

def cmd_old_tools():
    rec = record_dir()
    global OUT
    OUT = Out("old-tools", rec)
    OUT.item("没有定时执行 panel1_cluster.sh、panel1_upgrade.py、arrange_boards.py 的任务")
    _, cron = run(["bash", "-c", "crontab -l 2>/dev/null"], check=False)
    hits = [l for l in cron.splitlines() if re.search(r"panel1_cluster|panel1_upgrade|arrange_boards", l)]
    for h in hits:
        OUT.bad("有定时任务使用旧工具：" + h)
    if hits:
        raise Fail("有 %d 个定时任务使用旧工具：用 crontab -e 删除后再执行本命令" % len(hits), shown=True)
    OUT.res("没有使用旧工具的定时任务")


# ---------------------------------------------------------------- 第 5 步

def yq(s):
    return json.dumps(s, ensure_ascii=False)


def board_folder(rec, uids):
    rows = {x[0]: x for x in read_tsv(os.path.join(rec, "export", "dashboards.tsv"))}
    fu = sorted({rows[u][4] for u in uids if u in rows})
    if len(fu) != 1:
        raise Fail("看板 %s 不在同一个文件夹中，需要人工处理" % "、".join(uids))
    folders = {f["uid"]: f for f in json.load(open(os.path.join(rec, "export", "folders.json"), encoding="utf-8"))}
    return fu[0], folders[fu[0]]["title"]


def datasource_entries(path):
    """数据源预置文件中的条目：{"datasources": [{name, uid}], "deleteDatasources": [{name, uid}]}；读不懂时返回 None。"""
    out = {"datasources": [], "deleteDatasources": []}
    sec, item, col = None, None, None
    for raw in open(path, encoding="utf-8").read().splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.match(r"^(\w+):\s*(.*)$", line)
        if m:
            sec = m.group(1)
            if sec == "apiVersion" or (sec in out and m.group(2) in ("", "[]")):
                continue
            return None
        if sec not in out:
            return None
        m = re.match(r"^(\s*)-\s+(\w+):\s*(.*)$", line)
        if m:
            item, col = {}, len(m.group(1)) + 2
            out[sec].append(item)
            key, val = m.group(2), m.group(3)
        else:
            m = re.match(r"^(\s*)(\w+):\s*(.*)$", line)
            if not m or item is None or len(m.group(1)) != col:
                continue
            key, val = m.group(2), m.group(3)
        if key in ("name", "uid"):
            item[key] = val.strip().strip("\"'")
    return out


def datasources_yaml(extra):
    lines = ["# 同事在网页上添加的数据源，由 migrate.py legacy 按第 0 步的导出写出；名称和 UID 与原来相同", "apiVersion: 1"]
    if not extra:
        return "\n".join(lines + ["datasources: []"]) + "\n"
    lines.append("datasources:")
    for e in extra:
        d = e["def"]
        lines.append("  - name: %s" % yq(d["name"]))
        lines.append("    uid: %s" % yq(d["uid"]))
        lines.append("    type: %s" % yq(d["type"]))
        for k in ("access", "url", "database", "user", "basicAuth", "basicAuthUser", "isDefault"):
            if d.get(k) not in (None, ""):
                lines.append("    %s: %s" % (k, yq(d[k])))
        if d.get("jsonData"):
            lines.append("    jsonData: %s" % json.dumps(d["jsonData"], ensure_ascii=False))
        if e["secure"]:
            lines.append("    secureJsonData:")
            for k in e["secure"]:
                lines.append("      %s: \"<口令>\"" % k)
        lines.append("    editable: false")
    return "\n".join(lines) + "\n"


def cmd_legacy():
    rec = record_dir()
    global OUT
    OUT = Out("legacy", rec)
    r = load_record(rec)
    gr = r["grafana"]
    gdir = os.path.join(P, "grafana")
    other = os.path.join(P, "projects", "other-panel1")
    pv = os.path.join(gdir, "provisioning", "dashboards")
    saved = os.path.join(rec, "legacy-providers")
    pypto_boards = [u for u in r["legacy_boards"] if r["legacy_files"][u] in gr["pypto_files"]]
    legacy_boards = [u for u in r["legacy_boards"] if u not in pypto_boards]

    OUT.item("写 other-panel1 的数据源文件（同事添加的数据源）")
    dsf = os.path.join(other, "grafana", "datasources.yaml")
    cur = open(dsf, encoding="utf-8").read() if os.path.isfile(dsf) else ""
    if not cur.startswith("# 同事在网页上添加的数据源"):
        open(dsf, "w", encoding="utf-8").write(datasources_yaml(r["extra_datasources"]))
        cur = open(dsf, encoding="utf-8").read()
    os.chmod(dsf, 0o640)
    os.chown(dsf, 0, 0)
    if "<口令>" in cur:
        raise Fail("数据源有口令：在 %s 中把 <口令> 换成实际口令，再执行本命令；其他内容尚未改动" % dsf)
    OUT.res("%d 个：%s" % (len(r["extra_datasources"]), "、".join(e["name"] for e in r["extra_datasources"]) or "无"))

    OUT.item("原有提供者文件 %s 移到记录目录，重新加载，它们的看板随之删除" % "、".join(LEGACY_PROVIDERS))
    others = [f for f in os.listdir(pv) if not os.path.islink(os.path.join(pv, f)) and f not in LEGACY_PROVIDERS]
    if others:
        raise Fail("grafana/provisioning/dashboards/ 中还有 %s，整理方案未包括，需要人工处理" % "、".join(others))
    os.makedirs(saved, exist_ok=True)
    moved = [f for f in LEGACY_PROVIDERS if os.path.exists(os.path.join(pv, f))]
    for f in moved:
        shutil.move(os.path.join(pv, f), os.path.join(saved, f))
    tool("grafana_reload.py", "--only", "dashboards")
    time.sleep(WAIT_RELOAD)
    out, _ = export(rec, "export-during-legacy")
    left = [x[0] for x in read_tsv(os.path.join(out, "dashboards.tsv")) if x[0] in r["legacy_boards"]]
    if left:
        raise Fail("重新加载后这些看板仍在：%s" % "、".join(left))
    OUT.res("已移走 %s；看板 %s 已删除" % ("、".join(moved) or "（此前已移走）", "、".join(r["legacy_boards"]) or "无"))

    OUT.item("看板文件移到 other-panel1，写 other-panel1 的提供者文件")
    os.makedirs(os.path.join(other, "pypto-test"), exist_ok=True)
    src = os.path.join(gdir, "provisioning", "pypto-test")
    if os.path.isdir(src):
        for f in glob.glob(os.path.join(src, "*.json")):
            shutil.move(f, os.path.join(other, "pypto-test", os.path.basename(f)))
    providers = []
    if pypto_boards:
        fu, ft = board_folder(rec, pypto_boards)
        providers.append(("other-panel1-pypto-test", ft, fu, os.path.join(other, "pypto-test")))
    if legacy_boards:
        os.makedirs(os.path.join(other, "legacy-dashboards"), exist_ok=True)
        for f in glob.glob(os.path.join(gdir, "legacy-dashboards", "*.json")):
            shutil.move(f, os.path.join(other, "legacy-dashboards", os.path.basename(f)))
        fu, ft = board_folder(rec, legacy_boards)
        providers.append(("other-panel1-legacy", ft, fu, os.path.join(other, "legacy-dashboards")))
    y = ["# other-panel1 的看板提供者，由 migrate.py legacy 写出", "apiVersion: 1"]
    if providers:
        y.append("providers:")
        for name, ft, fu, path in providers:
            y += ["  - name: %s" % name, "    type: file", "    folder: %s" % yq(ft), "    folderUid: %s" % yq(fu),
                  "    allowUiUpdates: false", "    updateIntervalSeconds: 10", "    options:", "      path: %s" % path]
    else:
        y.append("providers: []")
    open(os.path.join(other, "grafana", "dashboards.yaml"), "w", encoding="utf-8").write("\n".join(y) + "\n")
    OUT.res("提供者 %s；原看板目录%s" % ("、".join(p[0] for p in providers) or "无",
                                    "中的文件已移走" if legacy_boards else "没有提供看板，其中的文件留在 grafana/legacy-dashboards/"))

    OUT.item("重新加载，链接 %s 改指向 other-panel1" % PYPTO_LINK)
    tool("grafana_reload.py")
    time.sleep(WAIT_RELOAD)
    if gr["pypto_link"]:
        run(["ln", "-sfn", os.path.join(other, "pypto-test"), PYPTO_LINK])
    if os.path.isdir(src) and not os.listdir(src):
        os.rmdir(src)
    OUT.res("指向 %s" % (os.readlink(PYPTO_LINK) if os.path.islink(PYPTO_LINK) else "（第 0 步没有该链接）"))

    OUT.item("导出，与第 0 步比较")
    out = check_same_as_record(rec, "export-after-legacy", (0, 3))
    now = {x[0]: x for x in read_tsv(os.path.join(out, "dashboards.tsv"))}
    ds = {x[0]: x for x in read_tsv(os.path.join(out, "datasources.tsv"))}
    bad = [u for u in r["legacy_boards"] if not now.get(u, ["", "", ""])[2].startswith("预置")]
    bad += [e["uid"] for e in r["extra_datasources"] if ds.get(e["uid"], ["", "", "", ""])[3] != "预置"]
    if bad:
        raise Fail("没有改由文件管理：%s" % "、".join(bad))
    OUT.res("原有看板和 pypto-test 看板为预置，同事添加的数据源为预置")

    OUT.item("grafana/provisioning/datasources/ 中原有的数据源文件：内容已由各项目提供或已无作用的，移到记录目录")
    pds = os.path.join(gdir, "provisioning", "datasources")
    stray = sorted(f for f in os.listdir(pds) if not os.path.islink(os.path.join(pds, f)))
    if not stray:
        OUT.res("没有")
    else:
        mine_uids, mine_names = set(), set()
        for f in os.listdir(pds):
            if os.path.islink(os.path.join(pds, f)) and os.path.isfile(os.path.join(pds, f)):
                e = datasource_entries(os.path.join(pds, f)) or {"datasources": []}
                mine_uids |= {x.get("uid") for x in e["datasources"] if x.get("uid")}
                mine_names |= {x.get("name") for x in e["datasources"] if x.get("name")}
        base = read_tsv(os.path.join(rec, "export", "datasources.tsv"))
        cur = read_tsv(os.path.join(out, "datasources.tsv"))
        present = {x[0] for x in base + cur} | {x[1] for x in base + cur if len(x) > 1}
        why = []
        for f in stray:
            e = datasource_entries(os.path.join(pds, f))
            if e is None:
                raise Fail("datasources/%s 的内容无法识别，需要人工处理；其他内容尚未改动" % f)
            own = [x.get("uid") or x.get("name") for x in e["datasources"]
                   if not (x.get("uid") in mine_uids or (not x.get("uid") and x.get("name") in mine_names))]
            live = [x.get("uid") or x.get("name") for x in e["deleteDatasources"]
                    if x.get("uid") in present or x.get("name") in present]
            if own or live:
                raise Fail("datasources/%s %s，需要人工处理；其他内容尚未改动" % (f, "；".join(
                    (["提供的数据源 %s 不由任何项目提供" % "、".join(own)] if own else [])
                    + (["要删除的数据源 %s 目前存在" % "、".join(live)] if live else []))))
            why.append("%s（%s）" % (f, "；".join(
                (["提供的 %s 已由项目文件提供" % "、".join(x.get("uid") or x.get("name") for x in e["datasources"])]
                 if e["datasources"] else [])
                + (["删除的 %s 第 0 步已不存在" % "、".join(x.get("uid") or x.get("name") for x in e["deleteDatasources"])]
                   if e["deleteDatasources"] else [])) or "没有条目"))
        dsaved = os.path.join(saved, "datasources")
        os.makedirs(dsaved, exist_ok=True)
        for f in stray:
            shutil.move(os.path.join(pds, f), os.path.join(dsaved, f))
        tool("grafana_reload.py", "--only", "datasources")
        time.sleep(WAIT_RELOAD)
        out2, _ = export(rec, "export-after-legacy-datasources")
        now = read_tsv(os.path.join(out2, "datasources.tsv"))
        if cols(now, (0, 1, 2, 3, 4)) != cols(cur, (0, 1, 2, 3, 4)) or cols(now, (0, 1, 2, 4)) != cols(base, (0, 1, 2, 4)):
            for f in stray:
                shutil.move(os.path.join(dsaved, f), os.path.join(pds, f))
            tool("grafana_reload.py", "--only", "datasources")
            raise Fail("移走后数据源有变化，已放回并重新加载；需要人工处理；完整内容见 %s/datasources.tsv" % out2)
        OUT.res("已移到 %s：%s；数据源导出与移走前相同，与第 0 步相同" % (dsaved, "，".join(why)))

    OUT.item("文件夹、端口和预置文件目录核对")
    tool("grafana_folders.py", "--check")
    OUT.res("Grafana 中的文件夹与 folders.yaml 一致")
    tool("port_check.py")
    OUT.res("各项目声明的端口没有冲突")
    regular = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(gdir, "provisioning"))
               for f in fs if not os.path.islink(os.path.join(dp, f))]
    if regular:
        raise Fail("grafana/provisioning/ 中除链接外还有 %s" % "、".join(regular))
    OUT.res("grafana/provisioning/ 中只有五个项目的十个链接")


def cmd_legacy_rollback():
    rec = record_dir()
    global OUT
    OUT = Out("legacy-rollback", rec)
    r = load_record(rec)
    gdir = os.path.join(P, "grafana")
    other = os.path.join(P, "projects", "other-panel1")
    saved = os.path.join(rec, "legacy-providers")

    OUT.item("清空 other-panel1 的提供者文件，重新加载，其中的看板随之删除")
    open(os.path.join(other, "grafana", "dashboards.yaml"), "w").write("apiVersion: 1\nproviders: []\n")
    tool("grafana_reload.py", "--only", "dashboards")
    time.sleep(WAIT_RELOAD)
    OUT.res("完成")

    OUT.item("看板文件和原有提供者文件放回原处，重新加载")
    src = os.path.join(gdir, "provisioning", "pypto-test")
    os.makedirs(src, exist_ok=True)
    for f in glob.glob(os.path.join(other, "pypto-test", "*.json")):
        shutil.move(f, os.path.join(src, os.path.basename(f)))
    for f in glob.glob(os.path.join(other, "legacy-dashboards", "*.json")):
        shutil.move(f, os.path.join(gdir, "legacy-dashboards", os.path.basename(f)))
    back = []
    for f in LEGACY_PROVIDERS:
        if os.path.exists(os.path.join(saved, f)):
            shutil.move(os.path.join(saved, f), os.path.join(gdir, "provisioning", "dashboards", f))
            back.append(f)
    dsaved = os.path.join(saved, "datasources")
    for f in sorted(os.listdir(dsaved)) if os.path.isdir(dsaved) else []:
        shutil.move(os.path.join(dsaved, f), os.path.join(gdir, "provisioning", "datasources", f))
        back.append("datasources/" + f)
    tool("grafana_reload.py")
    time.sleep(WAIT_RELOAD)
    OUT.res("放回 %s" % ("、".join(back) or "无"))

    if r["grafana"]["pypto_link"]:
        OUT.item("链接 %s 改回 grafana/provisioning/pypto-test" % PYPTO_LINK)
        run(["ln", "-sfn", src, PYPTO_LINK])
        OUT.res("指向 %s" % src)

    OUT.item("导出，与第 0 步比较原有看板和 pypto-test 看板")
    keep = set(r["legacy_boards"])
    check_same_as_record(rec, "export-after-legacy-rollback", (0, 2, 3), only=lambda u: u in keep)
    OUT.res("同事添加的数据源保留在 other-panel1 的数据源文件中，照常可用")


# ---------------------------------------------------------------- 入口

def main():
    args = sys.argv[1:]
    cmds = {"record": cmd_record, "prepare": cmd_prepare, "grafana": cmd_grafana,
            "grafana-rollback": cmd_grafana_rollback, "old-tools": cmd_old_tools,
            "legacy": cmd_legacy, "legacy-rollback": cmd_legacy_rollback}
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if os.geteuid() != 0:
        print("RESULT: FAIL：要以 root 执行")
        return 1
    try:
        if args[0] == "panel1":
            if len(args) > 2 or (len(args) == 2 and args[1] not in PANEL1_PROJECTS):
                raise Fail("用法：migrate.py panel1 [vllm-panel1|vllm-test-panel1]")
            cmd_panel1(args[1] if len(args) == 2 else None)
        elif args[0] == "panel1-rollback":
            if len(args) != 2 or args[1] not in PANEL1_PROJECTS:
                raise Fail("用法：migrate.py panel1-rollback vllm-panel1|vllm-test-panel1")
            cmd_panel1_rollback(args[1])
        elif args[0] in cmds and len(args) == 1:
            cmds[args[0]]()
        else:
            raise Fail("未知的子命令：%s；migrate.py --help 列出全部子命令" % " ".join(args))
    except Fail as e:
        if OUT:
            if not e.shown:
                OUT.bad(str(e))
            print("详细输出：%s" % OUT.path)
        print("RESULT: FAIL：%s" % (OUT.cur + "不通过" if OUT and not e.shown else e))
        return 1
    except Exception as e:  # 意外错误也给出一行结论
        if OUT:
            import traceback
            OUT.log(traceback.format_exc())
            OUT.bad("%s: %s" % (type(e).__name__, e))
            print("详细输出：%s" % OUT.path)
        print("RESULT: FAIL：%s: %s" % (type(e).__name__, e))
        return 1
    print("详细输出：%s" % OUT.path)
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
