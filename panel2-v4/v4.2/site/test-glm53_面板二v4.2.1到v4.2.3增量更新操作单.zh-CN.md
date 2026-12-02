# test-glm53 面板二 v4.2.1 → v4.2.3 增量更新操作单

## 总览

**内容。** 把已部署的面板二 v4.2.1 更新为 v4.2.3，不停机。改动只在看板：「D 侧分段时延分布」和「D 侧分段明细」中，「第一步合计」移到「第一步」一组的最下面，「第二步起 · 每步合计」移到「第二步起 · 每步」一组的最下面。合计行的取值不变。

**不改的部分。** 集群各机器（vLLM、诊断补丁、Mooncake 替换库、节点文件、采集进程）都不改；监控机上的 ClickHouse、建表任务和入库进程也不改，不重启。v4.2.3 发布包中集群侧运行的程序（诊断补丁、Mooncake 替换库、节点文件、采集进程）与 v4.2.1 相同，集群各机器不需要这个发布包。

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.2.3.tar` | 面板二 v4.2.3 的全部程序。与 v4.2.1 相比，监控机用到的程序中只有生成看板脚本 `scripts/generate.py` 不同。解到监控机宿主机的 `releases/vllm-test-panel2/v4.2.3/`，与 v4.2、v4.2.1 的发布目录并列 |
| 检查脚本 `panel2_check.py`（v4.2.3） | 监控机侧的只读检查。本操作单用其中的 `release`、`board`、`data` 三个子命令 |
| 生成看板任务 `board-test-glm53` | 一次性任务：按库中的段定义和项目 `.env` 中 `PANEL2_VERSION` 所指的发布目录中的程序，写出看板文件 `clusters/test-glm53/boards/vllm-test-panel2-request-test-glm53.json`。Grafana 每 10 秒读取一次看板目录 |

**前提。**

| 项 | 说明 |
|---|---|
| 部署 | 面板二 v4.2.1 已按「test-glm53 面板二 v4.2 → v4.2.1 增量更新操作单」更新完成，项目 `.env` 中为 `PANEL2_VERSION=v4.2.1` |
| 材料 | 取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.3/`：`panel2-v4.2.3.tar`、`panel2-v4.2.3.tar.sha256`、`panel2_check.py` |
| 监控机 | 以 root 登录宿主机 |

**对服务的影响。**

| 对象 | 影响 |
|---|---|
| vLLM、采集进程 | 不涉及 |
| 入库进程、ClickHouse | 不重启。入库进程继续使用 v4.2 的发布目录 |
| Grafana | 不重启。第 4 步写出新的看板文件后，Grafana 在 10 秒内换上新看板；已打开的看板页面刷新后显示新看板 |

**各步一览。** 全部在监控机的宿主机上执行。

| 步 | 内容 | 对服务的影响 |
|---|---|---|
| 1 | 放置材料 | 无 |
| 2 | 解开并核对发布包 | 无 |
| 3 | 备份 `.env`，版本改为 v4.2.3 | 无 |
| 4 | 生成看板文件 | Grafana 10 秒内换上新看板 |
| 5 | 核对看板数据和合计行的位置 | 无 |

每一步都有回退；整体回退回 v4.2.1 见附录 A。

**执行位置与命令的写法。** 所有命令都在监控机的宿主机上以 root 执行。每个代码块是一条命令，逐条复制执行。检查脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令报错时同样停止，带回报错。

---

## 第 1 步：放置材料

**做什么。** 把发布包、校验文件和检查脚本放到监控机的 `/root/panel2-v4.2.3/`。文件取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.3/`，拷贝方式按现场惯例，放到下表的完整路径：

| 文件 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.2.3.tar` | 监控机 | `/root/panel2-v4.2.3/panel2-v4.2.3.tar` |
| `panel2-v4.2.3.tar.sha256` | 监控机 | `/root/panel2-v4.2.3/panel2-v4.2.3.tar.sha256` |
| `panel2_check.py` | 监控机 | `/root/panel2-v4.2.3/panel2_check.py` |

建材料目录：

```bash
mkdir -p /root/panel2-v4.2.3
```

没有输出。按现场惯例把三个文件拷到 `/root/panel2-v4.2.3/`，然后核对：

```bash
ls /root/panel2-v4.2.3/panel2-v4.2.3.tar /root/panel2-v4.2.3/panel2-v4.2.3.tar.sha256 /root/panel2-v4.2.3/panel2_check.py
```

输出这三个文件名。缺文件时报 `No such file or directory`：补拷，再执行本命令。

**回退。** 删除材料目录：

```bash
rm -rf /root/panel2-v4.2.3
```

## 第 2 步：解开并核对发布包

**做什么。** 把发布包解到项目的发布目录 `releases/vllm-test-panel2/v4.2.3/`。解包命令带 `--no-same-owner`，解出的文件属主为执行者 root。再由检查脚本核对：发布包与 `panel2-v4.2.3.tar.sha256` 一致；运行镜像能运行；解开的文件与其中的 `SHA256SUMS` 一致；版本为 v4.2.3；属主为 root:root。

```bash
tar --no-same-owner -xf /root/panel2-v4.2.3/panel2-v4.2.3.tar -C /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

```bash
python3 /root/panel2-v4.2.3/panel2_check.py release /data/grafana/panels/projects/vllm-test-panel2
```

最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：执行本步的回退，按第 1 步重新拷贝。

**回退。** 在第 3 步回退之后执行，删除 v4.2.3 的发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.2.3
```

## 第 3 步：备份 `.env`，版本改为 v4.2.3

**做什么。** 把项目的 `.env` 备份到 `backup/v4.2.3-vllm-test-panel2-test-glm53/`，再把其中 `PANEL2_VERSION=v4.2.1` 一行改为 `PANEL2_VERSION=v4.2.3`。之后生成看板任务使用 v4.2.3 的发布目录。正在运行的入库进程不受影响：它的挂载在创建时已确定，不重新创建。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.3-vllm-test-panel2-test-glm53
```

没有输出。

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/.env /data/grafana/panels/backup/v4.2.3-vllm-test-panel2-test-glm53/
```

没有输出。

改版本号：

```bash
sed -i 's/^PANEL2_VERSION=v4\.2\.1$/PANEL2_VERSION=v4.2.3/' /data/grafana/panels/projects/vllm-test-panel2/.env
```

没有输出。

核对改动的结果：

```bash
grep PANEL2_VERSION /data/grafana/panels/projects/vllm-test-panel2/.env
```

输出 `PANEL2_VERSION=v4.2.3`。不是时执行本步的回退，带回输出。

**回退。** 从备份恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

## 第 4 步：生成看板文件

**做什么。** 生成看板任务用 v4.2.3 的程序和库中最新的段定义写出看板文件；Grafana 在 10 秒内读到。再由检查脚本核对看板文件、Grafana 中的数据源和看板。

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为段定义版本 `pd-diag-v3.3-extra-glm53-2026-12-02a@fcf78d14`、两侧段数、panel 数和文件名。

```bash
python3 /root/panel2-v4.2.3/panel2_check.py board /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 先执行第 3 步的回退（`.env` 恢复为 v4.2.1），再用 v4.2.1 的程序重新生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行与本步相同。

## 第 5 步：核对看板数据和合计行的位置

**做什么。** 检查脚本经 Grafana 执行看板的全部查询（最近 60 分钟），核对：没有查询报错；「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据；「D 侧分段时延分布」「D 侧分段明细」中「第一步合计」「第二步起 · 每步合计」都在该组最下面。没有数据时每 10 秒重查一次，最多等 2 分钟。

```bash
python3 /root/panel2-v4.2.3/panel2_check.py data /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 附录 A　整体回退回 v4.2.1

回退把 `.env` 和看板换回 v4.2.1 的，不停机。

从备份恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

核对版本号：

```bash
grep PANEL2_VERSION /data/grafana/panels/projects/vllm-test-panel2/.env
```

输出 `PANEL2_VERSION=v4.2.1`。

用 v4.2.1 的程序重新生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为段定义版本、两侧段数、panel 数和文件名。Grafana 在 10 秒内换回 v4.2.1 的看板，两行合计回到各组的最上面。

删除 v4.2.3 的发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.2.3
```

没有输出。

删除材料目录：

```bash
rm -rf /root/panel2-v4.2.3
```

没有输出。备份目录 `backup/v4.2.3-vllm-test-panel2-test-glm53/` 保留。
