# dsv41-flash-1 至 dsv41-flash-5 面板二 v4.3 监控端配置操作单

## 总览

**内容。** 在监控机的项目 `vllm-panel2` 中加入线上 dsv41-flash-1 至 dsv41-flash-5 五个集群的面板二监控端配置：每个集群一个 ClickHouse 和一次建表任务，Grafana 中每个集群一个数据源。本操作单只在监控机上执行。集群侧（诊断补丁、新容器、采集进程）不在本操作单范围内；入库进程只写入 `compose.yaml`，不启动；不加看板、看板提供者和 Grafana 文件夹。

项目 `vllm-panel2` 正在服务 glm53-0、glm53-1、glm53-2。本操作单对项目文件只做追加：`compose.yaml` 加五个集群的服务，`grafana/datasources.yaml` 加五个数据源，`clusters/` 下加五个集群目录。glm53 的容器、集群目录、数据目录和数据源都不改动，`.env`、`grafana/dashboards.yaml`、`grafana/folders.yaml` 和发布目录 `releases/vllm-panel2/v4.3/` 都不改。dsv4.1 使用监控机上已有的 v4.3 发布目录中的程序。

**流程。**

| 阶段 | 内容 | 步 |
|---|---|---|
| 准备 | 放置材料，只读核对前提 | 1–2 |
| 放入文件 | 备份项目文件，放入 `compose.yaml` 与五个集群目录，填写口令并加入数据源 | 3–5 |
| 启动 | 启动五个集群的 ClickHouse 和建表任务，Grafana 重新读取数据源，核对 | 6–8 |

**组成。**

| 名称 | 作用 |
|---|---|
| 材料目录 `/root/panel2-dsv41-monitor/` | 本操作单使用的全部材料，取自 ServingBench 仓库的目录 `面板二-dsv41-v4.3-监控端/`，第 1 步放置。`面板二-dsv41-v4.3-监控端/` 是交付时的目录名，本仓库中对应的目录为 `panel2-v4/v4.3/dsv41-monitor/`；仓库中不含各集群目录的 `clickhouse.env`、`grafana.env`、`ingest.json`（`.gitignore` 忽略这三个文件名），从仓库拷贝时第 1 步的校验会报这 15 个文件不存在 |
| 项目 `vllm-panel2` | 监控机宿主机上的 `/data/grafana/panels/projects/vllm-panel2/`：`compose.yaml` 定义各集群的容器和任务，`.env` 写版本和镜像，`grafana/datasources.yaml` 是 Grafana 读取的数据源预置文件，`clusters/<集群名>/` 是各集群的配置 |
| 材料中的 `vllm-panel2/compose.yaml` | glm53 v4.3 上线时放入的 `compose.yaml` 原文，在末尾的 `networks:` 之前加五个集群的服务。每个集群四项：ClickHouse `clickhouse-<集群名>`、建表任务 `init-<集群名>`、入库进程 `ingest-<集群名>`、生成看板任务 `board-<集群名>`；本操作单只启动前两项 |
| 材料中的 `vllm-panel2/clusters/<集群名>/` | 五个集群目录，与 glm53 的集群目录文件相同，只换集群名和端口：`clickhouse.env`（ClickHouse 的地址、端口、三个口令、保留天数）、`grafana.env`（生成看板任务读取）、`ingest.json`（入库进程读取，采集进程的地址留空）、`clickhouse/`（配置目录 `config.d/`、首次启动执行的 `initdb/`、容器环境 `server.env`）、`boards/`（空） |
| ClickHouse 容器 `vllm-panel2-clickhouse-<集群名>` | 存放请求文档的数据库。首次启动时建库 `vllm_pd` 和写入、只读两个账号；数据目录为 `/data/vllm-panel2-clickhouse-<集群名>/` |
| 建表任务 `vllm-panel2-init-<集群名>` | 一次性任务：执行发布目录中的 `pd_ingest.py init`，建表、设置保留期 30 天，完成后退出 |
| 填写脚本 `fill_dsv41.py` | 材料中的脚本：为一个集群生成 ClickHouse 的管理员、写入、只读三个口令，填入集群目录的四个文件，并在项目的数据源文件中加入该集群的数据源；回退时生成删除数据源用的数据源文件。口令不在命令行和屏幕上出现 |
| 检查脚本 `panel2_check_dsv41.py` | 材料中的只读检查脚本，子命令 `before`、`files`、`up`、`removed` |
| `tools/` | 监控机宿主机上 `/data/grafana/panels/tools/` 中的共用脚本：`port_check.py`（只读检查端口）、`grafana_reload.py`（让 Grafana 重新读取预置文件，不重启 Grafana） |
| 备份目录 `/data/grafana/panels/backup/v4.3-dsv41-monitor/` | 第 3 步把要改的四个文件复制到这里；回退时从这里复制回去 |

**前提。**

| 项 | 说明 |
|---|---|
| 项目 `vllm-panel2` | glm53-0、glm53-1、glm53-2 已按《glm53-0、glm53-1、glm53-2 面板二 v4.3 上线操作单》上线，项目文件在上线后没有改动（第 2 步核对） |
| 监控机 | 运行镜像 `python:3.12.16-slim`、ClickHouse 镜像 `clickhouse/clickhouse-server:26.8.36.3` 和 Grafana 的 ClickHouse 插件已在本机（glm53 正在使用）；Grafana 账号文件 `/root/.vllm-pd-grafana.env` 存在 |
| 变更窗口 | 不需要。各步对 glm53 三个集群没有中断 |

**各步一览。**

| 步 | 内容 | 对服务的影响 |
|---|---|---|
| 1 | 放置材料 | 无 |
| 2 | 只读核对前提，查看内存与磁盘 | 无 |
| 3 | 备份项目文件 | 无 |
| 4 | 放入 `compose.yaml` 与五个集群目录 | 无 |
| 5 | 填写口令，加入数据源 | 无 |
| 6 | 启动 ClickHouse 和建表任务 | 无；只创建 dsv4.1 的容器 |
| 7 | Grafana 重新读取数据源 | 无；dsv4.1 的五个数据源出现，glm53 的数据源照常可查询 |
| 8 | 核对 | 无 |

**集群的取值。**

| 集群 | `<集群名>` | ClickHouse 主机端口 | 入库进程状态端口（预留，不启动） | 数据源 |
|---|---|---|---|---|
| dsv41-flash-1 | `dsv41-flash-1` | 21030 | 21031 | `vllm-panel2-clickhouse-dsv41-flash-1` |
| dsv41-flash-2 | `dsv41-flash-2` | 21040 | 21041 | `vllm-panel2-clickhouse-dsv41-flash-2` |
| dsv41-flash-3 | `dsv41-flash-3` | 21050 | 21051 | `vllm-panel2-clickhouse-dsv41-flash-3` |
| dsv41-flash-4 | `dsv41-flash-4` | 21060 | 21061 | `vllm-panel2-clickhouse-dsv41-flash-4` |
| dsv41-flash-5 | `dsv41-flash-5` | 21070 | 21071 | `vllm-panel2-clickhouse-dsv41-flash-5` |

**执行位置与命令的写法。** 所有命令都在监控机的宿主机上以 root 执行，没有占位符。每个代码块是一条命令，按顺序逐条复制执行。检查由脚本完成，只看最后一行：`RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其余命令报错时同样停止，带回报错。

`docker compose` 只使用本操作单中带服务名的命令。不执行不带服务名的 `docker compose up`（会启动 dsv4.1 的入库进程），不执行 `docker compose down`（会停止 glm53 三个集群的全部容器）。

---

## 第 1 步：放置材料

**做什么。** 把材料目录放到监控机上，核对校验和。

| 材料 | 机器 | 完整路径 |
|---|---|---|
| ServingBench 仓库目录 `面板二-dsv41-v4.3-监控端/` 中的全部文件和子目录（含 `SHA256SUMS`） | 监控机（宿主机） | `/root/panel2-dsv41-monitor/` |

按现场惯例把仓库目录 `面板二-dsv41-v4.3-监控端/` 拷到监控机，目录名改为 `/root/panel2-dsv41-monitor`。然后核对：

```bash
sha256sum -c /root/panel2-dsv41-monitor/SHA256SUMS
```

**现象。** 每个文件一行，行末为 `OK`，共 53 行。有 `FAILED` 或 `No such file` 时重新拷贝。

**回退。** 删除材料目录：

```bash
rm -rf /root/panel2-dsv41-monitor
```

## 第 2 步：只读核对前提，查看内存与磁盘

**做什么。** 检查脚本核对：材料完整；项目 `vllm-panel2` 的 `compose.yaml` 是 glm53 v4.3 上线时的原文件，`.env` 为 `PANEL2_VERSION=v4.3` 等四行，集群目录只有 glm53 三个，数据源文件只有 glm53 三个数据源并以 `deleteDatasources: []` 结尾；备份目录尚未建立；发布目录 `releases/vllm-panel2/v4.3/` 完整；`tools/grafana_reload.py` 支持 `--only`；端口 21030、21031、21040、21041、21050、21051、21060、21061、21070、21071 空闲；docker 网络 `vllm-pd-monitor`、两个镜像和 Grafana 的 ClickHouse 插件都在；dsv4.1 的容器名、数据目录和数据源名都未被占用；glm53 六个常驻容器（三个 ClickHouse、三个入库进程）在运行。

```bash
python3 /root/panel2-dsv41-monitor/panel2_check_dsv41.py before /data/grafana/panels/projects/vllm-panel2
```

最后一行应为 `RESULT: OK`。报「compose.yaml 与 glm53 v4.3 上线时的原文件不同」时，项目在上线后改过（例如按《监控机 Grafana 面板操作说明》第 18 节改过端口），停止，带回该行。

查看内存：

```bash
free -g
```

`available` 一列应不少于 4（GiB）。实验室中一个空库的 ClickHouse 启动 20 分钟后占用内存约 0.5 GiB，五个约 2.5 GiB。

查看 glm53-0 的 ClickHouse 数据目录的大小：

```bash
du -sh /data/vllm-panel2-clickhouse-glm53-0
```

查看磁盘：

```bash
df -h /data
```

`Avail` 一列应大于上一条命令所示大小的 5 倍。空库的数据目录也会增长：ClickHouse 自身的日志表保留 3–7 天，实验室中一个空库的数据目录每小时增长约 110 MB；glm53-0 的数据目录已运行一段时间，其大小可作为一个集群所需空间的上限参考。

**现象。** Grafana 和 glm53 都没有变化。

**回退。** 只读，无需回退。

## 第 3 步：备份项目文件

**做什么。** 把项目中要修改的 `compose.yaml`、`grafana/datasources.yaml`，以及用于核对未改的 `.env`、`grafana/dashboards.yaml` 复制到备份目录。备份目录中 `grafana/` 子目录的修改时间作为备份时间，第 8 步据此核对 glm53 的容器在本操作单执行期间没有重建或重启。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-dsv41-monitor/grafana
```

备份 `compose.yaml` 和 `.env`：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/.env /data/grafana/panels/backup/v4.3-dsv41-monitor/
```

备份两个 `grafana/` 文件：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/grafana/dashboards.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml /data/grafana/panels/backup/v4.3-dsv41-monitor/grafana/
```

**现象。** 以上命令都没有输出。

**回退。** 无需回退。

## 第 4 步：放入 `compose.yaml` 与五个集群目录

**做什么。** 用材料中的 `compose.yaml` 替换项目的 `compose.yaml`（第 2 步已核对项目的原文件与材料所依据的原文件相同），把五个集群目录复制到项目的 `clusters/` 下。然后由检查脚本核对：备份齐全；`compose.yaml` 与材料相同，去掉 dsv4.1 的服务后与备份逐字节相同；`.env` 和两个 `grafana/` 文件未改；五个集群目录与材料相同。

放入 `compose.yaml`：

```bash
cp /root/panel2-dsv41-monitor/vllm-panel2/compose.yaml /data/grafana/panels/projects/vllm-panel2/compose.yaml
```

放入五个集群目录：

```bash
cp -r /root/panel2-dsv41-monitor/vllm-panel2/clusters/dsv41-flash-1 /root/panel2-dsv41-monitor/vllm-panel2/clusters/dsv41-flash-2 /root/panel2-dsv41-monitor/vllm-panel2/clusters/dsv41-flash-3 /root/panel2-dsv41-monitor/vllm-panel2/clusters/dsv41-flash-4 /root/panel2-dsv41-monitor/vllm-panel2/clusters/dsv41-flash-5 /data/grafana/panels/projects/vllm-panel2/clusters/
```

以上两条命令都没有输出。核对：

```bash
python3 /root/panel2-dsv41-monitor/panel2_check_dsv41.py files /data/grafana/panels/projects/vllm-panel2
```

**现象。** 最后一行应为 `RESULT: OK`。运行中的容器不读取 `compose.yaml`，glm53 没有变化。

**回退。** 见附录 A 第 5、6 条。

## 第 5 步：填写口令，加入数据源

**做什么。** 填写脚本每个集群执行一次：生成该集群的三个口令，填入集群目录的四个文件（权限 600）；在项目的 `grafana/datasources.yaml` 中 `deleteDatasources` 一行之前加入该集群的数据源（文件权限 640，属主 `root:root`）。然后核对该集群没有未填写的占位符、数据源文件去掉 dsv4.1 各项后与备份逐字节相同（glm53 各项未改），并用 `docker compose config` 核对 compose 配置。`ingest.json` 中采集进程的地址不填，集群侧安装时再填。

dsv41-flash-1：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py fill /data/grafana/panels/projects/vllm-panel2 dsv41-flash-1
```

dsv41-flash-2：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py fill /data/grafana/panels/projects/vllm-panel2 dsv41-flash-2
```

dsv41-flash-3：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py fill /data/grafana/panels/projects/vllm-panel2 dsv41-flash-3
```

dsv41-flash-4：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py fill /data/grafana/panels/projects/vllm-panel2 dsv41-flash-4
```

dsv41-flash-5：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py fill /data/grafana/panels/projects/vllm-panel2 dsv41-flash-5
```

**现象。** 每条命令每个文件一行「已填写」，最后一行应为 `RESULT: OK`。再次执行同一条命令时各行为「未改（已填好）」。Grafana 还没有读取新的数据源文件，没有变化。

**回退。** 见附录 A 第 1–6 条。

## 第 6 步：启动 ClickHouse 和建表任务

**做什么。** 每个集群启动 ClickHouse（首次启动时建库和写入、只读两个账号）和建表任务（建表、设置保留期 30 天，完成后退出）。命令只写 dsv4.1 的两个服务名，compose 只创建和启动这两项，glm53 的容器不受影响；入库进程不启动。

启动 dsv41-flash-1：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-dsv41-flash-1 init-dsv41-flash-1
```

启动 dsv41-flash-2：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-dsv41-flash-2 init-dsv41-flash-2
```

启动 dsv41-flash-3：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-dsv41-flash-3 init-dsv41-flash-3
```

启动 dsv41-flash-4：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-dsv41-flash-4 init-dsv41-flash-4
```

启动 dsv41-flash-5：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml up -d clickhouse-dsv41-flash-5 init-dsv41-flash-5
```

**现象。** 每条命令数秒，输出该集群两个容器的 `Created`、`Started`，ClickHouse 另有 `Healthy`。输出中没有 glm53 的容器。

**回退。** 见附录 A。

## 第 7 步：Grafana 重新读取数据源

**做什么。** `grafana_reload.py --only datasources` 让 Grafana 重新读取全部数据源预置文件，不重启 Grafana，不重新读取看板提供者。dsv4.1 的五个数据源随之出现；glm53 的三个数据源按原内容重新写入，名称、UID 和连接参数不变，看板照常查询。

```bash
python3 /data/grafana/panels/tools/grafana_reload.py --only datasources
```

**现象。** 输出一行数据源重新加载的返回码 200，最后一行应为 `RESULT: OK`。Grafana 的数据源列表中出现 `vllm-panel2-clickhouse-dsv41-flash-1` 至 `-5` 五个数据源。没有新的看板和文件夹。

**回退。** 见附录 A 第 1–3 条。

## 第 8 步：核对

**做什么。** 检查脚本等待 dsv4.1 的容器就绪（最多 3 分钟），核对：五个 ClickHouse 健康检查通过；建表任务退出码 0、最后一行 `RESULT: OK`；库 `vllm_pd` 中有 `db_interface`、`request_doc`、`request_json`、`segment_def`、`status_doc`；入库进程没有启动；五个数据源能连接各自的 ClickHouse。另核对：`.env` 和 `grafana/dashboards.yaml` 与备份相同；数据源文件中 glm53 各项与备份相同；glm53 九个容器（三个 ClickHouse、三个入库进程、三个已完成的建表任务）的启动时间都早于第 3 步的备份时间，即未重建、未重启；glm53 的三个数据源能连接。

```bash
python3 /root/panel2-dsv41-monitor/panel2_check_dsv41.py up /data/grafana/panels/projects/vllm-panel2
```

**现象。** 最后一行应为 `RESULT: OK`。监控机上多了五个运行中的 ClickHouse 容器和五个已退出的建表任务容器，Grafana 中多了五个数据源；glm53 的看板照常更新。

**回退。** 见附录 A。

以后在集群侧安装 dsv4.1 的面板二时，按该集群的操作单填写 `ingest.json` 中采集进程的地址、启动入库进程、加文件夹和看板提供者并生成看板；本操作单放入的 `compose.yaml` 和集群目录不需要再改。

---

## 附录 A　回退

**做什么。** 去掉本操作单加入的全部内容：Grafana 中的五个数据源、十个容器、项目中的 dsv4.1 条目和五个集群目录；ClickHouse 的数据目录改名保留。glm53 的容器和数据源不受影响。各条只操作 dsv4.1 的条目，不使用 `docker compose down`。

按已执行到的步选做：

| 已执行到 | 执行的条 |
|---|---|
| 第 3 步 | 不需要回退 |
| 第 4 步 | 5、6、8 |
| 第 5 步 | 3、5、6、8 |
| 第 6 步 | 3、4、5、6、7、8 |
| 第 7、8 步 | 1–8 |

**1. 生成删除数据源用的数据源文件。** 写入的是备份的数据源文件，其中 `deleteDatasources` 一行换成删除五个 dsv4.1 数据源：

```bash
python3 -I /root/panel2-dsv41-monitor/fill_dsv41.py rollback-datasources /data/grafana/panels/projects/vllm-panel2
```

最后一行应为 `RESULT: OK`。

**2. Grafana 删除这五个数据源：**

```bash
python3 /data/grafana/panels/tools/grafana_reload.py --only datasources
```

最后一行应为 `RESULT: OK`。Grafana 的数据源列表中五个 dsv4.1 数据源消失，glm53 的三个数据源保留。

**3. 复制回备份的数据源文件：**

```bash
cp -p /data/grafana/panels/backup/v4.3-dsv41-monitor/grafana/datasources.yaml /data/grafana/panels/projects/vllm-panel2/grafana/datasources.yaml
```

没有输出。

**4. 删除 dsv4.1 的十个容器：**

```bash
docker rm -fv vllm-panel2-clickhouse-dsv41-flash-1 vllm-panel2-init-dsv41-flash-1 vllm-panel2-clickhouse-dsv41-flash-2 vllm-panel2-init-dsv41-flash-2 vllm-panel2-clickhouse-dsv41-flash-3 vllm-panel2-init-dsv41-flash-3 vllm-panel2-clickhouse-dsv41-flash-4 vllm-panel2-init-dsv41-flash-4 vllm-panel2-clickhouse-dsv41-flash-5 vllm-panel2-init-dsv41-flash-5
```

每个容器一行容器名。第 6 步只执行了一部分时，未创建的容器报 `No such container`，其余照常删除。

**5. 复制回备份的 `compose.yaml`：**

```bash
cp -p /data/grafana/panels/backup/v4.3-dsv41-monitor/compose.yaml /data/grafana/panels/projects/vllm-panel2/compose.yaml
```

没有输出。

**6. 把五个集群目录移到备份目录：**

```bash
mkdir -p /data/grafana/panels/backup/v4.3-dsv41-monitor/clusters
```

```bash
mv /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-1 /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-2 /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-3 /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-4 /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-5 /data/grafana/panels/backup/v4.3-dsv41-monitor/clusters/
```

都没有输出。

**7. ClickHouse 的数据目录改名保留。** 库中只有空表。每个集群一条：

```bash
mv /data/vllm-panel2-clickhouse-dsv41-flash-1 /data/vllm-panel2-clickhouse-dsv41-flash-1.removed
```

```bash
mv /data/vllm-panel2-clickhouse-dsv41-flash-2 /data/vllm-panel2-clickhouse-dsv41-flash-2.removed
```

```bash
mv /data/vllm-panel2-clickhouse-dsv41-flash-3 /data/vllm-panel2-clickhouse-dsv41-flash-3.removed
```

```bash
mv /data/vllm-panel2-clickhouse-dsv41-flash-4 /data/vllm-panel2-clickhouse-dsv41-flash-4.removed
```

```bash
mv /data/vllm-panel2-clickhouse-dsv41-flash-5 /data/vllm-panel2-clickhouse-dsv41-flash-5.removed
```

都没有输出。第 6 步只执行了一部分时，未启动的集群没有数据目录，报 `No such file or directory`。

**8. 核对：**

```bash
python3 /root/panel2-dsv41-monitor/panel2_check_dsv41.py removed /data/grafana/panels/projects/vllm-panel2
```

最后一行应为 `RESULT: OK`：dsv4.1 的容器和数据源都已删除，项目的四个文件与备份相同，集群目录只有 glm53 三个，数据目录已改名，glm53 的九个容器未重建、未重启，三个数据源能连接。

回退之后重新从第 1 步执行前，把备份目录改名（第 2 步要求备份目录尚未建立）：

```bash
mv /data/grafana/panels/backup/v4.3-dsv41-monitor /data/grafana/panels/backup/v4.3-dsv41-monitor.removed
```

改名后的数据目录和备份目录确认不再需要时可以删除。
