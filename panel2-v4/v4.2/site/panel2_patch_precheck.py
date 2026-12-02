#!/usr/bin/env python3
"""集群侧补丁提前检查：上线之前、新容器还没有新建时，在集群的每台机器上只读核对现有的 vLLM 容器，
提前发现操作单第 6 步（glm53-1 为第 15 步）预检中不会通过的项。

  python3 -I -S -B panel2_patch_precheck.py [--kit <集群侧材料目录>] [--allow <事实编号>,...] <容器名> [<容器名> ...]
  python3 -I -S -B panel2_patch_precheck.py [--kit <集群侧材料目录>] --image <镜像> [<容器名> ...]
  python3 -I -S -B panel2_patch_precheck.py                     不给容器名：列出本机的容器

核对的内容与第 6 步相同，判定由发布包中的集群侧脚本 pd_diag_node.py 完成（本脚本从 --kit 目录载入它，调用同一组函数）：
  - 集群侧材料与 SHA256SUMS 一致；
  - 容器中诊断补丁的安装状态；诊断补丁的预检 pd_diag_precheck.py：vLLM、vllm-ascend 中补丁要改的文件和函数，
    mooncake_connector.py 的结构核对条件和在内存中试重放一次；
  - 容器中的 Mooncake 库：现场原库时运行换库前核对脚本 mooncake_precheck.py，结果应为 ok_replace。
  第 6 步中启动文件的一项不核对（启动文件由集群配置文件给出，本脚本不读集群配置文件）。
  另报告容器中旧面板二补丁的迹象（p2d 补丁已装、Mooncake 为更早的替换库），只作提示，不改变判定。

--image <镜像>：核对一个镜像，例如由旧容器备份得到的镜像。用该镜像起一个一次性容器，只运行上述检查：
  docker run --rm -i --pull never --network none --read-only --memory 1g --cap-drop ALL
  --security-opt no-new-privileges --log-driver none --name panel2-patch-precheck-<进程号>-<序号>
  --entrypoint python3 <镜像> -I -S -B -
  --entrypoint 覆盖镜像自带的入口和 CMD，不启动 vLLM；不挂载目录（包括 /data），不映射设备（包括 NPU），
  不用 --privileged，不联网；检查结束后容器即删除，脚本再用 docker ps -a 核对这些容器确已删除（检查超时，
  或本脚本被 Ctrl-C、SIGTERM、SIGHUP 中断时同样核对），有残留时报不通过并给出 docker rm -f 命令。镜像要已在本机。

只读：本脚本不写文件，不发信号，不启动或停止 vLLM。在容器中运行的检查与第 6 步相同：经 docker exec 以
python3 -I -S -B 运行，从标准输入读入检查脚本，不写容器内的任何文件（包括 /tmp）。
以 root 执行（需要访问 docker）；标准库，Python 3.6 及以上。
"""
import importlib.util
import os
import signal
import subprocess
import sys
import time

DEFAULT_KIT = "/root/pd-diag/v4.2.3/cluster"
RUN_IMAGE = ["docker", "run", "--rm", "-i", "--pull", "never", "--network", "none", "--read-only", "--memory", "1g",
             "--cap-drop", "ALL",
             "--security-opt", "no-new-privileges", "--log-driver", "none"]
MAX_RESULT = 15


def usage(msg=""):
    if msg:
        print(msg)
    print(__doc__.split("\n\n")[1])
    return 2


class Report:
    """The calls pd_diag_node makes on its output object (ok, fail, info, say, detail), per checked target."""

    def __init__(self):
        self.target, self.skip_prefix = None, None
        self.bad, self.n_ok, self.fails, self.details = 0, 0, {}, []

    def start(self, target, skip_prefix):
        self.target, self.skip_prefix = target, skip_prefix
        self.fails.setdefault(target, [])

    def _skipped(self, s):
        return self.skip_prefix and s.startswith(self.skip_prefix)

    def say(self, s):
        print(s, flush=True)

    def detail(self, s):
        self.details.append(s)

    def ok(self, s):
        if self._skipped(s):
            return
        self.n_ok += 1
        self.say("通过    " + s)

    def info(self, s):
        self.say("INFO  " + s)

    def fail(self, s):
        if self._skipped(s):
            return
        self.bad += 1
        self.fails.setdefault(self.target, []).append(s)
        self.say("不通过：" + s)


def load_node_script(kit):
    path = os.path.join(kit, "pd_diag_node.py")
    spec = importlib.util.spec_from_file_location("pd_diag_node", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def docker_names(m):
    rc, out, err = m.run(["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}"], 60)
    return rc, out, err


def list_containers(m):
    rc, out, err = docker_names(m)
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


def old_panel_signs(m, name, k, lines):
    """Signs of an earlier panel-2 installation in a container whose v4.2 state is not installed."""
    signs = []
    own = sorted(set(m.agent_data()["new"]) | set(m.agent_data()["own_p2d"]))
    rc, out, err = m.dexec(name, ["python3", "-I", "-S", "-B", "-c", NEW_FILES_PRESENT] + own, 60)
    got = m.kv(out).get("present", "")
    if got.isdigit() and int(got):
        signs.append("诊断补丁新增的 %d 个文件中已有 %s 个" % (len(own), got))
    if any("已装 p2d 补丁" in x for x in lines):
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


class Interrupted(Exception):
    pass


def on_term(signum, frame):
    raise Interrupted()


def main():
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):
        print("要用 python3 -I -S -B 运行")
        return 3
    argv, kit, allow, images, names = sys.argv[1:], DEFAULT_KIT, [], [], []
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
        elif a in ("-h", "--help"):
            return usage()
        elif a.startswith("-"):
            return usage("未知参数 %s" % a)
        else:
            names.append(a)
    if not os.path.isfile(os.path.join(kit, "pd_diag_node.py")):
        print("%s 中没有 pd_diag_node.py：先按操作单第 1、2 步放置并解开发布包，或用 --kit 指定集群侧材料目录" % kit)
        print("RESULT: 未检查（没有集群侧材料）")
        return 3
    m = load_node_script(kit)
    if not names and not images:
        return list_containers(m)

    o = Report()
    print("面板二 %s 集群侧补丁提前检查：材料 %s，%s" % (m.RELEASE, kit, "、".join(
        ["容器 %s" % x for x in names] + ["镜像 %s" % x for x in images])))
    m.check_sums(o)

    # the same functions as step 6, with docker exec replaced by a one-off container for an image
    seen, image_set = {}, set(images)
    orig_dexec, orig_agent, orig_lines = m.dexec, m.agent, m.precheck_lines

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
        prc, lines = orig_lines(n, conf)
        seen.setdefault(n["container"], {})["lines"] = lines
        seen[n["container"]]["prc"] = prc
        return prc, lines

    orig_running, orig_tag = m.container_running, m.tag

    def container_running(c):
        return True if c in image_set else orig_running(c)

    def tag(n):
        return ("镜像 %s" if n["container"] in image_set else "容器 %s") % n["container"]

    m.dexec, m.agent, m.precheck_lines, m.container_running, m.tag = dexec, agent, precheck_lines, container_running, tag
    conf = {"allow": allow}
    checked = set()
    targets = [(x, False) for x in names] + [(x, True) for x in images]
    notes, exports, old, bring = [], [], set(), set()
    signal.signal(signal.SIGTERM, on_term)
    signal.signal(signal.SIGHUP, on_term)
    stopped, finished = False, set()
    try:
        for name, is_image in targets:
            label = ("镜像 %s" % name) if is_image else ("容器 %s" % name)
            n = {"side": "", "container": name, "start": ""}
            print("")
            print("---- %s ----" % label)
            o.start(name, "%s：启动文件 " % m.tag(n))
            if is_image:
                rc, out, err = m.run(["docker", "image", "inspect", "-f", "{{.Id}}", name], 60)
                if rc != 0:
                    o.fail("%s：本机没有这个镜像（docker image inspect：%s）" % (label, m.last_line(out, err)))
                    continue
                o.info("%s：用该镜像起一次性容器检查（入口改为 python3，不启动 vLLM；不挂载目录和设备，无网络，"
                       "只读文件系统，内存上限 1 GiB，结束即删除）" % label)
            else:
                running = m.container_running(name)
                if running is None:
                    o.fail("%s：本机没有这个容器（docker ps -a 列出本机的容器）" % label)
                    continue
                if not running:
                    o.fail("%s：容器未运行，不能经 docker exec 检查；可由它的镜像用 --image 检查" % label)
                    continue
            m.container_precheck(n, conf, o)
            checked.add(name)
            got = seen.get(name, {})
            k, lines = got.get("k", {}), got.get("lines", [])
            if k.get("state") != "installed" and o.fails.get(name):
                signs = old_panel_signs(m, name, k, lines)
                if signs:
                    o.info("%s：有旧面板二补丁的迹象（%s）。新容器由未打补丁的备份新建时，该容器的结果不代表新容器，"
                           "用 --image 核对该备份" % (label, "；".join(signs)))
                    notes.append("%s 有旧面板二补丁的迹象：新容器由未打补丁的备份新建时，用 --image 核对该备份" % label)
                    old.add(name)
            if "prc" in got and got["prc"] not in (0, 1) and not is_image and name not in old:
                exports.append(name)
            if k.get("mc_lib", "").startswith("other"):
                # step 6 stops here without the Mooncake precheck; its output is printed for the bring-back only
                rc, out, err = m.dexec(name, ["python3", "-I", "-S", "-B", "-"], 600,
                                       open(m.mc_precheck_path(), encoding="utf-8").read())
                res_mc = next((x.split("=", 1)[1] for x in out.splitlines()[::-1] if x.startswith("mc_pre result=")), "")
                build = next((x.rsplit("result=", 1)[1].split()[0] for x in out.splitlines()
                              if x.startswith("mc_build ") and "result=" in x), "")
                o.info("%s：换库前核对脚本的输出（只供带回，不改变判定）：" % label)
                for x in (out + err).splitlines()[-21:]:
                    o.say("      " + x)
                notes.append("%s 的 Mooncake 库不是已知版本：带回上方换库前核对的输出（结果 %s，编译内容 %s）"
                             % (label, res_mc or "无", build or "无"))
                bring.add(name)
            if is_image:
                left = left_over(m, one_off.get(name, []))
                if left is None:
                    o.fail("%s：不能核对一次性容器是否已删除（docker ps 没有执行成功）" % label)
                elif left:
                    o.fail("%s：一次性容器没有删除：%s；执行 docker rm -f %s" % (label, "、".join(left), " ".join(left)))
                else:
                    o.ok("%s：一次性容器 %d 个均已删除" % (label, len(one_off.get(name, []))))
            finished.add(name)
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
        o.start(None, None)
        if left is None:
            o.fail("不能核对一次性容器是否已删除（docker ps 没有执行成功）")
        elif left:
            o.fail("一次性容器没有删除：%s；执行 docker rm -f %s" % ("、".join(left), " ".join(left)))
        elif names_all:
            o.ok("一次性容器 %d 个均已删除" % len(names_all))
        o.fail("检查被中断，结果不完整")

    print("")
    print("==== 结果（补丁提前检查）====")
    res = ["%s不通过：%s" % ("" if stopped else "材料：", x[:120]) for x in o.fails.get(None, [])]
    for name, is_image in targets:
        label = ("镜像 %s" % name) if is_image else ("容器 %s" % name)
        f = o.fails.get(name, [])
        first = f[0][len(label) + 1:] if f and f[0].startswith(label + "：") else (f[0] if f else "")
        if f:
            res.append("%s：不通过 %d 项：%s" % (label, len(f), first[:110]))
        else:
            res.append("%s：%s" % (label, "通过" if name in finished else "未完成（检查被中断）"))
    res += notes
    if exports:
        res.append("诊断补丁的预检没有通过：按操作单附录 C 导出涉及的函数（容器 %s），与本屏输出一起带回" % "、".join(exports))
    elif bring or any(o.fails.get(x) for x in checked - old):
        res.append("带回本屏输出")
    if len(res) > MAX_RESULT - 1:
        res = res[:MAX_RESULT - 2] + ["另有 %d 行，见上方各项" % (len(res) - (MAX_RESULT - 2))]
    for x in res:
        print(x)
    print("RESULT: %s" % ("OK（%d 项通过）" % o.n_ok if not o.bad else "不通过 %d 项，通过 %d 项" % (o.bad, o.n_ok)))
    return 0 if not o.bad else 1


if __name__ == "__main__":
    sys.exit(main())
