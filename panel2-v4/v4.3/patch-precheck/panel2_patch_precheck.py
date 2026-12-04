#!/usr/bin/env python3
"""集群侧补丁提前检查：在未打补丁的 vLLM 容器或镜像上只读核对，按 vLLM、vllm-ascend、Mooncake 三个组件判定
面板二 v4.3 的补丁能否套上。用于上线之前和线下测试之前。

  python3 -I -S -B panel2_patch_precheck.py [--kit <集群侧材料目录>] [--allow <事实编号>,...] <容器名> [<容器名> ...]
  python3 -I -S -B panel2_patch_precheck.py [--kit <集群侧材料目录>] --image <镜像> [<容器名> ...]
  python3 -I -S -B panel2_patch_precheck.py [--kit ...] [--allow ...] --conf <集群配置文件> [--node <本机地址>]
  python3 -I -S -B panel2_patch_precheck.py [--kit ...] [--allow ...] [--conf <集群配置文件>] [--node <本机地址>]
                                             --image-map <镜像清单>
  python3 -I -S -B panel2_patch_precheck.py                     不给容器名：列出本机的容器

--conf <集群配置文件>：检查本机在集群配置文件（集群侧脚本的配置文件：CLUSTER、node 行、PROXY_MACHINE 或
  FETCHER_MACHINE）中全部 node 行的容器。本机的地址为 --node，不给时从 /proc/net/fib_trie、/proc/net/if_inet6
  读出本机的地址，在配置文件的机器地址中恰好找到一个时使用它。
--image-map <镜像清单>：检查清单中本机的镜像，代替 node 行的容器。清单每行为 <机器地址> <镜像> [<镜像> ...]，
  以 * 开头的一行用于清单中没有单独一行的机器，# 之后为注释。本机的地址按 --conf 和 --node 确定；不给 --conf
  时为 --node，或清单中恰好一个本机地址，都没有时用 * 一行。
这两个选项只决定检查哪些容器和镜像；与命令行上直接写出的容器名、--image 一起检查，检查和判定不变。

判定由发布包中的集群侧脚本 pd_diag_node.py 完成（本脚本从 --kit 目录载入它，调用上线操作单预检一步的同一组函数）：
  - 集群侧材料与 SHA256SUMS 一致；
  - 容器：诊断补丁 v4.3 的安装状态；是否装有 v4.2.x 诊断补丁（补丁文件的 SHA-256 与 v4.2.x 补丁的结果相同，
    或容器中有 v4.2.x 的备份清单 /data/pd-diag/backup-v4.2/<容器名>/MANIFEST.json）；
  - vLLM、vllm-ascend：诊断补丁的预检 pd_diag_precheck.py（补丁要改的文件、锚点与测点函数、V2 运行器的文件、
    调用事实；vllm-ascend 另有 mooncake_connector.py 的 p2d 结构核对和在内存中的试重放）；
  - Mooncake：容器中的库为现场原库时运行换库前核对脚本 mooncake_precheck.py，结果应为 ok_replace。
  启动文件和 proxy 容器不核对（由集群配置文件给出，在预检一步核对）。
  有项目不通过时另报告旧面板二补丁的迹象（诊断补丁新增的文件已存在、p2d 已装、Mooncake 为更早的替换库）。

--image <镜像>：核对一个镜像，例如未打补丁的备份镜像。用该镜像起一次性容器，只运行上述检查：
  docker run --rm -i --pull never --network none --read-only --memory 1g --cap-drop ALL
  --security-opt no-new-privileges --log-driver none --name panel2-patch-precheck-<进程号>-<序号>
  --entrypoint python3 <镜像> -I -S -B -
  --entrypoint 覆盖镜像自带的入口和 CMD，不启动 vLLM；不挂载目录（包括 /data），不映射设备（包括 NPU），
  不用 --privileged，不联网；检查结束后容器即删除，脚本再用 docker ps -a 核对这些容器确已删除（检查超时，
  或本脚本被 Ctrl-C、SIGTERM、SIGHUP 中断时同样核对），有残留时报 FAIL 并给出 docker rm -f 命令。镜像要已在本机。

只读：本脚本不写文件，不发信号，不启动或停止 vLLM。在容器中运行的检查经 docker exec 以 python3 -I -S -B 运行，
从标准输入读入检查脚本，不写容器内的任何文件（包括 /tmp）。
输出：每个容器按「容器」「vLLM」「vllm-ascend」「Mooncake」分组，逐项 OK 或 FAIL；最后一行为 RESULT。
以 root 执行（需要访问 docker）；标准库，Python 3.6 及以上。
"""
import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time

DEFAULT_KIT = "/data/pd-diag-new/release/v4.3/cluster"
RUN_IMAGE = ["docker", "run", "--rm", "-i", "--pull", "never", "--network", "none", "--read-only", "--memory", "1g",
             "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--log-driver", "none"]
MAX_RESULT = 15
MAX_ROWS = 6          # STOP rows shown under one item
V42_BACKUP = "/data/pd-diag/backup-v4.2"

# The files the v4.2.x diagnostics patch changes and their SHA-256 after the patch (the same in v4.2, v4.2.1, v4.2.2
# and v4.2.3), and the files it adds.
V42_AFTER = {
    "vllm/entrypoints/openai/chat_completion/api_router.py":
        "47a7effec584b1f3d0b29e32eb8f27f9592ea765cde8b0a5babc63185afcbddc",
    "vllm/entrypoints/openai/chat_completion/serving.py":
        "433cab8062b914d6c1f01b9f4805f9b49142ec0b339e75569e953fe8e50475f2",
    "vllm/entrypoints/openai/completion/api_router.py":
        "8f16ef87afcbaf13ff02ab8792db07a76610466c88e894045b42ddf93c2794fa",
    "vllm/entrypoints/openai/completion/serving.py":
        "e228205442054c9ea39bdd980421795479f4eeda0f2070c6e593d63166fd7c5a",
    "vllm/renderers/base.py":
        "101ffecbb29c55ae90f0474e7d4a22ca581c1bf019fd751d6f8acfba5e7047ea",
    "vllm/renderers/online_renderer.py":
        "f87e22b2588cc947c6065231f2870bc47769e9d67044bdff03022fca21403ac4",
    "vllm/v1/core/kv_cache_manager.py":
        "b19cd70f02f95e5e53ecdb532ae1a5ea5a67dcec48ed2a8bd1f7f273ed9dba53",
    "vllm/v1/core/sched/output.py":
        "a291745978d0573f60ebb1eb3fc23a5e5a94d95ebdd7aa48d9e6ff0ae0796754",
    "vllm/v1/core/sched/scheduler.py":
        "10d1ed679d5373a505e2f685a542df3651c2167cc6a35719fb97ca135cf2b073",
    "vllm/v1/engine/__init__.py":
        "f36da808dd8ae2dbc1f811beb7e2d75d0995c5c3f8e6dcb4575021770d068858",
    "vllm/v1/engine/async_llm.py":
        "5a5029cc8068cad92c709dc2689dbd5c50e031a82ea6659a2ea6f22cc8b9f927",
    "vllm/v1/engine/core.py":
        "37b7de706c81355e81dc7f53303cea85d807cde15c026046a9d209ad84317cd3",
    "vllm/v1/engine/core_client.py":
        "668dc437817cfb09869599255221ec1eee46ca6664a6fe32433c64156f457717",
    "vllm/v1/engine/input_processor.py":
        "4ba636547951a89ede02803df07ca4ad15419a60681124e6852b8b113ada6367",
    "vllm/v1/engine/output_processor.py":
        "7370afea019caac9e0412502d17033fe604233c86c621d3c2f5bada7a454c7c7",
    "vllm/v1/metrics/stats.py":
        "fa634293a4aa0d86f00b4a162e5cd844c6f510dc4023f7e5f811077d2ae7e2a2",
    "vllm/v1/request.py":
        "a56dc2ca794d7eb8fd3fd8405719446938760c8713e2a17df4ab4eaf66a71f76",
    "vllm/v1/worker/gpu/kv_connector.py":
        "b48f7e354d9e58a6ae817a32b6c5fd7d0e641dad7b339958fee4c104214f7a60",
    "vllm/v1/worker/gpu/model_runner.py":
        "7c79dd3fb16c9d31f73d38e6e09841ac6ae5420337be3a875bcb6541cf62db71",
    "vllm/v1/worker/kv_connector_model_runner_mixin.py":
        "c567172705bfe81e78b109dbad78217e3cfe7bf169b1b6ae3b7efd4302a26345",
    "vllm/v1/worker/worker_base.py":
        "b5f801950b48d1f4de879a87a8da1ff7161a01ecc6359be5191816353758e03d",
    "vllm_ascend/core/recompute_scheduler.py":
        "01b68f21668155d9d27c4d79f0db2c7df3650974372375b232234940fbe6a252",
    "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/backend/mooncake_backend.py":
        "62a6a34f1e09a5edea0952bdedec8385719d7d48e4995e3112cc0f5b0f489ad9",
    "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/kv_transfer.py":
        "e61f2096d420a048607dd28bcf96c21d801ea304c09ea336aded6adc7cdbee47",
    "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/metadata.py":
        "d95b58fb9925a6a196fefe8da8da297b8a3a797a158e261c28abc4f6219fdab9",
    "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/pool_scheduler.py":
        "8c2167eaf77dda1ca5a81c5ee8e367bf120338d858162cd0392f8f9351979518",
    "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/pool_worker.py":
        "583fa6c9ac24c3137a922c7c23faed2ae5e637f3cda5fc899227c5f04c836a2d",
    "vllm_ascend/worker/model_runner_v1.py":
        "df60b62a0b0313379560e281a01691218dacaf1fee5cbabe3bc1f58326d20522",
    "vllm_ascend/worker/v2/model_runner.py":
        "7fa4aa047a23c5f2931d100575ff3884871ff4d5893704dc55ff5e6a00c5bdcb",
}
V42_NEW = ("vllm/entrypoints/serve/utils/pd_diagnostics.py",
           "vllm/v1/metrics/pd_diagnostics.py",
           "vllm/v1/metrics/pd_hooks/__init__.py",
           "vllm/v1/metrics/pd_hooks/engine.py",
           "vllm/v1/metrics/pd_hooks/frontend.py",
           "vllm/v1/metrics/pd_hooks/output.py",
           "vllm/v1/metrics/pd_hooks/render.py",
           "vllm/v1/metrics/pd_hooks/request.py",
           "vllm/v1/metrics/pd_hooks/scheduler.py",
           "vllm/v1/metrics/pd_hooks/worker.py",
           "vllm_ascend/core/recompute_diagnostics.py",
           "vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/diagnostics.py",
           "vllm_ascend/worker/pd_device_timing.py")


def local_addrs():
    """This machine's addresses, from /proc (nothing is run)."""
    addrs = set()
    try:
        with open("/proc/net/fib_trie") as f:
            lines = f.read().splitlines()
        for i, ln in enumerate(lines):
            if ln.strip() == "/32 host LOCAL" and i > 0:
                addrs.add(lines[i - 1].split()[-1])
    except OSError:
        pass
    try:
        with open("/proc/net/if_inet6") as f:
            for ln in f:
                addrs.add(socket.inet_ntop(socket.AF_INET6, bytes.fromhex(ln.split()[0])))
    except (OSError, ValueError):
        pass
    return {a for a in addrs if not a.startswith("127.") and a != "::1"}


def read_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except OSError as e:
        raise ValueError("读不到 %s：%s" % (path, e.strerror or e))


def conf_machines(path):
    """(CLUSTER, {address: [container names of its node lines]}) of a cluster config; the proxy machine included."""
    cluster, fm, machines = "", "", {}
    for i, ln in enumerate(read_lines(path), 1):
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        if "<" in ln:
            raise ValueError("%s 第 %d 行还有占位符：%s" % (path, i, ln))
        if ln.startswith("node "):
            f = ln.split()
            if len(f) != 6 or f[2] not in ("P", "D"):
                raise ValueError("%s 第 %d 行：node 行应为 node <地址> <P 或 D> <容器名> <启动文件> <端口>" % (path, i))
            machines.setdefault(f[1], []).append(f[3])
        elif "=" in ln:
            k, _, v = ln.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k == "CLUSTER":
                cluster = v
            elif k == "FETCHER_MACHINE" or (k == "PROXY_MACHINE" and not fm):
                fm = v
    if not cluster or not machines:
        raise ValueError("%s：没有 CLUSTER 或没有 node 行" % path)
    if fm:
        machines.setdefault(fm, [])
    return cluster, machines


def image_map(path):
    out = {}
    for i, ln in enumerate(read_lines(path), 1):
        ln = ln.split("#", 1)[0].strip()
        if not ln:
            continue
        f = ln.split()
        if len(f) < 2 or "<" in ln:
            raise ValueError("%s 第 %d 行：应为 <机器地址> <镜像> [<镜像> ...]" % (path, i))
        out.setdefault(f[0], []).extend(f[1:])
    return out


def this_machine(addrs, node, what):
    """The address of this machine among addrs: node (must be one of them), or the one local address among them."""
    if node:
        if node not in addrs:
            raise ValueError("--node %s 不在%s中" % (node, what))
        return node
    mine = sorted(a for a in addrs if a in local_addrs())
    if len(mine) == 1:
        return mine[0]
    if not mine:
        raise ValueError("本机的地址都不在%s中，用 --node <本机地址> 指定" % what)
    raise ValueError("本机有多个地址在%s中（%s），用 --node <本机地址> 指定" % (what, "、".join(mine)))


class NoContainer(ValueError):
    """This machine has no node line (the proxy machine only): nothing to check here."""


def targets_of(conf, node, imap):
    """(names, images, line describing the choice) from --conf, --node and --image-map."""
    if conf:
        cluster, machines = conf_machines(conf)
        addr = this_machine(machines, node, "集群配置文件 %s 的机器地址" % conf)
        if imap is None:
            if not machines[addr]:
                raise NoContainer("本机 %s 在 %s 中没有 node 行，没有要检查的 vLLM 容器" % (addr, conf))
            return machines[addr], [], "按集群配置文件 %s（集群 %s）：本机 %s，检查本机 node 行的容器 %s" % (
                conf, cluster, addr, "、".join(machines[addr]))
    else:
        cluster = ""
        keys = [a for a in imap if a != "*"]
        if node:
            addr = node
        else:
            mine = sorted(a for a in keys if a in local_addrs())
            if len(mine) > 1:
                raise ValueError("本机有多个地址在镜像清单中（%s），用 --node <本机地址> 指定" % "、".join(mine))
            addr = mine[0] if mine else ""
    imgs = imap.get(addr) or imap.get("*") or []
    if not imgs:
        raise ValueError("镜像清单中没有本机%s的镜像，也没有 * 一行" % ("（%s）" % addr if addr else ""))
    return [], imgs, "按镜像清单%s：本机%s，检查镜像 %s" % (
        "（集群 %s）" % cluster if cluster else "", " %s" % addr if addr else "地址不在清单中，用 * 一行", "、".join(imgs))


def usage(msg=""):
    if msg:
        print(msg)
    print(__doc__.split("\n\n")[1])
    return 2


class Report:
    """The calls pd_diag_node makes on its output object (ok, fail, info, say, detail): recorded per target and per
    group, printed later as the items of the groups."""

    def __init__(self):
        self.target, self.group, self.skip_prefix = None, "容器", None
        self.events = {}     # target -> [(group, kind, text)]
        self.material = []   # (kind, text) before any target

    def start(self, target, skip_prefix):
        self.target, self.group, self.skip_prefix = target, "容器", skip_prefix
        self.events.setdefault(target, [])

    def _add(self, kind, s):
        if self.skip_prefix and s.startswith(self.skip_prefix):
            return
        if self.target is None:
            self.material.append((kind, s))
        else:
            self.events[self.target].append((self.group, kind, s))

    def say(self, s):
        self._add("say", s)

    def detail(self, s):
        pass

    def ok(self, s):
        self._add("ok", s)

    def info(self, s):
        self._add("info", s)

    def fail(self, s):
        self._add("fail", s)


class Items:
    """The printed items of one target: (group, OK/FAIL/INFO, text, detail lines)."""

    def __init__(self):
        self.rows = []

    def add(self, group, verdict, text, detail=()):
        self.rows.append((group, verdict, text, list(detail)))

    def fails(self, group=None):
        return [r for r in self.rows if r[1] == "FAIL" and (group is None or r[0] == group)]


def load_node_script(kit):
    path = os.path.join(kit, "pd_diag_node.py")
    spec = importlib.util.spec_from_file_location("pd_diag_node", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def list_containers(m):
    rc, out, err = m.run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}"], 60)
    if rc != 0:
        print("docker ps 没有执行成功：%s" % m.last_line(out, err))
        print("RESULT: 未检查（docker 不可用）")
        return 1
    print("本机的容器（名称、镜像、状态）：")
    for ln in out.splitlines():
        print("  " + ln)
    print("")
    print("在命令末尾写要检查的 vLLM 容器名，可以写多个，例如：")
    print("  python3 -I -S -B %s <容器名> <容器名>" % os.path.abspath(sys.argv[0]))
    print("RESULT: 未检查（没有给出容器名）")
    return 1


# in the container: how many of the given files (relative to site-packages) exist; stat only
NEW_FILES_PRESENT = ("import os,sys,sysconfig\n"
                     "r=sysconfig.get_paths()['purelib']\n"
                     "print('present=%d' % sum(os.path.isfile(os.path.join(r,x)) for x in sys.argv[1:]))")

# in the container: the v4.2.x backup manifest of this container, and which files equal the v4.2.x patch result;
# reads files only
V42_PROBE = ("import hashlib,os,sys,sysconfig\n"
             "r=sysconfig.get_paths()['purelib']\n"
             "bk=sys.argv[1]\n"
             "print('man=%d' % (bk!='-' and os.path.isfile(os.path.join(bk,'MANIFEST.json'))))\n"
             "print('restored=%d' % (bk!='-' and os.path.isfile(os.path.join(bk,'MANIFEST.json.restored'))))\n"
             "hit=[]\n"
             "for a in sys.argv[2:]:\n"
             " k,rel=a.split(':',1)\n"
             " p=os.path.join(r,rel)\n"
             " if k=='new':\n"
             "  hit+=['new:'+rel] if os.path.isfile(p) else []\n"
             "  continue\n"
             " try:\n"
             "  h=hashlib.sha256(open(p,'rb').read()).hexdigest()\n"
             " except OSError:\n"
             "  continue\n"
             " if h==k:\n"
             "  hit.append(rel)\n"
             "print('hits=' + ','.join(hit))\n")


def v42_probe(m, name, is_image):
    args = [V42_BACKUP + "/" + name if not is_image else "-"]
    args += ["%s:%s" % (h, rel) for rel, h in sorted(V42_AFTER.items())] + ["new:" + x for x in V42_NEW]
    rc, out, err = m.dexec(name, ["python3", "-I", "-S", "-B", "-c", V42_PROBE] + args, 120)
    k = m.kv(out)
    if "hits" not in k:
        return None
    hits = [x for x in k["hits"].split(",") if x]
    return {"man": k.get("man") == "1", "restored": k.get("restored") == "1",
            "files": [x for x in hits if not x.startswith("new:")], "new": [x[4:] for x in hits if x.startswith("new:")]}


def old_panel_signs(m, name, k, rows):
    """Signs of an earlier panel-2 installation in a container whose state of this version is not installed."""
    signs = []
    own = sorted(set(m.agent_data()["new"]) | set(m.agent_data()["own_p2d"]))
    rc, out, err = m.dexec(name, ["python3", "-I", "-S", "-B", "-c", NEW_FILES_PRESENT] + own, 60)
    got = m.kv(out).get("present", "")
    if got.isdigit() and int(got):
        signs.append("诊断补丁新增的 %d 个文件中已有 %s 个" % (len(own), got))
    if any(r[0] == "PATCHED" and r[1] == "p2d" for r in rows):
        signs.append("mooncake_connector.py 已装 p2d 补丁")
    lab = k.get("mc_lib", "")
    if lab in ("v1", "v2", "v3"):
        signs.append("Mooncake 库为替换库 %s" % lab)
    return signs


def left_over(m, names):
    """The given one-off containers that still exist (running or not), or None when docker ps fails."""
    if not names:
        return []
    rc, out, err = m.run(["docker", "ps", "-a", "--filter", "name=panel2-patch-precheck-", "--format", "{{.Names}}"], 60)
    if rc != 0:
        return None
    have = set(out.split())
    return [x for x in names if x in have]


# ---- the precheck of the diagnostics patch, with every finding --------------------------------------------------------
MAIN_CALL = 'if __name__ == "__main__":\n    sys.exit(main(sys.argv[1:]))\n'
ROWS_CALL = ('_init = Result.__init__\n\n\n'
             'def _keep(self):\n'
             '    _init(self)\n'
             '    Result.last = self\n\n\n'
             'Result.__init__ = _keep\n'
             'if __name__ == "__main__":\n'
             '    _code = main(sys.argv[1:])\n'
             '    for _v, _c, _t in getattr(getattr(Result, "last", None), "rows", []):\n'
             '        print("@@ROW\\t%s\\t%s\\t%s" % (_v, _c, _t.replace("\\n", " ")))\n'
             '    sys.exit(_code)\n')


def precheck_source(m):
    """pd_diag_precheck.py of the kit; after its own output it prints each finding as a line '@@ROW<tab>verdict<tab>
    component<tab>text'. Its checks, output and exit code are unchanged."""
    src = open(os.path.join(m.PATCH_KIT, "precheck", "pd_diag_precheck.py"), encoding="utf-8").read()
    if src.count(MAIN_CALL) != 1 or not src.endswith(MAIN_CALL):
        return None
    return src[:-len(MAIN_CALL)] + ROWS_CALL


def surfaces(m):
    """component -> (base text, [files]) from the kit's anchors.json."""
    out = {}
    for part, comp in (("vllm", "vllm"), ("vllm-ascend", "vllm_ascend")):
        spec = json.load(open(os.path.join(m.PATCH_KIT, part, "anchors.json"), encoding="utf-8"))
        out[comp] = [e["path"] for e in spec["files"]]
    return out


V2_PREFIX = {"vllm": "vllm/v1/worker/gpu/", "vllm_ascend": "vllm_ascend/worker/v2/"}
GROUP = {"vllm": "vLLM", "vllm_ascend": "vllm-ascend"}


def file_of(text, files):
    """The file a finding is about, or None for a call fact."""
    head = text.split("：", 1)[0].split(" ", 1)[0]
    return head if head in files else None


def short(rows):
    lines = ["%s %s" % (v, t)[:170] for v, t in rows[:MAX_ROWS]]
    if len(rows) > MAX_ROWS:
        lines.append("另有 %d 行（导出命令见使用说明）" % (len(rows) - MAX_ROWS))
    return lines


def component_items(items, comp, files, rows, summary, facts_allowed):
    g = GROUP[comp]
    mine = [(v, t) for v, c, t in rows if c == comp]
    per = {}
    for v, t in mine:
        f = file_of(t, files)
        if f:
            per.setdefault(f, []).append(v)
    lost = sorted({file_of(t, files) for v, t in mine if v == "ANCHOR_LOST"} - {None})
    patched = sorted({file_of(t, files) for v, t in mine if v == "PATCHED"} - {None})
    m_whole = re.search(r"全部已装补丁 ([^）]+)", summary)
    if m_whole:
        patched = list(files)
    same = [f for f in files if f not in per and f not in patched]
    changed = [f for f in files if "CHANGED_SAFE" in per.get(f, []) and f not in lost]
    fchg = [f for f in files if "FILE_CHANGED" in per.get(f, []) and f not in lost]
    # files
    if patched:
        items.add(g, "FAIL", "补丁要改的 %d 个文件：%d 个已是补丁的结果（不是未打补丁的文件）" % (len(files), len(patched)),
                  ["PATCHED " + x for x in patched[:MAX_ROWS]])
    else:
        items.add(g, "OK", "补丁要改的 %d 个文件：与基线相同 %d，文件已改而测点函数未改 %d，测点函数已改而锚点、参数、调用事实未改 %d"
                  % (len(files), len(same), len(fchg), len(changed)),
                  short([(v, t) for v, t in mine if v in ("CHANGED_SAFE", "FILE_CHANGED")]))
    # anchors and test-point functions
    lost_rows = [(v, t) for v, t in mine if v == "ANCHOR_LOST"]
    if lost_rows:
        items.add(g, "FAIL", "STOP：锚点或测点函数与基线不符（ANCHOR_LOST），涉及 %d 个文件" % len(lost), short(lost_rows))
    elif not patched:
        items.add(g, "OK", "锚点与测点函数：均找到且唯一，参数未变")
    # the V2 model runner's files
    v2 = [f for f in files if f.startswith(V2_PREFIX[comp])]
    if v2:
        bad = [f for f in v2 if f in lost or f in patched]
        word = lambda f: ("ANCHOR_LOST" if f in lost else "已是补丁的结果" if f in patched else
                          "测点函数已改（CHANGED_SAFE）" if f in changed else "文件已改，测点函数未改" if f in fchg
                          else "与基线相同")
        items.add(g, "FAIL" if bad else "OK", "V2 运行器的文件：%s" % "；".join("%s %s" % (f, word(f)) for f in v2))
    # call facts
    fact_rows = [(v, t) for v, t in mine if v == "FACT_CHANGED"]
    mf = re.search(r"调用事实 (\d+) 项", summary)
    nf = mf.group(1) if mf else "?"
    if fact_rows:
        items.add(g, "FAIL", "STOP：调用事实与基线不同（FACT_CHANGED）%d 项，共 %s 项" % (len(fact_rows), nf), short(fact_rows))
    elif not patched:
        allowed = sum(1 for v, t in mine if v == "ALLOWED")
        items.add(g, "OK", "调用事实 %s 项：与基线相同%s" % (nf, "（其中 %d 项按 --allow 接受）" % allowed if allowed else ""))
    new_rows = [t for v, t in mine if v == "NEW_FILE"]
    if new_rows:
        items.add(g, "INFO", "补丁新增的文件已存在 %d 个（安装时覆盖）" % len(new_rows), new_rows[:MAX_ROWS])


def p2d_items(items, rows, summary):
    g = GROUP["vllm_ascend"]
    mine = [(v, t) for v, c, t in rows if c == "p2d"]
    if "已装 p2d 补丁" in summary:
        items.add(g, "FAIL", "mooncake_connector.py：已装 p2d 补丁（不是未打补丁的文件）")
        return
    if "无法读取" in summary or "无法计算" in summary:
        items.add(g, "FAIL", "STOP：mooncake_connector.py %s" % summary.split("：", 1)[-1], short(mine))
        return
    ms = re.search(r"结构判据 (\d+) 项，不符而停止 (\d+)，ALLOWED (\d+)；(.*)$", summary)
    if not ms:
        items.add(g, "FAIL", "p2d：预检没有给出结果（%s）" % (summary or "无输出"))
        return
    n, held, allowed, replay = ms.groups()
    stop_rows = [(v, t) for v, t in mine if v == "FACT_CHANGED"]
    if held != "0":
        items.add(g, "FAIL", "STOP：mooncake_connector.py 的 p2d 结构核对 %s 项中 %s 项不符" % (n, held), short(stop_rows))
    else:
        items.add(g, "OK", "mooncake_connector.py 的 p2d 结构核对 %s 项：均符合%s"
                  % (n, "（其中 %s 项按 --allow 接受）" % allowed if allowed != "0" else ""))
    if replay.startswith("重放成功"):
        items.add(g, "OK", "p2d 补丁在内存中试重放：成功")
    elif replay.startswith("重放失败"):
        items.add(g, "FAIL", "STOP：p2d 补丁在内存中试重放失败", short([(v, t) for v, t in mine if v == "ANCHOR_LOST"]))
    elif held == "0":
        items.add(g, "FAIL", "p2d 补丁没有试重放（%s）" % replay)


class Interrupted(Exception):
    pass


def on_term(signum, frame):
    raise Interrupted()


def brief(t):
    """The head of an item's text for the result block."""
    if t.startswith("STOP："):
        return "STOP：" + brief(t[5:])
    return re.split("[（：]", t)[0][:40]


def strip(label, s):
    return s[len(label) + 1:] if s.startswith(label + "：") else s


def main():
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        print("要用 python3 -I -S -B 运行")
        return 3
    argv, kit, allow, images, names = sys.argv[1:], DEFAULT_KIT, [], [], []
    conf = node = imap_path = ""
    it = iter(argv)
    for a in it:
        if a == "--kit":
            kit = next(it, "")
        elif a == "--allow":
            allow += [x.strip() for x in next(it, "").split(",") if x.strip()]
        elif a == "--image":
            v = next(it, "")
            if not v:
                return usage("--image 后面要写镜像名")
            images.append(v)
        elif a in ("--conf", "--node", "--image-map"):
            v = next(it, "")
            if not v:
                return usage("%s 后面要写%s" % (a, {"--conf": "集群配置文件", "--node": "本机地址", "--image-map": "镜像清单"}[a]))
            if a == "--conf":
                conf = v
            elif a == "--node":
                node = v
            else:
                imap_path = v
        elif a in ("-h", "--help"):
            return usage()
        elif a.startswith("-"):
            return usage("未知参数 %s" % a)
        else:
            names.append(a)
    if node and not (conf or imap_path):
        return usage("--node 只与 --conf 或 --image-map 一起使用")
    chosen = ""
    if conf or imap_path:
        try:
            more_names, more_images, chosen = targets_of(conf, node, image_map(imap_path) if imap_path else None)
        except ValueError as e:
            print(e)
            print("RESULT: 未检查（%s）" % ("本机没有 node 行" if isinstance(e, NoContainer) else "集群配置文件或镜像清单有误"))
            return 2
        names += [x for x in more_names if x not in names]
        images += [x for x in more_images if x not in images]
    if not os.path.isfile(os.path.join(kit, "pd_diag_node.py")):
        print("%s 中没有 pd_diag_node.py：先按操作单放置并解开发布包，或用 --kit 指定集群侧材料目录" % kit)
        print("RESULT: 未检查（没有集群侧材料）")
        return 3
    m = load_node_script(kit)
    if not names and not images:
        return list_containers(m)
    src = precheck_source(m)
    if src is None:
        print("%s 中的 pd_diag_precheck.py 与本脚本不配套（结尾不是预期的调用）" % kit)
        print("RESULT: 未检查（材料与本脚本不配套）")
        return 3

    o = Report()
    if chosen:
        print(chosen)
    print("面板二 %s 集群侧补丁提前检查：材料 %s，%s" % (m.RELEASE, kit, "、".join(
        ["容器 %s" % x for x in names] + ["镜像 %s" % x for x in images])))
    o.start(None, None)
    m.check_sums(o)
    mat_bad = [s for kind, s in o.material if kind == "fail"]
    for kind, s in o.material:
        print("%s材料：%s" % ("FAIL  " if kind == "fail" else "OK    ", s))

    # the same functions as the precheck step, with docker exec replaced by a one-off container for an image
    seen, image_set = {}, set(images)
    orig_dexec, orig_agent, orig_mc = m.dexec, m.agent, m.mc_check
    one_off = {}   # image -> names of the one-off containers started for it

    def dexec(container, args, timeout=120, stdin=None):
        if container in image_set:
            args = list(args)
            name = "panel2-patch-precheck-%d-%d" % (os.getpid(), sum(len(v) for v in one_off.values()) + 1)
            one_off.setdefault(container, []).append(name)
            return m.run(RUN_IMAGE + ["--name", name, "--entrypoint", args[0], container] + args[1:], timeout, stdin)
        return orig_dexec(container, args, timeout, stdin)

    def agent(n, mode, *args, **kw):
        rc, k, raw = orig_agent(n, mode, *args, **kw)
        seen.setdefault(n["container"], {})["k"] = k
        return rc, k, raw

    def precheck_lines(n, conf):
        args = ["python3", "-I", "-S", "-B", "-"] + (["--allow", ",".join(conf["allow"])] if conf["allow"] else [])
        o.group = "预检"
        rc, out, err = m.dexec(n["container"], args, 300, src)
        lines, rows = [], []
        for x in (out + err).splitlines():
            if x.startswith("@@ROW\t"):
                rows.append(tuple(x.split("\t", 3)[1:]))
            elif x.strip():
                lines.append(x)
        seen.setdefault(n["container"], {}).update(prc=rc, lines=lines, rows=rows)
        return rc, lines

    def mc_check(n, o_, label):
        o.group = "Mooncake"
        orig_mc(n, o_, label)
        o.group = "容器"

    def exports_hint(n, o_, ex):
        o.group = "容器"

    orig_running, orig_tag = m.container_running, m.tag

    def container_running(c):
        return True if c in image_set else orig_running(c)

    def tag(n):
        return ("镜像 %s" if n["container"] in image_set else "容器 %s") % n["container"]

    m.dexec, m.agent, m.precheck_lines, m.container_running, m.tag = dexec, agent, precheck_lines, container_running, tag
    m.mc_check, m.exports_hint = mc_check, exports_hint
    conf = {"allow": allow}
    surf = surfaces(m)
    targets = [(x, False) for x in names] + [(x, True) for x in images]
    results, notes, exports, bring, v42_found = {}, [], [], set(), []
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGHUP, on_term)
    stopped, finished = False, set()
    try:
        for name, is_image in targets:
            label = ("镜像 %s" % name) if is_image else ("容器 %s" % name)
            n = {"side": "", "container": name, "start": ""}
            it = Items()
            results[name] = it
            print("")
            print("---- %s ----" % label)
            o.start(name, "%s：启动文件 " % m.tag(n))
            if is_image:
                rc, out, err = m.run(["docker", "image", "inspect", "-f", "{{.Id}}", name], 60)
                if rc != 0:
                    it.add("容器", "FAIL", "本机没有这个镜像（docker image inspect：%s）" % m.last_line(out, err))
                    finished.add(name)
                    print_items(it, [])
                    continue
                it.add("容器", "INFO", "用该镜像起一次性容器检查（入口改为 python3，不启动 vLLM；不挂载目录和设备，无网络，"
                                     "只读文件系统，内存上限 1 GiB，结束即删除）")
            else:
                running = m.container_running(name)
                if running is None:
                    it.add("容器", "FAIL", "本机没有这个容器（docker ps -a 列出本机的容器）")
                    finished.add(name)
                    print_items(it, [])
                    continue
                if not running:
                    it.add("容器", "FAIL", "容器未运行，不能经 docker exec 检查；可由它的镜像用 --image 检查")
                    finished.add(name)
                    print_items(it, [])
                    continue
            m.container_precheck(n, conf, o)
            got = seen.get(name, {})
            k, rows, lines = got.get("k", {}), got.get("rows", []), got.get("lines", [])
            ev = o.events.get(name, [])
            # the container: v4.2.x, then the state of this version
            v42 = v42_probe(m, name, is_image)
            if v42 is None:
                it.add("容器", "FAIL", "v4.2.x 诊断补丁的核对没有运行")
            elif v42["man"] or any(V42_AFTER[f] != m.agent_data()["after"].get(f) for f in v42["files"]):
                why = []
                if v42["files"]:
                    why.append("%d 个文件为 v4.2.x 补丁的结果" % len(v42["files"]))
                if v42["new"]:
                    why.append("v4.2.x 补丁新增的 %d 个文件已存在" % len(v42["new"]))
                if v42["man"]:
                    why.append("有 v4.2.x 的备份清单 %s/%s/MANIFEST.json" % (V42_BACKUP, name))
                it.add("容器", "FAIL", "已装 v4.2.x 诊断补丁（%s）：先用 v4.2.x 的集群侧脚本按备份还原为未打补丁的状态，"
                                     "再检查" % "，".join(why))
                v42_found.append(label)
            elif v42["files"] or v42["new"]:
                it.add("容器", "OK", "没有 v4.2.x 的备份清单；补丁文件与 v4.2.x 相同的 %d 个文件同时也是 v4.3 补丁的结果，"
                                   "见下一项" % len(v42["files"]))
            else:
                it.add("容器", "OK", "没有 v4.2.x 诊断补丁（补丁文件不是 v4.2.x 补丁的结果，没有 v4.2.x 的备份清单%s）"
                       % ("；v4.2.x 已按备份还原过" if v42["restored"] else ""))
            is42 = label in v42_found
            for group, kind, s in ev:
                if group == "容器" and kind in ("ok", "fail") and not (is42 and "文件状态为" in s):
                    it.add("容器", "OK" if kind == "ok" else "FAIL",
                           strip(label, s).replace("诊断补丁未安装", "诊断补丁 v4.3 未安装"))
            # vLLM and vllm-ascend
            summ = {}
            for x in lines:
                for comp in ("vllm", "vllm_ascend", "p2d"):
                    if x.startswith(comp + "：") or x.startswith(comp + "（"):
                        summ[comp] = x
            if is42:
                for comp in ("vllm", "vllm_ascend"):
                    mine = [f for f in v42["files"] if f.startswith(comp + "/")]
                    it.add(GROUP[comp], "FAIL", "已装 v4.2.x 诊断补丁（本组件 %d 个文件为 v4.2.x 补丁的结果%s）：不能判定 v4.3 "
                           "补丁能否套上，还原后再检查" % (len(mine), "，mooncake_connector.py 已装 p2d 补丁"
                                                if comp == "vllm_ascend" and any(r[0] == "PATCHED" and r[1] == "p2d"
                                                                                 for r in rows) else ""))
            elif k.get("state") == "installed":
                for comp in ("vllm", "vllm_ascend"):
                    it.add(GROUP[comp], "OK", "诊断补丁 v4.3 已安装，不再检查")
            elif "prc" not in got or got["prc"] not in (0, 1, 2) or not summ.get("vllm"):
                res = lines[-1] if lines else "没有输出"
                for comp in ("vllm", "vllm_ascend"):
                    it.add(GROUP[comp], "FAIL", "诊断补丁的预检没有运行完：%s" % res)
            else:
                for comp in ("vllm", "vllm_ascend"):
                    component_items(it, comp, surf[comp], rows, summ.get(comp, ""), allow)
                p2d_items(it, rows, summ.get("p2d", ""))
                if got["prc"] == 2 and not (it.fails("vLLM") or it.fails("vllm-ascend")):
                    it.add("vLLM", "FAIL", "STOP：诊断补丁的预检 %s" % (lines[-1] if lines else "没有输出"))
                if got["prc"] == 2 and not is_image and not any(r[0] == "PATCHED" for r in rows):
                    exports.append(name)
            # Mooncake
            said = []
            for group, kind, s in ev:
                if is42 and group == "Mooncake" and k.get("mc_lib") == m.MC_NEW:
                    continue
                if group == "Mooncake" and kind == "say":
                    said.append(s.strip())
                elif group == "Mooncake" and kind in ("ok", "fail"):
                    it.add("Mooncake", "OK" if kind == "ok" else "FAIL", strip(label, s), said)
                    said = []
            if k.get("mc_lib") == m.MC_NEW and is42:
                it.add("Mooncake", "FAIL", "Mooncake 库为替换库 v4，由已装的 v4.2.x 换上：按 v4.2.x 的备份还原后应为现场原库，再检查")
            if not any(r[0] == "Mooncake" for r in it.rows):
                it.add("Mooncake", "FAIL", "Mooncake 库没有核对（容器内的检查没有运行）")
            if k.get("mc_lib", "").startswith("other"):
                # the precheck step stops here without the Mooncake precheck; its output is printed for the bring-back
                rc, out, err = m.dexec(name, ["python3", "-I", "-S", "-B", "-"], 600,
                                       open(m.mc_precheck_path(), encoding="utf-8").read())
                res_mc = next((x.split("=", 1)[1] for x in out.splitlines()[::-1] if x.startswith("mc_pre result=")), "")
                build = next((x.rsplit("result=", 1)[1].split()[0] for x in out.splitlines()
                              if x.startswith("mc_build ") and "result=" in x), "")
                it.add("Mooncake", "INFO", "换库前核对脚本的输出（只供带回，不改变判定）：结果 %s，编译内容 %s"
                       % (res_mc or "无", build or "无"), (out + err).splitlines()[-21:])
                bring.add(name)
            # signs of the earlier panel 2, the process line
            if k.get("state") != "installed" and it.fails() and label not in v42_found:
                signs = old_panel_signs(m, name, k, rows)
                if signs:
                    it.add("容器", "INFO", "有旧面板二补丁的迹象（%s）。新容器由未打补丁的备份新建时，该容器的结果不代表新容器，"
                                         "用 --image 核对该备份" % "；".join(signs))
                    notes.append("%s 有旧面板二补丁的迹象：新容器由未打补丁的备份新建时，用 --image 核对该备份" % label)
            for group, kind, s in ev:
                if kind == "info" and "vLLM 进程" in s:
                    it.add("容器", "INFO", strip(label, s))
            if is_image:
                left = left_over(m, one_off.get(name, []))
                if left is None:
                    it.add("容器", "FAIL", "不能核对一次性容器是否已删除（docker ps 没有执行成功）")
                elif left:
                    it.add("容器", "FAIL", "一次性容器没有删除：%s；执行 docker rm -f %s" % ("、".join(left), " ".join(left)))
                else:
                    it.add("容器", "OK", "一次性容器 %d 个均已删除" % len(one_off.get(name, [])))
            finished.add(name)
            print_items(it, lines)
    except (Interrupted, KeyboardInterrupt):
        # stopped by Ctrl-C or SIGTERM: the one-off containers started so far, after up to 10 seconds for --rm
        stopped = True
        print("")
        print("检查被中断，核对已起的一次性容器")
        names_all = [x for v in one_off.values() for x in v]
        left = left_over(m, names_all)
        for _ in range(10):
            if not left:
                break
            time.sleep(1)
            left = left_over(m, names_all)
        if left is None:
            mat_bad.append("不能核对一次性容器是否已删除（docker ps 没有执行成功）")
        elif left:
            mat_bad.append("一次性容器没有删除：%s；执行 docker rm -f %s" % ("、".join(left), " ".join(left)))
        elif names_all:
            print("OK    一次性容器 %d 个均已删除" % len(names_all))
        mat_bad.append("检查被中断，结果不完整")
        for x in mat_bad[-2:]:
            print("FAIL  " + x)

    print("")
    print("==== 结果（补丁提前检查）====")
    res = ["FAIL：%s" % x[:120] for x in mat_bad]
    n_ok = sum(1 for kind, s in o.material if kind == "ok")
    n_bad = len(mat_bad)
    for name, is_image in targets:
        label = ("镜像 %s" % name) if is_image else ("容器 %s" % name)
        it = results.get(name)
        if it is None or name not in finished:
            res.append("%s：未完成（检查被中断）" % label)
            continue
        n_ok += sum(1 for r in it.rows if r[1] == "OK")
        n_bad += len(it.fails())
        if any(r[2].startswith("本机没有") or r[2].startswith("容器未运行") for r in it.fails()):
            res.append("%s：FAIL：%s" % (label, it.fails()[0][2][:110]))
            continue
        if label in v42_found:
            res.append("%s：FAIL：已装 v4.2.x 诊断补丁，各组件不能判定" % label)
            continue
        parts = []
        for g in ("容器", "vLLM", "vllm-ascend", "Mooncake"):
            f = it.fails(g)
            parts.append("%s %s" % (g, "OK" if not f else "FAIL（%s）" % brief(f[0][2])))
        res.append("%s：%s" % (label, "；".join(parts)))
    if v42_found:
        res.append("已装 v4.2.x 诊断补丁：%s。先用 v4.2.x 的集群侧脚本按备份还原，再检查" % "、".join(v42_found))
    res += notes
    if exports:
        res.append("有 STOP：在容器 %s 中导出涉及的函数（使用说明第五部分），与本屏输出一起带回" % "、".join(exports))
    elif bring or n_bad:
        res.append("带回本屏输出")
    if len(res) > MAX_RESULT - 1:
        res = res[:MAX_RESULT - 2] + ["另有 %d 行，见上方各项" % (len(res) - (MAX_RESULT - 2))]
    for x in res:
        print(x)
    print("RESULT: %s" % ("OK（%d 项 OK）" % n_ok if not n_bad else "FAIL %d 项，OK %d 项" % (n_bad, n_ok)))
    return 0 if not n_bad else 1


def print_items(it, lines):
    for g in ("容器", "vLLM", "vllm-ascend", "Mooncake"):
        rows = [r for r in it.rows if r[0] == g]
        if not rows:
            continue
        print("[%s]" % g)
        for _, v, text, detail in rows:
            print("  %-5s %s" % (v, text))
            for d in detail:
                print("          " + d)
    if lines:
        print("[诊断补丁预检脚本的输出]")
        for x in lines:
            print("      " + x[:200])


if __name__ == "__main__":
    sys.exit(main())
