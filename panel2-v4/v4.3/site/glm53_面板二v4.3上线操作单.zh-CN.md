# glm53-0、glm53-1、glm53-2 面板二 v4.3 上线操作单

## 总览

**内容。** 在线上 glm53-0、glm53-1、glm53-2 三个集群上线面板二 v4.3。三个集群都从未打补丁的状态安装：由现有的容器（以下称旧容器）或其未打补丁的备份镜像新建容器（以下称新容器），在变更窗口之外装好诊断补丁、改好新容器的启动脚本，在变更窗口内停止旧容器的 vLLM、启动新容器的 vLLM。旧容器保留，用于回退。

v4.3 在一个发布包中同时支持 vLLM 的两种模型运行器：glm53-1、glm53-2 使用 V1 模型运行器，glm53-0 的 D 使用 V2 模型运行器。各集群使用同一套段定义和看板。

v4.3 在集群各机器和各容器中只使用目录 `/data/pd-diag-new`，不读写旧面板二的目录 `/data/pd-diag`。监控机上使用项目 `vllm-panel2`，容器名、端口和目录与旧面板二不重叠。v4.3 不修改 proxy：不打 proxy 补丁，不采集 proxy 日志，看板不显示 P 侧 api 网关和 P、D 的 LB proxy 各段。采集进程仍装在各集群 proxy 所在的容器中。

监控机与各集群之间只有一条数据连接：入库进程读取该集群 proxy 所在机器的 9300 端口。第 4 步的环境探测由监控机经 SSH 只读登录各机器。集群侧的命令有两种执行方式：glm53-0 的命令在各机器本地逐台执行；glm53-1、glm53-2 的命令可以在监控机上用批量执行工具经 SSH 批量执行，写在各步的「glm53-1、glm53-2：在监控机上批量执行」一节中。两种方式执行的是同一条集群侧命令，检查内容相同。

**流程。**

| 阶段 | 时间 | 内容 | 步 |
|---|---|---|---|
| 准备 | 变更窗口之外 | 放置材料，写集群配置文件，环境探测，链路探测 | 1–5 |
| 集群侧新容器 | 变更窗口之外 | 按 glm53-0、glm53-1、glm53-2 的顺序：新建容器（不启动 vLLM），只读预检，在新容器中安装诊断补丁，在 proxy 所在容器中安装采集进程，修改新容器的启动脚本 | 6–9 |
| 新监控端 | 变更窗口之外 | 部署各集群的 ClickHouse、建表任务和入库进程。切换之前，各集群文件夹中没有新面板二的看板 | 10–14 |
| 切换与检测 | 变更窗口之内 | 删除监控机上 glm53-1 的旧面板二；按 glm53-1、glm53-2、glm53-0 的顺序逐个集群：停止旧容器的 vLLM，启动新容器的 vLLM，启动采集进程，生成并核对看板，集群侧和监控机侧的链路探测与功能检测。glm53-1 在旧容器的 vLLM 停止之后清理旧面板二的集群侧残留 | 15–24 |

glm53-1 面板一的 Prometheus 改为读取项目目录，与面板二无关，变更窗口之外任何时间都可以做，按 ServingBench 仓库 `monitor/ops/监控机Grafana面板操作说明.zh-CN.md` 第 14 节执行，不在本操作单中。

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.3.tar` | 面板二 v4.3 的全部程序。集群各机器解到宿主机的 `/data/pd-diag-new/release/v4.3/`，使用其中的 `cluster/`；监控机解到 `/data/grafana/panels/releases/vllm-panel2/v4.3/`，由容器以只读方式挂载为容器内的 `/app` |
| 集群侧脚本 `pd_diag_node.py` | 发布包中的脚本，在集群每台机器的宿主机上以 root 执行，经 `docker exec` 操作本机的容器，经 Docker 的只读查询读取容器的挂载和进程，不连接其他机器。安装状态、备份和日志在宿主机的 `/data/pd-diag-new/node-v4.3/`，容器内的备份在 `/data/pd-diag-new/backup-v4.3/`。脚本不读写容器的启动脚本 |
| 集群配置文件 `<集群名>.conf` | 集群侧脚本读取的配置：各 vLLM 新容器所在的机器、容器名、启动文件和端口，proxy 所在的机器和容器。一个集群一份，放在该集群每台机器的 `/data/pd-diag-new/<集群名>.conf` |
| 旧容器、新容器 | 旧容器是现在提供服务的 vLLM 容器。新容器的端口、启动文件和挂载与旧容器相同：glm53-0、glm53-2 由旧容器的备份新建，glm53-1 由未打补丁的备份镜像新建。切换之后由新容器提供服务 |
| proxy 容器 | 集群配置文件中 `PROXY_CONTAINER` 所指的、现有的 proxy 容器。采集进程装在其中；proxy 本身不改动，切换时不停止。安装、启动、停止采集进程都经 `docker exec` 在容器中进行，不重启容器，不重启 proxy，不向 proxy 发信号，不影响 proxy 转发（附录 E 第 8 条）。以后升级或重建 proxy 容器时，采集进程按附录 E 第 8 条重新安装 |
| 诊断补丁 | 对 vLLM、vllm-ascend 的文件按锚点（文件中唯一出现的一段原文）插入计时调用，另加自有模块；对 `mooncake_connector.py` 重放计时补丁。V1、V2 两种模型运行器都支持。装在新容器自身的文件系统中，旧容器不受影响 |
| Mooncake 替换库 v4 | 带写入计时的 `libmooncake_store.so`，替换新容器中的现场原库 |
| 节点文件 | 容器内 `/data/pd-diag-new/conf/` 下的日志过滤器、日志配置和段定义 `segments.json` |
| 启动脚本的修改 | 新容器的启动脚本中，加入让 vLLM 读到节点文件的环境变量，删除旧面板二的环境变量（第 9 步）。由现场人员手工修改，部署脚本不改动 |
| 采集进程 `pd_fetcher.py` | 运行在 proxy 容器中，读取各实例内存中的诊断记录，合成每个请求一份的请求文档，在 9300 端口提供给入库进程。程序和请求摘要日志在 proxy 容器的 `/data/pd-diag-new/fetcher/` |
| 项目 `vllm-panel2` | 监控机宿主机上的 `/data/grafana/panels/projects/vllm-panel2/`：`compose.yaml` 定义三个集群的容器和任务，`.env` 写版本和镜像，`grafana/` 中两个预置文件（数据源、看板提供者）由 Grafana 读取，`clusters/<集群名>/` 是各集群的配置 |
| ClickHouse 容器 `vllm-panel2-clickhouse-<集群名>` | 存放请求文档的数据库；主机端口 glm53-0 为 21000，glm53-1 为 21010，glm53-2 为 21020 |
| 建表任务 `init-<集群名>` | 一次性任务：建表、设置保留期；可重复执行 |
| 入库进程 `vllm-panel2-ingest-<集群名>` | 从采集进程读取请求文档并写入 ClickHouse；状态端口为 ClickHouse 主机端口加 1（21001、21011、21021）。采集进程还没有启动时每 5 秒重试一次 |
| 生成看板任务 `board-<集群名>` | 一次性任务：按库中的段定义写出看板文件 `clusters/<集群名>/boards/vllm-panel2-request-<集群名>.json`；Grafana 每 10 秒读取一次看板目录 |
| 填写脚本 `fill_cluster.py` | 发布包中的脚本：把版本与镜像、采集进程地址、文件夹 UID 和三个 ClickHouse 口令填入项目文件中该集群的部分，并核对没有遗漏的占位符 |
| 检查脚本 `panel2_check.py` | 监控机侧的只读检查 |
| 环境探测脚本 `panel2_env_probe.py` | 在监控机上运行的只读探测：监控机的项目、端口、容器名与旧面板二是否冲突，监控机到各机器的 SSH，各机器和各容器中 `/data/pd-diag-new` 的可写性与剩余空间，启动脚本中引用的旧变量。用法见同目录的《新面板二环境探测脚本：使用说明》 |
| 链路探测脚本 `panel2_link_probe.py` | 只建立 TCP 连接、不发送数据的连通性探测：监控机到各集群 proxy 所在机器的 9300 端口，proxy 所在机器到各实例的端口；监控机上另只读核对代理设置 |
| 残留核对与清理脚本 `old_panel2_cleanup.py` | 核对 glm53-1 旧面板二在监控机和 glm53-1 各机器上的残留，并卸载或移到备份目录；回退时把集群侧移走的目录移回。用法与 v4.2.3 相同，只是集群侧的放置路径不同（第 2 步） |
| 批量执行工具 `panel2_batch.py` | 在监控机上运行，按集群配置文件经 SSH 对该集群的各台机器分发文件（`push`）或执行同一条宿主机命令（`run`），每台机器一行结果，最后一行为总 RESULT；每台机器的完整输出存在监控机的 `/root/panel2-batch-logs/`。工具本身不含安装、回退等逻辑。用于 glm53-1、glm53-2，用法见 `批量工具/使用说明.zh-CN.md` |
| 功能测试脚本 `panel2_functest.py` | 检测阶段的只读检测：集群各机器的诊断记录、监控机的入库进程、ClickHouse 和看板 |
| `tools/` | 监控机宿主机上 `/data/grafana/panels/tools/` 中的共用脚本，监控机目录整理时已放好：`port_check.py`（只读检查端口）、`grafana_reload.py`（让 Grafana 重新读取预置文件） |

**前提。**

| 项 | 说明 |
|---|---|
| 监控机 | 目录整理已完成：项目 `vllm-panel2` 只有 `.env`（`PORT_BASES=21000-21990` 一行）和两个内容为空的 `grafana/` 文件；`/data/grafana/panels/grafana/folders.yaml` 中有文件夹 `glm53-0`、`glm53-1`、`glm53-2`；运行镜像 `python:3.12.16-slim`、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机（test-glm53 的面板二使用同一镜像和插件）；Grafana 账号文件 `/root/.vllm-pd-grafana.env` 存在 |
| 材料 | 取自 ServingBench 仓库的目录 `面板二-glm53-v4.3/`、环境探测目录 `环境探测/` 和批量执行工具目录 `批量工具/`，第 1 步放置 |
| 集群各机器 | 以 root 登录宿主机；`python3 -V` 为 3.6 及以上；宿主机的 `/data` 可写。glm53-1、glm53-2 批量执行时，监控机经 SSH 能以 root 免口令登录这两个集群的每台机器，各机器的主机密钥已登记在监控机的 `known_hosts` 中（第 4 步环境探测核对） |
| 新容器 | 容器内能看到宿主机的 `/data`（与旧容器的挂载相同）；新容器的端口和启动脚本与旧容器相同；proxy 容器的 `/data` 剩余空间不少于 19 GiB |
| 集群的服务 | 第 1–14 步在变更窗口之外完成，旧容器照常服务；第 15–24 步在变更窗口之内 |

**各步一览。**

| 步 | 执行的机器 | 内容 | 对服务的影响 |
|---|---|---|---|
| 1 | 监控机；集群的每台机器 | 放置材料 | 无 |
| 2 | 集群的每台机器 | 解开并核对发布包 | 无 |
| 3 | 集群的每台机器 | 写集群配置文件 | 无 |
| 4 | 监控机 | 环境探测 | 无 |
| 5 | 监控机；集群 proxy 所在的机器 | 链路探测 | 无 |
| 6 | 集群的每台机器 | 新建容器 | 无 |
| 7 | 集群的每台机器 | 新容器的只读预检 | 无 |
| 8 | 集群的每台机器 | 核对共用目录，在新容器中安装 | 无 |
| 9 | 集群的每台机器 | 修改新容器的启动脚本 | 无 |
| 10 | 监控机 | 只读核对前提 | 无 |
| 11 | 监控机 | 解开发布包 | 无 |
| 12 | 监控机 | 备份项目文件，放入各集群的文件 | 无 |
| 13 | 监控机 | 填写版本、地址、文件夹 UID 和口令 | 无 |
| 14 | 监控机 | 启动 ClickHouse、建表任务和入库进程，Grafana 读取数据源 | 无 |
| 15 | 监控机 | 删除 glm53-1 旧面板二的监控机侧（仅 glm53-1） | glm53-1 的旧面板二看板消失 |
| 16 | 该集群 | 停止旧容器的 vLLM | 停机开始 |
| 17 | glm53-1 的每台机器 | 清理旧面板二的集群侧残留（仅 glm53-1） | 停机中 |
| 18 | 该集群的每台机器 | 核对实例端口已空闲、新容器已安装 | 停机中 |
| 19 | 该集群 | 启动新容器的 vLLM | 停机结束 |
| 20 | 该集群 proxy 所在的机器 | 启动采集进程 | 无 |
| 21 | 该集群的每台机器 | 集群侧只读核对 | 无 |
| 22 | 监控机 | 核对对接，生成看板并核对 | 该集群的新看板出现 |
| 23 | 该集群的每台机器 | 集群侧链路探测与功能检测 | 无 |
| 24 | 监控机 | 该集群的监控机侧链路探测与功能检测 | 无 |

第 6–9 步按 glm53-0、glm53-1、glm53-2 的顺序逐个集群执行。第 15 步之后，第 16–24 步按 glm53-1、glm53-2、glm53-0 的顺序逐个集群执行：一个集群从第 16 步做到第 24 步，再做下一个集群；第 17 步只用于 glm53-1；启动文件与旧容器共用的集群，第 9 步放在第 16 步与第 18 步之间（见「逐个集群切换」）。每个集群的停机从第 16 步到第 19 步。监控机不重启 Grafana，其他项目的看板和数据源不受影响。各集群切回旧容器的回退见附录 B，监控机侧的整体回退见附录 A。

上表中在集群各机器上执行的步骤（第 1–3、5、7–9、17、18、20、21、23 步）和附录 B、D，glm53-1、glm53-2 在监控机上批量执行，glm53-0 逐台执行。第 6、16、19 步按常规方式进行，两种方式相同。

**集群的取值。** 按集群不同的只有下表各项。

| 集群 | `<集群名>` | 集群配置文件 | 新容器的来源 | 模型运行器 | ClickHouse 主机端口 | 入库进程状态端口 | Grafana 文件夹 |
|---|---|---|---|---|---|---|---|
| glm53-0 | `glm53-0` | `/data/pd-diag-new/glm53-0.conf` | 旧容器的备份 | D 为 V2，P 以现场启动设置为准 | 21000 | 21001 | `GLM-5.3/glm53-0` |
| glm53-1 | `glm53-1` | `/data/pd-diag-new/glm53-1.conf` | 未打补丁的备份镜像 | V1 | 21010 | 21011 | `GLM-5.3/glm53-1` |
| glm53-2 | `glm53-2` | `/data/pd-diag-new/glm53-2.conf` | 旧容器的备份 | V1 | 21020 | 21021 | `GLM-5.3/glm53-2` |

**只上线 glm53-0。** glm53-0 可以单独上线，各步按下表执行；其他集群以后上线时，按同一张表把 glm53-0 换成该集群，第 10–12 步跳过（已做过），glm53-1 另做第 15、17 步。

| 步 | 只上线 glm53-0 时的做法 |
|---|---|
| 1 | 监控机照常放置；集群侧只在 glm53-0 的每台机器上放置，`old_panel2_cleanup.py` 不放 |
| 2、3 | 只在 glm53-0 的每台机器上执行，只写 `glm53-0.conf` |
| 4 | 只给 glm53-0 的一个 `--conf` |
| 5 | 监控机的命令只写 `glm53-0=<地址>`；只在 glm53-0 的 proxy 所在机器上执行 `node` |
| 6–9 | 只对 glm53-0 执行 |
| 10、12 | 命令最后一项写 `glm53-0` |
| 13、14 | 只执行 glm53-0 的一条；第 14 步的检查最后一项写 `glm53-0` |
| 15、17 | 跳过 |
| 16、18–22 | 只对 glm53-0 执行 |
| 23、24 | 只对 glm53-0 执行；第 24 步的链路探测只写 `glm53-0=<地址>` |

**占位符与取值。** 下表之外的名称、路径和端口都已填好。

| 占位符 | 含义 | 取值方法 |
|---|---|---|
| `<集群名>` | `glm53-0`、`glm53-1` 或 `glm53-2` | 上表 |
| `<本机地址>` | 执行命令的这台机器在集群配置文件中的地址 | 集群的机器分配记录 |
| `<机器地址>`、`<vLLM 容器名>`、`<启动文件>`、`<端口>` | 集群配置文件中一个 vLLM 新容器的一行：所在机器的地址，新容器的名字，容器内启动 vLLM 的脚本的完整路径（其中有一行 `vllm serve`、`launch_online_dp.py` 或 `run_dp_template.sh`），这个容器中各实例的 `--port` | 机器分配记录；新容器的名字按第 6 步新建时所起的名字；启动文件和端口与旧容器相同，按常规启动方式确认，第 7 步核对 |
| `<proxy 所在机器的地址>`、`<proxy 容器名>` | 该集群运行 proxy 的机器和现有的 proxy 容器，采集进程装在这个容器中 | 同上 |
| `<glm53-0 的 proxy 所在机器的地址>` 等 | 第 5、13 步在监控机上分别写各集群的 proxy 所在机器的地址 | 同上 |

**执行位置。** 所有命令都在宿主机上以 root 执行；进容器的操作由脚本或 `docker exec` 完成。路径注明「容器内」的在容器中，其余都是宿主机上的路径。

**命令的写法。** 每个代码块是一条命令，逐条复制执行。每一步的检查由脚本完成：脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令（复制、解包、启动）报错时同样停止，带回报错。集群侧脚本另把安装、启动和回退的完整输出存在各机器宿主机的 `/data/pd-diag-new/node-v4.3/logs/`。

**批量执行的写法。** 「glm53-1、glm53-2：在监控机上批量执行」一节的命令在监控机上执行，`<集群名>` 为 `glm53-1` 或 `glm53-2`，每个集群各执行一次；在这两个集群上代替本步逐台执行的命令，不再登录各机器。监控机上的集群配置文件 `/root/panel2-batch/<集群名>.conf` 与各机器上的 `/data/pd-diag-new/<集群名>.conf` 是同一份（第 1、3 步）。环境探测时用过 `--ssh-user`、`--ssh-option` 的，批量命令照样加上（`批量工具/使用说明.zh-CN.md` 第 1 节）。输出的第一行为集群名、机器数和本次的内容，`run` 另写出每台机器完整输出所在的日志目录（`/root/panel2-batch-logs/<集群名>_<日期>-<时间>_run/<地址>.log`）；然后每台机器一行，以 `OK` 或 `FAIL` 开头：`push` 写各文件是否与监控机上的一致，`run` 写该机器的退出码和输出的最后一行（没有输出时为「没有输出」）；最后一行为总 RESULT：
- 全部通过时为 `RESULT: OK（n 台通过）`，n 为所选机器的台数：不带 `--only` 时为集群配置文件中的全部机器，带 `--only proxy` 时为 1；
- 有机器不通过时为 `RESULT: FAIL（不通过 k 台：<地址>…；通过 m 台）`。一台不通过时其余机器照常执行。总 RESULT 不是 OK 时停止，带回屏幕输出和日志目录中不通过的机器的文件。

安装、回退、清理等改动机器状态的命令逐台执行，次序与逐台执行时相同：先有 P 实例的机器，后有 D 实例的机器，最后是 proxy 所在机器（不是 P、D 机器时）。只读核对带 `--parallel 12` 同时执行，屏幕上各机器的行按完成的先后排列，总 RESULT 中不通过的机器按上述次序列出。

---

## 准备（变更窗口之外）

## 第 1 步：放置材料

**做什么。** 在监控机和集群每台机器的宿主机上（不是容器内）建材料目录，把下表的文件和目录从 ServingBench 仓库的目录 `面板二-glm53-v4.3/` 拷过去，拷贝方式按现场惯例（`面板二-glm53-v4.3/` 是交付时的目录名，其中各文件在本仓库中的位置见 `panel2-v4/README.md` 第 4 节的对照表，发布包由该文件第 2 节生成）。两个目录整个拷贝（含其中全部文件）。环境探测脚本的两个文件取自环境探测目录 `环境探测/`，放在监控机上单独的目录中（第 4 步使用）。批量执行工具的两个文件取自 `批量工具/`，与 glm53-1、glm53-2 的集群配置文件一起放在监控机的 `/root/panel2-batch/`。这两份集群配置文件按第 3 步的格式和填写规则在监控机上写好（`node` 行写新容器的名字），第 3 步原样分发到该集群的每台机器。

| 文件或目录 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2-v4.3.tar` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 监控机 | `/root/panel2-v4.3/panel2-v4.3.tar.sha256` |
| `监控机/panel2_check.py` | 监控机 | `/root/panel2-v4.3/panel2_check.py` |
| 目录 `监控机/vllm-panel2/` | 监控机 | `/root/panel2-v4.3/vllm-panel2/` |
| 目录 `监控机/rollback/` | 监控机 | `/root/panel2-v4.3/rollback/` |
| `panel2_link_probe.py` | 监控机 | `/root/panel2-v4.3/panel2_link_probe.py` |
| `old_panel2_cleanup.py` | 监控机 | `/root/panel2-v4.3/old_panel2_cleanup.py` |
| `panel2_functest.py` | 监控机 | `/root/panel2-v4.3/panel2_functest.py` |
| `环境探测/panel2_env_probe.py` | 监控机 | `/root/panel2-env-probe/panel2_env_probe.py` |
| `环境探测/SHA256SUMS` | 监控机 | `/root/panel2-env-probe/SHA256SUMS` |
| `批量工具/panel2_batch.py` | 监控机 | `/root/panel2-batch/panel2_batch.py` |
| `批量工具/SHA256SUMS` | 监控机 | `/root/panel2-batch/SHA256SUMS` |
| glm53-1 的集群配置文件（按第 3 步填写） | 监控机 | `/root/panel2-batch/glm53-1.conf` |
| glm53-2 的集群配置文件（按第 3 步填写） | 监控机 | `/root/panel2-batch/glm53-2.conf` |
| `panel2-v4.3.tar` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar` |
| `panel2-v4.3.tar.sha256` | 集群的每台机器 | `/data/pd-diag-new/panel2-v4.3.tar.sha256` |
| `panel2_functest.py` | 集群的每台机器 | `/data/pd-diag-new/panel2_functest.py` |
| `panel2_link_probe.py` | 集群 proxy 所在的机器 | `/data/pd-diag-new/panel2_link_probe.py` |
| `old_panel2_cleanup.py` | glm53-1 的每台机器 | `/data/pd-diag-new/old_panel2_cleanup.py`（v4.2.3 为 `/root/pd-diag/old_panel2_cleanup.py`） |

监控机上建材料目录：

```bash
mkdir -p /root/panel2-v4.3
```

监控机上建环境探测目录：

```bash
mkdir -p /root/panel2-env-probe
```

监控机上建批量执行工具目录：

```bash
mkdir -p /root/panel2-batch
```

集群的每台机器上建材料目录：

```bash
mkdir -p /data/pd-diag-new
```

都没有输出。按现场惯例把上表的文件和目录拷到对应路径，然后核对都已放好。

监控机：

```bash
ls -d /root/panel2-v4.3/panel2-v4.3.tar /root/panel2-v4.3/panel2-v4.3.tar.sha256 /root/panel2-v4.3/panel2_check.py /root/panel2-v4.3/vllm-panel2/compose.yaml /root/panel2-v4.3/rollback/datasources.yaml /root/panel2-v4.3/panel2_link_probe.py /root/panel2-v4.3/old_panel2_cleanup.py /root/panel2-v4.3/panel2_functest.py /root/panel2-env-probe/panel2_env_probe.py /root/panel2-env-probe/SHA256SUMS
```

集群的每台机器：

```bash
ls /data/pd-diag-new/panel2-v4.3.tar /data/pd-diag-new/panel2-v4.3.tar.sha256 /data/pd-diag-new/panel2_functest.py
```

集群 proxy 所在的机器另执行：

```bash
ls /data/pd-diag-new/panel2_link_probe.py
```

glm53-1 的每台机器另执行：

```bash
ls /data/pd-diag-new/old_panel2_cleanup.py
```

**现象。** 每条命令输出所列的路径。缺少某一项时报 `No such file or directory`：补拷该项，再执行这条命令。发布包的内容由第 2 步和第 11 步的检查核对（与 `panel2-v4.3.tar.sha256` 一致），`vllm-panel2/` 中的文件在第 12 步放入项目后由检查脚本与这里的材料逐字节比较。

**回退。** 监控机上删除材料目录：

```bash
rm -rf /root/panel2-v4.3
```

监控机上删除环境探测目录：

```bash
rm -rf /root/panel2-env-probe
```

监控机上删除批量执行工具目录：

```bash
rm -rf /root/panel2-batch
```

集群各机器上删除本步放置的文件：

```bash
rm -f /data/pd-diag-new/panel2-v4.3.tar /data/pd-diag-new/panel2-v4.3.tar.sha256 /data/pd-diag-new/panel2_functest.py /data/pd-diag-new/panel2_link_probe.py /data/pd-diag-new/old_panel2_cleanup.py
```

### glm53-1、glm53-2：在监控机上批量执行

监控机的材料按上表放好之后，先核对批量执行工具（只需一次）：

```bash
sha256sum -c /root/panel2-batch/SHA256SUMS
```

输出应为 `/root/panel2-batch/panel2_batch.py: OK`。

然后每个集群执行下面的命令，代替集群各机器上的建目录、拷贝和 `ls`：工具在各机器上自行建目录，传送后逐个核对文件的 SHA-256 与监控机上的相同。

分发发布包、校验文件和功能测试脚本到每台机器：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py push --conf /root/panel2-batch/<集群名>.conf --dest /data/pd-diag-new /root/panel2-v4.3/panel2-v4.3.tar /root/panel2-v4.3/panel2-v4.3.tar.sha256 /root/panel2-v4.3/panel2_functest.py
```

最后一行应为 `RESULT: OK（n 台通过）`；每台机器一行 `OK  <地址>（P）：3 个文件的 SHA-256 与本地一致（新放置 3 个，原已存在且一致 0 个）`。

分发链路探测脚本到 proxy 所在机器：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py push --conf /root/panel2-batch/<集群名>.conf --only proxy --dest /data/pd-diag-new /root/panel2-v4.3/panel2_link_probe.py
```

最后一行应为 `RESULT: OK（1 台通过）`。

仅 glm53-1，分发残留核对与清理脚本到每台机器：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py push --conf /root/panel2-batch/glm53-1.conf --dest /data/pd-diag-new /root/panel2-v4.3/old_panel2_cleanup.py
```

最后一行应为 `RESULT: OK（n 台通过）`。某台机器上已有同名而内容不同的文件时，工具不覆盖，该机器报 `FAIL … 已存在且内容不同`：确认是旧文件后在该机器上删除，再执行同一条命令，已一致的文件不再传送。

## 第 2 步：解开并核对发布包

**做什么。** 在集群的每台机器上解开发布包，集群侧材料（含 `pd_diag_node.py`、配置文件模板 `node.conf.example`）在 `/data/pd-diag-new/release/v4.3/cluster/`；再核对发布包与 `panel2-v4.3.tar.sha256` 一致、解开的材料与其中的 `SHA256SUMS` 一致。

建解包目录：

```bash
mkdir -p /data/pd-diag-new/release
```

解开发布包：

```bash
tar --no-same-owner -xf /data/pd-diag-new/panel2-v4.3.tar -C /data/pd-diag-new/release
```

都没有输出。

核对发布包和解开的材料：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-package /data/pd-diag-new/panel2-v4.3.tar
```

**现象。** 最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：执行本步的回退命令，按第 1 步重新拷贝。

**回退。** 删除解开的目录：

```bash
rm -rf /data/pd-diag-new/release/v4.3
```

### glm53-1、glm53-2：在监控机上批量执行

建解包目录：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'mkdir -p /data/pd-diag-new/release'
```

解开发布包：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'tar --no-same-owner -xf /data/pd-diag-new/panel2-v4.3.tar -C /data/pd-diag-new/release'
```

这两条命令在各机器上没有输出，每台机器一行 `OK  <地址>（P） 退出码 0：没有输出`，最后一行应为 `RESULT: OK（n 台通过）`。

核对发布包和解开的材料：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-package /data/pd-diag-new/panel2-v4.3.tar'
```

最后一行应为 `RESULT: OK（n 台通过）`，每台机器一行，行末为该机器的 `RESULT: OK`。

回退：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'rm -rf /data/pd-diag-new/release/v4.3'
```

最后一行应为 `RESULT: OK（n 台通过）`。

## 第 3 步：写集群配置文件

**做什么。** 每个集群写一份集群配置文件 `/data/pd-diag-new/<集群名>.conf`，该集群每台机器上放同一份。`node` 行写新容器的名字；`PROXY_CONTAINER` 写现有的 proxy 容器的名字。新容器在第 6 步才建立，本步按计划使用的名字填写。在一台机器上由模板复制、填写并核对后，拷到该集群其他机器的同一位置也可以；拷过去后在那台机器上执行一次核对命令。

复制模板：

```bash
cp /data/pd-diag-new/release/v4.3/cluster/node.conf.example /data/pd-diag-new/<集群名>.conf
```

没有输出。

用编辑器打开并填写：

```bash
vi /data/pd-diag-new/<集群名>.conf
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
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-conf /data/pd-diag-new/<集群名>.conf
```

**现象。** 最后一行应为 `RESULT: OK`。有「不通过：第 N 行还有未填写的占位符」时，回到编辑器改正这一行，再执行本命令。

**回退。** 删除配置文件：

```bash
rm /data/pd-diag-new/<集群名>.conf
```

### glm53-1、glm53-2：在监控机上批量执行

集群配置文件已在第 1 步写好放在监控机上，不在各机器上复制模板和编辑。分发到每台机器的 `/data/pd-diag-new/<集群名>.conf`：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py push --conf /root/panel2-batch/<集群名>.conf --dest /data/pd-diag-new /root/panel2-batch/<集群名>.conf
```

最后一行应为 `RESULT: OK（n 台通过）`。

各机器上核对：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check-conf /data/pd-diag-new/<集群名>.conf'
```

最后一行应为 `RESULT: OK（n 台通过）`。有不通过的机器时，在监控机上改正 `/root/panel2-batch/<集群名>.conf`，执行下面的回退命令删除各机器上的这份文件，再执行上面两条命令。监控机上的文件还有未填写的占位符时，工具在第 1 步的第一条命令就报参数有误（退出码 2），不连接任何机器。

回退：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'rm /data/pd-diag-new/<集群名>.conf'
```

最后一行应为 `RESULT: OK（n 台通过）`。

## 第 4 步：环境探测

**做什么。** 在监控机上用环境探测脚本只读核对新面板二安装之前的条件：监控机上项目 `vllm-panel2` 的端口段、各集群的容器名和数据目录未被占用、端口空闲、与旧面板二的容器和端口不冲突；监控机经 SSH 登录集群每台机器，核对宿主机和各容器中 `/data/pd-diag-new` 的可写性与剩余空间、proxy 容器的网络模式和剩余空间，并统计各启动文件中引用的旧变量。脚本不创建目录，不写文件，不启动或停止容器。前提（免口令 SSH、`known_hosts`）、选项和各项的含义见 `环境探测/使用说明.zh-CN.md`。

把第 3 步写好的各集群配置文件拷到监控机的 `/root/panel2-env-probe/<集群名>.conf`，拷贝方式按现场惯例；glm53-1、glm53-2 的这份文件已在监控机的 `/root/panel2-batch/` 中。

核对脚本的 SHA-256：

```bash
cd /root/panel2-env-probe && sha256sum -c SHA256SUMS
```

输出应为 `panel2_env_probe.py: OK`。

执行探测（`--conf` 的顺序决定各集群的端口基址，按 glm53-0、glm53-1、glm53-2 的顺序写）：

```bash
python3 -I -S -B /root/panel2-env-probe/panel2_env_probe.py --conf /root/panel2-env-probe/glm53-0.conf --conf /root/panel2-env-probe/glm53-1.conf --conf /root/panel2-env-probe/glm53-2.conf
```

**现象。** 按监控机、各集群分组输出，每项一行，以 `OK` 或 `FAIL` 开头；最后一行应为 `RESULT: OK（n 项通过）`。不通过时停止，带回完整输出。启动文件一项之后的 `提示` 行列出该启动文件中引用的 `PD_DIAG_*` 变量名和 `/data/pd-diag` 路径，记下这些行，第 9 步据此删除旧变量。

**回退。** 只读，无需回退。

## 第 5 步：链路探测

**做什么。** 链路探测脚本只建立 TCP 连接并立即关闭，不发送任何数据，不写文件，不进入容器。监控机上探测到各集群 proxy 所在机器 9300 端口的路径：此时采集进程还没有安装，「连接被拒绝」说明路径通，判为通过；「连接超时」说明路径上的防火墙或网络策略拦截了连接。各集群 proxy 所在机器上探测到该集群全部实例端口的路径：旧容器在服务，新容器的端口与旧容器相同，各端口都应已连通。proxy 容器使用宿主机网络，宿主机上的结果与容器中相同。

监控机上另只读核对代理设置：docker 客户端配置中的代理设置不使入库进程经代理读取采集进程，只打印变量名。

监控机上执行一次：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_link_probe.py monitor glm53-0=<glm53-0 的 proxy 所在机器的地址> glm53-1=<glm53-1 的 proxy 所在机器的地址> glm53-2=<glm53-2 的 proxy 所在机器的地址>
```

各集群 proxy 所在的机器上各执行一次：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_link_probe.py node --conf /data/pd-diag-new/<集群名>.conf
```

**现象。** 最后一行应为 `RESULT: OK`。不通过的项写明原因：「连接超时」「主机或网络不可达」需要现场开通这条路径；`node` 的「连接被拒绝」表示该端口没有程序监听，核对配置文件中这台机器的端口；代理设置一项按该行的说明在 `noProxy` 中加上采集进程的地址。路径开通或配置改正后重新执行本步。

**回退。** 只读，无需回退。

### glm53-1、glm53-2：在监控机上批量执行

监控机上的命令照上面执行一次。proxy 所在机器上的探测：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --only proxy 'python3 -I -S -B /data/pd-diag-new/panel2_link_probe.py node --conf /data/pd-diag-new/<集群名>.conf'
```

最后一行应为 `RESULT: OK（1 台通过）`，proxy 所在机器一行，行末为该机器的 `RESULT: OK`。不通过时，各项的原因在日志目录中该机器的文件里，按上面的现象处理。

---

## 集群侧新容器（变更窗口之外）

第 6–9 步按 glm53-0、glm53-1、glm53-2 的顺序逐个集群执行，在该集群的每台机器上执行，先 P 机器、后 D 机器，proxy 所在机器不是 P、D 机器时第 7、8 步在它上面也执行；命令中的 `<集群名>` 和配置文件按总览「集群的取值」表填写；glm53-1、glm53-2 的第 7–9 步按各步的「glm53-1、glm53-2：在监控机上批量执行」一节在监控机上执行。旧容器照常服务，新容器不启动 vLLM，看板没有变化。

## 第 6 步：新建容器

**做什么。** 按常规方式新建该集群的新容器：
- glm53-0、glm53-2：备份旧容器，由备份新建容器；
- glm53-1：由未打补丁的备份镜像新建容器（旧容器装有旧面板二的补丁，不用它的备份）。

容器名与集群配置文件的 `node` 行相同，端口、启动文件和挂载与旧容器相同。新容器保持运行，不启动 vLLM。proxy 容器不新建。

**现象。** 宿主机上 `docker ps` 中多出新容器，状态为运行；旧容器照常服务。由第 7 步的预检核对：新容器在运行，诊断补丁未安装，Mooncake 为现场原库，启动文件中有启动 vLLM 的一行；由第 8 步的安装命令核对：新容器中没有 vLLM 进程。

**回退。** 按常规方式删除新建的容器。旧容器不受影响。

## 第 7 步：新容器的只读预检

**做什么。** 不改动任何东西，确认新容器与发布包的前提一致：
- 集群侧材料与 `SHA256SUMS` 一致；
- 本机每个新容器在运行；由脚本经 `docker exec` 在容器中运行诊断补丁的预检：vLLM、vllm-ascend 中补丁要改的文件和函数与补丁所依据的版本相同，`mooncake_connector.py` 满足计时补丁的结构要求，并在内存中试重放一次；
- 容器中的 Mooncake 库是现场原库，换库前的核对结果为 `ok_replace`；
- 启动文件中有启动 vLLM 的一行；
- 本机为 proxy 所在机器时，另核对 proxy 容器：Python 3.9 及以上，容器内 `/data` 剩余至少 19 GiB，9300 端口空闲。到各实例端口的连接只作提示：新容器的 vLLM 启动之前连不上属正常，切换之后由第 20、21 步核对。

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

**现象。** 最后一行应为 `RESULT: OK`。新容器应报「诊断补丁未安装」、Mooncake 为现场原库；诊断补丁的预检报「有提示」时同样通过。启动文件一项只打印以 `INFO` 开头的提示行，不计入结果：此时应为「……中还没有本版本的两行 export，启动 vLLM 之前按操作单加上」；有旧面板二的变量时另有「……第 n 行是旧面板二的 export（/data/pd-diag/conf），按操作单删除」。这两类行在第 9 步处理。

不是 `RESULT: OK` 时停止，带回「结果」一段。诊断补丁的预检没有通过时，再按附录 C 导出涉及的函数，一起带回。预检报 `FACT_CHANGED` 时，「结果」中列出事实编号；经确认测点语义不变后，在配置文件中加一行 `ALLOW_FACT=<事实编号>`，重新执行本命令。Mooncake 一项报 `STOP_build_differs` 时按附录 D 处理。其他不通过项不能放行。

**回退。** 只读，无需回退。

### glm53-1、glm53-2：在监控机上批量执行

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node {node}'
```

`{node}` 由工具换成每台机器的地址。最后一行应为 `RESULT: OK（n 台通过）`，每台机器的行末为该机器的 `RESULT: OK`。各新容器的「诊断补丁未安装」、Mooncake 一项和启动文件一项的 `INFO` 行在日志目录中各机器的文件里，按上面的现象核对，其中「第 n 行是旧面板二的 export」各行在第 9 步使用。不通过时带回屏幕输出和不通过的机器的日志文件，按上面的说明处理。

## 第 8 步：核对共用目录，在新容器中安装

**做什么。** 先只读核对节点文件目录：脚本按 Docker 记录的挂载，算出新容器的节点文件目录 `/data/pd-diag-new/conf` 在宿主机上的路径，找出本机其他也能看到它的容器（旧容器、proxy 容器等），核对其中运行的进程都没有在使用它（命令行、环境变量、工作目录、打开的文件）。旧容器只使用 `/data/pd-diag` 或不使用诊断目录，不使用这个目录。

然后安装：本机每个新容器先备份，再安装诊断补丁、换 Mooncake 库、写节点文件。备份在容器内 `/data/pd-diag-new/backup-v4.3/<容器名>/` 和宿主机的 `/data/pd-diag-new/node-v4.3/backup/<容器名>/`。本机为 proxy 所在机器时，另在 proxy 容器中装采集进程和它的配置文件 `fetcher.json`，不启动：文件只写到容器内的 `/data/pd-diag-new/kit-v4.3-fetcher/` 和 `/data/pd-diag-new/fetcher/`，不重启容器和 proxy，不改动 proxy 的文件和进程，proxy 照常转发。安装命令自身也先做同样的核对，有其他容器的进程在使用节点文件目录时不改动任何文件。安装只写 `/data/pd-diag-new` 下的文件和新容器自身的文件，不读写 `/data/pd-diag`，不改动启动文件。

核对共用的目录和文件（只读）：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。每个新容器一行：节点文件目录在宿主机上的路径和与之共用的容器。报「还有其他容器在使用」时停止，带回输出。

安装：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py install /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

**现象。** 最后一行应为 `RESULT: OK`。每个新容器有补丁、Mooncake 库和节点文件各一行，结果段中写「启动文件未改」；proxy 所在机器另有采集进程已安装一行，以及一行 `INFO  采集进程不读取 proxy（本版本不部署 proxy 补丁）：请求按 no_proxy 写出，proxy 各段为空，其余各段照常`。安装可以重复执行：已装好的容器不再改动。旧容器照常服务，看板没有变化。

**回退。** 按备份还原本机各新容器（新容器的 vLLM 没有启动，旧容器不受影响）；节点文件按第一次安装前的状态还原或删除：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py rollback /data/pd-diag-new/<集群名>.conf --node <本机地址> --yes
```

最后一行应为 `RESULT: OK`。

### glm53-1、glm53-2：在监控机上批量执行

核对共用的目录和文件（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`。

安装（逐台）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py install /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`，每台机器的行末为该机器的 `RESULT: OK`。各新容器的安装各行、「启动文件未改」和 proxy 所在机器的采集进程各行在日志目录中各机器的文件里。

回退：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py rollback /data/pd-diag-new/<集群名>.conf --node {node} --yes'
```

最后一行应为 `RESULT: OK（n 台通过）`。

## 第 9 步：修改新容器的启动脚本

**做什么。** 部署脚本不改动启动脚本。本步由现场人员在该集群每个新容器的启动文件中手工修改环境变量：加入让 vLLM 读到节点文件的两行，删除旧面板二的两行。先在容器内复制一份原启动文件，回退时用它还原。改完后由预检的提示行核对。各变量按下面两节，V1 集群（glm53-1、glm53-2）与 V2 集群（glm53-0）分开列出。

启动文件位于新旧容器都挂载的宿主机目录中（新旧容器读的是同一个文件）时，本步对该集群改到变更窗口之内、第 16 步停止旧容器的 vLLM 之后、第 18 步之前执行（「逐个集群切换」表中的第 3 项）：在此之前修改，旧容器的 vLLM 一旦重新启动就会读到新变量。

### V1 集群：glm53-1、glm53-2

**要加的两行。** 放在启动 vLLM 的命令（`vllm serve`、`launch_online_dp.py` 或 `run_dp_template.sh`）之前，缩进与该命令相同；P、D 相同：

```text
export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json
export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}
```

第一行让 vLLM 加载新版本的日志配置，从而加载节点文件中的日志过滤器；第二行把节点文件目录加入 Python 的模块搜索路径。

**要删的行。** 旧面板二的下面两行改变新版本的行为，必须删除：同一变量以最后一次 export 为准，旧行留在新行之后时，vLLM 加载的是旧目录中的节点文件。

| 要删的行 | 作用 |
|---|---|
| `VLLM_LOGGING_CONFIG_PATH` 指向 `/data/pd-diag/conf/pd_diag_logging.json` 的 export | 旧面板二的日志配置 |
| `PYTHONPATH` 中含 `/data/pd-diag/conf` 的 export | 旧面板二的日志过滤器所在目录 |

**可删的行。** 下面的变量新版本不读取，或值在 `/data/pd-diag` 之下时忽略，留在启动文件中不改变新版本的行为：`PD_DIAG_MAPPING`、`PD_DIAG_OUTLET`、`PD_DIAG_OUTLET_DIR`、`PD_DIAG_LOG_DIR`。

**保留的行。** 下面的变量在新旧版本中含义相同，已有的保留：`PD_DIAG_LEVEL`（诊断级别 1、2、3，不设为 3）、`VLLM_PD_DEVICE_STAGES`（D 侧可选设备阶段，`none` 关闭 prepare_inputs、lm_head、draft，不设为全开）、`MC_PD_TIMING`、`PD_DIAG_INSTANCE`、`PD_DIAG_INSTANCE_SOURCE`（手动设置过实例名的，值应与集群配置文件中的实例一致）。

各启动文件中实际出现的旧变量，见第 4 步环境探测的 `提示` 行和第 7 步预检的 `INFO` 行。glm53-2 的启动文件中没有旧面板二的变量时，只加上面两行。

### V2 集群：glm53-0

**要加的两行。** 与 V1 集群相同，位置相同，P、D 相同：

```text
export VLLM_LOGGING_CONFIG_PATH=/data/pd-diag-new/conf/pd_diag_logging.json
export PYTHONPATH=/data/pd-diag-new/conf${PYTHONPATH:+:$PYTHONPATH}
```

面板二在 V2 模型运行器上不需要其他变量。V2 模型运行器的启动设置（`VLLM_USE_V2_MODEL_RUNNER` 与图模式各项）保持现状，不因面板二改动。要删、可删、保留的旧变量与 V1 集群相同；启动文件中没有旧面板二的变量时，只加上面两行。

### 命令

每台机器上先对本机全部新容器复制原启动文件，再编辑。复制原启动文件（容器内，本机每个新容器执行一次）：

```bash
docker exec <vLLM 容器名> sh -c 'test -e <启动文件>.before-v4.3 || cp -p <启动文件> <启动文件>.before-v4.3'
```

没有输出。备份已存在时不复制：几个新容器共用同一个启动文件时，复制的是同一份原文件，后几个容器不再复制；第 18 步退回本步时，备份仍是原文件。

本机全部新容器复制完之后，按现场惯例编辑新容器中的启动文件，按上面两节加入、删除各行。

改完后在每台机器上核对（只读，与第 7 步相同）：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

**现象。** 最后一行应为 `RESULT: OK`。每个新容器的启动文件一项为 `INFO  <容器>：启动文件 <路径> 中已有本版本的两行 export`，没有「第 n 行是旧面板二的 export」一行；有时回到编辑器删除该行。新容器的 vLLM 还没有启动，服务和看板都没有变化。

**回退。** 用复制的原文件还原启动文件：

```bash
docker exec <vLLM 容器名> cp -p <启动文件>.before-v4.3 <启动文件>
```

没有输出。

### glm53-1、glm53-2：在监控机上批量执行

启动文件与旧容器共用的集群（「逐个集群切换」表中的第 3 项）在第 16 步之后执行本节，其余在变更窗口之外执行。

复制原启动文件（工具对集群配置文件中的每个 `node` 行各执行一次，`{container}`、`{start}` 换成该行的容器名和启动文件）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --per-container 'docker exec {container} sh -c "test -e {start}.before-v4.3 || cp -p {start} {start}.before-v4.3"'
```

最后一行应为 `RESULT: OK（n 台通过）`。备份已存在时不复制：几个新容器共用同一个启动文件时，复制的是同一份原文件；第 18 步退回本步时，备份仍是原文件。

按现场惯例编辑各新容器中的启动文件，按上面两节加入、删除各行。改完后核对：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`。各新容器启动文件一项的 `INFO` 行在日志目录中各机器的文件里，应为「已有本版本的两行 export」，没有「第 n 行是旧面板二的 export」。

回退：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --per-container 'docker exec {container} cp -p {start}.before-v4.3 {start}'
```

最后一行应为 `RESULT: OK（n 台通过）`。

---

## 新监控端（变更窗口之外）

## 第 10 步：只读核对前提

**做什么。** 检查脚本核对：材料中的发布包与 `.sha256` 一致；项目 `vllm-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件；材料中有三个集群的目录；`folders.yaml` 和 Grafana 中有所列集群的文件夹；所列集群的端口空闲（调用 `tools/port_check.py`）；docker 网络 `vllm-pd-monitor` 存在；运行镜像 `python:3.12.16-slim`、ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机。旧面板二的容器和目录不在核对范围内，第 10–14 步都不改动它们。

```bash
python3 /root/panel2-v4.3/panel2_check.py before /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

**现象。** 最后一行应为 `RESULT: OK`。Grafana 没有变化。

**回退。** 只读，无需回退。

## 第 11 步：解开发布包

**做什么。** 把发布包解到项目的发布目录 `releases/vllm-panel2/v4.3/`，再核对运行镜像（试运行一次）、解开的文件和文件属主（root:root）。解包命令带 `--no-same-owner`，解出的文件属主为执行者 root，不保留打包机的属主。

建项目的发布目录：

```bash
mkdir -p /data/grafana/panels/releases/vllm-panel2
```

没有输出。

解开发布包：

```bash
tar --no-same-owner -xf /root/panel2-v4.3/panel2-v4.3.tar -C /data/grafana/panels/releases/vllm-panel2
```

没有输出。

核对：

```bash
python3 /root/panel2-v4.3/panel2_check.py release /data/grafana/panels/projects/vllm-panel2
```

**现象。** 最后一行应为 `RESULT: OK`。Grafana 没有变化。

**回退。** 删除发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-panel2/v4.3
```

## 第 12 步：备份项目文件，放入各集群的文件

**做什么。** 把项目现有的三个文件备份到 `/data/grafana/panels/backup/v4.3-vllm-panel2/`，再从材料目录 `/root/panel2-v4.3/vllm-panel2/` 放入：`compose.yaml`（三个集群各有 ClickHouse、建表任务、入库进程、生成看板任务四项）、`clusters/` 下三个集群的目录、两个 `grafana/` 文件（三个数据源、三个看板提供者）。最后由检查脚本核对。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-vllm-panel2/grafana
```

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/.env /data/grafana/panels/backup/v4.3-vllm-panel2/
```

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.3-vllm-panel2/grafana/
```

放入 `compose.yaml`：

```bash
cp /root/panel2-v4.3/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/
```

放入三个集群的目录：

```bash
cp -r /root/panel2-v4.3/vllm-panel2/clusters /data/grafana/panels/projects/vllm-panel2/
```

放入两个 `grafana/` 文件：

```bash
cp /root/panel2-v4.3/vllm-panel2/grafana/dashboards.yaml /root/panel2-v4.3/vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

以上命令都没有输出。核对备份和放入的文件（与材料逐字节相同，没有多余或缺少的文件）：

```bash
python3 /root/panel2-v4.3/panel2_check.py files /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

**现象。** 最后一行应为 `RESULT: OK`。Grafana 还没有读取新的预置文件，没有变化。

**回退。** 删除放入的文件：

```bash
rm -rf /data/grafana/panels/projects/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/clusters
```

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.3-vllm-panel2/.env /data/grafana/panels/projects/vllm-panel2/
```

恢复两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/backup/v4.3-vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/backup/v4.3-vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

## 第 13 步：填写版本、地址、文件夹 UID 和口令

**做什么。** 填写脚本 `fill_cluster.py`（第 11 步解到发布目录的 `scripts/` 中）每个集群执行一次，只填该集群的部分：
- `.env`：`PANEL2_VERSION=v4.3`、`CLICKHOUSE_IMAGE=clickhouse/clickhouse-server:26.8.36.3`、`PYTHON_IMAGE=python:3.12.16-slim` 三行，`PORT_BASES` 保留（各集群相同，第二、三次执行时不再改动）；
- `clusters/<集群名>/ingest.json`：采集进程的地址 `http://<proxy 所在机器的地址>:9300`；
- `grafana/dashboards.yaml` 中该集群的看板提供者：文件夹的 UID，取自 `/data/grafana/panels/grafana/folders.yaml`；
- 口令：为该集群生成 ClickHouse 的管理员、写入、只读三个口令，填入集群目录的四个文件（权限 600）和项目数据源文件中该集群的数据源（文件权限 640，属主 `root:root`）。

然后核对该集群的部分没有遗漏的占位符，并用 `docker compose config` 核对 compose 配置。

glm53-0：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-0 --proxy <glm53-0 的 proxy 所在机器的地址>
```

glm53-1：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-1 --proxy <glm53-1 的 proxy 所在机器的地址>
```

glm53-2：

```bash
python3 -I /data/grafana/panels/releases/vllm-panel2/v4.3/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-panel2 glm53-2 --proxy <glm53-2 的 proxy 所在机器的地址>
```

**现象。** 每条命令每个文件一行「已填写」或「未改（已填好）」，最后一行应为 `RESULT: OK`。Grafana 没有变化。

**回退。** 执行第 12 步的回退命令，再重新执行第 12 步。

## 第 14 步：启动 ClickHouse、建表任务和入库进程

**做什么。** 每个集群启动该集群的 ClickHouse（首次启动时建库和写入、只读两个账号）、建表任务（建表、设置保留期 30 天，完成后退出）和入库进程；`grafana_reload.py` 让 Grafana 重新读取预置文件，各集群的数据源随之出现。采集进程要到切换时才启动，入库进程在此之前每 5 秒重试连接一次，不退出。检查脚本等待各容器就绪（最多 3 分钟），核对 ClickHouse 的健康检查、建表任务的结果、入库进程在运行、数据源能连接各自的 ClickHouse，以及入库容器读取采集进程时不经过代理（容器中有代理环境变量时只打印变量名）。

启动 glm53-0 的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-glm53-0 init-glm53-0 ingest-glm53-0
```

启动 glm53-1 的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-glm53-1 init-glm53-1 ingest-glm53-1
```

启动 glm53-2 的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-glm53-2 init-glm53-2 ingest-glm53-2
```

每条命令输出各容器的 `Created`、`Started`、`Healthy`。

Grafana 重新读取预置文件：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

检查：

```bash
python3 /root/panel2-v4.3/panel2_check.py up /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。入库进程一行写「在等待采集进程」属正常。报「读取采集进程 … 会经过代理」时，按该行的说明在 docker 客户端配置中排除采集进程的地址，执行附录 A 后从第 12 步重新开始。

**现象。** Grafana 的数据源列表中出现 `vllm-panel2-clickhouse-glm53-0`、`-glm53-1`、`-glm53-2` 三个数据源，连接测试通过。文件夹 `GLM-5.3/glm53-0`、`GLM-5.3/glm53-1`、`GLM-5.3/glm53-2` 中还没有新面板二的看板：看板按库中的段定义生成，段定义在采集进程启动、首批请求文档入库后才有，各集群的看板在切换时由第 22 步生成。glm53-1 的旧面板二看板照常更新，面板一不变。只上线 glm53-0 时，另外两个集群的数据源也出现在列表中，口令还没有填写，连接测试失败；那两个集群执行第 13、14 步之后正常。

**回退。** 见附录 A。

---

## 切换（变更窗口之内）

## 第 15 步：删除监控机上 glm53-1 的旧面板二（仅 glm53-1）

**做什么。** 本步是变更窗口内的第一步；只上线 glm53-0 或 glm53-2 时跳过。残留核对与清理脚本先只读核对 glm53-1 旧面板二在监控机上还剩什么：容器、拉取程序及其 SSH 连接复用进程、看板、数据源、告警标记段和规则文件、各目录，以及旧 test-glm53 面板二的残留；并核对 Grafana 的 ClickHouse 插件仍在、其他 ClickHouse 数据源连接正常。清理时：旧面板二仍在运行就先用它自带的卸载脚本 `bin/monitor_down.sh`（不带 `--purge`）卸载，没有删干净的项按名称逐项处理；残留目录移到 `/data/grafana/panels/backup/<日期时间>-old-panel2/`，不删除；不重启 Grafana，不删除 ClickHouse 插件和数据目录 `/data/clickhouse-glm53-1/`。新面板二的项目 `vllm-panel2` 不在清理范围内。glm53-1 各机器上的集群侧残留在第 17 步、旧容器的 vLLM 停止之后清理。

核对（只读）：

```bash
python3 -I -S -B /root/panel2-v4.3/old_panel2_cleanup.py monitor check
```

每项一行，行首为「已清理」「待清理」「保留」「仅列出」或「出错」，最后一行为 `RESULT: OK（没有待清理的项）` 或 `RESULT: 待清理 n 项`；旧面板二已经卸载干净时为前者，此时跳过下一条命令。有「出错」行时停止，带回输出。

清理：

```bash
python3 -I -S -B /root/panel2-v4.3/old_panel2_cleanup.py monitor remove
```

**现象。** 处理完后脚本自动再核对一次，最后一行应为 `RESULT: OK（没有待清理的项）`。文件夹 `GLM-5.3/glm53-1` 中旧面板二的看板和数据源 `vllm-pd-clickhouse-glm53-1` 消失，到 glm53-1 第 22 步完成之前 glm53-1 没有面板二的看板；面板一和新面板二的三个数据源不变。glm53-1 旧容器中的旧补丁仍在写集群侧的 `/data/pd-diag`，监控机已不再读取，服务不受影响。

**回退。** 移到备份目录的目录按其中的 `移动记录.txt` 原样移回，`<备份目录>` 为 `remove` 输出中的 `/data/grafana/panels/backup/<日期时间>-old-panel2`：

```bash
while read -r src _ dst; do mv "$dst" "$src"; done < <备份目录>/移动记录.txt
```

旧面板二的容器、看板和数据源不重建：旧面板二由新面板二取代，部署包随目录留在备份目录中。

## 逐个集群切换

第 15 步完成之后，按 glm53-1、glm53-2、glm53-0 的顺序，一个集群从第 16 步做到第 24 步，再做下一个集群。第 15 步须在 glm53-1 的第 17 步之前完成：旧面板二的拉取程序经 SSH 读取 glm53-1 各机器上的 `/data/pd-diag`，第 17 步要移动这些目录。各集群之间没有其他先后约束。

每个集群依次执行：

| 顺序 | 步 | 说明 |
|---|---|---|
| 1 | 第 16 步 | 停止该集群旧容器的 vLLM |
| 2 | 第 17 步 | 仅 glm53-1；glm53-2、glm53-0 跳过 |
| 3 | 第 9 步 | 仅启动文件与旧容器共用的集群（第 9 步开头的说明）：此时修改该集群新容器的启动文件；启动文件不共用的集群已在变更窗口之外改好，跳过 |
| 4 | 第 18–22 步 | 核对、启动新容器的 vLLM、启动采集进程、核对、生成看板 |
| 5 | 第 23、24 步 | 该集群的链路探测与功能检测，第 24 步只写本集群 |

命令中的 `<集群名>` 和配置文件按总览「集群的取值」表填写。第 17、18、21、23 步在该集群每台机器的宿主机上各执行一次，先 P 机器、后 D 机器，proxy 所在机器不是 P、D 机器时第 18、21、23 步在它上面也执行一次；第 20 步只在 proxy 所在机器上执行；第 22、24 步在监控机上执行。glm53-1、glm53-2 的第 9、17、18、20、21、23 步按各步的「glm53-1、glm53-2：在监控机上批量执行」一节在监控机上执行，不再登录各机器。

## 第 16 步：停止旧容器的 vLLM

**做什么。** 按常规方式停止该集群各旧容器中的 P、D 服务进程。旧容器保持运行；proxy 不停止。启动文件与旧容器共用的集群，本步之后先执行第 9 步（修改启动文件并用预检核对），再执行第 18 步。

**现象。** 该集群停止服务，proxy 的请求失败；面板一中该集群的实例离线。新面板二该集群的入库进程仍在等待采集进程。

**确认。** 由第 18 步的核对命令 `shared --stopped` 核对：新容器的端口与旧容器相同，本机还有实例端口有程序在监听时，报「仍有程序在监听：先停止旧容器的 vLLM」。

**回退。** 按常规方式启动旧容器的 vLLM。

## 第 17 步：清理旧面板二的集群侧残留（仅 glm53-1）

**做什么。** 在 glm53-1 的每台机器上核对并清理旧面板二的集群侧残留：mock 写入程序（只在 mock 模式下存在）、旧节点文件目录 `/data/pd-diag/conf`、诊断日志目录 `/data/pd-diag/logs`、节点目录 `/root/vllm-timing-node`。三个目录移到 `/data/pd-diag-old-panel2-<日期时间>/`，移动记录写在其中的 `移动记录.txt`；`/root` 与 `/data` 不在同一文件系统时，`/root/vllm-timing-node` 移到 `/root/pd-diag-old-panel2-<日期时间>/`，同样记入这份移动记录；有进程或容器在使用这些目录时不移动，报「出错」。旧容器的 vLLM 装有旧面板二的补丁，运行时一直在写 `/data/pd-diag/conf` 和 `/data/pd-diag/logs`，所以本步在第 16 步之后执行。新版本不使用这三个目录，`/data/pd-diag-new` 不受本步影响。

本步的用法与 v4.2.3 相同，只是脚本的路径由 `/root/pd-diag/old_panel2_cleanup.py` 改为 `/data/pd-diag-new/old_panel2_cleanup.py`；脚本处理的目录不变。

核对（只读）：

```bash
python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node check
```

最后一行为 `RESULT: OK（没有待清理的项）` 时跳过下一条命令。有「仍被使用」时，回到第 16 步核对旧容器的 vLLM 已停止；有「出错」行时停止，带回输出。

清理：

```bash
python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node remove
```

**现象。** 最后一行应为 `RESULT: OK（没有待清理的项）`。宿主机上 `/data/pd-diag/conf`、`/data/pd-diag/logs` 和 `/root/vllm-timing-node` 不再存在，`/data/pd-diag-old-panel2-<日期时间>/` 中有这些目录和 `移动记录.txt`。

**回退。** 见附录 B 第 5 条。

### glm53-1、glm53-2：在监控机上批量执行

仅 glm53-1。核对（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/glm53-1.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node check'
```

每台机器的行末为该机器的结果：`RESULT: OK（没有待清理的项）` 或 `RESULT: 待清理 n 项`。有待清理项时核对脚本的退出码为 1，工具把这台机器记为 `FAIL`，总 RESULT 为 `FAIL（不通过 k 台：…）`，此时属正常，接着执行清理。全部机器都没有待清理的项时，总 RESULT 为 `RESULT: OK（n 台通过）`，跳过清理命令。有机器的行末带「出错」时停止，带回该机器的日志文件。

清理（逐台）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/glm53-1.conf 'python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node remove'
```

最后一行应为 `RESULT: OK（n 台通过）`，每台机器的行末为 `RESULT: OK（没有待清理的项）`。有不通过的机器时，查看日志目录中该机器的文件：有「仍被使用」时回到第 16 步核对旧容器的 vLLM 已停止，再执行这条命令；有「出错」时停止，带回该文件。

## 第 18 步：核对实例端口已空闲、新容器已安装

**做什么。** 只读核对：本机各实例端口都没有程序在监听（旧容器的 vLLM 已停止）；共用节点文件目录的其他容器中没有进程在使用它；新容器的诊断补丁已在第 8 步装好。

核对端口和共用目录（只读）：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/<集群名>.conf --node <本机地址> --stopped
```

最后一行应为 `RESULT: OK`。报「仍有程序在监听」或「还有其他容器在使用」时，回到第 16 步。

核对新容器的安装（只读）：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

**现象。** 最后一行应为 `RESULT: OK`，各新容器报「诊断补丁 v4.3 已安装」，启动文件一项为 `INFO … 中已有本版本的两行 export`。proxy 所在机器另有一行 `INFO  容器 <proxy 容器名> 现在连不到部分实例的 API server 端口：…`，属正常：此时新旧容器的 vLLM 都未运行，第 19 步启动后不再出现。有「还没有本版本的两行 export」或「第 n 行是旧面板二的 export」时，回到第 9 步改好后再继续；第 9 步的复制命令在 `.before-v4.3` 已存在时不复制，备份仍是原启动文件。

**回退。** 只读，无需回退。

### glm53-1、glm53-2：在监控机上批量执行

核对端口和共用目录（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py shared /data/pd-diag-new/<集群名>.conf --node {node} --stopped'
```

最后一行应为 `RESULT: OK（n 台通过）`。有机器报「仍有程序在监听」或「还有其他容器在使用」时，回到第 16 步。

核对新容器的安装（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`。各新容器「诊断补丁 v4.3 已安装」、启动文件一项和 proxy 所在机器连不到实例端口的 `INFO` 行在日志目录中各机器的文件里，按上面的现象核对。

## 第 19 步：启动新容器的 vLLM

**做什么。** 按常规方式在该集群各新容器中启动 P、D 服务进程。

**现象。** 各实例启动完成后，该集群恢复服务，面板一中该集群的实例重新在线。vLLM 的启动日志中，每个 Worker 进程有以 `PD_DIAG_STARTUP worker` 开头的行，写出模型运行器和设备计时，例如 tp_rank 0 上：

```text
PD_DIAG_STARTUP worker model_runner=vllm_ascend.worker.model_runner_v1.NPUModelRunner tp_rank=0
PD_DIAG_STARTUP worker device_timing=on tp_rank=0 runner_stages=forward,sampling,prepare_inputs,lm_head,draft source=default
```

glm53-1、glm53-2 的模型运行器以 `model_runner_v1.NPUModelRunner` 结尾；glm53-0 的 D 以 `v2.model_runner.NPUModelRunner` 结尾，P 按现场的启动设置。D 的 `runner_stages` 列出 5 个阶段，P 只有 forward、sampling；tp_rank 非 0 的进程为 `device_timing=off`。新面板二的看板还没有出现。

**确认。** 由第 20 步的启动命令核对：全部实例都能读到时才报通过。

**回退。** 启动失败、启动日志中有 `undefined symbol`，或第 20 步一直读不到实例时，按附录 B 切回旧容器。

## 第 20 步：启动采集进程

**做什么。** 由脚本经 `docker exec -d` 在 proxy 容器中另起一个采集进程，监听 9300 端口（第 7 步已核对该端口空闲）。不重启容器和 proxy，proxy 照常转发。只在 proxy 所在机器上执行，在各实例启动完成之后。本步同时核对 proxy 容器能连到全部实例的端口。

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py start-fetcher /data/pd-diag-new/<集群名>.conf --node <proxy 所在机器的地址>
```

**现象。** 最后一行应为 `RESULT: OK`。报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令；采集进程已在运行时，重复执行不会再启动一个。几秒之后，监控机上该集群的入库进程连上采集进程，开始写入请求文档；看板要到第 22 步生成后才出现。

**回退。** 停止采集进程（只停止命令行为 `/data/pd-diag-new/fetcher/pd_fetcher.py` 的进程，proxy 不受影响）：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py stop-fetcher /data/pd-diag-new/<集群名>.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

### glm53-1、glm53-2：在监控机上批量执行

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --only proxy 'python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py start-fetcher /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（1 台通过）`。proxy 所在机器的行末报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令。

回退：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --only proxy 'python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py stop-fetcher /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（1 台通过）`。

## 第 21 步：集群侧只读核对

**做什么。** 不改动任何东西，核对本机每个新容器的补丁状态、节点文件和 Mooncake 库；proxy 所在机器上另核对采集进程在读该集群的全部实例、最近一次读取在 10 秒内。

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

**现象。** 最后一行应为 `RESULT: OK`，补丁状态显示版本 v4.3。proxy 所在机器另有一行 `INFO  proxy 来源：关，属正常：本版本不读取 proxy`。

**回退。** 只读，无需回退。

### glm53-1、glm53-2：在监控机上批量执行

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py check /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`。补丁状态的版本和 proxy 所在机器的「proxy 来源：关」一行在日志目录中各机器的文件里。

## 第 22 步：核对对接，生成看板并核对

**做什么。** 在监控机上：核对该集群的入库进程已连上采集进程并核对通过（最多等 2 分钟）；生成看板任务按库中的段定义写出看板文件，Grafana 在 10 秒内读到；检查脚本核对看板文件、数据源和看板所在的文件夹，再经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据（没有数据时每 10 秒重查一次，最多 2 分钟），「D 侧分段时延分布」「D 侧分段明细」中「第一步合计」「第二步起 · 每步合计」在各自一组的最下面。

核对对接：

```bash
python3 /root/panel2-v4.3/panel2_check.py linked /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。

生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml run --rm board-<集群名>
```

最后一行为看板的段数、panel 数和文件名。

核对看板文件和 Grafana 中的看板：

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-panel2 <集群名>
```

最后一行应为 `RESULT: OK`。

核对看板的查询和数据：

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-panel2 <集群名>
```

**现象。** 最后一行应为 `RESULT: OK`。文件夹 `GLM-5.3/<集群名>` 中出现看板「vLLM 请求时延拆解（<集群名>）」，有采集进程启动以来的数据。看板不显示 P 侧 api 网关和 P、D 的 LB proxy 各段（附录 E 第 1 条）。

**回退。** 监控机侧不需要逐个集群回退：该集群切回旧容器（附录 B）之后，它的入库进程按间隔重试，看板不再有新数据。要从监控机上撤下新面板二时按附录 A。

---

## 检测

第 23、24 步是逐个集群切换的最后两步，在该集群第 22 步之后接着执行。线上有业务流量，检测按最近 15 分钟的业务流量进行，不发送测试请求。

## 第 23 步：集群侧链路探测与功能检测

**做什么。** 在该集群的每台机器上执行（只读）：本机各实例的诊断记录接口应答，最近 15 分钟的诊断记录为新格式；proxy 所在机器另核对采集进程的段定义、请求文档和请求摘要日志，并再执行一次链路探测，核对到该集群全部实例端口的路径。数据未到齐时每 10 秒重查一次，最多等 2 分钟。

```bash
python3 -I -S -B /data/pd-diag-new/panel2_functest.py node /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

proxy 所在的机器另执行：

```bash
python3 -I -S -B /data/pd-diag-new/panel2_link_probe.py node --conf /data/pd-diag-new/<集群名>.conf
```

**现象。** 最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

### glm53-1、glm53-2：在监控机上批量执行

功能检测：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/panel2_functest.py node /data/pd-diag-new/<集群名>.conf --node {node}'
```

最后一行应为 `RESULT: OK（n 台通过）`。

proxy 所在机器的链路探测：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --only proxy 'python3 -I -S -B /data/pd-diag-new/panel2_link_probe.py node --conf /data/pd-diag-new/<集群名>.conf'
```

最后一行应为 `RESULT: OK（1 台通过）`。

## 第 24 步：监控机侧链路探测与功能检测

**做什么。** 在监控机上对该集群执行（只读）：链路探测核对到该集群采集进程 9300 端口的连接已建立（`--listening`：连接被拒绝也判为不通过），命令中只写本集群，尚未切换的集群的采集进程还没有启动，写入会判为不通过；功能检测：入库进程的状态，ClickHouse 中最近 15 分钟的请求文档和各段的值，看板全部查询，「P 侧分段时延分布」「D 侧分段时延分布」中第 1 级各段有值，D 侧两行合计和 P 侧 start_load_kv 的两个子段有值。

链路探测：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_link_probe.py monitor --listening <集群名>=<proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

功能检测：

```bash
python3 -I -S -B /root/panel2-v4.3/panel2_functest.py monitor /data/grafana/panels/projects/vllm-panel2 <集群名>
```

**现象。** 最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 附录 A　监控机侧的整体回退

把监控机恢复到第 12 步之前：停止并删除新面板二各集群的容器，Grafana 删除新面板二的数据源和看板，项目文件从备份恢复。旧面板二（第 15 步之前）的容器、目录和数据不受影响。集群侧各集群另按附录 B 切回旧容器。

停止并删除各集群的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml --profile tools down
```

输出各容器的 `Removed`。

恢复看板提供者文件：

```bash
cp -p /data/grafana/panels/backup/v4.3-vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

换上删除数据源用的数据源文件（第 1 步放置的 `/root/panel2-v4.3/rollback/datasources.yaml`，内容为删除三个数据源的 `deleteDatasources` 一项），权限 640、属主 `root:root`：

```bash
install -m 640 -o root -g root /root/panel2-v4.3/rollback/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml
```

Grafana 重新读取预置文件，看板和数据源随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

建存放移出文件的目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-vllm-panel2/removed
```

移出 `compose.yaml` 和集群目录：

```bash
mv /data/grafana/panels/projects/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/clusters /data/grafana/panels/backup/v4.3-vllm-panel2/removed/
```

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.3-vllm-panel2/.env /data/grafana/panels/projects/vllm-panel2/
```

恢复数据源文件：

```bash
cp -p /data/grafana/panels/backup/v4.3-vllm-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/
```

核对回退的结果（各集群的容器、Grafana 中的数据源和看板已删除，项目文件与第 12 步之前的备份相同）：

```bash
python3 /root/panel2-v4.3/panel2_check.py removed /data/grafana/panels/projects/vllm-panel2 glm53-0,glm53-1,glm53-2
```

最后一行应为 `RESULT: OK`。Grafana 中新面板二的数据源和看板消失。

ClickHouse 数据目录（宿主机）`/data/vllm-panel2-clickhouse-glm53-0/`、`/data/vllm-panel2-clickhouse-glm53-1/`、`/data/vllm-panel2-clickhouse-glm53-2/` 在第 14 步首次启动 ClickHouse 时建立，确认不再需要后删除。以后要重新安装（从第 12 步起）时，先删除这些目录：其中的写入、只读两个账号保留上一次安装时的口令，与第 13 步新生成的口令不符，入库进程和看板都无法连接 ClickHouse。

## 附录 B　集群侧回退：切回旧容器

**做什么。** 一个集群切换之后（第 19 步之后）要回退时，停止新容器的 vLLM，按备份还原新容器，还原启动文件，再启动旧容器的 vLLM。在该集群的每台机器上执行，命令中的取值与第 16–22 步相同。各目录这样处理：
- 新容器按备份还原：诊断补丁和 Mooncake 库还原为安装之前的状态；
- 节点文件 `/data/pd-diag-new/conf/` 下的三个文件按第一次安装之前的状态还原（原先没有的删除）；
- 启动文件用第 9 步复制的原文件还原；启动文件与旧容器共用时，旧容器读到的也是原文件；
- glm53-1：第 17 步移走的旧节点文件目录、诊断日志目录和节点目录按移动记录移回，旧容器的 vLLM 按旧面板二的方式启动；监控机上的旧面板二已在第 15 步删除，不再显示；
- 安装文件、备份 `/data/pd-diag-new/backup-v4.3/` 和采集进程的目录 `/data/pd-diag-new/fetcher/` 保留，旧容器不读取它们；`/data/pd-diag` 下的其他内容不读不写。

1. 按常规方式停止该集群各新容器中的 P、D 服务进程。新容器保持运行；proxy 不停止。

2. 按备份还原本机各新容器（proxy 所在机器上先停止采集进程）：

```bash
python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py rollback /data/pd-diag-new/<集群名>.conf --node <本机地址> --yes
```

   最后一行应为 `RESULT: OK`。报「vLLM 仍在运行」时回到本附录第 1 条。

3. 核对还原的结果（只读）：本机各新容器中安装改动过的全部文件（补丁文件、新增文件、Mooncake 库）和节点文件，SHA-256 与安装之前备份清单中记录的原文件相同，安装时新增的文件已不存在：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py verify-restored /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

   最后一行应为 `RESULT: OK`。

4. 每个新容器用复制的原文件还原启动文件（第 9 步的回退命令）：

```bash
docker exec <vLLM 容器名> cp -p <启动文件>.before-v4.3 <启动文件>
```

   没有输出。

5. 仅 glm53-1：把第 17 步移走的目录移回原路径：

```bash
python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node restore
```

   最后一行应为 `RESULT: OK（n 个目录已移回原路径）`。第 17 步没有移动过目录时，输出「没有做任何改动」，退出码为 0。

6. 按常规方式启动该集群各旧容器中的 P、D 服务进程。

7. 核对新容器的安装状态（只读）：

```bash
python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node <本机地址>
```

   新容器应报「诊断补丁未安装」。最后一行应为 `RESULT: OK`。

**现象。** 旧容器恢复服务；新面板二该集群的看板不再有新数据，入库进程每 5 秒重试一次。

切回之后再切换时，先按第 8、9 步在新容器中重新安装、修改启动文件，再从第 16 步开始。

### glm53-1、glm53-2：在监控机上批量执行

第 1、6 条按常规方式进行，与上面相同。第 2–5、7 条在监控机上执行：

2. 按备份还原（逐台；proxy 所在机器上脚本先停止采集进程）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf 'python3 /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py rollback /data/pd-diag-new/<集群名>.conf --node {node} --yes'
```

   最后一行应为 `RESULT: OK（n 台通过）`。有机器报「vLLM 仍在运行」时回到本附录第 1 条。

3. 核对还原的结果（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py verify-restored /data/pd-diag-new/<集群名>.conf --node {node}'
```

   最后一行应为 `RESULT: OK（n 台通过）`。

4. 还原启动文件（每个新容器一次）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --per-container 'docker exec {container} cp -p {start}.before-v4.3 {start}'
```

   最后一行应为 `RESULT: OK（n 台通过）`。

5. 仅 glm53-1，移回第 17 步移走的目录（逐台）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/glm53-1.conf 'python3 -I -S -B /data/pd-diag-new/old_panel2_cleanup.py node restore'
```

   最后一行应为 `RESULT: OK（n 台通过）`，每台机器的行末为 `RESULT: OK（k 个目录已移回原路径）`，第 17 步没有移动过目录的机器为「没有做任何改动」。

7. 核对新容器的安装状态（只读）：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --parallel 12 'python3 -I -S -B /data/pd-diag-new/release/v4.3/cluster/pd_diag_node.py precheck /data/pd-diag-new/<集群名>.conf --node {node}'
```

   最后一行应为 `RESULT: OK（n 台通过）`。各新容器「诊断补丁未安装」在日志目录中各机器的文件里。

## 附录 C　导出预检涉及的函数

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

## 附录 D　Mooncake 换库前核对报 STOP_build_differs

现场原库与实验室核对件只有 `.comment` 节不同时，第 7 步的 Mooncake 一项为 `mc_pre result=STOP_build_differs`。规则仍是 STOP：停在预检，带回输出，由用户逐个集群决定是否按例外继续；生产集群没有自动例外。

用户同意例外时：
1. 确认该集群每台机器预检的不通过项只有 Mooncake 这一项，输出中有 `mc_orig size=17610953 sha16=3bf82f8b0c5ab715 f1=same`。有其他不通过项，或原库的字节数、sha256 不同时，不能按例外处理，停止并带回输出。
2. 安装（第 8 步）按原文执行。`install` 不运行换库前核对，只按库的字节数和 sha256 判断是否为现场原库；输出中有一行「Mooncake 库由现场原库换成替换库 v4」。
3. 第 19 步启动之前，在每台运行 vLLM 的机器上另执行一条只读核对，确认备份中是现场原库，`<vLLM 容器名>` 为本机的新容器名：

```bash
find /data/pd-diag-new/node-v4.3/backup/<vLLM 容器名> -name libmooncake_store.so -exec sha256sum {} +
```

   每条输出中，sha256 都应以 `3bf82f8b0c5ab715` 开头。不是时不启动新容器的 vLLM，按附录 B 第 2–6 条切回旧容器。
4. 第 19 步起按原文执行。

### glm53-1、glm53-2：在监控机上批量执行

第 3 条的核对：

```bash
python3 -I -S -B /root/panel2-batch/panel2_batch.py run --conf /root/panel2-batch/<集群名>.conf --per-container 'find /data/pd-diag-new/node-v4.3/backup/{container} -name libmooncake_store.so -exec sha256sum {} +'
```

`find` 命令中的 `{}` 不是工具的替换项，原样传到各机器。最后一行应为 `RESULT: OK（n 台通过）`。屏幕上每台机器只显示最后一行；各容器的全部 sha256 在日志目录中各机器的文件里，每条都应以 `3bf82f8b0c5ab715` 开头。

## 附录 E　已知情况

1. proxy：v4.3 不修改 proxy 文件，不采集 proxy 日志。看板不显示 P 侧 api 网关和 P、D 的 LB proxy 各段；端到端时延从实例起算；P、D 的「其他」一行保持原口径，不包含 proxy 的时间。
2. 替换库 v4 只替换现场原库。新容器中的 Mooncake 库已是更早的替换库（v1、v2、v3）或未知版本时，预检停止。
3. proxy 容器重启后，采集进程不会自动启动：在 proxy 所在机器上重新执行第 20 步。集群整体重启时同样在启动后执行第 20 步。
4. 生成看板只写出文件。集群侧换了段定义（入库进程日志出现新的「段定义 …」一行）后，执行第 22 步的生成看板命令；Grafana 每 10 秒读取一次看板目录，看板随之更新，不需要再执行 `grafana_reload.py`。
5. 看板上不显示到面板一看板的链接：`grafana.env` 中 `PANEL1_P_UID`、`PANEL1_D_UID` 为空。
6. 模型运行器：同一套段定义和看板同时支持 V1、V2 两种模型运行器。集群以后改用另一种运行器时，ClickHouse 和看板不需要重装。
7. 启动脚本：部署脚本不读写启动脚本，`precheck`、`check` 对其中的 export 只打 `INFO` 提示，不计入结果。旧面板二的 `PD_DIAG_MAPPING`、`PD_DIAG_OUTLET`、`PD_DIAG_OUTLET_DIR` 的值在 `/data/pd-diag` 之下时，新版本忽略并使用 `/data/pd-diag-new` 下的路径；`PD_DIAG_LOG_DIR` 不读取。会改变新版本行为的只有旧的 `VLLM_LOGGING_CONFIG_PATH`、`PYTHONPATH` 两行，由第 9 步删除。
8. 采集进程与 proxy 同在一个容器。安装只经 `docker exec` 向容器内 `/data/pd-diag-new/` 写文件；启动经 `docker exec -d` 另起一个进程；停止只向命令行为 `/data/pd-diag-new/fetcher/pd_fetcher.py` 的进程发信号。三者都不重启容器，不重启 proxy，不向 proxy 发信号，不改动 proxy 的文件和端口。两者共用容器的 CPU 和内存。proxy 容器升级或重建后，在 proxy 所在机器上重新执行第 7 步的预检、第 8 步的安装（已装好的 vLLM 新容器不再改动）和第 20 步。
