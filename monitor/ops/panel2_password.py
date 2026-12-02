#!/usr/bin/env python3
"""更换面板二一个集群的 ClickHouse 口令，或按备份还原。

用法（root）：
  python3 -I -S -B panel2_password.py change <面板二项目> <集群> <账号> <备份目录>
  python3 -I -S -B panel2_password.py restore <面板二项目> <集群> <备份目录>

账号：admin（管理员 default）、writer（写入 vllm_writer）、reader（只读 vllm_reader）。

change：先把下列五个文件按原属主、权限和修改时间复制到备份目录（备份目录不能已存在），再生成 24 位字母和数字的
新口令。writer、reader 在运行中的 ClickHouse 上执行 ALTER USER；admin 的新口令在重建 ClickHouse 容器后生效。
随后只把该账号的各处副本换成新口令，文件保持原属主和权限：
  clusters/<集群>/clickhouse.env               三个口令（入库进程、建表任务读取）
  clusters/<集群>/grafana.env                  只读口令（生成看板任务读取）
  clusters/<集群>/clickhouse/server.env        管理员口令（ClickHouse 容器启动时读取）
  clusters/<集群>/clickhouse/initdb/02-users.sql 写入、只读口令（数据目录为空时首次启动执行）
  grafana/datasources.yaml                     该集群数据源的只读口令
restore：在 ClickHouse 上把 writer、reader 的口令设为备份目录中 clickhouse.env 的值，再把五个文件按原属主、权限
复制回来。admin 与备份不同时，重建 ClickHouse 容器后生效。

连接 ClickHouse 时用运行中的容器的管理员口令，经本机的主机端口。不在命令行和输出中出现口令。
成功时先列出要执行的后续命令（「后续：」各行），最后一行为 RESULT: OK；失败时最后一行为 RESULT: FAIL 和原因。退出码：0 成功；1 失败；2 参数错误。
"""
import base64
import json
import os
import re
import secrets
import shutil
import string
import subprocess
import sys
import urllib.error
import urllib.request

P = "/data/grafana/panels"
PROJECTS = ("vllm-panel2", "vllm-test-panel2")
ACCOUNTS = {"admin": ("CH_ADMIN_PASSWORD", "default"), "writer": ("CH_WRITER_PASSWORD", "vllm_writer"),
            "reader": ("CH_READER_PASSWORD", "vllm_reader")}


class Fail(Exception):
    pass


def files(project, cluster):
    c = os.path.join("clusters", cluster)
    return [os.path.join(c, "clickhouse.env"), os.path.join(c, "grafana.env"), os.path.join(c, "clickhouse", "server.env"),
            os.path.join(c, "clickhouse", "initdb", "02-users.sql"), os.path.join("grafana", "datasources.yaml")]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def env_value(text, key):
    m = re.findall(r"^%s=(.*)$" % key, text, re.M)
    if len(m) != 1:
        raise Fail("%s 出现 %d 次" % (key, len(m)))
    return m[0].strip()


def copy_keep(src, dst):
    """按原属主、权限和修改时间复制。"""
    shutil.copy2(src, dst)
    st = os.stat(src)
    os.chown(dst, st.st_uid, st.st_gid)


def write_keep(path, text):
    st = os.stat(path)
    tmp = path + ".tmp-password"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.chown(tmp, st.st_uid, st.st_gid)
    os.chmod(tmp, st.st_mode & 0o7777)
    os.replace(tmp, path)


def docker_inspect(name):
    r = subprocess.run(["docker", "inspect", name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if r.returncode != 0:
        raise Fail("没有容器 %s" % name)
    return json.loads(r.stdout.decode("utf-8"))[0]


def ch_post(project, cluster, sql):
    """以运行中的容器的管理员口令执行一条语句。"""
    c = docker_inspect("%s-clickhouse-%s" % (project, cluster))
    if not c["State"].get("Running"):
        raise Fail("ClickHouse 容器没有运行")
    env = dict(e.split("=", 1) for e in c["Config"].get("Env") or [] if "=" in e)
    port = ((c["HostConfig"].get("PortBindings") or {}).get("8123/tcp") or [{}])[0].get("HostPort")
    if not port:
        raise Fail("ClickHouse 容器没有把 8123 发布到主机")
    auth = base64.b64encode(("default:%s" % env.get("CLICKHOUSE_PASSWORD", "")).encode()).decode()
    req = urllib.request.Request("http://127.0.0.1:%s/" % port, data=sql.encode("utf-8"), method="POST",
                                 headers={"Authorization": "Basic " + auth})
    try:
        urllib.request.urlopen(req, timeout=60).read()
    except urllib.error.HTTPError as e:
        raise Fail("ClickHouse 返回 HTTP %d：%s" % (e.code, e.read().decode("utf-8", "replace").strip()[:200]))
    except OSError as e:
        raise Fail("连不上 ClickHouse：%s" % e)


def alter(project, cluster, user, pw):
    ch_post(project, cluster, "ALTER USER %s IDENTIFIED WITH sha256_password BY '%s'" % (user, pw))


def replace_copies(pdir, rel, key, old, new):
    """只替换该账号的副本（文件中的全部出现处）；应有副本的文件中找不到时不写任何文件。"""
    want = {"clickhouse.env": {"CH_ADMIN_PASSWORD": 1, "CH_WRITER_PASSWORD": 1, "CH_READER_PASSWORD": 1},
            "grafana.env": {"CH_READER_PASSWORD": 1}, "server.env": {"CH_ADMIN_PASSWORD": 1},
            "02-users.sql": {"CH_WRITER_PASSWORD": 1, "CH_READER_PASSWORD": 1},
            "datasources.yaml": {"CH_READER_PASSWORD": 1}}
    plan = []
    for r in rel:
        n = want[os.path.basename(r)].get(key, 0)
        if not n:
            continue
        path = os.path.join(pdir, r)
        text = read(path)
        if text.count(old) < n:
            raise Fail("%s 中没有该口令的副本；没有改动任何文件" % r)
        plan.append((path, r, text.replace(old, new)))
    return plan


def change(project, cluster, account, backup):
    pdir = os.path.join(P, "projects", project)
    rel = files(project, cluster)
    for r in rel:
        if not os.path.isfile(os.path.join(pdir, r)):
            raise Fail("没有文件 %s" % os.path.join(pdir, r))
    if os.path.exists(backup):
        raise Fail("备份目录 %s 已存在，换一个目录" % backup)
    key, user = ACCOUNTS[account]
    old = env_value(read(os.path.join(pdir, rel[0])), key)
    if not old or "{" in old:
        raise Fail("clickhouse.env 中的 %s 未填写" % key)
    new = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(24))
    plan = replace_copies(pdir, rel, key, old, new)
    os.makedirs(backup, mode=0o700)
    for r in rel:
        d = os.path.join(backup, r)
        os.makedirs(os.path.dirname(d), mode=0o700, exist_ok=True)
        copy_keep(os.path.join(pdir, r), d)
    print("已备份：%s（%d 个文件，原属主和权限）" % (backup, len(rel)))
    if account != "admin":
        alter(project, cluster, user, new)
        print("已在 ClickHouse 上更换 %s 的口令" % user)
    for path, r, text in plan:
        write_keep(path, text)
        print("已写入：%s" % r)
    ingest = "docker compose -f %s/compose.yaml restart ingest-%s" % (pdir, cluster)
    return {"admin": ["docker compose -f %s/compose.yaml up -d clickhouse-%s" % (pdir, cluster), ingest],
            "writer": [ingest],
            "reader": [ingest, "python3 %s/tools/grafana_reload.py" % P]}[account]


def restore(project, cluster, backup):
    pdir = os.path.join(P, "projects", project)
    rel = files(project, cluster)
    for r in rel:
        if not os.path.isfile(os.path.join(backup, r)):
            raise Fail("备份目录中没有 %s" % r)
    cur, saved = read(os.path.join(pdir, rel[0])), read(os.path.join(backup, rel[0]))
    diff = [a for a, (k, u) in ACCOUNTS.items() if env_value(cur, k) != env_value(saved, k)]
    for a in ("writer", "reader"):
        alter(project, cluster, ACCOUNTS[a][1], env_value(saved, ACCOUNTS[a][0]))
    print("已在 ClickHouse 上把 vllm_writer、vllm_reader 的口令设为备份中的值")
    for r in rel:
        copy_keep(os.path.join(backup, r), os.path.join(pdir, r))
        print("已复制回：%s" % r)
    nxt = []
    if "admin" in diff:
        nxt.append("docker compose -f %s/compose.yaml up -d clickhouse-%s" % (pdir, cluster))
    if diff:
        nxt.append("docker compose -f %s/compose.yaml restart ingest-%s" % (pdir, cluster))
    if "reader" in diff:
        nxt.append("python3 %s/tools/grafana_reload.py" % P)
    return nxt


def main():
    a = sys.argv[1:]
    ok_args = (len(a) == 5 and a[0] == "change" and a[3] in ACCOUNTS) or (len(a) == 4 and a[0] == "restore")
    if not ok_args or a[1] not in PROJECTS or not re.match(r"^[a-z0-9][a-z0-9-]*$", a[2]):
        print(__doc__.strip())
        return 2
    if os.geteuid() != 0:
        print("RESULT: FAIL：要以 root 执行")
        return 1
    try:
        nxt = change(a[1], a[2], a[3], os.path.abspath(a[4])) if a[0] == "change" else restore(a[1], a[2], os.path.abspath(a[3]))
    except (Fail, OSError, subprocess.SubprocessError) as e:
        print("RESULT: FAIL：%s" % e)
        return 1
    for c in nxt:
        print("后续：%s" % c)
    print("RESULT: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
