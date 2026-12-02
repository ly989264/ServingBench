# test-glm53 面板二 v4.2 → v4.2.1 增量更新操作单

## 总览

**内容。** 把已部署的面板二 v4.2 更新为 v4.2.1，不停机。v4.2.1 有两类改动：

- **看板（只在监控机）：**
  1. 删除看板顶部的「采集状态」行及其中的「最近文档距今秒数」「段定义变化」；
  2. 「D 侧分段时延分布」和「D 侧分段明细」中，「第一步」「第二步起 · 每步」两个组标题下各加一行合计：「第一步合计」「第二步起 · 每步合计」；
  3. 「Top-100 最慢请求」中「命中率」保留 2 位小数；
  4. 行标题「最慢请求 · 排序依据：…」改为「最慢请求」；
  5. 删除看板最下面的「请求文档」。
- **P 的 KV 读取段（集群侧和监控机）：** P 侧 start_load_kv 下的 submit 和 wait_for_transfer 分开取值：
  - wait_for_transfer 为 Mooncake 读取调用 `mooncake_get` 的时长；
  - submit 为读取任务的处理时长减去 Mooncake 读取调用的时长，异步加载时另加后台读取线程中的入队等待；
  - 二者之和为 start_load_kv。

  这一项改的是段定义 `segments.json` 和采集进程，看板随之重新生成。

**现场事实。** test-glm53 的 P 为同步加载（`load_async=0`，`use_layerwise` 未设置），没有入队等待：submit 为 vLLM 一侧在调用 Mooncake 读取之前的处理，wait_for_transfer 为 Mooncake 读取调用。glm53-0、glm53-1、glm53-2 的 P 同为同步加载。

**不改的部分。** 诊断补丁、Mooncake 替换库 v4、vLLM 的启动文件、ClickHouse、建表任务和入库进程都不改，也不重启。

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.2.1.tar` | 面板二 v4.2.1 的全部程序，比 v4.2 只多改了段定义、采集进程、集群侧脚本、生成看板脚本和看板样式模板。集群各机器用其中的 `cluster/`；监控机解到宿主机的 `releases/vllm-test-panel2/v4.2.1/` |
| 集群侧脚本 `pd_diag_node.py`（v4.2.1） | 第 2 步解到集群各机器宿主机的 `/root/pd-diag/v4.2.1/cluster/`。新增子命令 `update-segments`：只更新段定义和采集进程，不停机，见第 4 步。安装状态、备份和日志沿用 v4.2 的目录（宿主机 `/root/pd-diag-v4.2/`，容器内 `/data/pd-diag/backup-v4.2/`），`check`、`rollback` 照常作用于 v4.2 的安装 |
| 段定义 `segments.json` | 各段的取值规则。一份在每个 vLLM 容器内的 `/data/pd-diag/conf/`，由日志过滤器读取，文件变化后 2 秒内自动重读，不重启 vLLM；一份在 proxy 容器内的采集进程目录 `/data/pd-diag/fetcher/` |
| 段定义版本 | 段定义的 `config_id` 加文件 SHA-1 的前 8 位。v4.2 为 `pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf`，v4.2.1 为 `pd-diag-v3.3-extra-glm53-2026-12-02a@fcf78d14`。日志过滤器和采集进程各自报告所用的版本，二者应相同 |
| 采集进程 `pd_fetcher.py` | 运行在 proxy 容器中，按段定义合成请求文档。第 4 步在 proxy 所在机器上停止、装入 v4.2.1 的程序和段定义、再启动；启动后从停止处接着读取各实例 |
| 检查脚本 `panel2_check.py`（v4.2.1） | 第 1 步放到监控机宿主机 `/root/panel2-v4.2.1/`。本操作单用其中的 `update-before`、`release`、`updated`、`data` 四个子命令，都只读 |
| 生成看板任务 `board-test-glm53` | 一次性任务：按库中的段定义和项目 `.env` 中 `PANEL2_VERSION` 所指的发布目录中的程序，写出看板文件 `clusters/test-glm53/boards/vllm-test-panel2-request-test-glm53.json`。Grafana 每 10 秒读取一次看板目录 |

**前提。**

| 项 | 说明 |
|---|---|
| 部署 | 面板二 v4.2 已按「test-glm53 面板二部署操作单」部署完成 |
| 材料 | 取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.1/`：`panel2-v4.2.1.tar`、`panel2-v4.2.1.tar.sha256`、`panel2_check.py` |
| 集群的服务 | test-glm53 在服务；本操作单不停机 |
| 集群各机器、监控机 | 以 root 登录宿主机 |

**对服务的影响。**

| 对象 | 影响 |
|---|---|
| vLLM | 不停机，不重启。日志过滤器在段定义文件变化后 2 秒内重读，请求照常处理 |
| 采集进程 | 第 4 步在 proxy 所在机器上重启一次，停止到重新启动约 10–20 秒。启动后从停止处接着读取各实例内存中的诊断记录，不丢记录；这段时间看板没有新数据 |
| 入库进程、ClickHouse | 不重启。采集进程重启期间入库进程连接失败几次，之后自动恢复。入库进程继续使用 v4.2 的发布目录，其中的程序两版相同 |
| Grafana | 不重启。第 9 步写出新的看板文件后，Grafana 在 10 秒内换上新看板；已打开的看板页面刷新后显示新看板 |
| 第 4 步进行中 | 已更新的机器与还没有更新的采集进程之间段定义版本不同，采集进程的状态中列出这些实例；请求文档照常写出。各机器都执行完第 4 步后一致 |
| 更新前的请求文档 | 保持原样：P 的 start_load_kv 下只有 submit 有值（整个读取任务），wait_for_transfer 为空。时间范围跨过更新时刻时，两种请求一起统计 |

**各步一览。**

| 步 | 在哪台机器 | 内容 | 对服务的影响 |
|---|---|---|---|
| 1 | 集群每台机器、监控机（宿主机） | 放置材料 | 无 |
| 2 | 集群每台机器（宿主机） | 解开并核对发布包 | 无 |
| 3 | 集群每台机器（宿主机） | 更新前只读核对 | 无 |
| 4 | 集群每台机器（宿主机），proxy 所在机器最后 | 更新段定义；proxy 所在机器上另更新采集进程 | 采集进程重启约 10–20 秒，期间看板没有新数据 |
| 5 | 集群每台机器（宿主机） | 更新后只读核对 | 无 |
| 6 | 监控机（宿主机） | 只读核对前提 | 无 |
| 7 | 监控机（宿主机） | 解开发布包 | 无 |
| 8 | 监控机（宿主机） | 备份 `.env`，版本改为 v4.2.1 | 无 |
| 9 | 监控机（宿主机） | 生成看板文件 | Grafana 10 秒内换上新看板 |
| 10 | 监控机（宿主机） | 核对看板数据 | 无 |

先集群侧（第 1–5 步），后监控机（第 6–10 步）：监控机生成看板时要用到集群侧新的段定义。每一步都有回退；整体回退回 v4.2 见附录 A。

**占位符与取值。** 下表之外的名称、路径和端口都已填好。

| 占位符 | 含义 | 取值方法 |
|---|---|---|
| `<本机地址>` | 执行命令的这台机器在集群配置文件 `/root/pd-diag/test-glm53.conf` 中的地址 | 与部署操作单中的取值相同：P 机器上为 P 机器地址，D 机器上为 D 机器地址，proxy 所在机器上为它的地址 |

**执行位置。** 所有命令都在宿主机上以 root 执行；进容器的操作由脚本经 `docker exec` 完成。路径注明「容器内」的在容器中，其余都是宿主机上的路径。

**命令的写法。** 每个代码块是一条命令，逐条复制执行。检查都由脚本完成：集群侧脚本和检查脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令（建目录、复制、解包、改版本号、生成看板）报错时同样停止，带回报错。

---

## 第一部分　集群侧

第 1–5 步在 test-glm53 每台机器的宿主机上各执行一次：先在不是 proxy 所在机器的 P、D 机器上执行，proxy 所在机器最后执行。proxy 与 P 在同一台机器上时，这台机器最后执行。

## 第 1 步：放置材料

**做什么。** 把发布包和它的校验文件放到集群每台机器的 `/root/pd-diag/`，把发布包、校验文件和检查脚本放到监控机的 `/root/panel2-v4.2.1/`。文件取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.1/`，拷贝方式按现场惯例，放到下表的完整路径：

| 文件 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.2.1.tar` | P 机器 | `/root/pd-diag/panel2-v4.2.1.tar` |
| `panel2-v4.2.1.tar.sha256` | P 机器 | `/root/pd-diag/panel2-v4.2.1.tar.sha256` |
| `panel2-v4.2.1.tar` | D 机器 | `/root/pd-diag/panel2-v4.2.1.tar` |
| `panel2-v4.2.1.tar.sha256` | D 机器 | `/root/pd-diag/panel2-v4.2.1.tar.sha256` |
| `panel2-v4.2.1.tar` | proxy 所在机器（不是 P、D 机器时） | `/root/pd-diag/panel2-v4.2.1.tar` |
| `panel2-v4.2.1.tar.sha256` | proxy 所在机器（不是 P、D 机器时） | `/root/pd-diag/panel2-v4.2.1.tar.sha256` |
| `panel2-v4.2.1.tar` | 监控机 | `/root/panel2-v4.2.1/panel2-v4.2.1.tar` |
| `panel2-v4.2.1.tar.sha256` | 监控机 | `/root/panel2-v4.2.1/panel2-v4.2.1.tar.sha256` |
| `panel2_check.py` | 监控机 | `/root/panel2-v4.2.1/panel2_check.py` |

在集群每台机器上建目录（v4.2 部署时已建，重复执行无害）：

```bash
mkdir -p /root/pd-diag
```

没有输出。按现场惯例把两个文件拷到 `/root/pd-diag/`，然后在集群每台机器上核对：

```bash
ls /root/pd-diag/panel2-v4.2.1.tar /root/pd-diag/panel2-v4.2.1.tar.sha256
```

输出这两个文件名。缺文件时报 `No such file or directory`：补拷，再执行本命令。

在监控机上建材料目录：

```bash
mkdir -p /root/panel2-v4.2.1
```

没有输出。按现场惯例把三个文件拷到 `/root/panel2-v4.2.1/`，然后在监控机上核对：

```bash
ls /root/panel2-v4.2.1/panel2-v4.2.1.tar /root/panel2-v4.2.1/panel2-v4.2.1.tar.sha256 /root/panel2-v4.2.1/panel2_check.py
```

输出这三个文件名。文件内容是否完整，由第 2 步和第 6 步的检查核对。

**回退。** 在集群每台机器上删除两个文件：

```bash
rm /root/pd-diag/panel2-v4.2.1.tar /root/pd-diag/panel2-v4.2.1.tar.sha256
```

在监控机上删除材料目录：

```bash
rm -rf /root/panel2-v4.2.1
```

## 第 2 步：解开并核对发布包

**做什么。** 在集群每台机器上解开发布包，集群侧材料在 `/root/pd-diag/v4.2.1/cluster/`；v4.2 的材料目录 `/root/pd-diag/v4.2/` 保留，附录 A 回退时使用。再核对发布包与校验文件一致、解开的材料与其中的 `SHA256SUMS` 一致。

解开发布包：

```bash
tar -xf /root/pd-diag/panel2-v4.2.1.tar -C /root/pd-diag
```

没有输出。

核对：

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py check-package /root/pd-diag/panel2-v4.2.1.tar
```

最后一行应为 `RESULT: OK`。报不一致时，发布包在拷贝中损坏：执行本步的回退，按第 1 步重新拷贝。

**回退。** 删除解开的目录：

```bash
rm -rf /root/pd-diag/v4.2.1
```

## 第 3 步：更新前只读核对

**做什么。** 用 v4.2 的集群侧脚本核对本机现状：各 vLLM 容器的补丁已安装、节点文件能读取、Mooncake 库为替换库 v4；proxy 所在机器上另核对采集进程在读全部 17 个实例。不改动任何东西。

```bash
python3 -I -S -B /root/pd-diag/v4.2/cluster/pd_diag_node.py check /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。不是时停止，不做第 4 步。

**回退。** 只读，无需回退。

## 第 4 步：更新段定义和采集进程

**做什么。** 集群侧脚本 v4.2.1 的 `update-segments` 依次：
1. 核对材料目录中的段定义和采集进程与 `SHA256SUMS` 一致；
2. 对本机每个 vLLM 容器：要求补丁为已安装状态、容器内 `/data/pd-diag/conf/segments.json` 为 v4.2 或 v4.2.1 的一份（是别的内容时不改并报不通过）；先写临时文件再替换，保留原文件的权限和属主；替换后核对内容，并确认节点文件能读取。日志过滤器 2 秒内自动重读，vLLM 不重启；
3. 本机为 proxy 所在机器时：停止采集进程，装入 v4.2.1 的采集进程和段定义（`fetcher.json` 中的设置保留），再启动；等到采集进程读到全部实例，且采集进程与各实例的段定义版本都是 v4.2.1（最多 150 秒）。

先在不是 proxy 所在机器的各机器上执行，proxy 所在机器最后执行：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py update-segments /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。各容器一行「节点文件 segments.json 由 v4.2 换成 v4.2.1」；proxy 所在机器上另有「采集进程已启动，17 个实例都已读到」「采集进程的段定义版本为 pd-diag-v3.3-extra-glm53-2026-12-02a@fcf78d14」「各实例的段定义版本与采集进程相同」。

- 报「N 个实例的段定义版本与采集进程不同」时：先确认其他机器都已执行本命令，再在 proxy 所在机器上重新执行本命令。重复执行无害：段定义已是 v4.2.1 的容器不再改动。
- 完整输出另存在本机的 `/root/pd-diag-v4.2/logs/` 中，文件名以 `update-segments.log` 结尾。

**回退。** 用同一脚本把段定义和采集进程换回 v4.2 的材料目录中的一份。顺序相同，proxy 所在机器最后执行：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py update-segments /root/pd-diag/test-glm53.conf --node <本机地址> --from /root/pd-diag/v4.2/cluster
```

最后一行应为 `RESULT: OK`，各容器一行「由 v4.2.1 换成 v4.2」，proxy 所在机器上采集进程的段定义版本为 `pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf`。

## 第 5 步：更新后只读核对

**做什么。** 用 v4.2.1 的集群侧脚本核对：第 3 步的各项，加上各 vLLM 容器的节点文件 `segments.json` 为 v4.2.1；proxy 所在机器上另核对采集进程的段定义版本为 v4.2.1、各实例的段定义版本与采集进程相同。

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py check /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第二部分　监控机侧

以下命令都在监控机的宿主机上以 root 执行。

## 第 6 步：只读核对前提

**做什么。** 检查脚本核对：
- 发布包与校验文件一致；
- 项目 `vllm-test-panel2` 的 `.env` 中 `PANEL2_VERSION=v4.2`，发布目录 `releases/vllm-test-panel2/v4.2/` 在；
- 备份目录 `backup/v4.2.1-vllm-test-panel2-test-glm53/` 中还没有 `.env`，或与现在的 `.env` 相同；
- 入库进程在运行；
- 采集进程的段定义版本已是 v4.2.1（集群侧第 4 步已完成），ClickHouse 的段定义表中已有这一版（入库进程每分钟取一次，最多等 2 分钟）。

```bash
python3 /root/panel2-v4.2.1/panel2_check.py update-before /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 7 步：解开发布包

**做什么。** 把发布包解到项目的发布目录 `releases/vllm-test-panel2/v4.2.1/`，与 v4.2 的发布目录并列；再由检查脚本核对解开的文件和运行镜像。

```bash
tar -xf /root/panel2-v4.2.1/panel2-v4.2.1.tar -C /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

```bash
python3 /root/panel2-v4.2.1/panel2_check.py release /data/grafana/panels/projects/vllm-test-panel2
```

最后一行应为 `RESULT: OK`。

**回退。** 在第 8 步回退之后执行，删除 v4.2.1 的发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.2.1
```

## 第 8 步：备份 `.env`，版本改为 v4.2.1

**做什么。** 把项目的 `.env` 备份到 `backup/v4.2.1-vllm-test-panel2-test-glm53/`，再把其中 `PANEL2_VERSION=v4.2` 一行改为 `PANEL2_VERSION=v4.2.1`。之后生成看板任务使用 v4.2.1 的发布目录。正在运行的入库进程不受影响：它的挂载在创建时已确定，不重新创建。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53
```

没有输出。

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/.env /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/
```

没有输出。

改版本号：

```bash
sed -i 's/^PANEL2_VERSION=v4\.2$/PANEL2_VERSION=v4.2.1/' /data/grafana/panels/projects/vllm-test-panel2/.env
```

没有输出。改动的结果由第 9 步的检查核对。

**回退。** 从备份恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

## 第 9 步：生成看板文件

**做什么。** 生成看板任务用 v4.2.1 的程序和库中最新的段定义（v4.2.1）写出看板文件；Grafana 在 10 秒内读到。再由检查脚本核对：
- `.env` 中 `PANEL2_VERSION=v4.2.1`，其余各行与备份相同；
- 采集进程的段定义版本与发布目录中 v4.2.1 的段定义相同，各实例相同；
- 入库进程挂载的仍是 v4.2 的发布目录；
- 看板文件和 Grafana 中的看板都是 v4.2.1 的看板：没有「采集状态」行和「请求文档」，行标题为「最慢请求」，D 侧有两行合计，命中率 2 位小数（最多等 2 分钟）。

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为段定义版本 `pd-diag-v3.3-extra-glm53-2026-12-02a@fcf78d14`、两侧段数、panel 数和文件名。

```bash
python3 /root/panel2-v4.2.1/panel2_check.py updated /data/grafana/panels/projects/vllm-test-panel2 test-glm53 v4.2.1
```

最后一行应为 `RESULT: OK`。

**回退。** 先执行第 8 步的回退（`.env` 恢复为 v4.2），再用 v4.2 的程序按 v4.2 的段定义版本重新生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53 python3 /app/scripts/generate.py --env /conf/grafana.env --out /boards/vllm-test-panel2-request-test-glm53.json --config-version pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf
```

最后一行为段定义版本 `pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf`、两侧段数、panel 数和文件名。命令中写明段定义版本，是因为库中最新写入的一版仍是 v4.2.1。

## 第 10 步：核对看板数据

**做什么。** 检查脚本经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据；没有数据时每 10 秒重查一次，最多等 2 分钟。集群有流量约 1 分钟后执行。

```bash
python3 /root/panel2-v4.2.1/panel2_check.py data /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

更新完成后，按 ServingBench 仓库 `面板二-test-glm53-v4.2.1/功能测试/test-glm53_面板二功能测试说明.zh-CN.md` 做功能测试，从其中第 1 步开始：v4.2.1 的功能测试脚本与采集进程一样直接连接各实例，不经宿主机上设置的 HTTP 代理，用它替换各机器上 v4.2 的脚本。

**回退。** 只读，无需回退。

---

## 附录 A　整体回退回 v4.2

回退把集群各容器的节点文件 `segments.json` 和采集进程换回 v4.2 的，把监控机的 `.env` 和看板换回 v4.2 的；同样不停机，影响与更新相同（采集进程重启约 10–20 秒）。先集群侧，后监控机。

**集群侧。** 在每台机器的宿主机上执行，先在不是 proxy 所在机器的各机器上执行，proxy 所在机器最后执行。

换回 v4.2 的段定义和采集进程：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py update-segments /root/pd-diag/test-glm53.conf --node <本机地址> --from /root/pd-diag/v4.2/cluster
```

最后一行应为 `RESULT: OK`。

用 v4.2 的集群侧脚本核对（与第 3 步相同）：

```bash
python3 -I -S -B /root/pd-diag/v4.2/cluster/pd_diag_node.py check /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

**监控机。**

从备份恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

用 v4.2 的程序按 v4.2 的段定义版本重新生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53 python3 /app/scripts/generate.py --env /conf/grafana.env --out /boards/vllm-test-panel2-request-test-glm53.json --config-version pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf
```

最后一行为段定义版本 `pd-diag-v3.3-extra-glm53-2026-11-20a@ed7bcbcf`、两侧段数、panel 数和文件名。

核对回退的结果（`.env` 与备份相同，采集进程和各实例为 v4.2 的段定义，看板文件和 Grafana 中的看板为 v4.2 的看板）：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py updated /data/grafana/panels/projects/vllm-test-panel2 test-glm53 v4.2
```

最后一行应为 `RESULT: OK`。

删除 v4.2.1 的发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.2.1
```

没有输出。之后按第 1、2 步的回退命令删除集群各机器和监控机上的 v4.2.1 材料。备份目录 `backup/v4.2.1-vllm-test-panel2-test-glm53/` 保留。

**回退后的已知情况。**
- 回退期间写入的请求文档按 v4.2 的段定义计算；更新期间写入的请求文档保持 v4.2.1 的取值。
- ClickHouse 的段定义表中保留 v4.2.1 一版，不影响按 v4.2 版本生成的看板。

## 附录 B　段的取值（v4.2.1）

P 侧 start_load_kv 的来源为读取任务记录 `pool_task[operation=load]`（终态 succeeded、backend_failure、unknown_result、exception）：

| 段 | 取值 | 同步加载（现场） | 异步加载 |
|---|---|---|---|
| start_load_kv | submit 与 wait_for_transfer 之和 | 整个读取任务，读取期间这一步的其他请求一起等待 | 后台读取线程中的入队等待加上读取 |
| submit | `duration_ns` − `associated_stages.backend_mooncake_get.duration_ns`，加 `counters.queue_wait_ns` | 读取前处理（没有入队等待） | 入队等待加上读取前处理 |
| wait_for_transfer | `associated_stages.backend_mooncake_get.duration_ns` | Mooncake 读取调用 | Mooncake 读取调用 |

- 这里的 wait_for_transfer 是整个 Mooncake 读取调用，含查询对象元数据、Mooncake 内部提交传输和等待传输完成；P 侧「后台任务」中 put 下的 wait_for_transfer 只含等待传输，二者含义不同。
- 读取任务没有调用 Mooncake 时（例如读取前出错），submit 只计入队等待（同步加载时为空），wait_for_transfer 为空，start_load_kv 随之偏小。没有为这种情况加后备来源：段定义的条件只能按记录的顶层字段区分，区分不出「没有调用 Mooncake」，按 `status=exception` 取整段时长会把调用过 Mooncake 的出错任务重复计入。
- D 侧的段不变。
