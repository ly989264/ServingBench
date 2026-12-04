#!/usr/bin/env python3
"""Fills the values of a new panel-two cluster into the project's files, once, after the files were copied in.

    python3 -I fill_cluster.py <项目目录> <集群> --proxy <proxy 所在机器的地址>

  .env                              PANEL2_VERSION (this release's VERSION), CLICKHOUSE_IMAGE, PYTHON_IMAGE; other lines
                                    (PORT_BASES) kept
  clusters/<集群>/ingest.json       fetcher_url http://<proxy 所在机器的地址>:9300
  grafana/dashboards.yaml           in the provider <项目>-<集群> only, the placeholder <名称 文件夹的 UID>: the uid of
                                    that folder in <项目目录>/../../grafana/folders.yaml
  passwords                         {CH_ADMIN_PASSWORD}, {CH_WRITER_PASSWORD}, {CH_READER_PASSWORD}: 24 random letters and
                                    digits each, the same value in every file, never in comment lines (-- or #, whose
                                    placeholders stay); the four cluster files (clickhouse.env, grafana.env,
                                    clickhouse/server.env, clickhouse/initdb/02-users.sql) mode 600; in the project's
                                    grafana/datasources.yaml the data source <项目>-clickhouse-<集群> only, mode 640 and,
                                    as root, owner root:root
A project may hold several clusters: the two grafana/ files have one block per cluster, and a run fills only its own
cluster's block, so each cluster gets its own passwords. Then every filled file (in the two grafana/ files, the
cluster's block) is checked for a remaining < or {CH_, and `docker compose config --quiet` checks the project's
compose.yaml with the filled .env. One line per file, a 通过 or 不通过 line per check, the last line RESULT.
Running it again changes nothing that is already filled (passwords are written only over the placeholders).
Standard library only.
"""
import json
import os
import re
import secrets
import string
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CLICKHOUSE_IMAGE = "clickhouse/clickhouse-server:26.8.36.3"
PYTHON_IMAGE = "python:3.12.16-slim"
FETCHER_PORT = 9300
KEYS = ("CH_ADMIN_PASSWORD", "CH_WRITER_PASSWORD", "CH_READER_PASSWORD")
PW_FILES = ("clickhouse.env", "grafana.env", "clickhouse/server.env", "clickhouse/initdb/02-users.sql")


def is_comment(line):
    """A comment line of the .sql and .env files: its placeholders are never filled, so no password is written there."""
    return line.lstrip().startswith(("--", "#"))


def fill_pw(text, pw):
    return "".join(x if is_comment(x) else re.sub(r"\{(%s)\}" % "|".join(KEYS), lambda m: pw[m.group(1)], x)
                   for x in text.splitlines(True))


def write(path, text, mode=None):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode if mode is not None else os.stat(path).st_mode & 0o777)
    os.replace(tmp, path)


def block(text, name):
    """(start, end) of the list item '- name: <name>' in a provisioning file, up to the next item or top-level key."""
    start, pos = None, 0
    for ln in text.splitlines(True):
        if start is None and re.match(r"^\s*- name:\s*%s\s*$" % re.escape(name), ln):
            start = pos
        elif start is not None and (re.match(r"^\s*- ", ln) or re.match(r"^\S", ln)):
            return start, pos
        pos += len(ln)
    return (start, pos) if start is not None else None


def main():
    a = sys.argv[1:]
    if len(a) != 4 or a[2] != "--proxy":
        print(__doc__.split("\n\n")[1])
        return 2
    prj, cluster, proxy = os.path.abspath(a[0]), a[1], a[3]
    names = {"boards": "%s-%s" % (os.path.basename(prj), cluster), "ds": "%s-clickhouse-%s" % (os.path.basename(prj), cluster)}
    if not re.match(r"^[A-Za-z0-9.-]+$", proxy) or "<" in proxy:
        print("--proxy 应为地址，例如 10.1.0.21：%s" % proxy)
        return 2
    cdir = os.path.join(prj, "clusters", cluster)
    files = {"env": os.path.join(prj, ".env"), "ingest": os.path.join(cdir, "ingest.json"),
             "boards": os.path.join(prj, "grafana", "dashboards.yaml"),
             "ds": os.path.join(prj, "grafana", "datasources.yaml"),
             "folders": os.path.join(prj, "..", "..", "grafana", "folders.yaml")}
    pw_files = [os.path.join(cdir, f) for f in PW_FILES]
    missing = [p for p in list(files.values()) + pw_files + [os.path.join(HERE, "..", "VERSION")] if not os.path.isfile(p)]
    if missing:
        print("没有这些文件：%s" % "、".join(os.path.normpath(p) for p in missing))
        print("RESULT: 不通过（缺文件）")
        return 1
    bad = 0

    # .env
    version = open(os.path.join(HERE, "..", "VERSION"), encoding="utf-8").read().strip()
    want = {"PANEL2_VERSION": version, "CLICKHOUSE_IMAGE": CLICKHOUSE_IMAGE, "PYTHON_IMAGE": PYTHON_IMAGE}
    old = open(files["env"], encoding="utf-8").read()
    keep = [x for x in old.splitlines() if x.split("=", 1)[0].strip() not in want]
    new = "\n".join(keep + ["%s=%s" % kv for kv in want.items()]) + "\n"
    if new != old:
        write(files["env"], new)
    print("%s：%s" % ("已填写" if new != old else "未改（已填好）", files["env"]) + "（%s）" % "，".join("%s=%s" % kv for kv in want.items()))

    # ingest.json
    old = open(files["ingest"], encoding="utf-8").read()
    doc = json.loads(old)
    doc["fetcher_url"] = "http://%s:%d" % (proxy, FETCHER_PORT)
    new = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
    if new != old:
        write(files["ingest"], new)
    print("%s：%s（fetcher_url %s）" % ("已填写" if new != old else "未改（已填好）", files["ingest"], doc["fetcher_url"]))

    # the cluster's blocks in the two grafana/ files
    span = {}
    for k in ("boards", "ds"):
        span[k] = block(open(files[k], encoding="utf-8").read(), names[k])
        if span[k] is None:
            print("不通过：%s 中没有 %s 一项" % (files[k], names[k]))
            bad += 1
    if bad:
        print("RESULT: 不通过（%d 项）" % bad)
        return 1

    # folder uid
    old = open(files["boards"], encoding="utf-8").read()
    m = re.search(r"<(.+?) 文件夹的 UID>", old[span["boards"][0]:span["boards"][1]])
    if m:
        title = m.group(1)
        fy = open(files["folders"], encoding="utf-8").read()
        f = re.search(r"\{\s*uid:\s*([^,}\s]+)\s*,\s*title:\s*%s\s*[,}]" % re.escape(title), fy)
        if not f:
            print("不通过：%s 中没有文件夹 %s：先在其中加上这个文件夹，执行 tools/grafana_folders.py" % (os.path.normpath(files["folders"]), title))
            bad += 1
        else:
            a0, a1 = span["boards"]
            write(files["boards"], old[:a0] + old[a0:a1].replace(m.group(0), f.group(1)) + old[a1:])
            print("已填写：%s（%s：文件夹 %s 的 UID %s）" % (files["boards"], names["boards"], title, f.group(1)))
    else:
        print("未改（已填好）：%s（%s）" % (files["boards"], names["boards"]))

    # passwords
    pw = {k: "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(24)) for k in KEYS}
    for path, mode in [(p, 0o600) for p in pw_files] + [(files["ds"], 0o640)]:
        old = open(path, encoding="utf-8").read()
        a0, a1 = block(old, names["ds"]) if path == files["ds"] else (0, len(old))
        new = old[:a0] + fill_pw(old[a0:a1], pw) + old[a1:]
        write(path, new, mode) if new != old else os.chmod(path, mode)
        if path == files["ds"] and os.geteuid() == 0:
            os.chown(path, 0, 0)
        print("%s：%s%s（口令，权限 %o）" % ("已填写" if new != old else "未改（已填好）", path,
                                       "（%s）" % names["ds"] if path == files["ds"] else "", mode))

    # check
    for path in [files["env"], files["ingest"], files["boards"], files["ds"]] + pw_files:
        text = open(path, encoding="utf-8").read()
        k = "boards" if path == files["boards"] else "ds" if path == files["ds"] else None
        a0, a1 = block(text, names[k]) if k else (0, len(text))
        first = text[:a0].count("\n") + 1
        for i, line in enumerate(text[a0:a1].splitlines(), first):
            if is_comment(line):
                continue
            body = line.split("#", 1)[0] if not path.endswith(".json") else line
            if "<" in body or "{CH_" in body:
                print("不通过：%s 第 %d 行还有占位符：%s" % (path, i, line.strip()[:120]))
                bad += 1
    if not bad:
        print("通过    各文件（两个 grafana/ 文件中 %s 的一段）没有未填写的占位符" % cluster)
    try:
        r = subprocess.run(["docker", "compose", "-f", os.path.join(prj, "compose.yaml"), "config", "--quiet"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        msg, rc = r.stdout.decode("utf-8", "replace").strip(), r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        msg, rc = str(e), 1
    if rc == 0 and not msg:
        print("通过    docker compose config：compose.yaml 与 .env 有效")
    else:
        print("不通过：docker compose config：%s" % (msg.splitlines() or ["退出码 %d" % rc])[-1][:200])
        bad += 1
    print("RESULT: %s" % ("OK" if not bad else "不通过（%d 项）" % bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
