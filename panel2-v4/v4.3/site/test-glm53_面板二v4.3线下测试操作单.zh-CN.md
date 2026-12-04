# test-glm53 面板二 v4.3 线下测试操作单

## 总览

**内容。** 在线下集群 test-glm53 上，把没有打过补丁的容器升级到面板二 v4.3，分三项：

| 项 | 启动设置 | 内容 | 步 |
|---|---|---|---|
| 线下 1 | V1 模型运行器（glm53-1、glm53-2 的设置） | 放置材料，解开并核对发布包，写集群配置文件，删除监控机上现有的 test-glm53 面板二，安装 v4.3（集群侧和监控机侧），在启动文件中加入和删去环境变量，功能检测 | 1–8 |
| 线下 2 | glm53-0 的设置：D 用 V2 模型运行器，P 按 glm53-0 的设置（V1、V2 都可以） | 删除线下 1 的残留，再按线下 1 的流程从零安装 | 9–16 |
| 线下 3 | 线下 1 或线下 2 的设置 | P 侧 KV 读取段 wait_for_transfer 的逐层核对：三条只读命令 | 17 |

线下 1 和线下 2 开始之前，现场已把 P、D 的各 vLLM 容器还原为没有打过补丁的版本，并已整集群停机：各容器在运行，其中的 vLLM 服务进程已停止。本操作单不做停机、启动和还原；vLLM 由现场在第 7 步和第 15 步中按常规方式启动。

v4.3 在集群各机器的宿主机和各容器中只使用目录 `/data/pd-diag-new`。v4.3 的集群侧脚本不修改启动文件，面板二需要的环境变量由现场在启动文件中加入或删去（第 7 步和第 15 步）。监控机上沿用项目 `vllm-test-panel2`，主机端口为 18190、18191。

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.3.tar` | 面板二 v4.3 的全部程序。集群各机器解到宿主机的 `/data/pd-diag-new/release/v4.3/`，使用其中的 `cluster/`；监控机解到 `/data/grafana/panels/releases/vllm-test-panel2/v4.3/`，由容器以只读方式挂载为容器内的 `/app` |
| 集群侧脚本 `pd_diag_node.py` | 发布包中的脚本，在集群每台机器的宿主机上以 root 执行，经 `docker exec` 操作本机的容器，不连接其他机器。安装状态、备份和日志在宿主机的 `/data/pd-diag-new/node-v4.3/`，容器内的备份在 `/data/pd-diag-new/backup-v4.3/` |
| 集群配置文件 `test-glm53.conf` | 集群侧脚本读取的配置：各 vLLM 容器所在的机器、容器名、启动文件和端口，proxy 所在的机器和容器。由发布包中的模板 `node.conf.example` 填写，集群每台机器上放同一份 `/data/pd-diag-new/test-glm53.conf` |
| 诊断补丁 | 对 vLLM、vllm-ascend 的文件按锚点（文件中唯一出现的一段原文）插入计时调用，另加自有模块；对 `mooncake_connector.py` 重放计时补丁。V1、V2 两种模型运行器都支持 |
| Mooncake 替换库 v4 | 带写入计时的 `libmooncake_store.so`，替换容器中的现场原库 |
| 节点文件 | 容器内 `/data/pd-diag-new/conf/` 下的日志过滤器、日志配置和段定义 `segments.json`。启动文件中加入的环境变量让 vLLM 读到它们 |
| 采集进程 `pd_fetcher.py` | 运行在 proxy 容器中，读取各实例内存中的诊断记录，合成每个请求一份的请求文档，在 9300 端口提供给入库进程。程序和请求摘要日志在 proxy 容器的 `/data/pd-diag-new/fetcher/` |
| 项目 `vllm-test-panel2` | 监控机宿主机上的 `/data/grafana/panels/projects/vllm-test-panel2/`：`compose.yaml` 定义本项目的容器和任务，`.env` 写版本和镜像，`grafana/` 中两个预置文件（数据源、看板提供者）由 Grafana 读取，`clusters/test-glm53/` 是本集群的配置 |
| ClickHouse 容器 `vllm-test-panel2-clickhouse-test-glm53` | 存放请求文档的数据库，主机端口 18190，数据目录为宿主机的 `/data/vllm-test-panel2-clickhouse-test-glm53/` |
| 建表任务 `init-test-glm53` | 一次性任务：建表、设置保留期；可重复执行 |
| 入库进程 `vllm-test-panel2-ingest-test-glm53` | 从采集进程读取请求文档并写入 ClickHouse；状态端口 18191。采集进程没有运行时每 5 秒重试一次 |
| 生成看板任务 `board-test-glm53` | 一次性任务：按库中的段定义写出看板文件 `clusters/test-glm53/boards/vllm-test-panel2-request-test-glm53.json`；Grafana 每 10 秒读取一次看板目录 |
| 填写脚本 `fill_cluster.py` | 发布包中的脚本：把版本与镜像、采集进程地址、文件夹 UID 和三个 ClickHouse 口令填入项目文件，并核对没有遗漏的占位符 |
| 检查脚本 `panel2_check.py` | 监控机侧安装过程的只读检查 |
| 功能测试脚本 `panel2_functest.py` | 发送固定数量的请求，并只读检测集群各机器的诊断记录、监控机的入库进程、ClickHouse 和看板各段 |
| 场景核对脚本 `panel2_scene_check.py` | 只读核对模型运行器与设备计时：`log` 在 P、D 机器上读取 vLLM 日志中的启动行和补丁异常；`db` 在监控机上读取采集进程与各实例的状态、请求文档数和设备计时覆盖率 |
| P 侧读取段核对脚本 `panel2_pload_check.py` | 线下 3 的只读核对，判读方法见材料中的「P 侧读取段核对使用说明」 |
| `tools/` | 监控机宿主机上 `/data/grafana/panels/tools/` 中的共用脚本：`port_check.py`（只读检查端口）、`grafana_reload.py`（让 Grafana 重新读取预置文件） |

**前提。**

| 项 | 说明 |
|---|---|
| 集群各容器 | P、D 的各 vLLM 容器已由现场还原为没有打过补丁的版本；proxy 容器中没有以前版本的采集进程在运行；各 vLLM 容器和 proxy 容器在运行，vLLM 服务进程已停止 |
| 材料 | 取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.3/`，第 1 步放置 |
| 集群各机器 | 以 root 登录宿主机；`python3 -V` 为 3.6 及以上；宿主机的 `/data` 可写 |
| 监控机 | 项目 `vllm-test-panel2` 中装有 test-glm53 的面板二（第 4 步删除）；运行镜像 `python:3.12.16-slim`、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机；`/data/grafana/panels/grafana/folders.yaml` 中有文件夹 `GLM-5.3-test`；Grafana 账号文件 `/root/.vllm-pd-grafana.env` 存在 |

**各步一览。**

| 步 | 执行的机器 | 内容 |
|---|---|---|
| **线下 1** | | |
| 1 | 集群每台机器；监控机 | 放置材料 |
| 2 | 集群每台机器 | 解开并核对发布包 |
| 3 | 集群每台机器 | 写集群配置文件 |
| 4 | 监控机 | 删除现有的 test-glm53 面板二 |
| 5 | 集群每台机器 | 安装 v4.3：集群侧 |
| 6 | 监控机 | 安装 v4.3：监控机侧 |
| 7 | P、D 机器 | 在启动文件中加入和删去环境变量，由现场启动 vLLM |
| 8 | proxy 所在机器；集群每台机器；监控机 | 启动采集进程，功能检测 |
| **线下 2** | | |
| 9 | proxy 所在机器；集群每台机器；监控机 | 删除线下 1 的残留 |
| 10 | 集群每台机器；监控机 | 放置材料 |
| 11 | 集群每台机器 | 解开并核对发布包 |
| 12 | 集群每台机器 | 写集群配置文件 |
| 13 | 集群每台机器 | 安装 v4.3：集群侧 |
| 14 | 监控机 | 安装 v4.3：监控机侧 |
| 15 | P、D 机器 | 在启动文件中加入和删去环境变量，改为 glm53-0 的启动设置，由现场启动 vLLM |
| 16 | proxy 所在机器；集群每台机器；监控机 | 启动采集进程，功能检测（V2 模型运行器） |
| **线下 3** | | |
| 17 | P 机器；proxy 所在机器；监控机 | P 侧读取段逐层核对 |

**占位符与取值。** 下表之外的名称、路径和端口都已填好。

| 占位符 | 含义 | 取值方法 |
|---|---|---|
| `<本机地址>` | 执行命令的这台机器在集群配置文件中的地址 | 集群配置文件中的 `node` 行 |
| `<P 机器地址>` | 运行 P 的机器的地址 | 同上 |
| `<proxy 所在机器的地址>` | 运行 proxy 的机器，采集进程装在其中的 proxy 容器 | 集群配置文件中的 `PROXY_MACHINE` |
| `<服务端口>` | test-glm53 服务入口的端口 | 按常规启动方式确认 |
| `<proxy 容器名>` | proxy 容器的名字（第 9 步） | 集群配置文件中的 `PROXY_CONTAINER` |
| `<vLLM 容器名>` | 本机一个 vLLM 容器的名字（第 9 步） | 集群配置文件中本机的 `node` 行 |
| `<vLLM 日志文件>` | 宿主机上 vLLM 服务进程的日志文件；每个 DP 进程一个文件时写全部文件，用空格隔开 | 按常规启动方式确认 |
| `<启动时刻>` | 现场启动 vLLM 的时刻，格式与 vLLM 日志的时间相同，例如 `12-03 15:20:00` | 启动时记下 |

**执行位置。** 除特别注明外，所有命令都在宿主机上以 root 执行；进容器的操作由脚本经 `docker exec` 完成。路径注明「容器内」的在容器中，其余都是宿主机上的路径。

**命令的写法。** 每个代码块是一条命令，逐条复制执行。每一步的检查由脚本完成：脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令（复制、解包、启动）报错时同样停止，带回报错。集群侧脚本另把安装和启动的完整输出存在各机器宿主机的 `/data/pd-diag-new/node-v4.3/logs/`。

---

## 线下 1　V1 模型运行器

## 第 1 步：放置材料

**做什么。** 在集群每台机器和监控机的宿主机上建材料目录，把下表的文件和目录从 ServingBench 仓库的目录 `面板二-test-glm53-v4.3/` 拷过去，拷贝方式按现场惯例。目录 `vllm-test-panel2/` 和 `rollback/` 整个拷贝（含其中全部文件）。

| 文件或目录 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.3.tar` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar.sha256` |
| `panel2_functest.py` | 集群的每台机器 | `/data/pd-diag-new/panel2_functest.py` |
| `panel2_pload_check.py` | P 机器和 proxy 所在机器 | `/data/pd-diag-new/panel2_pload_check.py` |
| `panel2_scene_check.py` | P 机器和 D 机器 | `/data/pd-diag-new/panel2_scene_check.py` |
| `panel2-v4.3.tar` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar.sha256` |
| `panel2_check.py` | 监控机 | `/root/panel2-v4.3/panel2_check.py` |
| 目录 `vllm-test-panel2/` | 监控机 | `/root/panel2-v4.3/vllm-test-panel2/` |
| 目录 `rollback/` | 监控机 | `/root/panel2-v4.3/rollback-test/` |
| `panel2_functest.py` | 监控机 | `/root/panel2-v4.3/panel2_functest.py` |
| `panel2_pload_check.py` | 监控机 | `/root/panel2-v4.3/panel2_pload_check.py` |
| `panel2_scene_check.py` | 监控机 | `/root/panel2-v4.3/panel2_scene_check.py` |

目录 `rollback/` 在监控机上放为 `rollback-test/`：线上操作单在同名材料目录 `/root/panel2-v4.3/` 中使用 `rollback/`，两者内容不同。

集群的每台机器上建材料目录：

```bash
mkdir -p /data/pd-diag-new
```

监控机上建材料目录：

```bash
mkdir -p /root/panel2-v4.3
```

都没有输出。按现场惯例把上表的文件和目录拷到对应路径，然后核对都已放好。

集群的每台机器：

```bash
ls /data/pd-diag-new/panel2-v4.3.tar /data/pd-diag-new/panel2-v4.3.tar.sha256 /data/pd-diag-new/panel2_functest.py
```

P 机器和 proxy 所在机器另执行：

```bash
ls /data/pd-diag-new/panel2_pload_check.py
```

P 机器和 D 机器另执行：

```bash
ls /data/pd-diag-new/panel2_scene_check.py
```

监控机：

```bash
ls -d /root/panel2-v4.3/panel2-v4.3.tar /root/panel2-v4.3/panel2-v4.3.tar.sha256 /root/panel2-v4.3/panel2_check.py /root/panel2-v4.3/vllm-test-panel2/compose.yaml /root/panel2-v4.3/rollback-test/datasources.yaml /root/panel2-v4.3/panel2_functest.py /root/panel2-v4.3/panel2_pload_check.py /root/panel2-v4.3/panel2_scene_check.py
```

每条命令输出所列的路径。缺少某一项时报 `No such file or directory`：补拷该项，再执行这条命令。发布包的内容由第 2 步和第 6 步的检查核对。

## 第 2 步：解开并核对发布包

**做什么。** 在集群的每台机器上解开发布包，集群侧材料在 `/data/pd-diag-new/release/v4.3/cluster/`；核对发布包与 `panel2-v4.3.tar.sha256` 一致、解开的材料与其中的 `SHA256SUMS` 一致。

建解包目录：

```bash
mkdir -p /data/pd-diag-new/release
```

没有输出。

解开发布包：

```bash
tar --no-same-owner -xf /data/pd-diag-new/panel2-v4.3.tar -C /data/pd-diag-new/release
```

没有输出。

核对发布包和解开的材料：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-package /data/pd-diag-new/panel2-v4.3.tar
```

最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：按第 1 步重新拷贝，再执行本步。

## 第 3 步：写集群配置文件

**做什么。** 由发布包中的模板复制出集群配置文件，按 test-glm53 的实际情况填写，再核对。集群每台机器上的配置文件内容相同：在一台机器上写好后，可按现场惯例拷到其他机器的同一路径。

复制模板：

```bash
cp /data/pd-diag-new/release/v4.3/cluster/node.conf.example /data/pd-diag-new/test-glm53.conf
```

没有输出。按现场惯例编辑 `/data/pd-diag-new/test-glm53.conf`，把 `<…>` 换成实际的值，各项的写法见文件中的注释：

| 行 | 内容 |
|---|---|
| `CLUSTER=` | 集群名 `test-glm53` |
| `node` | 每个 vLLM 容器一行，依次为机器地址、`P` 或 `D`、容器名、启动 vLLM 的启动文件在容器内的完整路径、这个容器中各实例的端口 |
| `PROXY_MACHINE=`、`PROXY_CONTAINER=` | proxy 所在机器的地址和 proxy 容器名，采集进程装在这个容器中 |

填好之后形如（地址、容器名、路径和端口为示例）：

```text
CLUSTER=test-glm53
node 10.1.0.11 P vllm-p /root/start_p.sh 9900
node 10.1.0.21 D vllm-d /root/start_d.sh 9100-9115
PROXY_MACHINE=10.1.0.11
PROXY_CONTAINER=vllm-proxy
```

核对集群配置文件：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-conf /data/pd-diag-new/test-glm53.conf
```

最后一行应为 `RESULT: OK`。报有未填的占位符或格式不对时，按输出修改配置文件，再执行本命令。

## 第 4 步：删除监控机上现有的 test-glm53 面板二

**做什么。** 把项目 `vllm-test-panel2` 恢复为没有安装集群的状态，供第 6 步安装：
- 停止并删除 test-glm53 的 ClickHouse、入库进程等容器；
- 换上删除数据源用的数据源文件和空的看板提供者文件，Grafana 重新读取后删除面板二的数据源和看板；
- 删除 `compose.yaml` 和集群目录，`.env` 只保留 `PORT_BASES` 一行，数据源文件换为空文件；
- 删除 ClickHouse 的数据目录。其中的账号口令与第 6 步新生成的口令不符，留着会使入库进程和看板无法连接 ClickHouse。

结果由第 6 步的第一条检查命令核对：项目中只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件，端口 18190、18191 空闲。

停止并删除 test-glm53 的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml --profile tools down
```

输出各容器的 `Removed`。

换上删除数据源用的数据源文件（内容为 `deleteDatasources` 一项），权限 640、属主 `root:root`：

```bash
install -m 640 -o root -g root /root/panel2-v4.3/rollback-test/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml
```

换上空的看板提供者文件：

```bash
printf 'apiVersion: 1\nproviders: []\n' > /data/grafana/panels/projects/vllm-test-panel2/grafana/dashboards.yaml
```

Grafana 重新读取预置文件，面板二的数据源和看板随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

删除 `compose.yaml` 和集群目录：

```bash
rm -rf /data/grafana/panels/projects/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/clusters
```

`.env` 只保留 `PORT_BASES` 一行：

```bash
sed -i '/^PORT_BASES=/!d' /data/grafana/panels/projects/vllm-test-panel2/.env
```

数据源文件换为空文件：

```bash
printf 'apiVersion: 1\ndatasources: []\n' > /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml
```

删除 ClickHouse 的数据目录：

```bash
rm -rf /data/vllm-test-panel2-clickhouse-test-glm53
```

以上命令除注明的以外都没有输出。

**本步之后 Grafana 中的现象。** 文件夹 `GLM-5.3-test` 中没有面板二的看板，数据源列表中没有 `vllm-test-panel2-clickhouse-test-glm53`；第 6 步数据源重新出现，第 8 步看板重新出现，此前的数据不在新看板中。面板一不受影响。

## 第 5 步：安装 v4.3：集群侧

**做什么。** 在集群的每台机器上依次执行三条命令。

1. 只读预检，不改动任何东西：集群侧材料与 `SHA256SUMS` 一致；本机每个 vLLM 容器在运行，由脚本经 `docker exec` 在容器中运行诊断补丁的预检（vLLM、vllm-ascend 中补丁要改的文件和函数与补丁所依据的版本相同，`mooncake_connector.py` 满足计时补丁的结构要求，并在内存中试重放一次）；容器中的 Mooncake 库是现场原库；启动文件中有启动 vLLM 的一行；本机为 proxy 所在机器时，另核对 proxy 容器的 Python 为 3.9 及以上、容器内 `/data` 剩余至少 19 GiB、9300 端口空闲。
2. 只读核对节点文件目录：脚本按 Docker 记录的挂载，算出各容器的节点文件目录 `/data/pd-diag-new/conf` 在宿主机上的路径，找出本机其他也能看到它的容器，核对其中运行的进程都没有在使用它。
3. 安装：本机每个 vLLM 容器先备份，再安装诊断补丁、换 Mooncake 库、写节点文件。启动文件不改动。本机为 proxy 所在机器时，另在 proxy 容器中装采集进程和它的配置文件 `fetcher.json`，不启动。安装只写 `/data/pd-diag-new` 下的文件和容器中补丁涉及的文件。

预检：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。各容器应报「诊断补丁未安装」、Mooncake 为现场原库；诊断补丁的预检报「有提示」时同样通过；到各实例端口的连接只作提示，vLLM 停止时连不上属正常。启动文件的环境变量只打印以 `INFO` 开头的提示，不计入结果：应为「……中还没有本版本的两行 export，启动 vLLM 之前按操作单加上」；有「……第 n 行是旧面板二的 export（/data/pd-diag/conf），按操作单删除」时，在第 7 步删去这一行。

不是 `RESULT: OK` 时停止，带回「结果」一段。诊断补丁的预检没有通过时，再按附录 A 导出涉及的函数，一起带回。预检报 `FACT_CHANGED` 时，「结果」中列出事实编号；经确认测点语义不变后，在配置文件中加一行 `ALLOW_FACT=<事实编号>`，重新执行本命令。其他不通过项不能放行。

核对共用的目录：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。报「还有其他容器在使用」时停止，带回输出。

安装：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py install /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`，结果段中每个容器写「启动文件未改」。安装可以重复执行：已装好的容器不再改动。报「vLLM 仍在运行」时，先由现场停止该容器中的 vLLM，再执行本命令。

## 第 6 步：安装 v4.3：监控机侧

**做什么。** 在监控机上依次：
1. 只读核对前提：材料中的发布包与 `.sha256` 一致；项目 `vllm-test-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件（第 4 步的结果）；材料中有 test-glm53 的目录；`folders.yaml` 和 Grafana 中有文件夹 `GLM-5.3-test`；端口 18190、18191 空闲；docker 网络 `vllm-pd-monitor` 存在；运行镜像、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机。
2. 把发布包解到项目的发布目录 `releases/vllm-test-panel2/v4.3/`，核对运行镜像（试运行一次）、解开的文件和文件属主（root:root）。
3. 把项目现有的三个文件备份到 `/data/grafana/panels/backup/v4.3-vllm-test-panel2/`，再从材料目录放入 `compose.yaml`、`clusters/test-glm53/` 和两个 `grafana/` 文件，核对。
4. 填写脚本 `fill_cluster.py` 填写：`.env` 中的版本 `PANEL2_VERSION=v4.3` 和两个镜像（`PORT_BASES` 保留）；`clusters/test-glm53/ingest.json` 中采集进程的地址 `http://<proxy 所在机器的地址>:9300`；看板提供者中文件夹 `GLM-5.3-test` 的 UID；新生成的 ClickHouse 管理员、写入、只读三个口令。然后核对没有遗漏的占位符，并用 `docker compose config` 核对 compose 配置。
5. 启动 ClickHouse（首次启动时建库和写入、只读两个账号）、建表任务（建表、设置保留期，完成后退出）和入库进程；Grafana 重新读取预置文件，数据源随之出现；检查脚本等待各容器就绪（最多 3 分钟），核对 ClickHouse 的健康检查、建表任务的结果、入库进程在运行、数据源能连接 ClickHouse，以及入库容器读取采集进程时不经过代理。

核对前提：

```bash
python3 /root/panel2-v4.3/panel2_check.py before /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

解开发布包：

```bash
tar --no-same-owner -xf /root/panel2-v4.3/panel2-v4.3.tar -C /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

核对发布目录：

```bash
python3 /root/panel2-v4.3/panel2_check.py release /data/grafana/panels/projects/vllm-test-panel2
```

最后一行应为 `RESULT: OK`。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-vllm-test-panel2/grafana
```

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/.env /data/grafana/panels/backup/v4.3-vllm-test-panel2/
```

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.3-vllm-test-panel2/grafana/
```

放入 `compose.yaml`：

```bash
cp /root/panel2-v4.3/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/
```

放入集群目录：

```bash
cp -r /root/panel2-v4.3/vllm-test-panel2/clusters /data/grafana/panels/projects/vllm-test-panel2/
```

放入两个 `grafana/` 文件：

```bash
cp /root/panel2-v4.3/vllm-test-panel2/grafana/dashboards.yaml /root/panel2-v4.3/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

以上命令都没有输出。核对备份和放入的文件（与材料逐字节相同，没有多余或缺少的文件）：

```bash
python3 /root/panel2-v4.3/panel2_check.py files /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

填写版本、地址、文件夹 UID 和口令：

```bash
python3 -I /data/grafana/panels/releases/vllm-test-panel2/v4.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-test-panel2 test-glm53 --proxy <proxy 所在机器的地址>
```

每个文件一行「已填写」或「未改（已填好）」，最后一行应为 `RESULT: OK`。

启动 ClickHouse、建表任务和入库进程：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml up -d
```

输出各容器的 `Created`、`Started`、`Healthy`。

Grafana 重新读取预置文件：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。Grafana 的数据源列表中出现 `vllm-test-panel2-clickhouse-test-glm53`。

核对各容器和数据源：

```bash
python3 /root/panel2-v4.3/panel2_check.py up /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。入库进程此时连不上采集进程，每 5 秒重试，属正常：采集进程在第 8 步启动。

## 第 7 步：在启动文件中加入和删去环境变量，由现场启动 vLLM

**做什么。** 在 P、D 每个 vLLM 容器的启动文件中，紧挨启动 vLLM 的命令（`vllm serve`、`launch_online_dp.py`、`run_dp_template.sh` 等）之前，加入下表「加入」的两行，缩进与该命令相同；启动文件中有「删去」的行时删去。修改方式按现场惯例（例如进入容器用编辑器修改）。P、D 两侧加入的内容相同；V1、V2 两种模型运行器加入的内容相同，面板二不需要其他变量。

| 操作 | 行 | 作用 |
|---|---|---|
| 加入 | `export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json` | vLLM 按面板二的日志配置启动，从而载入节点文件目录中的日志过滤器 |
| 加入 | `export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}` | 日志过滤器的模块从节点文件目录载入 |
| 删去 | 值引用 `/data/pd-diag/conf` 的 `VLLM_LOGGING_CONFIG_PATH` 行 | 旧面板二的日志配置。同一变量以最后一次 export 为准，留着会使 vLLM 载入旧的日志过滤器 |
| 删去 | 值含 `/data/pd-diag/conf` 的 `PYTHONPATH` 行 | 旧面板二的模块搜索路径。留着时，排在前面的目录中的日志过滤器生效 |

第 5 步的预检报「第 n 行是旧面板二的 export」时，删去的就是该行；没有报时启动文件中没有要删去的行。旧面板二的其他 `PD_DIAG_*` 变量不改变 v4.3 的行为，可以留在启动文件中。

加入之后启动文件中相关的几行形如（缩进与启动行一致）：

```text
export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json
export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}
vllm serve ...
```

改好之后，由现场按常规方式启动 test-glm53 的 P、D 和 proxy 的服务进程，记下启动的时刻（第 8 步的 `<启动时刻>`）。

**确认。** 第 8 步的核对命令对每个容器打印一行 `INFO  <容器>：启动文件 <路径> 中已有本版本的两行 export`。启动失败或启动日志中有 `undefined symbol` 时停止，带回启动日志中的报错。

## 第 8 步：启动采集进程，功能检测

**做什么。** 在各实例启动完成之后依次：
1. 在 proxy 所在机器上由脚本经 `docker exec` 在 proxy 容器中启动采集进程，同时核对 proxy 容器能连到全部实例的端口。
2. 在集群每台机器上只读核对本机每个容器的补丁状态、启动文件中的环境变量、节点文件和 Mooncake 库；proxy 所在机器上另核对采集进程在读全部实例、最近一次读取在 10 秒内。
3. 在监控机上核对入库进程已连上采集进程（最多等 2 分钟），生成看板并核对：看板「面板二：请求时延拆解（P / D）（test-glm53）」出现在文件夹 `GLM-5.3-test` 中。
4. 功能测试：发送 20 个请求，在集群每台机器上核对本机各实例的诊断记录接口应答、最近 15 分钟的诊断记录为新格式，proxy 所在机器另核对采集进程的段定义、请求文档和请求摘要日志；在监控机上核对入库进程的状态、ClickHouse 中最近 15 分钟的请求文档和各段的值、看板全部查询，「P 侧分段时延分布」「D 侧分段时延分布」中第 1 级各段有值；再经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据。
5. 场景核对：P、D 机器上，vLLM 日志中诊断补丁在每个工作进程启动后写的启动行 `PD_DIAG_STARTUP worker model_runner=…` 全部为 V1 模型运行器（类名以 `model_runner_v1.NPUModelRunner` 结尾），`tp_rank=0` 的 `PD_DIAG_STARTUP worker device_timing=…` 为 `on`，日志中没有诊断补丁的异常（经过补丁模块的 Traceback，提到补丁模块或 `PD_DIAG` 的 WARNING、ERROR 行）；监控机上，采集进程和各实例最近 3 分钟有状态文档，段定义版本为 v4.3，有经过 P 和 D 的请求文档，P 的 forward、sampling，D 的 forward、sampling、prepare_inputs、lm_head、draft，各阶段有设备计时值的步不少于 99%。

proxy 所在机器，启动采集进程：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py start-fetcher /data/pd-diag-new/test-glm53.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令；采集进程已在运行时，重复执行不会再启动一个。

集群的每台机器，只读核对：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`，补丁状态显示版本 v4.3。P、D 机器上每个容器另有一行 `INFO  <容器>：启动文件 <路径> 中已有本版本的两行 export`；写「还没有本版本的两行 export」或「是旧面板二的 export」时，回到第 7 步核对启动文件。proxy 所在机器另有一行 `INFO  proxy 来源：关，属正常：本版本不读取 proxy`。以 `INFO` 开头的行不计入结果。

监控机，核对对接：

```bash
python3 /root/panel2-v4.3/panel2_check.py linked /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

监控机，生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为看板的段数、panel 数和文件名。

监控机，核对看板文件和 Grafana 中的看板：

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

proxy 所在机器，发送请求：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_functest.py send http://<proxy 所在机器的地址>:<服务端口> --count 20
```

最后一行应为 `RESULT: OK`。报模型名不对时，在命令末尾加 `--model <模型名>` 重新执行。

集群的每台机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_functest.py node /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

监控机：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_functest.py monitor /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

监控机，核对看板的查询和数据：

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。看板上没有 P 侧 api 网关和 P、D 的 LB proxy 各段（附录 B 第 1 条）。

场景核对中，`<启动时刻>` 写第 7 步记下的启动时刻，格式与 vLLM 日志的时间相同，例如 `"12-03 15:20:00"`：脚本只看这一时刻之后的日志行。日志文件中只有本次启动的内容时，可去掉 `--since` 及其取值。

P 机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_scene_check.py log v1 P <vLLM 日志文件> --since "<启动时刻>"
```

D 机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_scene_check.py log v1 D <vLLM 日志文件> --since "<启动时刻>"
```

监控机：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_scene_check.py db v1 /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

场景核对三条命令的最后一行都应为 `RESULT: OK（n 项通过）`。带回全部输出。

---

## 线下 2　glm53-0 的启动设置（D 用 V2 模型运行器）

开始之前，现场已把 P、D 的各 vLLM 容器还原为没有打过补丁的版本，并已整集群停机。集群各机器和监控机上仍留有线下 1 安装的 v4.3，由第 9 步删除。

## 第 9 步：删除线下 1 的残留

**做什么。** 删除线下 1 安装的 v4.3 留下的全部内容，之后从第 10 步起从零安装。v4.3 在集群各机器的宿主机和各容器中只写 `/data/pd-diag-new`；在监控机上只写项目 `vllm-test-panel2` 中 test-glm53 的文件、ClickHouse 的数据目录、发布目录 `releases/vllm-test-panel2/v4.3/` 和备份目录 `backup/v4.3-vllm-test-panel2/`。要删除的内容如下：

| 机器 | 要删除的内容 |
|---|---|
| proxy 所在机器 | proxy 容器中运行的采集进程；proxy 容器内的 `/data/pd-diag-new`（采集进程的程序、配置和请求摘要日志） |
| 集群每台机器 | 每个 vLLM 容器内的 `/data/pd-diag-new`（节点文件、安装备份、补丁材料）；宿主机的 `/data/pd-diag-new`（材料、发布包解开的目录、集群配置文件、安装状态和日志） |
| 监控机 | test-glm53 的 ClickHouse、入库进程等容器；Grafana 中面板二的数据源和看板；项目中的 `compose.yaml`、`clusters/` 和 `.env` 中第 6 步写入的各行；ClickHouse 的数据目录；发布目录 `v4.3/`；备份目录 `v4.3-vllm-test-panel2/`；材料目录 `/root/panel2-v4.3/` |

容器内的 `/data` 挂载自宿主机时，容器内的 `/data/pd-diag-new` 与宿主机上的是同一个目录，先执行的删除命令已把它删掉，后面的删除命令同样没有输出、不报错。容器已随还原换新、其中没有这个目录时，删除命令也没有输出。

### 集群侧

proxy 所在机器，先停止采集进程（随后要删除它的程序）：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py stop-fetcher /data/pd-diag-new/test-glm53.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

proxy 所在机器，删除 proxy 容器内的目录（`<proxy 容器名>` 为集群配置文件中 `PROXY_CONTAINER` 的值）：

```bash
docker exec <proxy 容器名> rm -rf /data/pd-diag-new
```

没有输出。

集群的每台机器，对本机每个 vLLM 容器执行一次，删除容器内的目录（`<vLLM 容器名>` 为集群配置文件中本机 `node` 行的容器名）：

```bash
docker exec <vLLM 容器名> rm -rf /data/pd-diag-new
```

没有输出。

集群的每台机器，删除宿主机上的目录：

```bash
rm -rf /data/pd-diag-new
```

没有输出。核对已删除：

```bash
ls /data/pd-diag-new
```

应报 `No such file or directory`。

### 监控机侧

停止并删除 test-glm53 的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml --profile tools down
```

输出各容器的 `Removed`。

换上删除数据源用的数据源文件（内容为 `deleteDatasources` 一项），权限 640、属主 `root:root`：

```bash
install -m 640 -o root -g root /root/panel2-v4.3/rollback-test/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml
```

没有输出。

换上空的看板提供者文件：

```bash
printf 'apiVersion: 1\nproviders: []\n' > /data/grafana/panels/projects/vllm-test-panel2/grafana/dashboards.yaml
```

没有输出。

Grafana 重新读取预置文件，面板二的数据源和看板随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。之后 Grafana 的文件夹 `GLM-5.3-test` 中没有面板二的看板，数据源列表中没有 `vllm-test-panel2-clickhouse-test-glm53`。

删除 `compose.yaml` 和集群目录：

```bash
rm -rf /data/grafana/panels/projects/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/clusters
```

没有输出。

`.env` 只保留 `PORT_BASES` 一行：

```bash
sed -i '/^PORT_BASES=/!d' /data/grafana/panels/projects/vllm-test-panel2/.env
```

没有输出。

数据源文件换为空文件：

```bash
printf 'apiVersion: 1\ndatasources: []\n' > /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml
```

没有输出。

删除 ClickHouse 的数据目录（其中的账号口令与第 14 步新生成的口令不符，留着会使入库进程和看板无法连接 ClickHouse）：

```bash
rm -rf /data/vllm-test-panel2-clickhouse-test-glm53
```

没有输出。

删除发布目录 `v4.3/`（v4.2.x 的发布目录不动）：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.3
```

没有输出。

删除第 6 步建立的备份目录：

```bash
rm -rf /data/grafana/panels/backup/v4.3-vllm-test-panel2
```

没有输出。

删除材料目录（第 10 步重新放置）：

```bash
rm -rf /root/panel2-v4.3
```

没有输出。监控机侧的结果由第 14 步的第一条检查命令核对：项目中只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件，端口 18190、18191 空闲。

## 第 10 步：放置材料

**做什么。** 与第 1 步相同：在集群每台机器和监控机的宿主机上重新建材料目录，把下表的文件和目录从 ServingBench 仓库的目录 `面板二-test-glm53-v4.3/` 拷过去，拷贝方式按现场惯例。目录 `vllm-test-panel2/` 和 `rollback/` 整个拷贝（含其中全部文件）。

| 文件或目录 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.3.tar` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar.sha256` |
| `panel2_functest.py` | 集群的每台机器 | `/data/pd-diag-new/panel2_functest.py` |
| `panel2_pload_check.py` | P 机器和 proxy 所在机器 | `/data/pd-diag-new/panel2_pload_check.py` |
| `panel2_scene_check.py` | P 机器和 D 机器 | `/data/pd-diag-new/panel2_scene_check.py` |
| `panel2-v4.3.tar` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar.sha256` |
| `panel2_check.py` | 监控机 | `/root/panel2-v4.3/panel2_check.py` |
| 目录 `vllm-test-panel2/` | 监控机 | `/root/panel2-v4.3/vllm-test-panel2/` |
| 目录 `rollback/` | 监控机 | `/root/panel2-v4.3/rollback-test/` |
| `panel2_functest.py` | 监控机 | `/root/panel2-v4.3/panel2_functest.py` |
| `panel2_pload_check.py` | 监控机 | `/root/panel2-v4.3/panel2_pload_check.py` |
| `panel2_scene_check.py` | 监控机 | `/root/panel2-v4.3/panel2_scene_check.py` |

目录 `rollback/` 在监控机上放为 `rollback-test/`：线上操作单在同名材料目录 `/root/panel2-v4.3/` 中使用 `rollback/`，两者内容不同。

集群的每台机器上建材料目录：

```bash
mkdir -p /data/pd-diag-new
```

监控机上建材料目录：

```bash
mkdir -p /root/panel2-v4.3
```

都没有输出。按现场惯例把上表的文件和目录拷到对应路径，然后核对都已放好。

集群的每台机器：

```bash
ls /data/pd-diag-new/panel2-v4.3.tar /data/pd-diag-new/panel2-v4.3.tar.sha256 /data/pd-diag-new/panel2_functest.py
```

P 机器和 proxy 所在机器另执行：

```bash
ls /data/pd-diag-new/panel2_pload_check.py
```

P 机器和 D 机器另执行：

```bash
ls /data/pd-diag-new/panel2_scene_check.py
```

监控机：

```bash
ls -d /root/panel2-v4.3/panel2-v4.3.tar /root/panel2-v4.3/panel2-v4.3.tar.sha256 /root/panel2-v4.3/panel2_check.py /root/panel2-v4.3/vllm-test-panel2/compose.yaml /root/panel2-v4.3/rollback-test/datasources.yaml /root/panel2-v4.3/panel2_functest.py /root/panel2-v4.3/panel2_pload_check.py /root/panel2-v4.3/panel2_scene_check.py
```

每条命令输出所列的路径。缺少某一项时报 `No such file or directory`：补拷该项，再执行这条命令。发布包的内容由第 11 步和第 14 步的检查核对。

## 第 11 步：解开并核对发布包

**做什么。** 在集群的每台机器上解开发布包，集群侧材料在 `/data/pd-diag-new/release/v4.3/cluster/`；核对发布包与 `panel2-v4.3.tar.sha256` 一致、解开的材料与其中的 `SHA256SUMS` 一致。

建解包目录：

```bash
mkdir -p /data/pd-diag-new/release
```

没有输出。

解开发布包：

```bash
tar --no-same-owner -xf /data/pd-diag-new/panel2-v4.3.tar -C /data/pd-diag-new/release
```

没有输出。

核对发布包和解开的材料：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-package /data/pd-diag-new/panel2-v4.3.tar
```

最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：按第 10 步重新拷贝，再执行本步。

## 第 12 步：写集群配置文件

**做什么。** 与第 3 步相同：由发布包中的模板复制出集群配置文件，按 test-glm53 改为 glm53-0 启动设置之后的实际情况填写，再核对；容器名、启动文件和端口没有变化时，内容与线下 1 相同。集群每台机器上的配置文件内容相同：在一台机器上写好后，可按现场惯例拷到其他机器的同一路径。

复制模板：

```bash
cp /data/pd-diag-new/release/v4.3/cluster/node.conf.example /data/pd-diag-new/test-glm53.conf
```

没有输出。按现场惯例编辑 `/data/pd-diag-new/test-glm53.conf`，把 `<…>` 换成实际的值，各项的写法见文件中的注释：

| 行 | 内容 |
|---|---|
| `CLUSTER=` | 集群名 `test-glm53` |
| `node` | 每个 vLLM 容器一行，依次为机器地址、`P` 或 `D`、容器名、启动 vLLM 的启动文件在容器内的完整路径、这个容器中各实例的端口 |
| `PROXY_MACHINE=`、`PROXY_CONTAINER=` | proxy 所在机器的地址和 proxy 容器名，采集进程装在这个容器中 |

填好之后形如（地址、容器名、路径和端口为示例）：

```text
CLUSTER=test-glm53
node 10.1.0.11 P vllm-p /root/start_p.sh 9900
node 10.1.0.21 D vllm-d /root/start_d.sh 9100-9115
PROXY_MACHINE=10.1.0.11
PROXY_CONTAINER=vllm-proxy
```

核对集群配置文件：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-conf /data/pd-diag-new/test-glm53.conf
```

最后一行应为 `RESULT: OK`。报有未填的占位符或格式不对时，按输出修改配置文件，再执行本命令。

## 第 13 步：安装 v4.3：集群侧

**做什么。** 在集群的每台机器上依次执行三条命令。

1. 只读预检，不改动任何东西：集群侧材料与 `SHA256SUMS` 一致；本机每个 vLLM 容器在运行，由脚本经 `docker exec` 在容器中运行诊断补丁的预检（vLLM、vllm-ascend 中补丁要改的文件和函数与补丁所依据的版本相同，`mooncake_connector.py` 满足计时补丁的结构要求，并在内存中试重放一次）；容器中的 Mooncake 库是现场原库；启动文件中有启动 vLLM 的一行；本机为 proxy 所在机器时，另核对 proxy 容器的 Python 为 3.9 及以上、容器内 `/data` 剩余至少 19 GiB、9300 端口空闲。
2. 只读核对节点文件目录：脚本按 Docker 记录的挂载，算出各容器的节点文件目录 `/data/pd-diag-new/conf` 在宿主机上的路径，找出本机其他也能看到它的容器，核对其中运行的进程都没有在使用它。
3. 安装：本机每个 vLLM 容器先备份，再安装诊断补丁、换 Mooncake 库、写节点文件。启动文件不改动。本机为 proxy 所在机器时，另在 proxy 容器中装采集进程和它的配置文件 `fetcher.json`，不启动。安装只写 `/data/pd-diag-new` 下的文件和容器中补丁涉及的文件。

预检：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。各容器应报「诊断补丁未安装」、Mooncake 为现场原库；诊断补丁的预检报「有提示」时同样通过；到各实例端口的连接只作提示，vLLM 停止时连不上属正常。启动文件的环境变量只打印以 `INFO` 开头的提示，不计入结果：应为「……中还没有本版本的两行 export，启动 vLLM 之前按操作单加上」；有「……第 n 行是旧面板二的 export（/data/pd-diag/conf），按操作单删除」时，在第 15 步删去这一行。

不是 `RESULT: OK` 时停止，带回「结果」一段。诊断补丁的预检没有通过时，再按附录 A 导出涉及的函数，一起带回。预检报 `FACT_CHANGED` 时，「结果」中列出事实编号；经确认测点语义不变后，在配置文件中加一行 `ALLOW_FACT=<事实编号>`，重新执行本命令。其他不通过项不能放行。

核对共用的目录：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。报「还有其他容器在使用」时停止，带回输出。

安装：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py install /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`，结果段中每个容器写「启动文件未改」。安装可以重复执行：已装好的容器不再改动。报「vLLM 仍在运行」时，先由现场停止该容器中的 vLLM，再执行本命令。

## 第 14 步：安装 v4.3：监控机侧

**做什么。** 在监控机上依次：
1. 只读核对前提：材料中的发布包与 `.sha256` 一致；项目 `vllm-test-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件（第 9 步的结果）；材料中有 test-glm53 的目录；`folders.yaml` 和 Grafana 中有文件夹 `GLM-5.3-test`；端口 18190、18191 空闲；docker 网络 `vllm-pd-monitor` 存在；运行镜像、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机。
2. 把发布包解到项目的发布目录 `releases/vllm-test-panel2/v4.3/`，核对运行镜像（试运行一次）、解开的文件和文件属主（root:root）。
3. 把项目现有的三个文件备份到 `/data/grafana/panels/backup/v4.3-vllm-test-panel2/`，再从材料目录放入 `compose.yaml`、`clusters/test-glm53/` 和两个 `grafana/` 文件，核对。
4. 填写脚本 `fill_cluster.py` 填写：`.env` 中的版本 `PANEL2_VERSION=v4.3` 和两个镜像（`PORT_BASES` 保留）；`clusters/test-glm53/ingest.json` 中采集进程的地址 `http://<proxy 所在机器的地址>:9300`；看板提供者中文件夹 `GLM-5.3-test` 的 UID；新生成的 ClickHouse 管理员、写入、只读三个口令。然后核对没有遗漏的占位符，并用 `docker compose config` 核对 compose 配置。
5. 启动 ClickHouse（首次启动时建库和写入、只读两个账号）、建表任务（建表、设置保留期，完成后退出）和入库进程；Grafana 重新读取预置文件，数据源随之出现；检查脚本等待各容器就绪（最多 3 分钟），核对 ClickHouse 的健康检查、建表任务的结果、入库进程在运行、数据源能连接 ClickHouse，以及入库容器读取采集进程时不经过代理。

核对前提：

```bash
python3 /root/panel2-v4.3/panel2_check.py before /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

解开发布包：

```bash
tar --no-same-owner -xf /root/panel2-v4.3/panel2-v4.3.tar -C /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

核对发布目录：

```bash
python3 /root/panel2-v4.3/panel2_check.py release /data/grafana/panels/projects/vllm-test-panel2
```

最后一行应为 `RESULT: OK`。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-vllm-test-panel2/grafana
```

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/.env /data/grafana/panels/backup/v4.3-vllm-test-panel2/
```

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.3-vllm-test-panel2/grafana/
```

放入 `compose.yaml`：

```bash
cp /root/panel2-v4.3/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/
```

放入集群目录：

```bash
cp -r /root/panel2-v4.3/vllm-test-panel2/clusters /data/grafana/panels/projects/vllm-test-panel2/
```

放入两个 `grafana/` 文件：

```bash
cp /root/panel2-v4.3/vllm-test-panel2/grafana/dashboards.yaml /root/panel2-v4.3/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

以上命令都没有输出。核对备份和放入的文件（与材料逐字节相同，没有多余或缺少的文件）：

```bash
python3 /root/panel2-v4.3/panel2_check.py files /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

填写版本、地址、文件夹 UID 和口令：

```bash
python3 -I /data/grafana/panels/releases/vllm-test-panel2/v4.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-test-panel2 test-glm53 --proxy <proxy 所在机器的地址>
```

每个文件一行「已填写」或「未改（已填好）」，最后一行应为 `RESULT: OK`。

启动 ClickHouse、建表任务和入库进程：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml up -d
```

输出各容器的 `Created`、`Started`、`Healthy`。

Grafana 重新读取预置文件：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。Grafana 的数据源列表中出现 `vllm-test-panel2-clickhouse-test-glm53`。

核对各容器和数据源：

```bash
python3 /root/panel2-v4.3/panel2_check.py up /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。入库进程此时连不上采集进程时每 5 秒重试，属正常：采集进程在第 16 步核对。

## 第 15 步：在启动文件中加入和删去环境变量，改为 glm53-0 的启动设置，由现场启动 vLLM

**做什么。** 现场按 glm53-0 的启动设置修改 test-glm53 的启动设置，改动方式按现场惯例。P、D 每个 vLLM 容器的启动文件中，与面板二有关的环境变量如下表；「加入」的行紧挨启动 vLLM 的命令之前，缩进与该命令相同。图模式等其他启动设置与 glm53-0 一致，不在本操作单中列出。

| 侧 | 操作 | 行 | 说明 |
|---|---|---|---|
| P、D | 加入 | `export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json` | 与第 7 步相同 |
| P、D | 加入 | `export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}` | 与第 7 步相同 |
| P、D | 删去 | 值引用 `/data/pd-diag/conf` 的 `VLLM_LOGGING_CONFIG_PATH` 行、值含 `/data/pd-diag/conf` 的 `PYTHONPATH` 行 | 与第 7 步相同；第 13 步的预检报「第 n 行是旧面板二的 export」时删去该行 |
| D | 加入 | `export VLLM_USE_V2_MODEL_RUNNER=1` | D 改用 V2 模型运行器 |
| D | 删去 | `DYNAMIC_EPLB` 的 export 行（有时） | V2 模型运行器启动时拒绝 `DYNAMIC_EPLB` |
| P | 按 glm53-0 | glm53-0 的 P 有 `VLLM_USE_V2_MODEL_RUNNER=1` 时加入，并删去 `DYNAMIC_EPLB`；没有时不加 | 面板二对 P 用 V1、V2 都支持 |

加入之后 D 的启动文件中相关的几行形如（缩进与启动行一致）：

```text
export VLLM_USE_V2_MODEL_RUNNER=1
export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json
export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}
vllm serve ...
```

改好之后，由现场按常规方式启动 test-glm53 的 P、D 和 proxy 的服务进程，记下启动的时刻（第 16 步的 `<启动时刻>`）。

**确认。** 第 16 步的核对命令对每个容器打印一行 `INFO  <容器>：启动文件 <路径> 中已有本版本的两行 export`。启动失败或启动日志中有 `undefined symbol` 时停止，带回启动日志中的报错。

## 第 16 步：启动采集进程，功能检测（V2 模型运行器）

**做什么。** 在各实例启动完成之后依次：
1. 在 proxy 所在机器上由脚本经 `docker exec` 在 proxy 容器中启动采集进程，同时核对 proxy 容器能连到全部实例的端口。
2. 在集群每台机器上只读核对本机每个容器的补丁状态、启动文件中的环境变量、节点文件和 Mooncake 库；proxy 所在机器上另核对采集进程在读全部实例、最近一次读取在 10 秒内。
3. 在监控机上核对入库进程已连上采集进程（最多等 2 分钟），生成看板并核对：看板「面板二：请求时延拆解（P / D）（test-glm53）」出现在文件夹 `GLM-5.3-test` 中。
4. 功能测试：发送 20 个请求，在集群每台机器上核对本机各实例的诊断记录接口应答、最近 15 分钟的诊断记录为新格式，proxy 所在机器另核对采集进程的段定义、请求文档和请求摘要日志；在监控机上核对入库进程的状态、ClickHouse 中最近 15 分钟的请求文档和各段的值、看板全部查询，「P 侧分段时延分布」「D 侧分段时延分布」中第 1 级各段有值；再经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据。
5. 场景核对：P、D 机器上，vLLM 日志中诊断补丁在每个工作进程启动后写的启动行 `PD_DIAG_STARTUP worker model_runner=…` D 全部为 V2 模型运行器（类名以 `v2.model_runner.NPUModelRunner` 结尾），P 为第 15 步所设的运行器；`tp_rank=0` 的 `PD_DIAG_STARTUP worker device_timing=…` 为 `on`，V2 时另列出 5 个阶段 `runner_stages=forward,sampling,prepare_inputs,lm_head,draft`，日志中没有诊断补丁的异常（经过补丁模块的 Traceback，提到补丁模块或 `PD_DIAG` 的 WARNING、ERROR 行）；监控机上，采集进程和各实例最近 3 分钟有状态文档，段定义版本为 v4.3，有经过 P 和 D 的请求文档，P 的 forward、sampling，D 的 forward、sampling、prepare_inputs、lm_head、draft，各阶段有设备计时值的步不少于 99%。

proxy 所在机器，启动采集进程：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py start-fetcher /data/pd-diag-new/test-glm53.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令；线下 1 启动的采集进程仍在运行时，本命令不再启动一个，只核对它读到全部实例。

集群的每台机器，只读核对：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`，补丁状态显示版本 v4.3。P、D 机器上每个容器另有一行 `INFO  <容器>：启动文件 <路径> 中已有本版本的两行 export`；写「还没有本版本的两行 export」或「是旧面板二的 export」时，回到第 15 步核对启动文件。proxy 所在机器另有一行 `INFO  proxy 来源：关，属正常：本版本不读取 proxy`。以 `INFO` 开头的行不计入结果。

监控机，核对对接：

```bash
python3 /root/panel2-v4.3/panel2_check.py linked /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

监控机，生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为看板的段数、panel 数和文件名。

监控机，核对看板文件和 Grafana 中的看板：

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

proxy 所在机器，发送请求：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_functest.py send http://<proxy 所在机器的地址>:<服务端口> --count 20
```

最后一行应为 `RESULT: OK`。报模型名不对时，在命令末尾加 `--model <模型名>` 重新执行。

集群的每台机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_functest.py node /data/pd-diag-new/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

监控机：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_functest.py monitor /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

监控机，核对看板的查询和数据：

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。看板上没有 P 侧 api 网关和 P、D 的 LB proxy 各段（附录 B 第 1 条）。

场景核对中，`<启动时刻>` 写第 15 步记下的启动时刻，格式与 vLLM 日志的时间相同，例如 `"12-03 15:20:00"`：脚本只看这一时刻之后的日志行。日志文件中只有本次启动的内容时，可去掉 `--since` 及其取值。

D 机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_scene_check.py log v2 D <vLLM 日志文件> --since "<启动时刻>"
```

P 机器，P 用 V2 模型运行器时：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_scene_check.py log v2 P <vLLM 日志文件> --since "<启动时刻>"
```

P 机器，P 仍用 V1 模型运行器时：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_scene_check.py log v1 P <vLLM 日志文件> --since "<启动时刻>"
```

监控机：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_scene_check.py db v2 /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

场景核对各条命令的最后一行都应为 `RESULT: OK（n 项通过）`。带回全部输出。

---

---

---

## 线下 3　P 侧读取段逐层核对

## 第 17 步：P 侧读取段逐层核对

**做什么。** 看板「P 侧分段时延分布」「P 侧分段明细」中 start_load_kv 下的 wait_for_transfer 一行，依次经过 P 实例的诊断记录接口、采集进程、ClickHouse 和看板四层。三条只读命令逐层核对这个值在哪一层缺失。在线下 1 或线下 2 的功能检测之后、集群有流量时执行，三条命令的执行时间相隔不超过几分钟，各统计最近 30 分钟。判读方法见材料中的「P 侧读取段核对使用说明」。

P 机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_pload_check.py node /data/pd-diag-new/test-glm53.conf --node <P 机器地址>
```

proxy 所在机器：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_pload_check.py fetcher /data/pd-diag-new/test-glm53.conf
```

监控机：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_pload_check.py monitor /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

每条命令最后一行为 `RESULT`，括号中写本层的结论。三条命令的完整输出都带回，并注明执行时属于线下 1 还是线下 2。

---

---

## 附录 A　导出预检涉及的函数

诊断补丁的预检没有通过时，在报出问题的容器所在机器的宿主机上执行，`<容器>` 换成「结果」中那一行的容器名。

经 `docker exec` 在容器中导出：

```bash
docker exec -i <容器> python3 -I -S -B - --export < /data/pd-diag-new/release/v4.3/cluster/patch-kit/precheck/pd_diag_precheck.py
```

输出中以「导出」开头的一行给出导出文件在容器内的路径 `/tmp/pd_diag_precheck_<时间>.txt`。文件中只有涉及的函数源码和预检的全部判定，地址、主机名、个人目录和工号已替换为占位符。

从容器中取出到宿主机的 `/data/pd-diag-new/precheck-export.txt`：

```bash
docker exec <容器> cat /tmp/pd_diag_precheck_<时间>.txt > /data/pd-diag-new/precheck-export.txt
```

## 附录 B　已知情况

1. 看板不显示 P 侧 api 网关和 P、D 的 LB proxy 各段；端到端时延从实例起算，P、D 的「其他」一行口径不变，其余各段不受影响。
2. 替换库 v4 只替换现场原库。容器中的 Mooncake 库已是更早的替换库（v1、v2、v3）或未知版本时，预检停止。
3. proxy 容器重启后，采集进程不会自动启动：在 proxy 所在机器上重新执行第 8 步的 `start-fetcher` 命令。集群整体重启时同样在启动后执行。
4. 旧环境变量：v4.3 不修改启动文件。旧面板二的变量中，只有引用 `/data/pd-diag/conf` 的 `VLLM_LOGGING_CONFIG_PATH`、`PYTHONPATH` 两行会改变 v4.3 的行为，由现场按第 7 步删去，预检和核对对它们只打印以 `INFO` 开头的提示。`PD_DIAG_MAPPING`、`PD_DIAG_OUTLET`、`PD_DIAG_OUTLET_DIR` 的值在 `/data/pd-diag` 之下时 v4.3 忽略，改用 `/data/pd-diag-new` 下的缺省路径；`PD_DIAG_LOG_DIR` 不读取；`PD_DIAG_LEVEL`、`PD_DIAG_INSTANCE`、`VLLM_PD_DEVICE_STAGES`、`MC_PD_TIMING` 的含义与 v4.2.x 相同。
