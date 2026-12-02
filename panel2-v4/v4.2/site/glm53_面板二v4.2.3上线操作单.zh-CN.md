# glm53-0、glm53-1、glm53-2 面板二 v4.2.3 上线操作单

## 总览

**内容。** 在线上 glm53-0、glm53-1、glm53-2 三个集群上线面板二 v4.2.3。诊断补丁装在新建的容器中：由现有的容器（以下称旧容器）备份并新建容器（以下称新容器），新容器打好补丁后，在变更窗口内停止旧容器的 vLLM、启动新容器的 vLLM。监控机与各集群之间只有一条连接：入库进程读取该集群 proxy 所在机器的 9300 端口。监控机不登录集群的任何机器，集群侧命令都在各机器本地执行。

**流程。**

| 阶段 | 时间 | 内容 | 步 |
|---|---|---|---|
| 准备 | 变更窗口之外 | 放置材料，写集群配置文件，链路探测 | 1–4 |
| glm53-0、glm53-2 的新容器 | 变更窗口之外 | 备份旧容器并新建容器（不启动 vLLM），在新容器中安装诊断补丁，在 proxy 容器中安装采集进程 | 5–7 |
| 监控机侧 | 变更窗口之内 | 清理监控机上 glm53-1 的旧面板二，部署三个集群的监控机侧（ClickHouse、建表任务、入库进程） | 8–13 |
| 逐个集群切换 | 变更窗口之内 | 依次为 glm53-0、glm53-2、glm53-1：停止旧容器的 vLLM，启动新容器的 vLLM，启动采集进程，核对对接和看板。glm53-1 的新容器在本阶段由未打补丁的备份新建，旧容器的 vLLM 停止后先清理旧面板二的节点侧残留，再在新容器中安装 | 14–22 |
| 检测 | 变更窗口之内 | 集群侧和监控机侧的只读检测 | 23–24 |

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.2.3.tar` | 面板二 v4.2.3 的全部程序。集群各机器解到宿主机的 `/root/pd-diag/v4.2.3/`，使用其中的 `cluster/`；监控机解到 `/data/grafana/panels/releases/vllm-panel2/v4.2.3/`，由容器以只读方式挂载为容器内的 `/app` |
| 集群侧脚本 `pd_diag_node.py` | 发布包中的脚本，在集群每台机器的宿主机上以 root 执行，经 `docker exec` 操作本机的容器，经 Docker 的只读查询读取容器的挂载和进程，不连接其他机器。安装状态、备份和日志在宿主机的 `/root/pd-diag-v4.2/`，容器内的备份在 `/data/pd-diag/backup-v4.2/`（这两个目录名沿用 v4.2） |
| 集群配置文件 `<集群名>.conf` | 集群侧脚本读取的配置：各 vLLM 新容器所在的机器、容器名、启动文件和端口，proxy 所在的机器和容器。一个集群一份，该集群每台机器上放同一份 |
| 旧容器、新容器 | 旧容器是现在提供服务的 vLLM 容器；新容器由旧容器的备份新建，端口、启动文件和挂载与旧容器相同，与旧容器共用宿主机上的 `/data/pd-diag` 目录。切换之后由新容器提供服务，旧容器保留，用于回退 |
| proxy 容器 | 集群配置文件中 `PROXY_CONTAINER` 所指的容器，采集进程装在其中。新建或沿用现有的容器都可以，集群配置文件中写切换之后运行 proxy 的容器 |
| 诊断补丁 | 对 vLLM、vllm-ascend 的文件按锚点（文件中唯一出现的一段原文）插入计时调用，另加自有模块；对 `mooncake_connector.py` 重放计时补丁。装在新容器自身的文件系统中，旧容器不受影响 |
| Mooncake 替换库 v4 | 带写入计时的 `libmooncake_store.so`，替换新容器中的现场原库 |
| 节点文件 | `/data/pd-diag/conf/` 下的日志过滤器、日志配置和段定义 `segments.json`；启动文件中的两行 export 让 vLLM 读到它们。这个目录在宿主机上，新旧容器都能看到 |
| 采集进程 `pd_fetcher.py` | 运行在 proxy 容器中，读取各实例内存中的诊断记录，合成每个请求一份的请求文档，在 9300 端口提供给入库进程 |
| 项目 `vllm-panel2` | 监控机宿主机上的 `/data/grafana/panels/projects/vllm-panel2/`：`compose.yaml` 定义三个集群的容器和任务，`.env` 写版本和镜像，`grafana/` 中两个预置文件（数据源、看板提供者）由 Grafana 读取，`clusters/<集群名>/` 是各集群的配置 |
| ClickHouse 容器 `vllm-panel2-clickhouse-<集群名>` | 存放请求文档的数据库；主机端口 glm53-1 为 21000，glm53-0 为 21010，glm53-2 为 21020 |
| 建表任务 `init-<集群名>` | 一次性任务：建表、设置保留期；可重复执行 |
| 入库进程 `vllm-panel2-ingest-<集群名>` | 从采集进程读取请求文档并写入 ClickHouse；状态端口为 ClickHouse 主机端口加 1（21001、21011、21021）。采集进程还没有启动时每 5 秒重试一次 |
| 生成看板任务 `board-<集群名>` | 一次性任务：按库中的段定义写出看板文件 `clusters/<集群名>/boards/vllm-panel2-request-<集群名>.json`；Grafana 每 10 秒读取一次看板目录 |
| 填写脚本 `fill_cluster.py` | 发布包中的脚本：把版本与镜像、采集进程地址、文件夹 UID 和三个 ClickHouse 口令填入项目文件中该集群的部分，并核对没有遗漏的占位符 |
| 检查脚本 `panel2_check.py` | 监控机侧的只读检查 |
| 链路探测脚本 `panel2_link_probe.py` | 只建立 TCP 连接、不发送数据的连通性探测：监控机到各集群 proxy 所在机器的 9300 端口，proxy 所在机器到各实例的端口；另只读核对请求速率、代理设置和采集进程可用的内存 |
| 残留核对与清理脚本 `old_panel2_cleanup.py` | 核对 glm53-1 旧面板二在监控机和 glm53-1 各机器上的残留，并卸载或移到备份目录；回退时把节点侧移走的目录移回 |
| 功能测试脚本 `panel2_functest.py` | 检测阶段的只读检测：集群各机器的诊断记录、监控机的入库进程、ClickHouse 和看板 |
| `tools/` | 监控机宿主机上 `/data/grafana/panels/tools/` 中的共用脚本，监控机目录整理时已放好：`port_check.py`（只读检查端口）、`grafana_reload.py`（让 Grafana 重新读取预置文件） |

**前提。**

| 项 | 说明 |
|---|---|
| 监控机 | 目录整理已完成：项目 `vllm-panel2` 只有 `.env`（`PORT_BASES=21000-21990` 一行）和两个内容为空的 `grafana/` 文件；`/data/grafana/panels/grafana/folders.yaml` 中有文件夹 `glm53-0`、`glm53-1`、`glm53-2`；运行镜像 `python:3.12.16-slim`、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机（test-glm53 的面板二使用同一镜像和插件）；Grafana 账号文件 `/root/.vllm-pd-grafana.env` 存在 |
| 材料 | 取自 ServingBench 仓库的目录 `面板二-glm53-v4.2.3/`，第 1 步放置 |
| 集群各机器 | 以 root 登录宿主机；`python3 -V` 为 3.6 及以上 |
| 新容器 | 新旧容器共用宿主机上的 `/data/pd-diag` 目录；新容器的端口和启动脚本与旧容器完全一致；proxy 容器的 `/data` 剩余空间不少于 19 GiB |
| 集群的服务 | 准备和 glm53-0、glm53-2 的新容器两个阶段在变更窗口之外完成，旧容器照常服务；其余阶段在变更窗口之内 |

**各步一览。**

| 步 | 执行的机器 | 内容 | 对服务的影响 |
|---|---|---|---|
| 1 | 监控机；三个集群的每台机器 | 放置材料 | 无 |
| 2 | 三个集群的每台机器 | 解开并核对发布包 | 无 |
| 3 | 三个集群的每台机器 | 写集群配置文件 | 无 |
| 4 | 监控机；三个集群各自 proxy 所在的机器 | 链路探测 | 无 |
| 5 | glm53-0、glm53-2 的每台机器 | 备份旧容器，新建容器 | 无 |
| 6 | glm53-0、glm53-2 的每台机器 | 新容器的只读预检 | 无 |
| 7 | glm53-0、glm53-2 的每台机器 | 核对共用目录，在新容器中安装 | 无 |
| 8 | 监控机 | 核对并清理 glm53-1 旧面板二的监控机侧残留 | glm53-1 的旧面板二看板消失 |
| 9 | 监控机 | 只读核对前提 | 无 |
| 10 | 监控机 | 解开发布包 | 无 |
| 11 | 监控机 | 备份项目文件，放入三个集群的文件 | 无 |
| 12 | 监控机 | 填写版本、地址、文件夹 UID 和口令 | 无 |
| 13 | 监控机 | 启动三个集群的 ClickHouse、建表任务和入库进程，Grafana 读取数据源 | 无 |
| 14 | glm53-1 的每台机器 | 由未打补丁的备份新建容器（仅 glm53-1） | 无 |
| 15 | 该集群的每台机器 | 新容器的只读预检 | 无 |
| 16 | 该集群 | 停止旧容器的 vLLM | 停机开始 |
| 17 | glm53-1 的每台机器 | 核对并清理旧面板二的节点侧残留（仅 glm53-1） | 停机中 |
| 18 | 该集群的每台机器 | 核对共用目录，在新容器中安装 | 停机中 |
| 19 | 该集群 | 启动新容器的 vLLM | 停机结束 |
| 20 | 该集群 proxy 所在的机器 | 启动采集进程 | 无 |
| 21 | 该集群的每台机器 | 集群侧只读核对 | 无 |
| 22 | 监控机 | 核对对接，生成看板并核对 | 无 |
| 23 | 三个集群的每台机器 | 集群侧检测 | 无 |
| 24 | 监控机 | 监控机侧检测 | 无 |

第 14–22 步按 glm53-0、glm53-2、glm53-1 的顺序逐个集群执行，每个集群从第 14 步做到第 22 步，再做下一个集群；第 14、17 步只用于 glm53-1。每个集群的停机从第 16 步到第 19 步。监控机不重启 Grafana，其他项目的看板和数据源不受影响。各集群切回旧容器的回退见附录 B。

**集群的取值。** 第 14–22 步的命令中只有下表各项随集群不同。

| 集群 | `<集群名>` | 集群配置文件 | ClickHouse 主机端口 | 入库进程状态端口 | Grafana 文件夹 |
|---|---|---|---|---|---|
| glm53-0 | `glm53-0` | `/root/pd-diag/glm53-0.conf` | 21010 | 21011 | `GLM-5.3/glm53-0` |
| glm53-2 | `glm53-2` | `/root/pd-diag/glm53-2.conf` | 21020 | 21021 | `GLM-5.3/glm53-2` |
| glm53-1 | `glm53-1` | `/root/pd-diag/glm53-1.conf` | 21000 | 21001 | `GLM-5.3/glm53-1` |

**占位符与取值。** 下表之外的名称、路径和端口都已填好。

| 占位符 | 含义 | 取值方法 |
|---|---|---|
| `<集群名>` | `glm53-0`、`glm53-1` 或 `glm53-2` | 上表 |
| `<本机地址>` | 执行命令的这台机器在集群配置文件中的地址 | 集群的机器分配记录 |
| `<机器地址>`、`<vLLM 容器名>`、`<启动文件>`、`<端口>` | 集群配置文件中一个 vLLM 新容器的一行：所在机器的地址，新容器的名字，容器内启动 vLLM 的脚本的完整路径（其中有一行 `vllm serve`、`launch_online_dp.py` 或 `run_dp_template.sh`），这个容器中各实例的 `--port` | 机器分配记录；新容器的名字按第 5、14 步新建时所起的名字；启动文件和端口与旧容器相同，按常规启动方式确认，第 6、15 步核对 |
| `<proxy 所在机器的地址>`、`<proxy 容器名>` | 该集群运行 proxy 的机器和容器，采集进程装在这个容器中。proxy 容器新建时写新容器的名字，沿用时写现有容器的名字 | 同上 |
| `<glm53-0 的 proxy 所在机器的地址>` 等 | 第 4、12 步在监控机上分别写三个集群的 proxy 所在机器的地址 | 同上 |

**执行位置。** 所有命令都在宿主机上以 root 执行；进容器的操作由脚本经 `docker exec` 完成。路径注明「容器内」的在容器中，其余都是宿主机上的路径。

**命令的写法。** 每个代码块是一条命令，逐条复制执行。每一步的检查由脚本完成：脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令（复制、解包、启动）报错时同样停止，带回报错。集群侧脚本另把安装、启动和回退的完整输出存在各机器宿主机的 `/root/pd-diag-v4.2/logs/`。

---

## 准备（变更窗口之外）

## 第 1 步：放置材料

**做什么。** 在监控机和三个集群每台机器的宿主机上（不是容器内）建材料目录，把下表的文件和目录从 ServingBench 仓库的目录 `面板二-glm53-v4.2.3/` 拷过去，拷贝方式按现场惯例。两个目录整个拷贝（含其中全部文件）。

| 文件或目录 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.2.3.tar` | 监控机 | `/root/panel2-v4.2.3/panel2-v4.2.3.tar` |
| `panel2-v4.2.3.tar.sha256` | 监控机 | `/root/panel2-v4.2.3/panel2-v4.2.3.tar.sha256` |
| `监控机/panel2_check.py` | 监控机 | `/root/panel2-v4.2.3/panel2_check.py` |
| 目录 `监控机/vllm-panel2/` | 监控机 | `/root/panel2-v4.2.3/vllm-panel2/` |
| 目录 `监控机/rollback/` | 监控机 | `/root/panel2-v4.2.3/rollback/` |
| `panel2_link_probe.py` | 监控机 | `/root/panel2-v4.2.3/panel2_link_probe.py` |
| `old_panel2_cleanup.py` | 监控机 | `/root/panel2-v4.2.3/old_panel2_cleanup.py` |
| `panel2_functest.py` | 监控机 | `/root/panel2-v4.2.3/panel2_functest.py` |
| `panel2-v4.2.3.tar` | 三个集群的每台机器 | `/root/pd-diag/panel2-v4.2.3.tar` |
| `panel2-v4.2.3.tar.sha256` | 三个集群的每台机器 | `/root/pd-diag/panel2-v4.2.3.tar.sha256` |
| `panel2_functest.py` | 三个集群的每台机器 | `/root/pd-diag/panel2_functest.py` |
| `panel2_link_probe.py` | 三个集群各自 proxy 所在的机器 | `/root/pd-diag/panel2_link_probe.py` |
| `old_panel2_cleanup.py` | glm53-1 的每台机器 | `/root/pd-diag/old_panel2_cleanup.py` |

监控机上建材料目录：

```bash
mkdir -p /root/panel2-v4.2.3
```

三个集群的每台机器上建材料目录：

```bash
mkdir -p /root/pd-diag
```

都没有输出。按现场惯例把上表的文件和目录拷到对应路径，然后核对都已放好。

监控机：

```bash
ls -d /root/panel2-v4.2.3/panel2-v4.2.3.tar /root/panel2-v4.2.3/panel2-v4.2.3.tar.sha256 /root/panel2-v4.2.3/panel2_check.py /root/panel2-v4.2.3/vllm-panel2/compose.yaml /root/panel2-v4.2.3/rollback/datasources.yaml /root/panel2-v4.2.3/panel2_link_probe.py /root/panel2-v4.2.3/old_panel2_cleanup.py /root/panel2-v4.2.3/panel2_functest.py
```

三个集群的每台机器：

```bash
ls /root/pd-diag/panel2-v4.2.3.tar /root/pd-diag/panel2-v4.2.3.tar.sha256 /root/pd-diag/panel2_functest.py
```

三个集群各自 proxy 所在的机器另执行：

```bash
ls /root/pd-diag/panel2_link_probe.py
```

glm53-1 的每台机器另执行：

```bash
ls /root/pd-diag/old_panel2_cleanup.py
```

每条命令输出所列的路径。缺少某一项时报 `No such file or directory`：补拷该项，再执行这条命令。发布包的内容由第 2 步和第 9 步的检查核对（与 `panel2-v4.2.3.tar.sha256` 一致），`vllm-panel2/` 中的文件在第 11 步放入项目后由检查脚本与这里的材料逐字节比较。

**回退。** 监控机上删除材料目录：

```bash
rm -rf /root/panel2-v4.2.3
```

集群各机器上删除本步放置的文件：

```bash
rm -f /root/pd-diag/panel2-v4.2.3.tar /root/pd-diag/panel2-v4.2.3.tar.sha256 /root/pd-diag/panel2_functest.py /root/pd-diag/panel2_link_probe.py /root/pd-diag/old_panel2_cleanup.py
```

## 第 2 步：解开并核对发布包

**做什么。** 在三个集群的每台机器上解开发布包，集群侧材料（含 `pd_diag_node.py`、配置文件模板 `node.conf.example`）在 `/root/pd-diag/v4.2.3/cluster/`；再核对发布包与 `panel2-v4.2.3.tar.sha256` 一致、解开的材料与其中的 `SHA256SUMS` 一致。

解开发布包：

```bash
tar --no-same-owner -xf /root/pd-diag/panel2-v4.2.3.tar -C /root/pd-diag
```

没有输出。

核对发布包和解开的材料：

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py check-package /root/pd-diag/panel2-v4.2.3.tar
```

最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：执行本步的回退命令，按第 1 步重新拷贝。

**回退。** 删除解开的目录：

```bash
rm -rf /root/pd-diag/v4.2.3
```

## 第 3 步：写集群配置文件

**做什么。** 每个集群写一份集群配置文件 `/root/pd-diag/<集群名>.conf`，该集群每台机器上放同一份。`node` 行写新容器的名字；`PROXY_CONTAINER` 写切换之后运行 proxy 的容器：新建时写新容器的名字，沿用时写现有容器的名字。新容器在第 5、14 步才建立，本步按计划使用的名字填写。在一台机器上由模板复制、填写并核对后，拷到该集群其他机器的同一位置也可以；拷过去后在那台机器上执行一次核对命令。

复制模板：

```bash
cp /root/pd-diag/v4.2.3/cluster/node.conf.example /root/pd-diag/<集群名>.conf
```

没有输出。

用编辑器打开并填写：

```bash
vi /root/pd-diag/<集群名>.conf
```

填写后，文件中不以 `#` 开头的行应为以下各行，`<…>` 换成现场的值；`MODEL` 一行去掉行首的 `# `。该集群每个 vLLM 新容器写一行 `node`，P、D 都写；以往记录为 P 8 台、D 4 台，以现场为准：

```text
CLUSTER=<集群名>
node <机器地址> P <vLLM 容器名> <启动文件> <端口>
node <机器地址> D <vLLM 容器名> <启动文件> <端口>
PROXY_MACHINE=<proxy 所在机器的地址>
PROXY_CONTAINER=<proxy 容器名>
MODEL=GLM-5.3
```

例如 `node 10.1.0.31 D vllm-d-new /root/start_d.sh 9100-9115`。端口写 `9900`、`9100-9115`，或 `9000,9002`（逗号间不要空格）；同一台机器上有两个容器就写两行。各项的说明见文件中的注释。

核对配置文件（未填写的占位符、各项是否齐全、格式）：

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py check-conf /root/pd-diag/<集群名>.conf
```

最后一行应为 `RESULT: OK`。有「不通过：第 N 行还有未填写的占位符」时，回到编辑器改正这一行，再执行本命令。

**回退。** 删除配置文件：

```bash
rm /root/pd-diag/<集群名>.conf
```

## 第 4 步：链路探测

**做什么。** 链路探测脚本只建立 TCP 连接并立即关闭，不发送任何数据，不写文件，不进入容器。监控机上探测到三个集群 proxy 所在机器 9300 端口的路径：此时采集进程还没有安装，「连接被拒绝」说明路径通，判为通过；「连接超时」说明路径上的防火墙或网络策略拦截了连接。各集群 proxy 所在机器上探测到该集群全部实例端口的路径：旧容器在服务，新容器的端口与旧容器相同，各端口都应已连通。proxy 容器使用宿主机网络，宿主机上的结果与容器中相同。

同时只读核对面板二新增的负载和代理设置，并与实验室负载验证的结论（72 个实例、约 104 个请求/s 时采集进程占一个核的 19%，常驻内存 601 MiB）比较：
- 监控机：各集群面板一 Prometheus 中 D 侧完成请求数的速率，最近 7 天峰值不超过 104 个请求/s；docker 客户端配置中的代理设置不使入库进程经代理读取采集进程，只打印变量名。
- proxy 所在机器：采集进程可用的内存（本机可用内存与 proxy 容器内存上限的余量中较小者）不少于 1 GiB。proxy 容器还没有新建时只按本机可用内存核对，第 6 步（glm53-1 为第 15 步）建好容器后再核对一次。

监控机上执行一次：

```bash
python3 -I -S -B /root/panel2-v4.2.3/panel2_link_probe.py monitor glm53-0=<glm53-0 的 proxy 所在机器的地址> glm53-1=<glm53-1 的 proxy 所在机器的地址> glm53-2=<glm53-2 的 proxy 所在机器的地址>
```

三个集群各自 proxy 所在的机器上各执行一次：

```bash
python3 -I -S -B /root/pd-diag/panel2_link_probe.py node --conf /root/pd-diag/<集群名>.conf
```

最后一行应为 `RESULT: OK`。不通过的项写明原因：「连接超时」「主机或网络不可达」需要现场开通这条路径；`node` 的「连接被拒绝」表示该端口没有程序监听，核对配置文件中这台机器的端口；代理设置一项按该行的说明在 `noProxy` 中加上采集进程的地址。路径开通或配置改正后重新执行本步。请求速率或可用内存不通过时停止，带回输出。

**回退。** 只读，无需回退。

---

## glm53-0、glm53-2 的新容器（变更窗口之外）

第 5–7 步在 glm53-0、glm53-2 两个集群的每台机器上执行，先 P 机器、后 D 机器，proxy 所在机器不是 P、D 机器时在它上面也执行；命令中的 `<集群名>` 和配置文件按总览「集群的取值」表填写。旧容器照常服务，新容器不启动 vLLM。

## 第 5 步：备份旧容器，新建容器

**做什么。** 按常规方式备份 glm53-0、glm53-2 的旧容器，由备份新建容器：容器名与集群配置文件的 `node` 行相同，端口、启动文件和挂载与旧容器相同，与旧容器共用宿主机上的 `/data/pd-diag` 目录。新容器保持运行，不启动 vLLM。proxy 容器新建时，同样由备份新建，不启动其中的服务。

**确认。** 由第 6 步的预检核对：新容器在运行，启动文件中有启动 vLLM 的一行；由第 7 步的安装命令核对：新容器中没有 vLLM 进程。

**回退。** 按常规方式删除新建的容器。旧容器不受影响。

## 第 6 步：新容器的只读预检

**做什么。** 不改动任何东西，确认新容器与发布包的前提一致：
- 集群侧材料与 `SHA256SUMS` 一致；
- 本机每个新容器在运行；由脚本经 `docker exec` 在容器中运行诊断补丁的预检：vLLM、vllm-ascend 中补丁要改的文件和函数与补丁所依据的版本相同，`mooncake_connector.py` 满足计时补丁的结构判据，并在内存中试重放一次；
- 容器中的 Mooncake 库是现场原库，换库前的核对结果为 `ok_replace`；
- 启动文件中有启动 vLLM 的一行；
- 本机为 proxy 所在机器时，另核对 proxy 容器：Python 3.9 及以上，容器内 `/data` 剩余至少 19 GiB，9300 端口空闲。到各实例端口的连接只作提示：新容器的 vLLM 启动之前连不上属正常，切换之后由第 20 步和第 21 步核对。

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py precheck /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。新容器应报「诊断补丁未安装」、Mooncake 为现场原库；诊断补丁的预检报「有提示」时同样通过。

不是 `RESULT: OK` 时停止，带回「结果」一段。诊断补丁的预检没有通过时，再按附录 C 导出涉及的函数，一起带回。预检报 `FACT_CHANGED` 时，「结果」中列出事实编号；经确认测点语义不变后，在配置文件中加一行 `ALLOW_FACT=<事实编号>`，重新执行本命令。Mooncake 一项报 `STOP_build_differs` 时按附录 D 处理。其他不通过项不能放行。

proxy 所在的机器另执行一次链路探测，核对采集进程在 proxy 容器中可用的内存：

```bash
python3 -I -S -B /root/pd-diag/panel2_link_probe.py node --conf /root/pd-diag/<集群名>.conf
```

最后一行应为 `RESULT: OK`，可用内存一项写出 proxy 容器的内存上限和用量。

**回退。** 只读，无需回退。

## 第 7 步：核对共用目录，在新容器中安装

**做什么。** 先只读核对共用的目录和文件：脚本按 Docker 记录的挂载，算出新容器的节点文件目录 `/data/pd-diag/conf` 和启动文件在宿主机上的路径，找出本机其他也能看到它们的容器（旧容器、proxy 容器等）：
- 节点文件目录：其他运行中的容器里没有进程在使用它（命令行、环境变量、工作目录、打开的文件），本步写入节点文件不影响旧容器；
- 启动文件：在新容器自身的文件系统中时，写入两行 export 只影响新容器；与其他容器共用、且那个容器的 vLLM 在运行时，安装时不改启动文件，两行 export 在第 18 步停止旧容器的 vLLM 之后写入。旧容器的 vLLM 按常规方式重启时因此不会读到这两行。

然后安装：本机每个新容器先备份，再安装诊断补丁、换 Mooncake 库、写节点文件和启动文件的两行 export（按上面的核对结果）；备份在容器内 `/data/pd-diag/backup-v4.2/<容器名>/` 和宿主机的 `/root/pd-diag-v4.2/backup/<容器名>/`。本机为 proxy 所在机器时，另在 proxy 容器中装采集进程和它的配置文件 `fetcher.json`，不启动。安装命令自身也先做同样的核对，有其他容器的进程在使用节点文件目录时不改动任何文件。

核对共用的目录和文件（只读）：

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py shared /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。每个新容器两行：节点文件目录在宿主机上的路径和与之共用的容器，启动文件是否与其他容器共用。报「还有其他容器在使用」时停止，带回输出。

安装：

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py install /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。启动文件与旧容器共用时，有一行 INFO「两行 export 暂不写入」，属正常。proxy 所在机器另有一行 INFO「proxy 文件没有替换」（附录 E 第 1 条）。安装可以重复执行：已装好的容器不再改动。

**回退。** 按备份还原本机各新容器（新容器的 vLLM 没有启动，旧容器不受影响）；节点文件按第一次安装前的状态还原或删除：

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py rollback /root/pd-diag/<集群名>.conf --node <本机地址> --yes
```

最后一行应为 `RESULT: OK`。

---

## 监控机侧（变更窗口之内）

## 第 8 步：核对并清理监控机上 glm53-1 的旧面板二

**做什么。** 残留核对与清理脚本先只读核对 glm53-1 旧面板二在监控机上还剩什么：容器、拉取程序及其 SSH 连接复用进程、看板、数据源、告警标记段和规则文件、各目录，以及旧 test-glm53 面板二的残留；并核对 Grafana 的 ClickHouse 插件仍在、其他 ClickHouse 数据源连接正常。清理时：旧面板二仍在运行就先用它自带的卸载脚本 `bin/monitor_down.sh`（不带 `--purge`）卸载，没有删干净的项按名称逐项处理；残留目录移到 `/data/grafana/panels/backup/<日期时间>-old-panel2/`，不删除；不重启 Grafana，不删除 ClickHouse 插件和数据目录 `/data/clickhouse-glm53-1/`。glm53-1 各机器上的节点侧残留在第 17 步、旧容器的 vLLM 停止之后清理。

核对（只读）：

```bash
python3 -I -S -B /root/panel2-v4.2.3/old_panel2_cleanup.py monitor check
```

每项一行，行首为「已清理」「待清理」「保留」「仅列出」或「出错」，最后一行为 `RESULT: OK（没有待清理的项）` 或 `RESULT: 待清理 n 项`；旧面板二已经卸载干净时为前者，此时跳过下一条命令。有「出错」行时停止，带回输出。

清理：

```bash
python3 -I -S -B /root/panel2-v4.2.3/old_panel2_cleanup.py monitor remove
```

处理完后脚本自动再核对一次，最后一行应为 `RESULT: OK（没有待清理的项）`。旧面板二的看板从此消失，到 glm53-1 切换完成之前 glm53-1 没有面板二；面板一不变。

**回退。** 移到备份目录的目录按其中的 `移动记录.txt` 原样移回，`<备份目录>` 为 `remove` 输出中的 `/data/grafana/panels/backup/<日期时间>-old-panel2`：

```bash
while read -r src _ dst; do mv "$dst" "$src"; done < <备份目录>/移动记录.txt
```

旧面板二的容器、看板和数据源不重建：旧面板二由新面板二取代，部署包随目录留在备份目录中。

## 第 9 步：只读核对前提

**做什么。** 检查脚本核对：材料中的发布包与 `.sha256` 一致；项目 `vllm-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件；材料中有三个集群的目录；`folders.yaml` 和 Grafana 中有三个集群的文件夹；端口 21000、21001、21010、21011、21020、21021 空闲（调用 `tools/port_check.py`）；docker 网络 `vllm-pd-monitor` 存在；运行镜像 `python:3.12.16-slim`、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机。

```bash
python3 /root/panel2-v4.2.3/panel2_check.py before /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 10 步：解开发布包

**做什么。** 把发布包解到项目的发布目录 `releases/vllm-panel2/v4.2.3/`，再核对运行镜像（试运行一次）、解开的文件和文件属主（root:root）。解包命令带 `--no-same-owner`，解出的文件属主为执行者 root，不保留打包机的属主。

建项目的发布目录：

```bash
mkdir -p /data/grafana/panels/releases/vllm-panel2
```

没有输出。

解开发布包：

```bash
tar --no-same-owner -xf /root/panel2-v4.2.3/panel2-v4.2.3.tar -C /data/grafana/panels/releases/vllm-panel2
```

没有输出。

核对：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py release /data/grafana/panels/projects/vllm-panel2
```

最后一行应为 `RESULT: OK`。

**回退。** 删除发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-panel2/v4.2.3
```

## 第 11 步：备份项目文件，放入三个集群的文件

**做什么。** 把项目现有的三个文件备份到 `/data/grafana/panels/backup/v4.2.3-vllm-panel2/`，再从材料目录 `/root/panel2-v4.2.3/vllm-panel2/` 放入：`compose.yaml`（三个集群各有 ClickHouse、建表任务、入库进程、生成看板任务四项）、`clusters/` 下三个集群的目录、两个 `grafana/` 文件（三个数据源、三个看板提供者）。最后由检查脚本核对。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana
```

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/.env /data/grafana/panels/backup/v4.2.3-vllm-panel2/
```

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana/
```

放入 `compose.yaml`：

```bash
cp /root/panel2-v4.2.3/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/
```

放入三个集群的目录：

```bash
cp -r /root/panel2-v4.2.3/vllm-panel2/clusters /data/grafana/panels/projects/vllm-panel2/
```

放入两个 `grafana/` 文件：

```bash
cp /root/panel2-v4.2.3/vllm-panel2/grafana/dashboards.yaml /root/panel2-v4.2.3/vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

以上命令都没有输出。核对备份和放入的文件（与材料逐字节相同，没有多余或缺少的文件）：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py files /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。

**回退。** 删除放入的文件：

```bash
rm -rf /data/grafana/panels/projects/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/clusters
```

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/.env /data/grafana/panels/projects/vllm-panel2/
```

恢复两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

## 第 12 步：填写版本、地址、文件夹 UID 和口令

**做什么。** 填写脚本 `fill_cluster.py`（第 10 步解到发布目录的 `scripts/` 中）每个集群执行一次，只填该集群的部分：
- `.env`：`PANEL2_VERSION=v4.2.3`、`CLICKHOUSE_IMAGE=clickhouse/clickhouse-server:26.8.36.3`、`PYTHON_IMAGE=python:3.12.16-slim` 三行，`PORT_BASES` 保留（三个集群相同，第二、三次执行时不再改动）；
- `clusters/<集群名>/ingest.json`：采集进程的地址 `http://<proxy 所在机器的地址>:9300`；
- `grafana/dashboards.yaml` 中该集群的看板提供者：文件夹的 UID，取自 `/data/grafana/panels/grafana/folders.yaml`；
- 口令：为该集群生成 ClickHouse 的管理员、写入、只读三个口令，填入集群目录的四个文件（权限 600）和项目数据源文件中该集群的数据源（文件权限 640，属主 `root:root`）。

然后核对该集群的部分没有遗漏的占位符，并用 `docker compose config` 核对 compose 配置。

glm53-0：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.2.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-0 --proxy <glm53-0 的 proxy 所在机器的地址>
```

glm53-1：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.2.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-1 --proxy <glm53-1 的 proxy 所在机器的地址>
```

glm53-2：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.2.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-2 --proxy <glm53-2 的 proxy 所在机器的地址>
```

每条命令每个文件一行「已填写」或「未改（已填好）」，最后一行应为 `RESULT: OK`。

**回退。** 执行第 11 步的回退命令，再重新执行第 11 步。

## 第 13 步：启动 ClickHouse、建表任务和入库进程

**做什么。** 依次启动三个集群的 ClickHouse（首次启动时建库和写入、只读两个账号）、建表任务（建表、设置保留期 30 天，完成后退出）和入库进程；`grafana_reload.py` 让 Grafana 重新读取预置文件，三个数据源随之出现。采集进程要到切换时才启动，入库进程在此之前每 5 秒重试连接一次，不退出。检查脚本等待各容器就绪（最多 3 分钟），核对 ClickHouse 的健康检查、建表任务的结果、入库进程在运行、三个数据源都能连接各自的 ClickHouse，以及入库容器读取采集进程时不经过代理（容器中有代理环境变量时只打印变量名）。

启动：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d
```

输出各容器的 `Created`、`Started`、`Healthy`。

Grafana 重新读取预置文件：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

检查：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py up /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。入库进程一行写「在等待采集进程」属正常。报「读取采集进程 … 会经过代理」时，按该行的说明在 docker 客户端配置中排除采集进程的地址，执行附录 A 后从第 11 步重新开始。

**回退。** 见附录 A。

---

## 逐个集群切换（变更窗口之内）

本阶段按 glm53-0、glm53-2、glm53-1 的顺序逐个集群执行：一个集群从第 14 步做到第 22 步，再做下一个集群；第 14、17 步只用于 glm53-1，glm53-0、glm53-2 跳过。命令中的 `<集群名>` 和配置文件按总览「集群的取值」表填写。第 14、15、17、18、21 步在该集群每台机器的宿主机上各执行一次，先 P 机器、后 D 机器，proxy 所在机器不是 P、D 机器时在它上面也执行一次；第 20 步只在 proxy 所在机器上执行；第 22 步在监控机上执行。

## 第 14 步：由未打补丁的备份新建容器（仅 glm53-1）

**做什么。** 按常规方式把 glm53-1 未打补丁的备份还原成新容器：容器名与集群配置文件的 `node` 行相同，端口、启动文件和挂载与旧容器相同，与旧容器共用宿主机上的 `/data/pd-diag` 目录。新容器保持运行，不启动 vLLM。proxy 容器新建时，同样由备份新建，不启动其中的服务。旧容器照常服务。

**确认。** 由第 15 步的预检核对：新容器在运行，诊断补丁未安装，Mooncake 为现场原库。

**回退。** 按常规方式删除新建的容器。旧容器不受影响。

## 第 15 步：新容器的只读预检

**做什么。** 与第 6 步相同：不改动任何东西，核对材料、新容器中的诊断补丁预检、Mooncake 库、启动文件，proxy 所在机器另核对 proxy 容器。glm53-0、glm53-2 的新容器已在第 7 步装好，应报「诊断补丁 v4.2 已安装」；glm53-1 的新容器应报「诊断补丁未安装」、Mooncake 为现场原库。

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py precheck /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。不是时停止，按第 6 步的说明处理。

glm53-1 的 proxy 容器在第 14 步新建时，proxy 所在的机器另执行一次链路探测，核对采集进程在 proxy 容器中可用的内存：

```bash
python3 -I -S -B /root/pd-diag/panel2_link_probe.py node --conf /root/pd-diag/<集群名>.conf
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 16 步：停止旧容器的 vLLM

**做什么。** 按常规方式停止该集群各旧容器中的 P、D 服务进程；proxy 容器新建时，同时停止旧 proxy 容器中的服务。旧容器保持运行。

**确认。** 由第 18 步的核对命令 `shared --stopped` 核对：新容器的端口与旧容器相同，本机还有实例端口有程序在监听时，报「仍有程序在监听：先停止旧容器的 vLLM」。

**回退。** 按常规方式启动旧容器的 vLLM。

## 第 17 步：核对并清理旧面板二的节点侧残留（仅 glm53-1）

**做什么。** 在 glm53-1 的每台机器上核对并清理旧面板二的节点侧残留：mock 写入程序（只在 mock 模式下存在）、旧节点文件目录 `/data/pd-diag/conf`、诊断日志目录 `/data/pd-diag/logs`、节点目录 `/root/vllm-timing-node`。三个目录移到 `/data/pd-diag-old-panel2-<日期时间>/`，移动记录写在其中的 `移动记录.txt`；`/root` 与 `/data` 不在同一文件系统时，`/root/vllm-timing-node` 移到 `/root/pd-diag-old-panel2-<日期时间>/`，同样记入这份移动记录；有进程或容器在使用这些目录时不移动，报「出错」。旧容器的 vLLM 装有旧面板二的补丁，运行时在使用 `/data/pd-diag/conf` 和 `/data/pd-diag/logs`，所以本步在第 16 步之后执行。第 18 步安装时 `/data/pd-diag/conf` 由新版本重新建立。

核对（只读）：

```bash
python3 -I -S -B /root/pd-diag/old_panel2_cleanup.py node check
```

最后一行为 `RESULT: OK（没有待清理的项）` 时跳过下一条命令。有「仍被使用」时，回到第 16 步核对旧容器的 vLLM 已停止；有「出错」行时停止，带回输出。

清理：

```bash
python3 -I -S -B /root/pd-diag/old_panel2_cleanup.py node remove
```

最后一行应为 `RESULT: OK（没有待清理的项）`。

**回退。** 见附录 B 第 3 条。

## 第 18 步：核对共用目录，在新容器中安装

**做什么。** 先只读核对：本机各实例端口都没有程序在监听（旧容器的 vLLM 已停止）；共用节点文件目录的其他容器中没有进程在使用它；共用启动文件的其他容器中没有 vLLM 在运行。再执行安装：
- glm53-0、glm53-2：新容器已在第 7 步装好，不再改动；启动文件与旧容器共用、第 7 步没有写入两行 export 时，本步写入，原启动文件先加入备份。
- glm53-1：与第 7 步相同，先备份，再安装诊断补丁、换 Mooncake 库、写节点文件和启动文件的两行 export；proxy 所在机器上另在 proxy 容器中装采集进程。

核对（只读）：

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py shared /root/pd-diag/<集群名>.conf --node <本机地址> --stopped
```

最后一行应为 `RESULT: OK`。报「仍有程序在监听」「还有其他容器在使用」或「还有 vLLM 在运行」时，回到第 16 步。

安装：

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py install /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`，输出中不应有「两行 export 暂不写入」。

**回退。** 见附录 B。

## 第 19 步：启动新容器的 vLLM

**做什么。** 按常规方式在该集群各新容器中启动 P、D 服务进程；proxy 容器新建时，同时启动新 proxy 容器中的服务。

**确认。** 由第 20 步的启动命令核对：全部实例都能读到时才报通过。

**回退。** 启动失败、启动日志中有 `undefined symbol`，或第 20 步一直读不到实例时，按附录 B 切回旧容器。

## 第 20 步：启动采集进程

**做什么。** 由脚本经 `docker exec` 在 proxy 容器中启动采集进程。只在 proxy 所在机器上执行，在各实例启动完成之后。本步同时核对 proxy 容器能连到全部实例的端口。

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py start-fetcher /root/pd-diag/<集群名>.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令；采集进程已在运行时，重复执行不会再启动一个。

**回退。** 停止采集进程：

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py stop-fetcher /root/pd-diag/<集群名>.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

## 第 21 步：集群侧只读核对

**做什么。** 不改动任何东西，核对本机每个新容器的补丁状态、启动文件的两行 export、节点文件和 Mooncake 库；proxy 所在机器上另核对采集进程在读该集群的全部实例、最近一次读取在 10 秒内。

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py check /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 22 步：核对对接，生成看板并核对

**做什么。** 在监控机上：核对该集群的入库进程已连上采集进程并核对通过（最多等 2 分钟）；生成看板任务按库中的段定义写出看板文件，Grafana 在 10 秒内读到，看板「面板二：请求时延拆解（P / D）（<集群名>）」出现在文件夹 `GLM-5.3/<集群名>` 中；检查脚本核对看板文件、数据源和看板所在的文件夹，再经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据（没有数据时每 10 秒重查一次，最多 2 分钟），「D 侧分段时延分布」「D 侧分段明细」中「第一步合计」「第二步起 · 每步合计」在各自一组的最下面。

核对对接：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py linked /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。

生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml run --rm board-<集群名>
```

最后一行为看板的段数、panel 数和文件名。

核对看板文件和 Grafana 中的看板：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py board /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。

核对看板的查询和数据：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py data /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。proxy 的各段为空，属正常（附录 E 第 1 条）。

**回退。** 监控机侧不需要逐个集群回退：该集群切回旧容器（附录 B）之后，它的入库进程按间隔重试，看板不再有新数据。要从监控机上撤下三个集群时按附录 A。

---

## 检测

线上有业务流量，检测按最近 15 分钟的业务流量进行，不发送测试请求。三个集群都完成切换之后执行。

## 第 23 步：集群侧检测

**做什么。** 在三个集群的每台机器上执行（只读）：本机各实例的诊断记录接口应答，最近 15 分钟的诊断记录为新格式；proxy 所在机器另核对采集进程的段定义、请求文档和请求摘要日志。数据未到齐时每 10 秒重查一次，最多等 2 分钟。

```bash
python3 -I -S -B /root/pd-diag/panel2_functest.py node /root/pd-diag/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 24 步：监控机侧检测

**做什么。** 在监控机上每个集群执行一次（只读）：入库进程的状态，ClickHouse 中最近 15 分钟的请求文档和各段的值，看板全部查询，「P 侧分段时延分布」「D 侧分段时延分布」中第 1 级各段有值，D 侧两行合计和 P 侧 start_load_kv 的两个子段有值。

```bash
python3 -I -S -B /root/panel2-v4.2.3/panel2_functest.py monitor /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 附录 A　监控机侧的整体回退

把监控机恢复到第 11 步之前：停止并删除三个集群的容器，Grafana 删除三个数据源和看板，项目文件从备份恢复。集群侧各集群另按附录 B 切回旧容器。

停止并删除三个集群的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml --profile tools down
```

输出各容器的 `Removed`。

恢复看板提供者文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

换上删除数据源用的数据源文件（第 1 步放置的 `/root/panel2-v4.2.3/rollback/datasources.yaml`，内容为删除三个数据源的 `deleteDatasources` 一项），权限 640、属主 `root:root`：

```bash
install -m 640 -o root -g root /root/panel2-v4.2.3/rollback/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml
```

Grafana 重新读取预置文件，看板和数据源随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

建存放移出文件的目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/removed
```

移出 `compose.yaml` 和集群目录：

```bash
mv /data/grafana/panels/projects/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/clusters /data/grafana/panels/backup/v4.2.3-vllm-panel2/removed/
```

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/.env /data/grafana/panels/projects/vllm-panel2/
```

恢复数据源文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.3-vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

核对回退的结果（三个集群的容器、Grafana 中的数据源和看板已删除，项目文件与第 11 步之前的备份相同）：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py removed /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。

三个 ClickHouse 数据目录（宿主机）`/data/vllm-panel2-clickhouse-glm53-0/`、`/data/vllm-panel2-clickhouse-glm53-1/`、`/data/vllm-panel2-clickhouse-glm53-2/` 在第 13 步首次启动 ClickHouse 时建立，确认不再需要后删除。以后要重新安装（从第 11 步起）时，先删除这三个目录：其中的写入、只读两个账号保留上一次安装时的口令，与第 12 步新生成的口令不符，入库进程和看板都无法连接 ClickHouse。

## 附录 B　集群侧回退：切回旧容器

**做什么。** 一个集群切换之后（第 19 步之后）要回退时，停止新容器的 vLLM，按备份还原新容器，处理共用目录中写入的文件，再启动旧容器的 vLLM。在该集群的每台机器上执行，命令中的取值与第 14–22 步相同。共用目录中的文件这样处理：
- 节点文件 `/data/pd-diag/conf/` 下的三个文件按第一次安装之前的状态还原：原先没有的删除，原先有的放回原内容；
- 启动文件按备份还原：写入的两行 export 随之去掉，启动文件与旧容器共用时旧容器读到的也是原文件；
- glm53-1：第 17 步移走的旧节点文件目录、诊断日志目录和节点目录按移动记录移回，旧容器的 vLLM 按旧面板二的方式启动；新面板二运行期间写在原路径上的内容移到同一备份目录下的 `new-panel2-<日期时间>/`，不删除；
- 安装文件 `/data/pd-diag/kit-v4.2/`、备份 `/data/pd-diag/backup-v4.2/` 和采集进程的目录 `/data/pd-diag/fetcher/` 保留，旧容器不读取它们。

1. 按常规方式停止该集群各新容器中的 P、D 服务进程；proxy 容器新建时，同时停止新 proxy 容器中的服务。新容器保持运行。

2. 按备份还原本机各新容器（proxy 所在机器上先停止采集进程）：

```bash
python3 /root/pd-diag/v4.2.3/cluster/pd_diag_node.py rollback /root/pd-diag/<集群名>.conf --node <本机地址> --yes
```

   最后一行应为 `RESULT: OK`。报「vLLM 仍在运行」时回到本附录第 1 条。

3. 仅 glm53-1：把第 17 步移走的目录移回原路径：

```bash
python3 -I -S -B /root/pd-diag/old_panel2_cleanup.py node restore
```

   最后一行应为 `RESULT: OK（n 个目录已移回原路径）`。第 17 步没有移动过目录时，输出「没有做任何改动」，退出码为 0。

4. 按常规方式启动该集群各旧容器中的 P、D 服务进程；proxy 容器新建时，同时启动旧 proxy 容器中的服务。

5. 核对启动文件和节点文件已还原（只读）：

```bash
python3 -I -S -B /root/pd-diag/v4.2.3/cluster/pd_diag_node.py precheck /root/pd-diag/<集群名>.conf --node <本机地址>
```

   新容器应报「诊断补丁未安装」，启动文件一项与第 6 步（glm53-1 为第 15 步）预检时相同。最后一行应为 `RESULT: OK`。

切回之后再切换时，从第 15 步开始。

## 附录 C　导出预检涉及的函数

诊断补丁的预检没有通过时，在报出问题的容器所在机器的宿主机上执行，`<容器>` 换成「结果」中那一行的容器名。

经 `docker exec` 在容器中导出：

```bash
docker exec -i <容器> python3 -I -S -B - --export < /root/pd-diag/v4.2.3/cluster/patch-kit/precheck/pd_diag_precheck.py
```

输出中以「导出」开头的一行给出导出文件在容器内的路径 `/tmp/pd_diag_precheck_<时间>.txt`。文件中只有涉及的函数源码和预检的全部判定，地址、主机名、个人目录和工号已替换为占位符。

从容器中取出到宿主机的 `/root/pd-diag/precheck-export.txt`：

```bash
docker exec <容器> cat /tmp/pd_diag_precheck_<时间>.txt > /root/pd-diag/precheck-export.txt
```

## 附录 D　Mooncake 换库前核对报 STOP_build_differs

现场原库与实验室核对件只有 `.comment` 节不同时，第 6、15 步的 Mooncake 一项为 `mc_pre result=STOP_build_differs`。规则仍是 STOP：停在预检，带回输出，由用户逐个集群决定是否按例外继续；生产集群没有自动例外。

用户同意例外时：
1. 确认该集群每台机器预检的不通过项只有 Mooncake 这一项，输出中有 `mc_orig size=17610953 sha16=3bf82f8b0c5ab715 f1=same`。有其他不通过项，或原库的字节数、sha256 不同时，不能按例外处理，停止并带回输出。
2. 安装（第 7 步或第 18 步）按原文执行。`install` 不运行换库前核对，只按库的字节数和 sha256 判断是否为现场原库；输出中有一行「Mooncake 库由现场原库换成替换库 v4」。
3. 第 19 步启动之前，在每台运行 vLLM 的机器上另执行一条只读核对，确认备份中是现场原库，`<vLLM 容器名>` 为本机的新容器名：

```bash
find /root/pd-diag-v4.2/backup/<vLLM 容器名> -name libmooncake_store.so -exec sha256sum {} +
```

   每条输出中，sha256 都应以 `3bf82f8b0c5ab715` 开头。不是时不启动新容器的 vLLM，按附录 B 第 2–4 条切回旧容器。
4. 第 19 步起按原文执行。

## 附录 E　已知情况

1. proxy 文件不替换：线上的 proxy 文件不能带出内网，没有逐行比对过。看板上 proxy 的各段为空，端到端时延从实例起算，其余各段不受影响。
2. 替换库 v4 只替换现场原库。新容器中的 Mooncake 库已是更早的替换库（v1、v2、v3）或未知版本时，预检停止。
3. proxy 容器重启后，采集进程不会自动启动：在 proxy 所在机器上重新执行第 20 步。集群整体重启时同样在启动后执行第 20 步。
4. 生成看板只写出文件。集群侧换了段定义（入库进程日志出现新的「段定义 …」一行）后，执行第 22 步的生成看板命令；Grafana 每 10 秒读取一次看板目录，看板随之更新，不需要再执行 `grafana_reload.py`。
5. 看板上不显示到面板一看板的链接：`grafana.env` 中 `PANEL1_P_UID`、`PANEL1_D_UID` 为空。
6. 采集进程的负载：采集进程用 16 个读取线程，每个实例每秒读一次。实验室用 72 个模拟实例（P 8 个、D 64 个）测得：约 52 个请求/s 时占一个核的 12%，常驻内存 320 MiB；约 104 个请求/s 时占一个核的 19%，常驻内存 601 MiB，读取都没有滞后。常驻内存随未完成的请求数增加，每个约 0.2 MiB；proxy 所在机器应留出至少 1 GiB 可用内存。
7. 共用的目录：第 7 步之后，`/data/pd-diag/conf/` 中已有新版本的节点文件，旧容器能看到但不读取（第 7 步已核对没有进程使用它）。启动文件与旧容器共用时，两行 export 在第 18 步才写入，此前旧容器的 vLLM 按常规方式重启不受影响。
8. test-glm53 按「test-glm53 面板二 v4.2.1 → v4.2.3 增量更新操作单」单独更新，不在本操作单中。它的发布目录是按 v4.2、v4.2.1 的操作单解包的，文件属主可能是打包机的 uid，按附录 F 核对和修正。

## 附录 F　test-glm53 发布目录的属主

**做什么。** v4.2、v4.2.1 的发布包中文件属主为打包机的 uid，以 root 解包时保留了这个属主。本附录只读核对 test-glm53 的发布目录 `/data/grafana/panels/releases/vllm-test-panel2/`，属主不是 root:root 时改为 root:root。只改属主，不改内容和权限，运行中的容器不受影响。在监控机上执行。

核对：

```bash
python3 /root/panel2-v4.2.3/panel2_check.py owner /data/grafana/panels/projects/vllm-test-panel2
```

最后一行为 `RESULT: OK` 时不需要修正。报「属主不是 root:root」时修正：

```bash
chown -R root:root /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。再执行一次核对命令，最后一行应为 `RESULT: OK`。

**回退。** 不需要回退。
