# test-glm53 面板二 v4.2.1 部署操作单

## 总览

**内容。** 在 test-glm53 上部署面板二 v4.2.1：集群侧在每台机器上本地安装诊断补丁和采集进程；监控机侧把 test-glm53 装入项目 `vllm-test-panel2`，看板放在 Grafana 文件夹 `GLM-5.3-test`。监控机与集群之间只有一条连接：入库进程读取 proxy 所在机器的 9300 端口。安装过程中监控机不登录集群的任何机器。

**组成。**

| 名称 | 作用 |
|---|---|
| 发布包 `panel2-v4.2.1.tar` | 面板二 v4.2.1 的全部程序。集群各机器用其中的 `cluster/`；监控机解到宿主机的 `releases/vllm-test-panel2/v4.2.1/`，由容器以只读方式挂载为容器内的 `/app` |
| 集群侧脚本 `pd_diag_node.py` | 发布包中的脚本，第 2 步解到各机器宿主机的 `/root/pd-diag/v4.2.1/cluster/`；在集群每台机器的宿主机上以 root 执行，经 `docker exec` 操作本机的容器，子命令见第 2、3、4、6、8、9 步；不连接其他机器。安装状态、备份和日志的目录名沿用 v4.2（宿主机 `/root/pd-diag-v4.2/`，容器内 `/data/pd-diag/backup-v4.2/`） |
| 集群配置文件 `test-glm53.conf` | 集群侧脚本读取的配置：各 vLLM 容器所在的机器、容器名、启动文件和端口，proxy 所在的机器和容器。每台机器上放同一份 |
| 诊断补丁 | 对 vLLM、vllm-ascend 的文件按锚点（文件中唯一出现的一段原文）插入计时调用，另加自有模块；对 `mooncake_connector.py` 重放计时补丁 |
| Mooncake 替换库 v4 | 带写入计时的 `libmooncake_store.so`，替换容器中的现场原库 |
| 节点文件 | 容器内 `/data/pd-diag/conf/` 下的日志过滤器、日志配置和段定义 `segments.json`；启动文件中的两行 export 让 vLLM 读到它们 |
| 采集进程 `pd_fetcher.py` | 运行在 proxy 容器中，读取各实例内存中的诊断记录，合成每个请求一份的请求文档，在 9300 端口提供给入库进程 |
| 项目 `vllm-test-panel2` | 监控机宿主机上的 `/data/grafana/panels/projects/vllm-test-panel2/`：`compose.yaml` 定义本项目的容器和任务，`.env` 写版本和镜像，`grafana/` 中两个预置文件（数据源、看板提供者）由 Grafana 读取，`clusters/test-glm53/` 是本集群的配置 |
| 填写脚本 `fill_cluster.py` | 发布包中的脚本（第 12 步解到发布目录的 `scripts/` 中）：把版本与镜像、采集进程地址、文件夹 UID 和三个 ClickHouse 口令填入项目文件，并核对没有遗漏的占位符 |
| 检查脚本 `panel2_check.py` | 第 10 步放到监控机宿主机 `/root/panel2-v4.2.1/` 中的脚本：监控机侧第 11–17 步和附录 A 的只读检查 |
| ClickHouse 容器 `vllm-test-panel2-clickhouse-test-glm53` | 存放请求文档的数据库，主机端口 18190 |
| 建表任务 `init-test-glm53` | 一次性任务：建表、设置保留期；可重复执行 |
| 入库进程 `vllm-test-panel2-ingest-test-glm53` | 从采集进程读取请求文档并写入 ClickHouse；状态端口 18191 |
| 生成看板任务 `board-test-glm53` | 一次性任务：按库中的段定义写出看板文件 `clusters/test-glm53/boards/vllm-test-panel2-request-test-glm53.json`，不经接口导入 Grafana |
| 运行镜像 `python:3.12.16-slim` | 建表、入库、生成看板三者的运行镜像（aarch64），离线导入 |
| `tools/` | 监控机宿主机上 `/data/grafana/panels/tools/` 中的共用脚本，监控机目录整理时已放好：`port_check.py`（只读检查端口）、`grafana_reload.py`（让 Grafana 重新读取预置文件） |

**前提。**

| 项 | 说明 |
|---|---|
| 监控机的目录整理 | 已完成：宿主机上的 `/data/grafana/panels/` 已建立，其中有 `offline/`、`backup/` 两个目录，项目 `vllm-test-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件，预置文件目录中有指向它们的两个链接，`grafana/folders.yaml` 中有文件夹 `GLM-5.3-test`，`tools/` 中有上表两个脚本，Grafana 由 `grafana/compose.yaml` 管理，网络 `vllm-pd-monitor` 存在，Grafana 账号文件 `/root/.vllm-pd-grafana.env`（宿主机）存在（`tools/` 中的脚本和检查脚本从中读取账号） |
| 材料 | 发布包 `panel2-v4.2.1.tar`、它的校验文件、检查脚本 `panel2_check.py` 取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.1/`；运行镜像包及其校验文件、目录 `vllm-test-panel2/` 和 `rollback/` 在 v4.2.1 中没有改动，取自目录 `面板二-test-glm53-v4.2/`。集群各机器所需的两个文件由第 1 步放置，监控机所需的文件和目录由第 10 步放置 |
| 集群各机器 | 以 root 登录宿主机；`python3 -V` 为 3.6 及以上 |
| 集群的服务 | test-glm53 已按常规方式启动并在服务（第 4 步要连各实例的端口）；第 5 步停机安装，第 7 步再启动 |
| 网络 | 监控机能连到 `<proxy 所在机器的地址>:9300` |

**各步一览。**

| 步 | 在哪台机器 | 内容 | 对服务的影响 |
|---|---|---|---|
| 1 | 集群每台机器（宿主机） | 放置材料 | 无 |
| 2 | 集群每台机器（宿主机） | 解开并核对发布包 | 无 |
| 3 | 集群每台机器（宿主机） | 写集群配置文件 | 无 |
| 4 | 集群每台机器（宿主机） | 只读预检 | 无 |
| 5 | 集群 | 按常规方式整集群停机，容器保持运行 | 停机开始 |
| 6 | 集群每台机器（宿主机） | 安装诊断补丁、Mooncake 替换库、节点文件和采集进程 | 停机中 |
| 7 | 集群 | 按常规方式整集群启动 | 停机结束 |
| 8 | proxy 所在机器（宿主机） | 启动采集进程 | 无 |
| 9 | 集群每台机器（宿主机） | 只读核对 | 无 |
| 10 | 监控机 | 放置材料 | 无 |
| 11 | 监控机 | 只读核对前提 | 无 |
| 12 | 监控机 | 导入运行镜像，解开发布包 | 无 |
| 13 | 监控机 | 备份项目文件，放入 test-glm53 的文件 | 无 |
| 14 | 监控机 | 填写版本、地址、文件夹 UID 和口令 | 无 |
| 15 | 监控机 | 启动 ClickHouse、建表任务和入库进程 | 无 |
| 16 | 监控机 | 生成看板文件，Grafana 重新读取预置文件 | 无 |
| 17 | 监控机 | 核对看板 | 无 |

集群侧整集群停机一次（第 5 步到第 7 步）。监控机侧不重启 Grafana，其他项目的看板和数据源不受影响。

**占位符与取值。** 下表之外的名称、路径和端口都已填好。

| 占位符 | 含义 | 取值方法 |
|---|---|---|
| `<P 机器地址>`、`<D 机器地址>` | 运行 P、D 的 vLLM 容器的机器地址，采集进程用这个地址连接各实例 | 集群的机器分配记录 |
| `<P 的 vLLM 容器名>`、`<D 的 vLLM 容器名>` | 两台机器上运行 vLLM 的容器 | 在该机器的宿主机上执行 `docker ps --format '{{.Names}} {{.Image}}'` |
| `<P 的启动文件>`、`<D 的启动文件>` | 容器内启动 vLLM 的脚本的完整路径，其中有一行 `vllm serve`、`launch_online_dp.py` 或 `run_dp_template.sh` | 按常规启动方式确认；第 4 步核对这一行 |
| `<proxy 所在机器的地址>`、`<proxy 容器名>` | 运行 proxy 的机器和容器，采集进程装在这个容器中 | 同上 |
| `<本机地址>` | 执行命令的这台机器在配置文件中的地址 | P 机器上为 `<P 机器地址>`，D 机器上为 `<D 机器地址>` |

**执行位置。** 除特别注明外，所有命令都在宿主机上以 root 执行；进容器的操作由脚本经 `docker exec` 完成。路径注明「容器内」的在容器中，其余都是宿主机上的路径。

**命令的写法。** 每个代码块是一条命令，逐条复制执行。每一步的检查由脚本完成：集群侧脚本 `pd_diag_node.py`、填写脚本、检查脚本和 `tools/` 中的脚本逐项打印「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令（复制、解包、导入、启动）报错时同样停止，带回报错。集群侧脚本另把安装、启动和回退的完整输出存在各机器宿主机的 `/root/pd-diag-v4.2/logs/`。

---

## 第一部分　集群侧

第 1、2、3、4、6、9 步在 test-glm53 每台机器的宿主机上各执行一次，先 P 机器、后 D 机器；第 8 步只在 proxy 所在机器的宿主机上执行。

## 第 1 步：放置材料

**做什么。** 在本机的宿主机上（不是容器内）建目录 `/root/pd-diag/`，把发布包和它的校验文件放进去。两个文件取自 ServingBench 仓库的目录 `面板二-test-glm53-v4.2.1/`，拷贝方式按现场惯例，放到下表的完整路径：

| 文件 | 放到本机宿主机的完整路径 |
|---|---|
| `panel2-v4.2.1.tar` | `/root/pd-diag/panel2-v4.2.1.tar` |
| `panel2-v4.2.1.tar.sha256` | `/root/pd-diag/panel2-v4.2.1.tar.sha256` |

建目录：

```bash
mkdir -p /root/pd-diag
```

没有输出。

按现场惯例把上表两个文件拷到 `/root/pd-diag/`，然后核对两个文件都已放好：

```bash
ls /root/pd-diag/panel2-v4.2.1.tar /root/pd-diag/panel2-v4.2.1.tar.sha256
```

输出这两个文件名。缺文件时报 `No such file or directory`：补拷该文件，再执行本命令。文件内容是否完整，由第 2 步的检查命令 `check-package` 核对（发布包与 `panel2-v4.2.1.tar.sha256` 一致，解开的文件与发布包中的 `SHA256SUMS` 一致）。

**回退。** 删除这两个文件：

```bash
rm /root/pd-diag/panel2-v4.2.1.tar /root/pd-diag/panel2-v4.2.1.tar.sha256
```

## 第 2 步：解开并核对发布包

**做什么。** 解开第 1 步放到 `/root/pd-diag/` 的发布包 `panel2-v4.2.1.tar`，集群侧的材料（含集群侧脚本 `pd_diag_node.py`、配置文件模板 `node.conf.example`）在宿主机的 `/root/pd-diag/v4.2.1/cluster/`；再核对发布包与 `panel2-v4.2.1.tar.sha256` 一致、解开的材料与其中的 `SHA256SUMS` 一致。

解开发布包：

```bash
tar -xf /root/pd-diag/panel2-v4.2.1.tar -C /root/pd-diag
```

没有输出。

核对发布包和解开的材料：

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py check-package /root/pd-diag/panel2-v4.2.1.tar
```

最后一行应为 `RESULT: OK`。报发布包与校验文件不一致时，发布包在拷贝中损坏：执行本步的回退命令，按第 1 步重新拷贝。

**回退。** 删除解开的目录：

```bash
rm -rf /root/pd-diag/v4.2.1
```

## 第 3 步：写集群配置文件

**做什么。** 由第 2 步解开的模板 `/root/pd-diag/v4.2.1/cluster/node.conf.example` 复制出宿主机上的 `/root/pd-diag/test-glm53.conf`，用编辑器填写，再由脚本核对。每台机器上的内容相同；在一台机器上写好后，拷到其他机器的同一位置也可以。

复制模板：

```bash
cp /root/pd-diag/v4.2.1/cluster/node.conf.example /root/pd-diag/test-glm53.conf
```

没有输出。

用编辑器打开并填写：

```bash
vi /root/pd-diag/test-glm53.conf
```

填写后，文件中不以 `#` 开头的行应为以下六行，`<…>` 换成现场的值；`MODEL` 一行去掉行首的 `# `：

```text
CLUSTER=test-glm53
node <P 机器地址> P <P 的 vLLM 容器名> <P 的启动文件> 9900
node <D 机器地址> D <D 的 vLLM 容器名> <D 的启动文件> 9100-9115
PROXY_MACHINE=<proxy 所在机器的地址>
PROXY_CONTAINER=<proxy 容器名>
MODEL=GLM-5.3
```

例如 `node 10.1.0.21 P vllm-p /root/start_p.sh 9900`。各项的说明见文件中的注释。

核对配置文件（未填写的占位符、各项是否齐全、格式）：

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py check-conf /root/pd-diag/test-glm53.conf
```

最后一行应为 `RESULT: OK`。有「不通过：第 N 行还有未填写的占位符」时，回到编辑器改正这一行，再执行本命令。

**回退。** 删除配置文件：

```bash
rm /root/pd-diag/test-glm53.conf
```

## 第 4 步：只读预检

**做什么。** 不改动任何东西，确认本机与发布包的前提一致：
- 集群侧材料与 `SHA256SUMS` 一致；
- 本机每个 vLLM 容器在运行；由脚本经 `docker exec` 在容器中运行诊断补丁的预检：vLLM、vllm-ascend 中补丁要改的文件和函数与补丁所依据的版本相同，`mooncake_connector.py` 满足计时补丁的结构判据，并在内存中试重放一次；
- 容器中的 Mooncake 库是现场原库，换库前的核对结果为 `ok_replace`；
- 启动文件中有启动 vLLM 的一行；
- 本机为 proxy 所在机器时，另核对 proxy 容器：Python 3.9 及以上，容器内 `/data` 剩余至少 19 GiB，9300 端口空闲，能连到全部 17 个实例的端口。

执行预检：

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py precheck /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。诊断补丁的预检报「有提示」时同样通过。

不是 `RESULT: OK` 时停止，带回「结果」一段。诊断补丁的预检没有通过时，再按附录 B 导出涉及的函数，一起带回。预检报 `FACT_CHANGED` 时，「结果」中列出事实编号；经确认测点语义不变后，在配置文件中加一行 `ALLOW_FACT=<事实编号>`，重新执行本步。其他不通过项不能放行。

**回退。** 只读，无需回退。

## 第 5 步：整集群停机

**做什么。** 按常规方式停止 test-glm53 的 P、D 和 proxy 的服务进程。各 vLLM 容器和 proxy 容器保持运行，第 6 步要在这些容器中安装。

**确认。** 由第 6 步的安装命令核对：容器中仍有 vLLM 进程时，它不改动任何文件，报「不通过：还有 N 个 vLLM 进程在运行：先整集群停机」。

**回退。** 按常规方式整集群启动。

## 第 6 步：安装

**做什么。** 本机每个 vLLM 容器先备份，再安装诊断补丁、换 Mooncake 库、写节点文件，并在启动文件的启动行之前写入两行 export；备份在容器内 `/data/pd-diag/backup-v4.2/<容器名>/` 和本机宿主机的 `/root/pd-diag-v4.2/backup/<容器名>/`。本机为 proxy 所在机器时，另在 proxy 容器中装采集进程和它的配置文件 `fetcher.json`。不启动任何进程。

执行安装：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py install /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。proxy 所在机器另有一行 INFO「proxy 文件没有替换」（附录 C 第 1 条）。安装可以重复执行：已装好的容器不再改动。

**回退。** 集群停机中，按备份还原本机各容器：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py rollback /root/pd-diag/test-glm53.conf --node <本机地址> --yes
```

最后一行应为 `RESULT: OK`。

## 第 7 步：整集群启动

**做什么。** 按常规方式启动 test-glm53 的 P、D 和 proxy 的服务进程。

**确认。** 由第 8 步的启动命令核对：全部 17 个实例都能读到时才报通过。

**回退。** 启动失败时：按常规方式整集群停机，在每台机器上执行第 6 步的回退命令，再按常规方式整集群启动。

## 第 8 步：启动采集进程

**做什么。** 由脚本经 `docker exec` 在 proxy 容器中启动采集进程。命令只在 proxy 所在机器的宿主机上执行，在各实例启动完成之后。

启动采集进程：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py start-fetcher /root/pd-diag/test-glm53.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。报「N 个实例还读不到」时，等这些实例启动完成后重新执行本命令；采集进程已在运行时，重复执行不会再启动一个。

**回退。** 停止采集进程：

```bash
python3 /root/pd-diag/v4.2.1/cluster/pd_diag_node.py stop-fetcher /root/pd-diag/test-glm53.conf --node <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

## 第 9 步：只读核对

**做什么。** 不改动任何东西，核对本机每个 vLLM 容器的补丁状态、启动文件、节点文件和 Mooncake 库；proxy 所在机器上另核对采集进程在读全部 17 个实例、最近一次读取在 10 秒内。

执行核对：

```bash
python3 -I -S -B /root/pd-diag/v4.2.1/cluster/pd_diag_node.py check /root/pd-diag/test-glm53.conf --node <本机地址>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第二部分　监控机侧

以下命令都在监控机的宿主机上以 root 执行。

## 第 10 步：放置材料

**做什么。** 在监控机的宿主机上建材料目录 `/root/panel2-v4.2.1/`，把监控机所需的文件和两个目录放进去。取自 ServingBench 仓库的目录见总览「前提」中的材料一项，拷贝方式按现场惯例，两个目录整个拷贝（含其中全部文件），放到下表的完整路径：

| 文件或目录 | 放到监控机宿主机的完整路径 | 用于 |
|---|---|---|
| `panel2-v4.2.1.tar` | `/root/panel2-v4.2.1/panel2-v4.2.1.tar` | 第 12 步解到发布目录 |
| `panel2-v4.2.1.tar.sha256` | `/root/panel2-v4.2.1/panel2-v4.2.1.tar.sha256` | 第 11 步核对发布包 |
| `python-3.12.16-slim-arm64.tar` | `/root/panel2-v4.2.1/python-3.12.16-slim-arm64.tar` | 第 12 步导入运行镜像 |
| `python-3.12.16-slim-arm64.tar.sha256` | `/root/panel2-v4.2.1/python-3.12.16-slim-arm64.tar.sha256` | 第 11 步核对运行镜像包 |
| `panel2_check.py` | `/root/panel2-v4.2.1/panel2_check.py` | 第 11–17 步和附录 A 的检查 |
| 目录 `vllm-test-panel2/` | `/root/panel2-v4.2.1/vllm-test-panel2/` | 第 13 步放入项目的文件 |
| 目录 `rollback/` | `/root/panel2-v4.2.1/rollback/` | 附录 A 删除数据源用的数据源文件 |

建材料目录：

```bash
mkdir -p /root/panel2-v4.2.1
```

没有输出。

按现场惯例把上表五个文件和两个目录拷到 `/root/panel2-v4.2.1/`，然后核对都已放好：

```bash
ls -d /root/panel2-v4.2.1/panel2-v4.2.1.tar /root/panel2-v4.2.1/panel2-v4.2.1.tar.sha256 /root/panel2-v4.2.1/python-3.12.16-slim-arm64.tar /root/panel2-v4.2.1/python-3.12.16-slim-arm64.tar.sha256 /root/panel2-v4.2.1/panel2_check.py /root/panel2-v4.2.1/vllm-test-panel2/compose.yaml /root/panel2-v4.2.1/rollback/datasources.yaml
```

输出这七个路径。缺少某一项时报 `No such file or directory`：补拷该项，再执行本命令。两个包的内容由第 11 步的检查脚本核对（与各自的 `.sha256` 一致）；`vllm-test-panel2/` 中的文件在第 13 步放入项目后，由检查脚本与这里的材料逐字节比较。

**回退。** 删除材料目录：

```bash
rm -rf /root/panel2-v4.2.1
```

## 第 11 步：只读核对前提

**做什么。** 检查脚本（第 10 步放到 `/root/panel2-v4.2.1/` 的 `panel2_check.py`）核对：
- 第 10 步放置的发布包、运行镜像包与各自的 `.sha256` 一致；
- 项目 `vllm-test-panel2` 只有 `.env`（`PORT_BASES` 一行）和两个内容为空的 `grafana/` 文件；
- `folders.yaml` 和 Grafana 中有文件夹 `GLM-5.3-test`；
- 端口 18190、18191 空闲（调用 `tools/port_check.py`）；
- docker 网络 `vllm-pd-monitor` 存在，ClickHouse 镜像和 Grafana 的 ClickHouse 插件已在本机（本机已有的旧面板二使用同一镜像和插件）；
- 监控机能连到采集进程的状态接口。

执行检查：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py before /data/grafana/panels/projects/vllm-test-panel2 test-glm53 --proxy <proxy 所在机器的地址>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

## 第 12 步：导入运行镜像，解开发布包

**做什么。** 把第 10 步放置的运行镜像包 `python-3.12.16-slim-arm64.tar` 复制到 `offline/` 并导入 docker；把第 10 步放置的发布包 `panel2-v4.2.1.tar` 解到项目的发布目录 `releases/vllm-test-panel2/v4.2.1/`；最后由检查脚本核对。

把运行镜像放进 `offline/`：

```bash
cp /root/panel2-v4.2.1/python-3.12.16-slim-arm64.tar /data/grafana/panels/offline/
```

没有输出。

导入运行镜像：

```bash
docker load -i /data/grafana/panels/offline/python-3.12.16-slim-arm64.tar
```

输出一行 `Loaded image: python:3.12.16-slim`。

建项目的发布目录：

```bash
mkdir -p /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

解开发布包：

```bash
tar -xf /root/panel2-v4.2.1/panel2-v4.2.1.tar -C /data/grafana/panels/releases/vllm-test-panel2
```

没有输出。

核对运行镜像（试运行一次）和解开的文件：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py release /data/grafana/panels/projects/vllm-test-panel2
```

最后一行应为 `RESULT: OK`。

**回退。** 删除发布目录：

```bash
rm -rf /data/grafana/panels/releases/vllm-test-panel2/v4.2.1
```

删除运行镜像（没有容器使用它时）：

```bash
docker rmi python:3.12.16-slim
```

删除镜像包：

```bash
rm /data/grafana/panels/offline/python-3.12.16-slim-arm64.tar
```

## 第 13 步：备份项目文件，放入 test-glm53 的文件

**做什么。** 把项目现有的三个文件备份到 `backup/v4.2.1-vllm-test-panel2-test-glm53/`，再从第 10 步放置的目录 `/root/panel2-v4.2.1/vllm-test-panel2/` 放入 test-glm53 的文件：`compose.yaml`（ClickHouse、建表任务、入库进程、生成看板任务四项）、`clusters/test-glm53/`、两个 `grafana/` 文件（数据源、看板提供者各一项）；最后由检查脚本核对。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana
```

没有输出。

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/.env /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/
```

没有输出。

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-test-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana/
```

没有输出。

放入 `compose.yaml`：

```bash
cp /root/panel2-v4.2.1/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

放入集群目录：

```bash
cp -r /root/panel2-v4.2.1/vllm-test-panel2/clusters /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

放入两个 `grafana/` 文件：

```bash
cp /root/panel2-v4.2.1/vllm-test-panel2/grafana/dashboards.yaml /root/panel2-v4.2.1/vllm-test-panel2/grafana/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

没有输出。

核对备份和放入的文件（与材料逐字节相同，没有多余或缺少的文件）：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py files /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 删除放入的文件：

```bash
rm -rf /data/grafana/panels/projects/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/clusters
```

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

恢复两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana/dashboards.yaml /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

## 第 14 步：填写版本、地址、文件夹 UID 和口令

**做什么。** 填写脚本 `fill_cluster.py`（第 12 步解到发布目录 `/data/grafana/panels/releases/vllm-test-panel2/v4.2.1/scripts/`）一次填好：
- `.env`：写入 `PANEL2_VERSION=v4.2.1`、`CLICKHOUSE_IMAGE=clickhouse/clickhouse-server:26.8.36.3`、`PYTHON_IMAGE=python:3.12.16-slim` 三行，`PORT_BASES` 保留；
- `clusters/test-glm53/ingest.json`：采集进程的地址 `http://<proxy 所在机器的地址>:9300`；
- `grafana/dashboards.yaml`：文件夹 `GLM-5.3-test` 的 UID，取自 `/data/grafana/panels/grafana/folders.yaml`；
- 口令：生成 ClickHouse 的管理员、写入、只读三个口令，填入集群目录的四个文件（权限 600）和项目的数据源文件（权限 640，属主 `root:root`）。

然后核对这些文件中没有遗漏的占位符，并用 `docker compose config` 核对 compose 配置。

执行填写脚本：

```bash
python3 -I /data/grafana/panels/releases/vllm-test-panel2/v4.2.1/scripts/fill_cluster.py /data/grafana/panels/projects/vllm-test-panel2 test-glm53 --proxy <proxy 所在机器的地址>
```

每个文件一行「已填写」，最后一行应为 `RESULT: OK`。「不通过：… 中没有文件夹 GLM-5.3-test」表示 `folders.yaml` 中缺这个文件夹，先补上这个文件夹并执行 `tools/grafana_folders.py`，再执行本命令。

**回退。** 执行第 13 步的回退命令，再重新执行第 13 步。

## 第 15 步：启动 ClickHouse、建表任务和入库进程

**做什么。** 依次启动 ClickHouse（首次启动时建库和写入、只读两个账号）、建表任务（建表、设置保留期 30 天，完成后退出）和入库进程。入库进程启动后从采集进程取得段定义，写入库中，然后持续写入请求文档。检查脚本等待各容器就绪（最多 3 分钟），核对 ClickHouse 的健康检查、建表任务的结果、入库进程的核对结果和状态接口中的错误计数。

启动：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml up -d
```

输出各容器的 `Created`、`Started`、`Healthy`。

检查：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py up /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 停止并删除这三个容器，ClickHouse 的数据目录保留：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml --profile tools down
```

## 第 16 步：生成看板文件，Grafana 重新读取预置文件

**做什么。** 生成看板任务按库中的段定义写出看板文件；`grafana_reload.py` 让 Grafana 重新读取数据源和看板提供者两类预置文件，数据源 `vllm-test-panel2-clickhouse-test-glm53` 和看板随之出现；最后由检查脚本核对看板文件、数据源到 ClickHouse 的连接和看板所在的文件夹。

生成看板文件：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml run --rm board-test-glm53
```

最后一行为看板的段数、panel 数和文件名。

Grafana 重新读取预置文件：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。返回码不是 200 时，按它打印的 Grafana 报错改正文件，再执行一次。

检查：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py board /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

**回退。** 见附录 A。

## 第 17 步：核对看板

**做什么。** 看板「面板二：请求时延拆解（P / D）（test-glm53）」在 Grafana 文件夹 `GLM-5.3-test` 中。检查脚本经 Grafana 执行看板的全部查询（最近 60 分钟），核对没有查询报错，「请求数」「P 侧分段时延分布」「D 侧分段时延分布」「Top-100 最慢请求」有数据；没有数据时每 10 秒重查一次，最多等 2 分钟。集群有流量约 1 分钟后执行。

执行检查：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py data /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。proxy 的各段为空，属正常（附录 C 第 1 条）。

**回退。** 见附录 A。

部署完成后，按 ServingBench 仓库 `面板二-test-glm53-v4.2.1/功能测试/test-glm53_面板二功能测试说明.zh-CN.md` 做功能测试。

---

## 附录 A　回退

回退把监控机恢复到第 13 步之前，把集群各容器的文件和 Mooncake 库还原到第 6 步之前。先监控机，后集群。

**监控机。**

停止并删除本集群的容器：

```bash
docker compose -f /data/grafana/panels/projects/vllm-test-panel2/compose.yaml --profile tools down
```

输出各容器的 `Removed`。

恢复看板提供者文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

没有输出。

换上删除数据源用的数据源文件（第 10 步放置的 `/root/panel2-v4.2.1/rollback/datasources.yaml`，内容为 `deleteDatasources` 一项），权限 640、属主 `root:root`：

```bash
install -m 640 -o root -g root /root/panel2-v4.2.1/rollback/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/datasources.yaml
```

没有输出。

Grafana 重新读取预置文件，看板和数据源随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

建存放删除文件的目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/removed
```

没有输出。

移出 `compose.yaml` 和集群目录：

```bash
mv /data/grafana/panels/projects/vllm-test-panel2/compose.yaml /data/grafana/panels/projects/vllm-test-panel2/clusters /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/removed/
```

没有输出。

恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/.env /data/grafana/panels/projects/vllm-test-panel2/
```

没有输出。

恢复数据源文件：

```bash
cp -p /data/grafana/panels/backup/v4.2.1-vllm-test-panel2-test-glm53/grafana/datasources.yaml /data/grafana/panels/projects/vllm-test-panel2/grafana/
```

没有输出。

核对回退的结果（本集群的容器、Grafana 中的数据源和看板已删除，项目文件与第 13 步之前的备份相同）：

```bash
python3 /root/panel2-v4.2.1/panel2_check.py removed /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

最后一行应为 `RESULT: OK`。

ClickHouse 的数据目录（宿主机）`/data/vllm-test-panel2-clickhouse-test-glm53/`（第 15 步首次启动 ClickHouse 时按 `compose.yaml` 建立）确认不再需要后删除。以后要重新安装（从第 13 步起）时，先删除这个目录：其中的写入、只读两个账号保留上一次安装时的口令，与第 14 步新生成的口令不符，入库进程和看板都无法连接 ClickHouse。

**集群。**

1. 按常规方式整集群停机，容器保持运行。
2. 在每台机器上执行第 6 步的回退命令。proxy 所在机器上先停止采集进程，并打印一行 INFO：采集进程的目录留在 proxy 容器中，不再运行。
3. 按常规方式整集群启动。

## 附录 B　导出预检涉及的函数

诊断补丁的预检没有通过时，在报出问题的容器所在机器的宿主机上执行，`<容器>` 换成「结果」中那一行的容器名。

经 `docker exec` 在容器中导出（命令在宿主机上执行）：

```bash
docker exec -i <容器> python3 -I -S -B - --export < /root/pd-diag/v4.2.1/cluster/patch-kit/precheck/pd_diag_precheck.py
```

输出中以「导出」开头的一行给出导出文件在容器内的路径 `/tmp/pd_diag_precheck_<时间>.txt`。文件中只有涉及的函数源码和预检的全部判定，地址、主机名、个人目录和工号已替换为占位符。

经 `docker exec` 从容器中取出到宿主机的 `/root/pd-diag/precheck-export.txt`：

```bash
docker exec <容器> cat /tmp/pd_diag_precheck_<时间>.txt > /root/pd-diag/precheck-export.txt
```

## 附录 C　已知情况

1. proxy 文件不替换：看板上 proxy 的各段为空，端到端时延从实例起算。
2. 替换库 v4 只替换现场原库。容器中的 Mooncake 库已是更早的替换库（v1、v2、v3）或未知版本时，第 4 步停止。
3. proxy 容器重启后，采集进程不会自动启动：在 proxy 所在机器上重新执行第 8 步。集群整体重启（第 5、7 步那样的停机和启动）时同样在启动后执行第 8 步。
4. 生成看板只写出文件。集群侧换了段定义（入库进程日志出现新的「段定义 …」一行）后，执行第 16 步的生成看板命令；Grafana 每 10 秒读取一次看板目录，看板随之更新，不需要再执行 `grafana_reload.py`。
5. 看板上不显示到面板一看板的链接：`grafana.env` 中 `PANEL1_P_UID`、`PANEL1_D_UID` 为空。
