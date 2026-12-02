#!/usr/bin/env python3
"""生成面板一项目的文件：每个集群的 prometheus.yml 和两张看板，以及项目的两个预置文件。

用法：
  panel1_render.py <项目>                      生成本项目全部集群
  panel1_render.py <项目> --cluster <集群>      只生成一个集群（项目的两个预置文件仍按全部集群重写）
  panel1_render.py <项目> --check [--cluster <集群>]
                                               只显示差异，不写文件；并列出版本与 .env 不一致的集群
<项目> 为 vllm-panel1 或 vllm-test-panel1。

读取（<根目录> 为本脚本上一级目录，监控机上为 /data/grafana/panels）：
  projects/<项目>/.env                          PANEL1_VERSION
  releases/<项目>/<PANEL1_VERSION>/             看板模板 grafana/dashboards/vllm-pd-{prefill,decode}.json
                                               和 prometheus/gen_prometheus_yml.py
  grafana/folders.yaml                          文件夹名称（提供者中的 folder）
  projects/<项目>/clusters/<集群>/cluster.env    DISPLAY_NAME、FOLDER_UID、BOARD_UID_P、BOARD_UID_D、
                                               DATASOURCE_NAME、DATASOURCE_UID、PROMETHEUS_CONTAINER
  projects/<项目>/clusters/<集群>/inventory.json 机器清单
写出：
  clusters/<集群>/prometheus/prometheus.yml     第一行写明生成所用的版本；原文件中面板二的标记段原样保留
  clusters/<集群>/boards/<看板 UID>.json        两张看板；该目录中其他 .json 文件删除
  projects/<项目>/grafana/dashboards.yaml       看板提供者，每个集群一条
  projects/<项目>/grafana/datasources.yaml      数据源，每个集群一个；原文件中有、现在没有集群的数据源
                                               移到 deleteDatasources 下
每个文件打印一行（新建、改动、未变；--check 时为「将新建」「将改动」等并附差异），最后一行是下一步要执行的命令。
"""
import argparse
import difflib
import importlib.util
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECTS = ("vllm-panel1", "vllm-test-panel1")
CLUSTER_KEYS = ("DISPLAY_NAME", "FOLDER_UID", "BOARD_UID_P", "BOARD_UID_D", "DATASOURCE_NAME", "DATASOURCE_UID",
                "PROMETHEUS_CONTAINER")
TEMPLATES = (("BOARD_UID_P", "vllm-pd-prefill.json"), ("BOARD_UID_D", "vllm-pd-decode.json"))
HEADER = "# 由 panel1_render.py 按面板一 %s 生成；改清单，不改本文件"
HEADER_RE = re.compile(r"^# 由 panel1_render\.py 按面板一 (\S+) 生成")
# 旧面板二写在 prometheus.yml 中的标记段（# BEGIN vllm-timing … (面板二 …) 到 # END …），生成时原样保留
PANEL2_BLOCK = re.compile(r"^# BEGIN vllm-timing (?:rules )?\(面板二[^)\n]*\)\n.*?^# END vllm-timing (?:rules )?\(面板二[^)\n]*\)\n",
                          re.S | re.M)
TOP_RULE_FILES = re.compile(r"^rule_files:[ \t]*\n(?:[ \t]+.*\n|[ \t]*\n)*", re.M)


class Stop(Exception):
    pass


def read_env(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for no, raw in enumerate(f, 1):
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if "=" not in line:
                raise Stop("%s 第 %d 行不是 KEY=VALUE：%s" % (path, no, raw.strip()))
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            out[k.strip()] = v
    return out


def folder_titles():
    path = os.path.join(ROOT, "grafana", "folders.yaml")
    if not os.path.isfile(path):
        raise Stop("找不到 %s" % path)
    titles = {}
    item = re.compile(r"^\s*-\s*\{(.*)\}\s*$")
    with open(path, encoding="utf-8") as f:
        for raw in f:
            m = item.match(raw.split("#", 1)[0])
            if not m:
                continue
            d = {}
            for part in m.group(1).split(","):
                if ":" in part:
                    k, v = part.split(":", 1)
                    d[k.strip()] = v.strip().strip("\"'")
            if d.get("uid"):
                titles[d["uid"]] = d.get("title", "")
    return titles


def load_generator(release):
    path = os.path.join(release, "prometheus", "gen_prometheus_yml.py")
    spec = importlib.util.spec_from_file_location("gen_prometheus_yml_%d" % abs(hash(release)), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def regex_of(name):
    return "/^%s$/" % re.sub(r"([\\^$.|?*+()\[\]{}/])", r"\\\1", name)


def board(template, c, uid_key):
    with open(template, encoding="utf-8") as f:
        d = json.load(f)
    d["uid"] = c[uid_key]
    d["title"] = "%s（%s）" % (d["title"], c["DISPLAY_NAME"])
    found = 0
    for v in d.get("templating", {}).get("list", []):
        if v.get("type") == "datasource":
            v["regex"] = regex_of(c["DATASOURCE_NAME"])
            v["current"] = {"text": c["DATASOURCE_NAME"], "value": c["DATASOURCE_UID"]}
            found += 1
    if found != 1:
        raise Stop("%s 中应有 1 个 datasource 变量，实际 %d 个" % (template, found))
    d.pop("id", None)
    d.pop("version", None)
    return json.dumps(d, ensure_ascii=False, indent=2) + "\n"


def keep_panel2_blocks(old, new):
    blocks = list(PANEL2_BLOCK.finditer(old))
    rest = PANEL2_BLOCK.sub("", old)
    extra = TOP_RULE_FILES.search(rest)
    if not blocks and not extra:
        return new, 0
    before, after = [], []
    for m in blocks:
        head = PANEL2_BLOCK.sub("", old[:m.start()])
        (after if re.search(r"^scrape_configs:[ \t]*\n\Z", head, re.M) else before).append(m.group(0))
    if extra and not TOP_RULE_FILES.search(new):
        before.insert(0, extra.group(0))
    text = re.sub(r"^scrape_configs:[ \t]*\n", lambda m: "".join(before) + m.group(0) + "".join(after), new,
                  count=1, flags=re.M)
    return text, len(blocks)


def prometheus_yml(gen, inv, version, old):
    body = gen.render(inv, gen.build(inv))
    lines = body.split("\n")
    if lines and lines[0].startswith("# Generated by"):
        lines = lines[1:]
    text = HEADER % version + "\n" + "\n".join(lines)
    if old is not None:
        text, _ = keep_panel2_blocks(old, text)
    return text


def yq(s):
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def dashboards_yaml(project, clusters, titles):
    out = ["# 由 panel1_render.py 生成；不手改。每个集群一条看板提供者", "apiVersion: 1", "providers:"]
    for name, c in clusters:
        out += ["  - name: %s-%s" % (project, name),
                "    type: file",
                "    folder: %s" % yq(titles[c["FOLDER_UID"]]),
                "    folderUid: %s" % c["FOLDER_UID"],
                "    allowUiUpdates: false",
                "    updateIntervalSeconds: 10",
                "    options:",
                "      path: %s" % os.path.join(ROOT, "projects", project, "clusters", name, "boards")]
    if not clusters:
        out[-1] = "providers: []"
    return "\n".join(out) + "\n"


def old_datasources(path):
    """上次生成的 datasources.yaml 中的数据源名称和 deleteDatasources 中的名称。"""
    live, deleted, section = [], [], None
    if not os.path.isfile(path):
        return live, deleted
    with open(path, encoding="utf-8") as f:
        for raw in f:
            if raw.startswith("datasources:"):
                section = live
            elif raw.startswith("deleteDatasources:"):
                section = deleted
            elif raw[:1] not in (" ", "\n", "#", ""):
                section = None
            m = re.match(r'^  - (?:\{)?name: (?:"((?:[^"\\]|\\.)*)"|([^,}\n]+))', raw)
            if m and section is not None:
                section.append((m.group(1) if m.group(1) is not None else m.group(2)).strip().replace('\\"', '"'))
    return live, deleted


def datasources_yaml(clusters, intervals, old_path):
    names = [c["DATASOURCE_NAME"] for _, c in clusters]
    live, deleted = old_datasources(old_path)
    gone = [n for n in deleted + live if n not in names]
    gone = [n for i, n in enumerate(gone) if n not in gone[:i]]
    out = ["# 由 panel1_render.py 生成；不手改。每个集群一个数据源", "apiVersion: 1", "datasources:"]
    for name, c in clusters:
        out += ["  - name: %s" % yq(c["DATASOURCE_NAME"]),
                "    uid: %s" % c["DATASOURCE_UID"],
                "    type: prometheus",
                "    access: proxy",
                "    url: http://%s:9090" % c["PROMETHEUS_CONTAINER"],
                "    isDefault: false",
                "    editable: false",
                "    jsonData: {timeInterval: %s, httpMethod: POST, prometheusType: Prometheus}" % intervals[name]]
    if not clusters:
        out[-1] = "datasources: []"
    if gone:
        out.append("deleteDatasources:")
        out += ["  - {name: %s, orgId: 1}" % yq(n) for n in gone]
    else:
        out.append("deleteDatasources: []")
    return "\n".join(out) + "\n"


def read_text(path):
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def write_in_place(path, text):
    """文件已存在时在原文件上改写（同一 inode），挂载单个文件的容器也能读到新内容。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "r+" if os.path.exists(path) else "w"
    with open(path, mode, encoding="utf-8") as f:
        if mode == "r+":
            f.seek(0)
        f.write(text)
        f.truncate()


def show_diff(path, old, new, limit=40):
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "现有", "生成", lineterm="", n=1))
    for line in diff[2:2 + limit]:
        print("    " + line)
    if len(diff) - 2 > limit:
        print("    …（共 %d 行差异，只显示前 %d 行）" % (len(diff) - 2, limit))


def main():
    ap = argparse.ArgumentParser(description="生成面板一项目的 prometheus.yml、看板和两个预置文件。")
    ap.add_argument("project", choices=PROJECTS)
    ap.add_argument("--cluster", help="只生成这一个集群")
    ap.add_argument("--check", action="store_true", help="只显示差异，不写文件；并列出版本与 .env 不一致的集群")
    args = ap.parse_args()
    pdir = os.path.join(ROOT, "projects", args.project)
    try:
        env_path = os.path.join(pdir, ".env")
        if not os.path.isfile(env_path):
            raise Stop("找不到 %s" % env_path)
        version = read_env(env_path).get("PANEL1_VERSION", "")
        if not version:
            raise Stop("%s 中没有 PANEL1_VERSION" % env_path)
        release = os.path.join(ROOT, "releases", args.project, version)
        for need in ["grafana/dashboards/" + t for _, t in TEMPLATES] + ["prometheus/gen_prometheus_yml.py"]:
            if not os.path.isfile(os.path.join(release, need)):
                raise Stop("发布目录 %s 中没有 %s（部署包是否解到了这个目录、是否多了一层目录？）" % (release, need))
        gen = load_generator(release)
        titles = folder_titles()

        cdir = os.path.join(pdir, "clusters")
        names = sorted(n for n in (os.listdir(cdir) if os.path.isdir(cdir) else [])
                       if os.path.isfile(os.path.join(cdir, n, "cluster.env")))
        if args.cluster and args.cluster not in names:
            raise Stop("没有集群 %s：找不到 %s" % (args.cluster, os.path.join(cdir, args.cluster, "cluster.env")))
        clusters, intervals, invs = [], {}, {}
        for n in names:
            c = read_env(os.path.join(cdir, n, "cluster.env"))
            miss = [k for k in CLUSTER_KEYS if not c.get(k) or "<" in c[k]]
            if miss:
                raise Stop("集群 %s 的 cluster.env 缺少或未填：%s" % (n, "、".join(miss)))
            if c["FOLDER_UID"] not in titles:
                raise Stop("集群 %s 的 FOLDER_UID %s 不在 grafana/folders.yaml 中" % (n, c["FOLDER_UID"]))
            inv_path = os.path.join(cdir, n, "inventory.json")
            if not os.path.isfile(inv_path):
                raise Stop("集群 %s 没有 inventory.json" % n)
            with open(inv_path, encoding="utf-8") as f:
                invs[n] = json.load(f)
            intervals[n] = invs[n].get("scrape_interval", "15s")
            clusters.append((n, c))
        seen = {}
        for n, c in clusters:
            for k in ("BOARD_UID_P", "BOARD_UID_D", "DATASOURCE_UID", "DATASOURCE_NAME", "PROMETHEUS_CONTAINER"):
                if (k, c[k]) in seen:
                    raise Stop("集群 %s 与 %s 的 %s 相同：%s" % (n, seen[(k, c[k])], k, c[k]))
                seen[(k, c[k])] = n

        files = []  # (路径, 新内容)；新内容为 None 表示删除
        yml_changed = []
        for n, c in clusters:
            if args.cluster and n != args.cluster:
                continue
            ypath = os.path.join(cdir, n, "prometheus", "prometheus.yml")
            old = read_text(ypath)
            text = prometheus_yml(gen, invs[n], version, old)
            files.append((ypath, text))
            if old != text:
                yml_changed.append(n)
            bdir = os.path.join(cdir, n, "boards")
            wanted = set()
            for key, tmpl in TEMPLATES:
                bpath = os.path.join(bdir, "%s.json" % c[key])
                wanted.add(os.path.basename(bpath))
                files.append((bpath, board(os.path.join(release, "grafana", "dashboards", tmpl), c, key)))
            if os.path.isdir(bdir):
                for fn in sorted(os.listdir(bdir)):
                    if fn.endswith(".json") and fn not in wanted:
                        files.append((os.path.join(bdir, fn), None))
        gdir = os.path.join(pdir, "grafana")
        files.append((os.path.join(gdir, "dashboards.yaml"), dashboards_yaml(args.project, clusters, titles)))
        dpath = os.path.join(gdir, "datasources.yaml")
        files.append((dpath, datasources_yaml(clusters, intervals, dpath)))

        changed = 0
        for path, new in files:
            old = read_text(path)
            rel = os.path.relpath(path, pdir)
            if new is None:
                state = "删除"
            elif old is None:
                state = "新建"
            elif old == new:
                state = "未变"
            else:
                state = "改动"
            if state != "未变":
                changed += 1
            print("%s%s\t%s" % ("将" if args.check and state != "未变" else "", state, rel))
            if args.check:
                if state == "改动":
                    show_diff(path, old, new)
                continue
            if state == "删除":
                os.remove(path)
            elif state != "未变":
                if path.endswith("datasources.yaml"):
                    write_in_place(path, new)
                    try:
                        os.chmod(path, 0o640)
                    except OSError:
                        pass
                else:
                    write_in_place(path, new)

        if args.check:
            stale = []
            for n, _ in clusters:
                first = (read_text(os.path.join(cdir, n, "prometheus", "prometheus.yml")) or "").split("\n", 1)[0]
                m = HEADER_RE.match(first)
                got = m.group(1) if m else ("尚未生成" if not first else "无版本行")
                if got != version:
                    stale.append("%s（%s）" % (n, got))
            print("版本与 .env（%s）不一致的集群：%s" % (version, "、".join(stale) if stale else "无"))
            print("RESULT: %s" % ("将有 %d 个文件变化；不带 --check 再执行一次即写入" % changed if changed else "没有差异"))
            return 0
        steps = []
        if changed:
            steps.append("tools/grafana_reload.py")
        if yml_changed:
            svc = " ".join("prometheus-%s" % n for n in yml_changed)
            steps.append("在 %s 中执行 docker compose kill -s SIGHUP %s" % (pdir, svc))
        print("下一步：%s" % ("；".join(steps) if steps else "无（文件都未变）"))
        return 0
    except Stop as e:
        print("错误：%s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
