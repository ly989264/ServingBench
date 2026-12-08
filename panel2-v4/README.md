# 新面板二

## 现状

| 集群 | 版本 | 状态 |
|---|---|---|
| test-glm53 | v4.2.1（现装版本待核对） | 已部署：监控机侧在项目 `vllm-test-panel2`，集群侧为诊断补丁、Mooncake 替换库 v4、节点文件和采集进程；监控机侧更新到 v4.2.3 待现场按增量更新操作单执行 |
| glm53-0、glm53-1、glm53-2 | v4.3 | 已上线（2026-12-04 按上线操作单完成，用户告知）：诊断补丁装在新建的 vLLM 容器中，旧容器保留用于回退；监控机侧在项目 `vllm-panel2`；glm53-1 的旧面板二已按上线第 15、17 步卸载。线上只用 role1 打过标记 `panel2-v4-online-<VERSION>` 的版本 |
| dsv41-flash-1 … dsv41-flash-5 | v4.3（只有监控机侧） | 2026-12-05 按监控端配置操作单完成（用户告知）：项目 `vllm-panel2` 中五个集群的 ClickHouse 在运行，Grafana 中已加入五个数据源；入库进程已写入 `compose.yaml`，未启动；没有看板和文件夹；集群侧未配置 |

v4.3 的源码在 [`v4.3/`](v4.3/)，本节和第 1–4 节说明它。[`v4.2/`](v4.2/) 是 v4.2、v4.2.1、v4.2.3，已被 v4.3 取代；test-glm53 现有部署的操作单仍在其中（第 4 节）。本目录中 `v4.2/`、`v4.3/` 以外的文件和第 5 节是 v4.0-extra（集群目录与注册表方式），已被 v4.2 取代，只作参考，不再用于部署。

## 1. v4.3 的组成

诊断记录的传输路径与接口一不变：各 vLLM 实例的日志过滤器把诊断记录留在实例内存中的缓冲区里；proxy 容器中的采集进程读取各实例的记录，合成请求文档，经接口一（`pd_diag/v1`，端口 9300）提供；监控机上的入库进程读取文档写进 ClickHouse，生成看板任务按库中的段定义写出看板文件，由 Grafana 的预置文件读取。v4.3 不读取 proxy 的记录，请求文档按 `no_proxy` 写出。集群各机器和各容器只使用目录 `/data/pd-diag-new`。

| 目录或文件（`v4.3/` 下） | 运行位置 | 作用 |
|---|---|---|
| `vllm-pd-grafana-panel2/ingest/pd_ingest.py` | 监控机，项目 compose 的服务 `ingest-<集群>`、`init-<集群>` | 入库进程；建表任务 |
| `vllm-pd-grafana-panel2/scripts/generate.py`、`segdef.py`、`board_names.py`，`grafana/board_style.json` | 监控机，一次性任务 `board-<集群>` | 按库中的段定义写出看板文件 |
| `vllm-pd-grafana-panel2/scripts/fill_cluster.py` | 监控机 | 新增集群时填写项目文件：版本与镜像、采集进程地址、文件夹 UID、三个 ClickHouse 口令 |
| `vllm-pd-grafana-panel2/clickhouse/` | 监控机 | 表结构 `schema.sql`、两个账号的模板 `users.sql`、服务配置 `config.d/` |
| `monitor/vllm-panel2/` | 监控机 `/data/grafana/panels/projects/vllm-panel2/` | glm53-0、glm53-1、glm53-2 的项目文件：`compose.yaml`、`env.example`、Grafana 预置文件、每个集群一个 `clusters/<集群>/`（口令为占位符，由 `fill_cluster.py` 填写） |
| `monitor/vllm-test-panel2/` | 监控机 `/data/grafana/panels/projects/vllm-test-panel2/` | test-glm53 的项目文件，结构同上 |
| `monitor/rollback-vllm-panel2/`、`monitor/rollback/` | 监控机 | 回退时恢复的数据源预置文件，分别用于 `vllm-panel2` 和 `vllm-test-panel2` |
| `monitor/panel2_check.py` | 监控机宿主机 | 检查脚本：部署各步的只读核对，可同时核对一个项目中的多个集群 |
| `dsv41-monitor/` | 监控机 `/root/panel2-dsv41-monitor/` | dsv41-flash-1 … 5 的监控机侧材料：`vllm-panel2/compose.yaml`（glm53 v4.3 的 `compose.yaml` 加五个集群的服务）、五个集群目录 `vllm-panel2/clusters/dsv41-flash-N/`（口令为占位符）、填写脚本 `fill_dsv41.py`（填写口令并加入数据源）、检查脚本 `panel2_check_dsv41.py`，以及 `SHA256SUMS`。集群目录中的 `clickhouse.env`、`grafana.env`、`ingest.json` 按 `panel2-v4/.gitignore` 不在仓库中 |
| `site/pd_diag_node.py`、`site/lib/node_agent.py`、`site/node.conf.example` | 集群每台机器的宿主机 | 集群侧脚本：`check-package`、`check-conf`、`precheck`、`shared`、`install`、`start-fetcher`、`stop-fetcher`、`check`、`rollback`、`verify-restored`、`update-segments`；在各 vLLM 容器中由 `node_agent.py` 执行安装与还原；安装状态、备份和日志在 `/data/pd-diag-new/node-v4.3/` |
| `vllm-pd-grafana-panel2/node/`、`vllm-pd-grafana-panel2/profiles/glm53/segments.json` | 各 vLLM 容器 `/data/pd-diag-new/conf/` | 节点文件：日志过滤器、日志配置、段定义 |
| `pd-diag-fetcher/` | proxy 容器 `/data/pd-diag-new/fetcher/` | 采集进程及其检查脚本 `fetcher_check.py`；`interface/pd_diag_v1/` 是接口一规范的副本，采集进程目录一行写 `/data/pd-diag-new/fetcher/`，其余与仓库根目录 `interface/pd_diag_v1/` 相同 |
| `functest/` | 集群各机器、监控机的宿主机 | 功能测试 `panel2_functest.py`；P 侧 KV 读取段的逐层只读核对 `panel2_pload_check.py` 和说明；模型运行器与设备计时的只读核对 `panel2_scene_check.py`（test-glm53 线下测试用） |
| `link-probe/` | 监控机、各集群 proxy 所在机器的宿主机 | 链路探测脚本：部署前核对网络连通和代理设置 |
| `env-probe/` | 监控机 `/root/panel2-env-probe/` | 环境探测脚本：经 SSH 只读核对各机器、各容器的 `/data/pd-diag-new` 与启动文件，以及监控机的项目、端口和容器名 |
| `batch/` | 监控机 `/root/panel2-batch/` | 批量执行工具：按集群配置文件经 SSH 对集群各机器分发文件（`push`）或执行同一条宿主机命令（`run`）；用于 glm53-1、glm53-2 |
| `patch-precheck/` | glm53-0、glm53-1、glm53-2 每台机器的宿主机 | 集群侧补丁提前检查：上线之前只读核对未打补丁的 vLLM 容器或镜像，按 vLLM、vllm-ascend、Mooncake 三个组件判定，判定由发布包中 `pd_diag_node.py` 的 `precheck` 函数完成 |
| `local-check/` | 集群每台机器的宿主机 | 不能经 SSH 登录各机器时的本机检查：环境探测脚本（`--local`）与补丁提前检查脚本（`--conf`、`--image-map`），与 `env-probe/`、`patch-precheck/` 中的同名文件相同 |
| `site/glm53_面板二v4.3上线操作单.zh-CN.md`、`site/old_panel2_cleanup.py` | — | glm53-0、glm53-1、glm53-2 以新建容器方式上线 v4.3 的操作单（24 步）；卸载 glm53-1 旧面板二的清理脚本 |
| `site/glm53_面板二v4.3看板标题修改操作单.zh-CN.md` | — | glm53-0、glm53-1、glm53-2 已上线看板的标题由「面板二：请求时延拆解（P / D）（<集群>）」改为「vLLM 请求时延拆解（<集群>）」的操作单（6 步，只在监控机上执行；项目中已有 dsv4.1 集群目录时，一并修改其看板生成设置文件中的标题行） |
| `site/dsv41_面板二v4.3监控端配置操作单.zh-CN.md` | — | 在项目 `vllm-panel2` 中加入 dsv41-flash-1 … 5 的监控机侧配置的操作单（8 步）：每个集群启动 ClickHouse 和建表任务，Grafana 中加入数据源；不启动入库进程，不加看板，不配置集群侧 |
| `site/test-glm53_面板二v4.3线下测试操作单.zh-CN.md` | — | test-glm53 由未打补丁的容器安装 v4.3 的操作单：V1、V2 两种模型运行器各安装一次，P 侧 KV 读取段的逐层核对 |
| `tests/v43/make_panel2_release.sh` | 开发机 | 生成发布包 |

不在本仓库的部分：诊断补丁（vLLM、vllm-ascend、Mooncake 连接器）及其预检、Mooncake 替换库 v4 及换库前核对脚本、运行镜像。v4.3 不使用 proxy 补丁。

### 1.1 ClickHouse 的建库、建账号与建表

监控机上每个集群一个 ClickHouse 容器，库名都是 `vllm_pd`：`initdb/01-database.sql`、`initdb/02-users.sql` 的授权、`clickhouse/schema.sql` 和入库程序中都写的是这个库名。为一个新集群建库，即为它新起一个 ClickHouse 容器，步骤见 dsv4.1 监控端配置操作单第 3–8 步或 glm53 上线操作单第 12–14 步（本文件第 4 节）。库、账号和表分以下阶段建立，都不需要手动执行 SQL 文件：

| 阶段 | 由什么执行 | 何时执行 | 涉及的文件 |
|---|---|---|---|
| 填写口令 | 填写脚本：glm53 用发布目录中的 `scripts/fill_cluster.py`，dsv4.1 用 `dsv41-monitor/fill_dsv41.py` | 集群目录放入项目之后、启动容器之前，每个集群一次 | 生成管理员、写入、只读三个口令，替换集群目录中 `clickhouse.env`、`grafana.env`、`clickhouse/server.env`、`clickhouse/initdb/02-users.sql` 四个文件和项目数据源文件中的占位符 `{CH_ADMIN_PASSWORD}`、`{CH_WRITER_PASSWORD}`、`{CH_READER_PASSWORD}`；注释行中的占位符保留 |
| 建库、建账号 | ClickHouse 镜像的启动程序：`compose.yaml` 把集群目录的 `clickhouse/initdb/` 挂载为容器内的 `/docker-entrypoint-initdb.d`，启动程序按文件名顺序，以管理员账号执行其中的 `.sql` 文件 | 容器启动时数据目录中还没有数据库文件的那一次（第一次启动）；以后的启动都不执行 | `01-database.sql` 建库 `vllm_pd`；`02-users.sql` 建写入账号 `vllm_writer`、只读账号 `vllm_reader` 及只读账号的资源限制。管理员账号 `default` 的口令来自 `clickhouse/server.env` 的 `CLICKHOUSE_PASSWORD`；同一文件中的 `CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1` 使管理员能用 SQL 建账号 |
| 建表、设置保留期 | 建表任务 `init-<集群>`：`pd_ingest.py init` 以管理员账号执行发布目录中的 `clickhouse/schema.sql`，`{SUMMARY_TTL_DAYS}` 取自 `clickhouse.env` | ClickHouse 健康检查通过之后；以 `docker compose up` 或 `start` 启动入库进程时连带执行；可重复执行，已有的表和数据不变 | `schema.sql`：表 `request_doc`、`status_doc`、`segment_def`、版本表 `db_interface`、视图 `request_json` |
| 增加段列 | 入库进程 | 读到新的段定义版本时 | `request_doc` 中每段一列，不在 `schema.sql` 中 |

第一次启动时，`docker compose logs clickhouse-<集群>` 中有 `running /docker-entrypoint-initdb.d/01-database.sql`、`… 02-users.sql` 两行；以后的启动没有这两行（实验室以 `clickhouse/clickhouse-server:26.8.36.3` 实测）。

`initdb/` 执行过之后，再修改其中的文件不起作用。初始化之后的修改走以下途径（节号为 `monitor/ops/监控机Grafana面板操作说明.zh-CN.md` 中的节）：

| 要改的内容 | 途径 |
|---|---|
| 三个账号的口令 | 第 17 节：口令更换脚本 `panel2_password.py` 在 ClickHouse 上修改，并同步集群目录和数据源文件中的全部副本 |
| 保留天数 | 第 16 节：改 `clickhouse.env` 后执行建表任务 |
| 内存上限 | 第 15 节：改 `clickhouse/config.d/vllm_pd_memory.xml`，不经 `initdb/` |
| 表的固定列 | `schema.sql` 只含 `CREATE TABLE IF NOT EXISTS`，对已有的表不改列，没有迁移路径（本文件第 5.9 节）；改动时在 PR 中附 `ALTER TABLE` 语句（仓库 `AGENTS.md` 第 6 节） |
| 其他账号或权限 | 仓库中没有现成途径 |

集群目录中的三个设置文件不在仓库中（`.gitignore` 忽略这三个文件名），由部署材料提供。程序读取的项：

| 文件 | 读取者 | 读取的项 |
|---|---|---|
| `clickhouse.env` | 入库进程、建表任务、检查脚本 | `CLICKHOUSE_ADDR`（ClickHouse 容器名，经 docker 网络连接容器内的 8123 端口；写 IPv4 地址时连接 `CLICKHOUSE_HTTP_PORT`）、`CLICKHOUSE_HTTP_PORT`（主机端口）、`CH_ADMIN_PASSWORD`、`CH_WRITER_PASSWORD`、`CH_READER_PASSWORD`、`SUMMARY_TTL_DAYS`、`INGEST_STATUS_PORT` |
| `grafana.env` | 生成看板任务 | `DB_INTERFACE`、`CLICKHOUSE_ADDR`、`CLICKHOUSE_HTTP_PORT`、`CH_READER_PASSWORD`、`GRAFANA_BOARD_UID`、`GRAFANA_BOARD_TITLE`、`GRAFANA_DS_UID`、`GRAFANA_DS_NAME`；可选 `PANEL1_P_UID`、`PANEL1_D_UID`（到面板一看板的链接）、`BOARD_HAS_VALUE` |
| `ingest.json` | 入库进程 | `fetcher_url`（采集进程的地址，必填）、`interface`、`poll_seconds`（缺省 5）、`max_bytes`（缺省 4194304） |

## 2. 生成发布包

仓库只放源码，不放发布包和镜像。发布包 `panel2-<版本>.tar` 由 `make_panel2_release.sh` 从 `v4.3/` 生成：

```bash
bash panel2-v4/v4.3/tests/v43/make_panel2_release.sh <诊断补丁目录> <Mooncake 替换库 libmooncake_store.so> <mooncake_precheck.py> <空的输出目录> v4.3
```

- 诊断补丁目录须带它自己的 `SHA256SUMS`，脚本先核对。
- 输出 `<输出目录>/panel2-v4.3.tar` 和 `.sha256`；包内为一个目录 `v4.3/`，文件属主为 root:root：监控机侧程序、`MANIFEST.txt`、`SHA256SUMS`，以及集群侧材料 `cluster/`（集群侧脚本、诊断补丁、Mooncake 替换库、节点文件、采集进程和 `cluster/SHA256SUMS`）。
- 集群各机器解到 `/data/pd-diag-new/release/v4.3/`；监控机解到 `/data/grafana/panels/releases/<项目>/v4.3/`，由项目的容器以只读方式挂载为 `/app`。
- 监控机的运行镜像为 `clickhouse/clickhouse-server:26.8.36.3` 和 `python:3.12.16-slim`，离线导入。
- 本仓库中的源码与现场使用的 v4.3 发布包只在注释和两个程序（采集进程、入库进程）的命令行说明文字上不同，程序逻辑相同；`pd-diag-fetcher/interface/pd_diag_v1/SHA256SUMS` 中接口一规范的一行改为与规范文件一致（发布包中这一行没有随规范更新）。由本仓库生成的发布包 sha256 与现场发布包不同。
- `functest/panel2_scene_check.py` 与现场使用的同名脚本只在文件头的说明文字上不同。

## 3. 各版本的改动

### v4.3 相对 v4.2.3

- 诊断补丁同时支持 vLLM 的 V1、V2 两种模型运行器：glm53-1、glm53-2 使用 V1，glm53-0 的 D 使用 V2。段定义 `segments.json` 增加两项累计，在 V2 的 sample 记录中取 D 的 submit 和 lm_head；段的名单不变，段定义版本 `config_id` 为 `pd-diag-v4.3-glm53-2026-12-03a`。集群以后改用另一种模型运行器时，ClickHouse 和看板不需要重装。
- 读取任务记录的字段白名单：vLLM 诊断补丁写出读取任务（`pool_task`，`operation=load`）的记录时保留 Mooncake 读取调用的时长 `associated_stages.backend_mooncake_get.duration_ns`，P 侧 start_load_kv 及其下的 submit、wait_for_transfer 有值。
- 集群各机器和各容器只使用 `/data/pd-diag-new`（发布包、集群配置文件、节点文件、安装状态与备份、采集进程），不读写旧面板二的 `/data/pd-diag`。启动文件中要加入的两行 export 指向 `/data/pd-diag-new/conf/`。
- 不修改 proxy：不打 proxy 补丁；`install` 写出的采集进程配置 `fetcher.json` 中 `proxy_source.enabled` 为 `false`，请求文档按 `no_proxy` 写出。看板不显示 P 侧 api 网关和 P、D 的 LB proxy 各段，P、D「其他」一行的口径不变。
- 集群侧脚本：`install` 不读写、不备份启动文件；`precheck`、`check` 对启动文件中的 export 只打 `INFO` 提示，不计入结果；新增只读子命令 `verify-restored`，核对还原后各文件与安装之前一致；`check` 打印「proxy 来源：关」。
- 新增环境探测脚本（`env-probe/`）和批量执行工具（`batch/`）。补丁提前检查按组件判定，识别已装 v4.2.x 的容器，可按集群配置文件选取本机的容器或镜像（`patch-precheck/`、`local-check/`）。
- 链路探测脚本不再核对请求速率和可用内存。
- 上线操作单为 24 步：glm53-0 的集群侧命令在各机器本地执行；glm53-1、glm53-2 可在监控机上用批量执行工具执行。
- 入库进程、ClickHouse 表结构不变。没有改表的固定列；接口二主版本不变；接口一主版本不变。

### v4.2.3 相对 v4.2.2

- 看板：「D 侧分段时延分布」「D 侧分段明细」中「第一步合计」「第二步起 · 每步合计」移到各自一组的最下面，取值不变；`panel2_check.py data` 核对合计行的位置。
- 线上部署改为新建容器方式：由旧容器备份新建容器，在新容器中安装，切换时停止旧容器的 vLLM、启动新容器的 vLLM；新旧容器共用宿主机上的 `/data/pd-diag`。
- 集群侧脚本新增只读子命令 `shared`：按 Docker 记录的挂载找出与新容器共用节点文件目录的容器，核对没有其他容器的进程在使用它；`--stopped` 另核对本机实例端口都没有程序在监听。`install` 先做同样的核对，不通过时不改动任何文件。
- `precheck` 中「proxy 容器能连到全部实例端口」改为提示，切换后由 `start-fetcher` 和 `check` 核对。
- `old_panel2_cleanup.py`：新增 `node restore`，回退时按移动记录把节点侧目录移回；与 `/data` 不在同一文件系统的目录移到所在目录下的备份目录；只在有仍在使用的新面板二安装时拒绝处理。
- 链路探测脚本：proxy 容器还不存在时，可用内存只按本机核对。
- 新增 `functest/panel2_pload_check.py`：逐层只读核对 P 侧 wait_for_transfer 的值在哪一层缺失。
- 诊断补丁、采集进程、入库进程、日志过滤器和段定义不变。
- 没有改表的固定列；接口二主版本不变。

### v4.2.2 相对 v4.2.1

- 一个监控机项目可以有多个集群：`fill_cluster.py` 只改本集群的数据源和看板提供者；`panel2_check.py` 的集群参数可写多个，各集群的入库进程状态端口从 `clickhouse.env` 读取。
- `fill_cluster.py` 不在注释行写入口令，`02-users.sql` 的注释保留占位符。
- 发布包内文件属主为 root:root，操作单解包时加 `--no-same-owner`；`panel2_check.py` 新增 `owner` 子命令。已按 v4.2、v4.2.1 装过的 test-glm53 的核对与修正见上线操作单附录 E。
- `panel2_check.py up` 核对入库容器的代理环境变量；链路探测脚本增加请求速率、代理设置和可用内存的核对。
- 功能测试按小写读取诊断记录接口的响应头，入库进程状态端口从 `clickhouse.env` 读取。
- 集群侧脚本和采集进程的检查脚本随发布版本更新；看板、入库进程、采集进程的程序逻辑不变。
- 没有改表的固定列；接口二主版本不变。

### v4.2.1 相对 v4.2

- 看板：删除顶部「采集状态」行和最下面的「请求文档」；D 侧两个组标题下各加一行合计「第一步合计」「第二步起 · 每步合计」；「命中率」保留 2 位小数；行标题「最慢请求 · 排序依据：…」改为「最慢请求」。
- P 侧 start_load_kv 拆为 submit 和 wait_for_transfer 两段分别取值（段定义 `segments.json` 和采集进程），二者之和为 start_load_kv。
- 集群侧脚本新增 `update-segments`：只更新段定义和采集进程，不停机。
- 功能测试和检查脚本直接连接，不经宿主机的 HTTP 代理。
- 没有改表的固定列；接口二主版本不变。

## 4. 部署与更新

| 场景 | 操作单 |
|---|---|
| glm53-0、glm53-1、glm53-2 以新建容器方式上线 v4.3（含卸载 glm53-1 的旧面板二） | `v4.3/site/glm53_面板二v4.3上线操作单.zh-CN.md` |
| glm53-0、glm53-1、glm53-2 已上线看板的标题修改 | `v4.3/site/glm53_面板二v4.3看板标题修改操作单.zh-CN.md` |
| dsv41-flash-1 … 5 的监控机侧配置（ClickHouse 与数据源） | `v4.3/site/dsv41_面板二v4.3监控端配置操作单.zh-CN.md` |
| 上线之前核对环境：各机器与容器的 `/data/pd-diag-new`、启动文件，监控机的项目、端口和容器名 | `v4.3/env-probe/使用说明.zh-CN.md` |
| 部署前核对网络连通和代理设置 | `v4.3/link-probe/使用说明.zh-CN.md` |
| 上线之前提前核对集群侧补丁（vLLM、vllm-ascend、Mooncake） | `v4.3/patch-precheck/使用说明.zh-CN.md` |
| 不能经 SSH 登录各机器时，在每台机器上本机执行环境探测和补丁提前检查 | `v4.3/local-check/使用说明.zh-CN.md` |
| 在监控机上批量执行 glm53-1、glm53-2 各机器的命令 | `v4.3/batch/使用说明.zh-CN.md` |
| test-glm53 由未打补丁的容器安装 v4.3 | `v4.3/site/test-glm53_面板二v4.3线下测试操作单.zh-CN.md` |
| P 侧 wait_for_transfer 为空时的逐层核对 | `v4.3/functest/P侧读取段核对使用说明.zh-CN.md` |
| test-glm53 全新部署 v4.2.1 | `v4.2/site/test-glm53_面板二部署操作单.zh-CN.md` |
| test-glm53 由 v4.2 更新到 v4.2.1 | `v4.2/site/test-glm53_面板二v4.2到v4.2.1增量更新操作单.zh-CN.md` |
| test-glm53 由 v4.2.1 更新到 v4.2.3 | `v4.2/site/test-glm53_面板二v4.2.1到v4.2.3增量更新操作单.zh-CN.md` |
| v4.2.x 部署或更新后的功能测试 | `v4.2/functest/test-glm53_面板二功能测试说明.zh-CN.md` |

v4.3 各操作单中的「材料」按下表对应到本仓库的文件；发布包由第 2 节生成。

| 操作单中的材料 | 本仓库中的位置（`v4.3/` 下） |
|---|---|
| `监控机/panel2_check.py`、`panel2_check.py` | `monitor/panel2_check.py` |
| `监控机/vllm-panel2/`、`监控机/rollback/` | `monitor/vllm-panel2/`、`monitor/rollback-vllm-panel2/` |
| `vllm-test-panel2/`、`rollback/`（线下测试操作单） | `monitor/vllm-test-panel2/`、`monitor/rollback/` |
| `panel2_functest.py`、`panel2_pload_check.py`、`panel2_scene_check.py` | `functest/` |
| `panel2_link_probe.py` | `link-probe/` |
| `old_panel2_cleanup.py` | `site/old_panel2_cleanup.py` |
| `面板二-dsv41-v4.3-监控端/`（监控端配置操作单） | `dsv41-monitor/`；操作单本身在 `site/` |
| `环境探测/`、`批量工具/`、`补丁提前检查/`、`本机检查/` | `env-probe/`、`batch/`、`patch-precheck/`、`local-check/` |

## 5. 附：v4.0-extra 的说明（已被 v4.2 取代）

本节的 `bin/clickhouse_up.sh` 属于 v4.0-extra，v4.3 不使用：v4.3 的建库、建账号与建表见第 1.1 节。`v4.3/` 下 `users.sql` 和各集群目录 `initdb/02-users.sql` 的注释中提到的 `bin/clickhouse_up.sh` 也是这个脚本；这些文件已随部署材料放到现场，注释保持原样。

本目录是面板二装在监控机上的部分：入库进程、ClickHouse 的建表与账号、看板生成、告警规则和各项命令。集群侧的过滤器、采集进程和 proxy 补丁不在本仓库。入库进程只经接口一（`../interface/`）读取数据。

### 5.1 组成与数据路径

诊断记录的传输路径：

```
vLLM 实例（P、D）的过滤器 → 实例缓冲区 ─┐
                                        ├→ 采集进程 → 写出队列 → 入库进程 → ClickHouse → Grafana 看板
proxy 的诊断记录 → proxy 缓冲区 ────────┘     （proxy 机器）              （监控机）
```

| 部件 | 运行位置 | 所在目录 | 作用 |
|---|---|---|---|
| 过滤器与实例缓冲区 | 每个 vLLM 实例 | 集群侧，不在本仓库 | 从 vLLM 日志中取出诊断记录，留在实例内存中的缓冲区里 |
| 采集进程 `pd_fetcher.py` | proxy 机器上的 proxy 容器 | 集群侧，不在本仓库 | 读取各实例和 proxy 的记录，把每个请求的记录合并成一份请求文档，每分钟写一份状态文档，按序号写进写出队列；经接口一（`pd_diag/v1`，端口 9300）提供。本地开发用 `../interface/mock_fetcher.py` 代替 |
| 写出队列 | proxy 机器 `/data/pd-diag/fetcher/spool/` | — | 采集进程写出的文档，合计至多 2 GiB（缺省）；入库进程停止期间文档留在这里 |
| 入库进程 `pd_ingest.py` | 监控机，每个集群一个 | `ingest/` | 经接口一按序号读取文档，写进 ClickHouse；状态端口供 Prometheus 抓取 |
| ClickHouse | 监控机，每个集群一个容器 | `clickhouse/` | 库 `vllm_pd`，表结构即接口二（`pd_diag_db/v1`） |
| 看板生成器 `generate.py` | 监控机 | `scripts/` | 按库中的段定义 `segment_def` 生成看板，导入现有 Grafana |
| 告警规则 | 本集群的 Prometheus | `prometheus/` | 入库进程状态端口的 4 条规则（第 5.5 节） |

两个接口，入库进程与看板只按规范工作：

| 接口 | 提供方 → 调用方 | 规范所在目录 | 谁改 |
|---|---|---|---|
| 接口一 `pd_diag/v1`：采集接口 | 采集进程 → 入库进程 | `../interface/pd_diag_v1/` | role1；本目录只读 |
| 接口二 `pd_diag_db/v1`：数据库接口 | ClickHouse 侧 → 看板与诊断工具 | `interface/pd_diag_db_v1/` | role3 |

段的增减只经接口一的段定义接口（`GET /pd_diag/v1/contract`）到达：入库进程把段定义写进 `segment_def`，看板生成器按 `segment_def` 生成看板。看板不自行加段，也不由其他数据推断段。

### 5.2 目录

| 目录或文件 | 内容 |
|---|---|
| `bin/` | 各项操作的命令（第 5.4 节），在集群目录中执行 |
| `ingest/pd_ingest.py` | 入库进程 |
| `clickhouse/` | 建表语句 `schema.sql`、账号 `users.sql`、ClickHouse 的配置片段 `config.d/` |
| `grafana/` | 看板的样式与会话面板定义 |
| `prometheus/pd-ingest-rules.yml` | 告警规则 |
| `scripts/` | 看板生成器、检查和诊断脚本（Python 3 标准库） |
| `interface/pd_diag_db_v1/` | 接口二的规范、建表语句副本和 `SHA256SUMS` |
| `docs/诊断工具说明.zh-CN.md` | 诊断工具的说明 |
| `VERSION` | 版本号 |

本目录不含集群侧的文件：节点文件（过滤器、日志配置）、`segments.json` 与各模型组的段定义、真实日志样本、日志格式检查工具 `tools/check_pd_diag_format.py`。诊断工具中用到它们的检查项（`bin/diag.sh log` 的格式校验和与已知样本的比较）报「不适用」。

### 5.3 配置文件

每个集群在监控机上有一个集群目录（`<总目录>/vllm-pd-grafana-panel2/<部署名>/`），其中三份文件由 `bin/panel2_cluster.sh add` 一次写出，容器名、端口和 UID 都写成具体值，运行时不再由部署名推导。

#### 5.3.1 `ingest.json`（入库进程）

| 字段 | 缺省 | 含义 |
|---|---|---|
| `interface` | `pd_diag/v1` | 入库进程依赖的接口一的名称和主版本，随软件发布写好 |
| `fetcher_url` | 必填 | 采集进程的地址 `http://<proxy 机器>:<listen_port>`，例如 `http://10.1.0.20:9300` |
| `poll_seconds` | 5 | 单次读取未达到上限时的等待时长（秒） |
| `max_bytes` | 4194304 | 单次读取的字节数上限 |

#### 5.3.2 `clickhouse.env`（ClickHouse 侧）

| 项 | 含义 |
|---|---|
| `CLICKHOUSE_CONTAINER`、`CLICKHOUSE_IMAGE`、`CLICKHOUSE_ADDR`、`CLICKHOUSE_HTTP_PORT` | 容器名、镜像、地址（容器名或 IPv4 地址）和映射到本机的 HTTP 端口 |
| `CLICKHOUSE_DATA_DIR`、`CLICKHOUSE_MIN_DISK_GB` | 数据目录（空则为 Docker 卷）、启动前要求的最小可用空间 |
| `DOCKER_NETWORK` | 与 Grafana 共用的容器网络 |
| `CH_ADMIN_PASSWORD`、`CH_WRITER_PASSWORD`、`CH_READER_PASSWORD` | 管理账号、入库进程的写入账号 `vllm_writer`、看板的只读账号 `vllm_reader` 的密码，安装时随机生成 |
| `SUMMARY_TTL_DAYS` | 文档保留天数，缺省 30 |
| `INGEST_STATUS_PORT` | 入库进程的状态端口（`/metrics`、`/status`） |
| `MONITOR_HOST` | 监控机地址，Prometheus 按它抓取状态端口 |
| `PROMETHEUS_URL`、`PROMETHEUS_CONTAINER`、`PROMETHEUS_YML`、`PROMETHEUS_MARK` | 本集群的 Prometheus，以及在 `prometheus.yml` 中标记本集群抓取任务的标记 |
| `INGEST_JOB`、`RULES_FILE`、`RULES_GROUP` | 抓取任务名、告警规则文件（Prometheus 容器内的路径）、规则组名 |
| `ALERT_STALE_SECONDS` | 「最近文档超过阈值」的阈值，缺省 120 秒 |

#### 5.3.3 `grafana.env`（面板端）

| 项 | 含义 |
|---|---|
| `DB_INTERFACE` | 看板依赖的接口二的名称和主版本 `pd_diag_db/v1`，随软件发布写好 |
| `CLICKHOUSE_ADDR`、`CLICKHOUSE_HTTP_PORT`、`CH_READER_PASSWORD` | Grafana 连接 ClickHouse 的地址、端口和只读账号的密码 |
| `GRAFANA_URL`、`GRAFANA_USER`、`GRAFANA_PASSWORD`、`GRAFANA_CONTAINER` | 现有 Grafana 的地址、管理账号和容器名 |
| `GRAFANA_DS_UID`、`GRAFANA_DS_NAME`、`GRAFANA_BOARD_UID`、`GRAFANA_BOARD_TITLE` | 数据源和看板的 UID、名称 |
| `MODEL_GROUP` | 模型组，决定看板分在哪个文件夹 |
| `PANEL1_P_UID`、`PANEL1_D_UID` | 面板一 P、D 看板的 UID，供看板间跳转 |
| `STALE_RED_SECONDS` | 状态面板「最近文档距今秒数」显示为红色的阈值，缺省 60 秒 |
| `BOARD_HAS_VALUE` | 为 1 时分布表显示「有值 / 请求」列 |

### 5.4 命令

在集群目录中执行。

| 命令 | 作用 | 修改者 |
|---|---|---|
| `bin/panel2_cluster.sh add <部署名> --model-group <组> [--fetcher-url …]` | 新装一个集群：写三份配置文件，启动 ClickHouse 并建表，装 Grafana 插件，加抓取任务和告警规则，启动入库进程，取得段定义后导入看板。某一步失败时改好后重跑同一条命令，已完成的步骤不重复执行 | role1 |
| `bin/panel2_cluster.sh remove <部署名> [--backup <目录>]` | 删除该集群及其数据和目录 | role1 |
| `bin/panel2_cluster.sh list`、`check <部署名>`、`quality <部署名>` | 已登记的集群；升级安全检查（只读）；数据准确性检查（不作为升级的条件） | role1 |
| `bin/clickhouse_up.sh` | 启动 ClickHouse，创建账号、表、版本表和视图；可重复执行 | role3 |
| `bin/ingest.sh start｜stop｜restart｜status` | 入库进程；退出后 5 秒自动重启，日志在 `logs/ingest.log` | role3 |
| `bin/grafana_plugin.sh`、`bin/grafana_board.sh` | 离线安装 ClickHouse 插件；按 `segment_def` 生成并导入数据源和看板 | role1（`grafana_plugin.sh`）；role3（`grafana_board.sh`） |
| `bin/prometheus_job.sh` | 向本集群的 Prometheus 加入抓取任务和 4 条告警规则；内容不变时不写入、不重新加载 | role1 |
| `bin/check_cpu.sh` | 监控机预检：CPU 特性与 ClickHouse 试运行、内存、Grafana 与 Prometheus 容器 | role1 |
| `bin/verify.sh`、`bin/postdeploy_check.sh`、`bin/coverage.sh` | 整条链路的检查；部署后文档的检查；各段在最近请求中有值的比例 | role3 |
| `bin/diag.sh <子命令>` | 诊断工具（只读，`pair` 除外），说明见 `docs/诊断工具说明.zh-CN.md` | role3 |
| `bin/clear_data.sh --yes [--all]` | 清空请求文档（`--all` 连同状态文档），保留表、段定义和看板 | role3 |
| `bin/monitor_down.sh [--purge]` | 从监控机移除本集群的面板二，缺省保留数据 | role1 |
| `bin/migrate_deploy_env.sh split｜retire-old｜drop-old-tables` | 由上一版迁移：拆分 `deploy.env`；停止上一版的拉取程序并删除 Vector 容器；删除上一版的 9 个表和视图 | role1 |
| `bin/has_value.sh show｜hide｜state` | 分布表「有值 / 请求」列的显示设置 | role3 |
| `bin/make_pack.sh <输出文件.tar.gz>` | 由本目录出部署包：复制一份（不含三份配置文件和 `generated/`、`run/`、`logs/`），在副本中写出 `SHA256SUMS` 后打包；本目录不变。安装后 `panel2_cluster.sh check` 按这份 `SHA256SUMS` 核对集群目录的文件 | role1 |

采集进程一侧的检查用 `../interface/fetcher_check.py --url http://<proxy 机器>:9300`（只读，只调用状态接口）。

### 5.5 告警规则

由入库进程的状态端口提供，`bin/prometheus_job.sh` 加入本集群的 Prometheus：规则文件经 `docker cp` 写到 Prometheus 容器内 `RULES_FILE` 的路径（容器的数据目录 `/prometheus`），再在 `prometheus.yml` 中加 `rule_files` 和抓取任务的标记段并重新加载。

| 规则 | 触发条件 | 通常的原因 |
|---|---|---|
| 入库进程停止 | 状态端口无法抓取 | 入库进程停止；期间文档留在写出队列中 |
| 最近文档超过阈值 | 最近一份文档距今超过 `ALERT_STALE_SECONDS` | 采集进程停止。状态文档也计入，采集进程每分钟写一份，所以集群没有流量时不触发 |
| 无法连接采集进程 | 入库进程连续连接失败 | 网络中断或采集进程停止 |
| 写出队列丢弃文档 | `fetcher` 状态文档的 `log_dropped` 增加 | 入库进程停止的时间超过写出队列可容纳的时长 |

### 5.6 文档的写出与计数

- 一个请求一份请求文档，`closed` 表示写出的原因：`complete`（各方记录齐全）、`no_proxy`（没有 proxy 记录，端到端时延从实例起算）、`incomplete`（记录不全且空闲超时）、`evicted`（尚未写出的请求超过上限）。
- 被 P 的前端拒绝的请求没有带请求号的记录，不产生文档，计入采集进程的 `no_api_dropped`。
- 写出后到达的迟到记录使这份文档重新写出，`doc_version` 加 1；查询用 `FINAL` 取最大的版本。
- 判为 `complete`、`no_proxy` 的第一份 `doc_version` 为 1，判为 `incomplete`、`evicted` 的第一份为 0。采集进程重启后由迟到的记录建出的不完整文档版本为 0，不会取代此前写出的完整文档。
- 没有 proxy 的记录是正常情况：proxy 的段为空，`client_request_id` 为空，端到端时延从实例起算；检查脚本和告警规则不把它当作异常。
- 状态文档每分钟一份，`scope` 为 `instance`（每个实例）、`proxy`（每个 proxy worker）或 `fetcher`；计数从进程启动起累计。
- 应为 0 的计数：实例缓冲区未读出即被覆盖的 `ring_overwritten_lines`、proxy 的 `buffer_overwritten`、`late_dropped`、`log_dropped`，以及入库进程的序号跳号 `ingest_gap`。

### 5.7 由上一版迁移

由上一版（拉取程序与 Vector）迁移、回退的现场步骤由 role1 执行，不在本仓库；迁移只用打过标记 `panel2-v4-online-<VERSION>` 的版本。监控机上的三条迁移命令：

| 命令 | 作用 |
|---|---|
| `bin/migrate_deploy_env.sh split <集群目录> [--fetcher-url …]` | 由 `deploy.env` 写出三份新配置文件，`deploy.env` 另存为 `deploy.env.before-t62`，原有脚本和 `inventory.json` 打包为 `pack-before-t62.tar.gz`；不启动、不停止任何进程 |
| `bin/migrate_deploy_env.sh retire-old <集群目录>` | 停止上一版的拉取程序，删除 Vector 容器和上一版的告警规则文件；ClickHouse、旧表、看板和数据源保留，随后由 `panel2_cluster.sh add` 替换看板、数据源和抓取任务 |
| `bin/migrate_deploy_env.sh drop-old-tables <集群目录> --yes` | 删除上一版的 9 个表和视图及其数据，不可恢复 |

执行 `drop-old-tables` 之前回退时旧表仍在，历史数据可查询。

### 5.8 接口的核对

- 入库进程启动时调用接口一的状态接口，接口主版本不支持或集群名与库中已有数据不同时不读取文档，原因写在 `/status` 的 `blocked` 和日志中。
- 遇到不认识的文档 `schema` 时，之前的文档照常写入，游标停在这份文档，原因同上。
- 看板生成器先读版本表 `db_interface`，与 `grafana.env` 的 `DB_INTERFACE` 不符时不生成看板、不改动已有看板。
- 接口一的变更规则见 `../interface/pd_diag_v1/接口一_采集接口规范.zh-CN.md` 第 5 节。

### 5.9 已知问题与限制

- **监控机重启后入库进程不会自动启动。** `bin/ingest.sh start` 用 `nohup` 起一个循环，入库进程退出后 5 秒由循环重启；但监控机重启或这个循环本身被结束后，没有任何机制再启动它，需要在集群目录执行 `bin/ingest.sh start`。期间文档留在写出队列中，启动后从库中的最大序号接着读取。
- **集群没有流量时，状态面板「最近文档距今秒数」变红。** 这个数字取请求文档表 `request_doc` 中最新一份文档的时间，超过 `STALE_RED_SECONDS`（缺省 60 秒）显示为红色。没有流量时没有新的请求文档，数字持续增长并变红，并不表示采集或入库中断。数据链路是否在工作，以状态文档表 `status_doc` 中 `scope = 'fetcher'` 的最新时间为准（采集进程每分钟写一份）。告警「最近文档超过阈值」同时计入状态文档，不受影响。
- **`migrate_deploy_env.sh split` 删除集群目录中的 `inventory.json`。** 原文件打包在 `pack-before-t62.tar.gz` 中。此后仍读取集群目录中 `inventory.json` 的脚本（例如 `scripts/uninstall_old.py`）会因找不到文件而失败；需要时用 `tar -xzf pack-before-t62.tar.gz -C <集群目录> inventory.json` 取回。
- **修改固定列没有迁移路径。** `request_doc`、`status_doc` 的固定列（段列以外的列）由 `clickhouse/schema.sql` 的 `CREATE TABLE IF NOT EXISTS` 建立；`pd_ingest.py init` 和 `bin/clickhouse_up.sh` 对已有的表只调整保留天数，不改列。入库进程只为新段加列。新增、删除、改名固定列或改变列的类型后，已有集群的表不会随之改变，需要另写 `ALTER TABLE` 语句并在升级时执行；删除、改名和改类型还要按接口二规范第 4 节把版本表的 `major` 加 1，与看板在同一次升级中完成。
- 接口一不做身份认证、不限制来源地址。
- 一台机器只登记给一个集群，这一点不由任何机制保证，由集群清单的填写者保证。
- 采集进程只在 proxy 容器中手动启动，没有自动重启；停止时由告警「无法连接采集进程」和「最近文档超过阈值」发现。

### 5.10 ClickHouse 放在另一台机器上

ClickHouse 缺省与 Grafana 在同一台监控机上。监控机的 CPU 或内存不满足预检时，可放在另一台机器上：

1. 把本目录和该架构的离线镜像拷到那台机器，`docker load` 镜像。
2. 集群目录的 `clickhouse.env` 和 `grafana.env` 中，`CLICKHOUSE_ADDR` 都写那台机器的 IPv4 地址，`CLICKHOUSE_HTTP_PORT` 写它映射出的端口。
3. 在那台机器上执行 `docker network create <DOCKER_NETWORK>` 和 `bin/clickhouse_up.sh`。
4. 其余步骤仍在监控机上执行；监控机须能访问那台机器的 `CLICKHOUSE_HTTP_PORT`，入库进程仍在监控机上运行。
