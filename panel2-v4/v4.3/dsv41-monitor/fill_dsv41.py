#!/usr/bin/env python3
"""面板二 dsv41-flash-1 至 dsv41-flash-5 监控端配置：填写口令、加入数据源，回退时生成删除数据源的数据源文件。
放在材料目录 /root/panel2-dsv41-monitor/，以 root 执行。

  python3 -I fill_dsv41.py fill <项目目录> <集群>
      为一个集群生成 ClickHouse 的管理员、写入、只读三个口令（各 24 个字母和数字），填入集群目录的四个文件
      （clickhouse.env、grafana.env、clickhouse/server.env、clickhouse/initdb/02-users.sql，权限 600；注释行中的占位符
      不填）；在项目的 grafana/datasources.yaml 中 deleteDatasources 一行之前加入该集群的数据源一项（只读口令取自
      clickhouse.env），文件权限 640、属主 root:root。不改 .env、grafana/dashboards.yaml 和 ingest.json。
      然后核对：该集群的文件没有未填写的占位符；数据源文件去掉 dsv41 各项后与备份逐字节相同（glm53 各项未改）；
      docker compose config 通过。再次执行时已填好的部分不改。
  python3 -I fill_dsv41.py rollback-datasources <项目目录>
      回退用：把备份的数据源文件写到项目的 grafana/datasources.yaml，其中 deleteDatasources 一行换成删除五个 dsv41
      数据源；glm53 各项与备份相同。随后由 tools/grafana_reload.py 让 Grafana 删除这五个数据源。

<项目目录> 为 /data/grafana/panels/projects/vllm-panel2，备份目录为其上两级的 backup/v4.3-dsv41-monitor/。
每个文件一行「已填写」或「未改（已填好）」，每项核对一行「通过」或「不通过：原因」，最后一行为 RESULT。
口令不在命令行和屏幕上出现。标准库，Python 3.6 及以上。
"""
import os
import re
import secrets
import string
import subprocess
import sys

CLUSTERS = ("dsv41-flash-1", "dsv41-flash-2", "dsv41-flash-3", "dsv41-flash-4", "dsv41-flash-5")
BACKUP = "v4.3-dsv41-monitor"
KEYS = ("CH_ADMIN_PASSWORD", "CH_WRITER_PASSWORD", "CH_READER_PASSWORD")
PW_FILES = ("clickhouse.env", "grafana.env", "clickhouse/server.env", "clickhouse/initdb/02-users.sql")
DELETE_LINE = "deleteDatasources: []"
DS_TEMPLATE = """  - name: vllm-panel2-clickhouse-{c}
    uid: vllm-panel2-clickhouse-{c}
    type: grafana-clickhouse-datasource
    access: proxy
    editable: false
    jsonData: {{host: vllm-panel2-clickhouse-{c}, port: 8123, protocol: http, username: vllm_reader, defaultDatabase: vllm_pd}}
    secureJsonData: {{password: "{{CH_READER_PASSWORD}}"}}
"""


def ds_entry(cluster):
    """The data-source entry of a cluster, with the reader password still a placeholder."""
    return DS_TEMPLATE.format(c=cluster)


def ds_name(cluster):
    return "vllm-panel2-clickhouse-%s" % cluster


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text, mode):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(tmp, mode)
    if os.geteuid() == 0:
        os.chown(tmp, 0, 0)
    os.replace(tmp, path)


def is_comment(line):
    return line.lstrip().startswith(("--", "#"))


def fill_pw(text, pw):
    return "".join(x if is_comment(x) else re.sub(r"\{(%s)\}" % "|".join(KEYS), lambda m: pw[m.group(1)], x)
                   for x in text.splitlines(True))


def ds_span(text, cluster):
    """(start, end) of the cluster's entry in the data-source file, or None."""
    m = re.search(r"^  - name: %s\n.*?(?=^  - name:|^\S)" % re.escape(ds_name(cluster)), text, re.S | re.M)
    return (m.start(), m.end()) if m else None


def without_dsv41(text):
    for c in CLUSTERS:
        s = ds_span(text, c)
        if s:
            text = text[:s[0]] + text[s[1]:]
    return text


def env_value(path, key):
    for x in read(path).splitlines():
        if x.startswith(key + "="):
            return x.split("=", 1)[1].strip()
    return ""


def placeholders(text):
    return [i for i, x in enumerate(text.splitlines(), 1) if not is_comment(x) and ("<" in x or "{CH_" in x)]


def paths(prj):
    prj = os.path.abspath(prj)
    root = os.path.dirname(os.path.dirname(prj))
    return prj, os.path.join(prj, "grafana", "datasources.yaml"), os.path.join(root, "backup", BACKUP, "grafana", "datasources.yaml")


def cmd_fill(prj, cluster):
    prj, ds_file, ds_backup = paths(prj)
    cdir = os.path.join(prj, "clusters", cluster)
    missing = [p for p in [ds_file, ds_backup] + [os.path.join(cdir, n) for n in PW_FILES] if not os.path.isfile(p)]
    if missing:
        print("不通过：没有这些文件：%s" % "、".join(missing))
        print("RESULT: 不通过（缺文件）")
        return 1
    bad = 0
    # the four cluster files: passwords over the placeholders only
    pw = {k: "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(24)) for k in KEYS}
    for n in PW_FILES:
        path = os.path.join(cdir, n)
        old = read(path)
        new = fill_pw(old, pw)
        write(path, new, 0o600)
        print("%s：%s（口令，权限 600）" % ("已填写" if new != old else "未改（已填好）", path))
    reader = env_value(os.path.join(cdir, "clickhouse.env"), "CH_READER_PASSWORD")
    # the data source: inserted before deleteDatasources, or its placeholder filled
    old = read(ds_file)
    span = ds_span(old, cluster)
    if span is None:
        i = old.find("\n" + DELETE_LINE.split(":")[0] + ":")
        if i < 0:
            print("不通过：%s 中没有 deleteDatasources 一行，无法加入数据源" % ds_file)
            print("RESULT: 不通过（1 项）")
            return 1
        new = old[:i + 1] + ds_entry(cluster).replace("{CH_READER_PASSWORD}", reader) + old[i + 1:]
    else:
        a, b = span
        new = old[:a] + old[a:b].replace("{CH_READER_PASSWORD}", reader) + old[b:]
    write(ds_file, new, 0o640)
    print("%s：%s（数据源 %s，权限 640，属主 root:root）" % ("已填写" if new != old else "未改（已填好）", ds_file, ds_name(cluster)))
    # checks
    left = []
    for n in PW_FILES:
        left += ["%s 第 %d 行" % (os.path.join(cdir, n), i) for i in placeholders(read(os.path.join(cdir, n)))]
    text = read(ds_file)
    a, b = ds_span(text, cluster)
    left += ["%s 中 %s 一项" % (ds_file, ds_name(cluster)) for _ in placeholders(text[a:b])[:1]]
    if left or not reader:
        bad += 1
        print("不通过：还有未填写的占位符：%s" % "、".join(left or ["clickhouse.env 中没有只读口令"]))
    else:
        print("通过    %s 的四个文件和数据源一项没有未填写的占位符" % cluster)
    if without_dsv41(text) == read(ds_backup):
        print("通过    数据源文件去掉 dsv41 各项后与备份逐字节相同（glm53 各项未改）")
    else:
        bad += 1
        print("不通过：数据源文件去掉 dsv41 各项后与备份 %s 不同：停止，执行回退" % ds_backup)
    try:
        r = subprocess.run(["docker", "compose", "-f", os.path.join(prj, "compose.yaml"), "config", "--quiet"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        msg, rc = r.stdout.decode("utf-8", "replace").strip(), r.returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        msg, rc = str(e), 1
    if rc == 0 and not msg:
        print("通过    docker compose config：compose.yaml 与 .env 有效")
    else:
        bad += 1
        print("不通过：docker compose config：%s" % (msg.splitlines() or ["退出码 %d" % rc])[-1][:200])
    print("RESULT: %s" % ("OK" if not bad else "不通过（%d 项）" % bad))
    return 0 if not bad else 1


def cmd_rollback(prj):
    prj, ds_file, ds_backup = paths(prj)
    if not os.path.isfile(ds_backup):
        print("不通过：没有备份 %s" % ds_backup)
        print("RESULT: 不通过（缺文件）")
        return 1
    old = read(ds_backup)
    lines = old.splitlines(True)
    idx = [i for i, x in enumerate(lines) if x.rstrip("\n") == DELETE_LINE]
    if len(idx) != 1:
        print("不通过：备份 %s 中应有一行 %s" % (ds_backup, DELETE_LINE))
        print("RESULT: 不通过（1 项）")
        return 1
    lines[idx[0]] = "deleteDatasources:\n" + "".join("  - {name: %s, orgId: 1}\n" % ds_name(c) for c in CLUSTERS)
    write(ds_file, "".join(lines), 0o640)
    print("已写入：%s（备份的数据源文件，deleteDatasources 为五个 dsv41 数据源；权限 640，属主 root:root）" % ds_file)
    print("RESULT: OK")
    return 0


def main():
    a = sys.argv[1:]
    if len(a) == 3 and a[0] == "fill" and a[2] in CLUSTERS:
        return cmd_fill(a[1], a[2])
    if len(a) == 2 and a[0] == "rollback-datasources":
        return cmd_rollback(a[1])
    print(__doc__.split("\n\n")[1] if len(a) else __doc__)
    print("<集群> 为 %s 之一" % "、".join(CLUSTERS))
    return 2


if __name__ == "__main__":
    sys.exit(main())
