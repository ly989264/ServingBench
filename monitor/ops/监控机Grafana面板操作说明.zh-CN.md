# 监控机 Grafana 面板操作说明

## 总览

**适用范围。** 本说明用于面板整理完成后的内网监控机：全部面板在宿主机的 `/data/grafana/panels/` 下，按项目组织，共用一个由 compose 管理的 Grafana（容器 `vllm-pd-grafana`）。目录、项目和端口段的现状见仓库中的 `site/内网现状.md`。

**操作一览。** 所有操作都只在监控机上进行（面板二增加集群另需在集群各机器上安装，见第 6 节）；除第 26 节重启 Grafana 外，都不重启 Grafana。第 7 节、第 15–18 节已按面板二 v4.3 的 `compose.yaml` 在实验室中复核，第 22–30 节的命令也在实验室中实测；实测环境与未实测的部分见附录。

| 节 | 操作 | 机器 | 对服务的影响 |
|---|---|---|---|
| 1 | 准备：放置检查脚本（只做一次） | 监控机 | 无 |
| 2 | 面板一：增加集群 | 监控机 | 无；新集群的看板在第 11 步后出现 |
| 3 | 面板一：修改抓取目标 | 监控机 | 该集群的 Prometheus 重新读取配置，不停止抓取 |
| 4 | 面板一：看板版本升级 | 监控机 | 该项目全部集群的看板约 10 秒内换成新版本；Prometheus 重新读取配置，不停止抓取 |
| 5 | 面板一：删除集群 | 监控机 | 该集群的看板、数据源和 Prometheus 删除；其他集群不受影响 |
| 6 | 面板二：增加集群 | 集群各机器、监控机 | 见所引用的部署操作单 |
| 7 | 面板二：删除集群 | 监控机 | 该集群的看板、数据源、ClickHouse 和入库进程删除；其他集群不受影响 |
| 8 | 自定义看板：新建看板目录 | 监控机 | 无 |
| 9 | 自定义看板：增加或修改看板 | 监控机 | 只有该看板，约 10 秒后生效 |
| 10 | 自定义看板：删除看板 | 监控机 | 只有该看板 |
| 11 | 自定义看板：删除看板目录 | 监控机 | 该目录中的全部看板删除 |
| 12 | 文件夹：增加、改名或移动 | 监控机 | 只有涉及的文件夹；其中看板的网址不变 |
| 13 | 文件夹：删除 | 监控机、Grafana 网页 | 只有该文件夹（必须为空） |
| 14 | 面板一：glm53-1 的 Prometheus 改为读取项目目录 | 监控机 | glm53-1 的 Prometheus 重建，约 10 秒没有抓取，看板上留一段空白；其他集群不受影响 |
| 15 | 面板二 ClickHouse：修改内存上限 | 监控机 | 无；约 10 秒后生效，不重启 |
| 16 | 面板二 ClickHouse：修改保留天数 | 监控机 | 入库进程重启，数秒；两张表在后台重算一次保留期，缩短时超出的数据删除 |
| 17 | 面板二 ClickHouse：更换口令 | 监控机 | 入库进程重启，数秒；管理员口令另需重建 ClickHouse，约 11 秒不可查询；只读口令在 Grafana 重新读取之前该集群看板查询失败，数秒 |
| 18 | 面板二 ClickHouse：修改主机端口 | 监控机 | ClickHouse 重建，约 11 秒不可查询，入库进程自动重试 |
| 19 | Grafana 数据源：增加 | 监控机 | 无 |
| 20 | Grafana 数据源：修改 | 监控机 | 只有该数据源 |
| 21 | Grafana 数据源：删除 | 监控机 | 只有该数据源（须没有看板引用） |
| 22 | 日常检查：检查脚本的选用；入库进程状态、建表任务结果、表结构 | 监控机 | 无（只读） |
| 23 | 查看容器状态与日志（ClickHouse、建表任务、入库进程、Prometheus、Grafana） | 监控机 | 无（只读） |
| 24 | 磁盘占用与数据量 | 监控机 | 无（只读） |
| 25 | 以只读方式查询面板二 ClickHouse | 监控机 | 无（只读） |
| 26 | 重启容器 | 监控机 | 见该节的影响表；重启 Grafana 时全部看板不可用 |
| 27 | 监控机重启后的核对 | 监控机 | 无（只读） |
| 28 | 面板一 Prometheus：修改保留时间 | 监控机 | 该集群的 Prometheus 重新读取配置，不停止抓取；缩短时超出的数据删除 |
| 29 | Grafana：导出看板、数据源和文件夹 | 监控机 | 无（只读） |
| 30 | Grafana：更换管理员口令 | 监控机 | 第 4、5 步之间 `tools/` 中的脚本认证失败；看板不受影响 |

**组成。**

| 名称 | 作用 |
|---|---|
| `tools/` | 宿主机 `/data/grafana/panels/tools/` 中的共用脚本，面板整理时已放好：`panel1_render.py`（按项目 `.env` 中的版本生成面板一各集群的抓取配置、看板和项目的两个预置文件）、`grafana_reload.py`（让 Grafana 重新读取数据源和看板提供者两类预置文件，不重启 Grafana）、`grafana_folders.py`（按 `grafana/folders.yaml` 建立文件夹、改正名称和上级，不删除文件夹）、`port_check.py`（只读检查端口和各项目端口段的余量） |
| 检查脚本 `panels_check.py` | 本说明附带的只读检查脚本，第 1 节放到 `tools/` 中。子命令见第 1 节；每项打印一行「通过」或「不通过：原因」，最后一行为 `RESULT: OK` 或 `RESULT: FAIL` |
| 口令更换脚本 `panel2_password.py` | 本说明附带，第 1 节放到 `tools/` 中，第 17 节使用：更换面板二一个集群的 ClickHouse 口令并同步全部副本，或按备份还原；口令不在命令行和屏幕上出现 |
| 面板二集群目录 `projects/<面板二项目>/clusters/<集群>/` | `clickhouse.env`（ClickHouse 的地址、端口、三个口令、保留天数，入库进程和建表任务读取）、`grafana.env`（生成看板任务读取）、`clickhouse/`（ClickHouse 的配置目录 `config.d/`、首次启动执行的 `initdb/`、容器环境 `server.env`）、`ingest.json`、`boards/` |
| 文件夹布局 `grafana/folders.yaml` | 全部 Grafana 文件夹的 UID、名称和上级 |
| 项目目录 `projects/<项目>/` | `compose.yaml`（本项目的容器）、`.env`（版本、镜像、端口段）、`grafana/dashboards.yaml`（看板提供者：看板目录与文件夹的对应关系）、`grafana/datasources.yaml`（数据源） |
| 面板一集群目录 `projects/<项目>/clusters/<集群>/` | `cluster.env`（该集群在 Grafana 中的名称和 UID）、`inventory.json`（机器清单）；`prometheus/prometheus.yml` 和 `boards/` 中的两张看板由 `panel1_render.py` 生成，不手改 |
| 备份目录 `backup/<操作>-<名称>/` | 每次操作前把要改的文件复制到这里；回退时从这里复制回去 |

**占位符。** 下表之外的名称和路径都已写好。

| 占位符 | 含义 | 取值 |
|---|---|---|
| `<项目>` | 面板一的项目 | 线上集群为 `vllm-panel1`，测试集群为 `vllm-test-panel1` |
| `<集群>` | 集群名，小写字母、数字和 `-` | 例如 `glm53-3`；看板 UID `<项目>-prefill-<集群>` 不超过 40 个字符 |
| `<面板二项目>` | 面板二的项目 | `vllm-panel2` 或 `vllm-test-panel2` |
| `<型号文件夹 UID>` | 集群所属型号的顶层文件夹，例如 `GLM-5.3` | `grafana/folders.yaml` 中该文件夹一行的 `uid` |
| `<基址>` | 新集群在项目端口段中的基址 | 第 2 节第 2 步 `port_check.py` 输出中该项目的「第一个空闲基址」 |
| `<端口>` | 面板一 Prometheus 的主机端口 | `<基址>` 加 2 |
| `<底本集群>` | 同一项目中机器组成与新集群相同的已有集群 | 例如 `glm53-0` |
| `<版本>` | 面板一新版本号 | 例如 `v1.3` |
| `<目录名>` | 自定义看板目录名，小写字母、数字和 `-` | 例如 `pypto-test` |
| `<文件夹 UID>`、`<文件夹名称>` | 自定义看板或文件夹调整中的文件夹 | UID 只用字母、数字、`-`、`_`，不超过 40 个字符 |
| `<看板 UID>`、`<看板文件>` | 自定义看板的 UID（文件中的 `uid`）和文件名 | 例如 `pypto-test-service`、`pypto-service.json` |
| `<字节数>` | 面板二 ClickHouse 的内存上限，以字节计 | MiB 数乘以 1048576，见第 15 节第 2 步 |
| `<天数>` | 面板二的保留天数 | 正整数，例如 `14` |
| `<账号>` | 面板二 ClickHouse 的账号 | `admin`（管理员）、`writer`（写入）、`reader`（只读） |
| `<状态端口>` | 面板二入库进程的状态端口 | 集群目录 `clickhouse.env` 的 `INGEST_STATUS_PORT`，为该集群的端口基址加 1 |
| `<compose 文件>`、`<服务>` | 第 23、26、27 节中的容器 | 按第 23 节开头的表取值 |
| `<备份目录>` | 第 17 节口令更换脚本建立的备份目录 | 该脚本输出中「已备份：」一行的目录 |
| `<原端口>`、`<新端口>` | 面板二 ClickHouse 的主机端口 | 原端口见集群目录 `clickhouse.env` 的 `CLICKHOUSE_HTTP_PORT`；新端口取第 18 节第 1 步的空闲端口 |
| `<数据源名称>`、`<数据源 UID>` | 自定义看板使用的 Grafana 数据源 | 名称和 UID 都不与已有的重复；UID 只用字母、数字、`-`、`_`，不超过 40 个字符，不以 `vllm-pd-`、`prometheus-` 和五个项目名开头 |
| `<地址>`、`<端口>`、`<账号名>`、`<口令>`、`<数据库>` | 第 19 节新数据源的连接参数 | 按数据源提供方给出的值；示例地址只用 10.1.x.x |

**执行位置与命令的写法。** 除第 13 节第 4 步在 Grafana 网页上操作外，所有命令都在监控机的宿主机上以 root 执行（第 16 节的建表任务由 `docker compose run` 在宿主机上启动；第 24、25 节的 ClickHouse 查询和第 30 节的 Grafana 命令行工具经 `docker compose exec` 在宿主机上启动，在容器内执行）。每个代码块是一条命令，按顺序逐条复制执行；写有占位符的命令，先把占位符换成实际值。需要编辑文件的步骤用 `vi` 打开文件，按该步给出的内容修改后保存。检查都由脚本完成，只看最后一行：`RESULT: OK` 即通过；不是时停止，带回以「不通过」开头的各行。其他命令报错时同样停止，带回报错。

---

## 第 1 节　准备：放置检查脚本

只做一次。以后各节都用这个脚本检查。

### 第 1 步：放置检查脚本（宿主机）

**做什么。** 把 ServingBench 仓库目录 `monitor/ops/` 中的检查脚本放到监控机：

| 文件 | 机器 | 完整路径 |
|---|---|---|
| `panels_check.py` | 监控机（宿主机） | `/data/grafana/panels/tools/panels_check.py` |
| `panel2_password.py` | 监控机（宿主机） | `/data/grafana/panels/tools/panel2_password.py` |

`tools/` 目录在面板整理时已建立。按现场惯例拷入后，把属主改为 root（拷入方式可能保留原机器上的属主，`panels_probe.py` 会把它列为不通过）：

```bash
chown root:root /data/grafana/panels/tools/panels_check.py /data/grafana/panels/tools/panel2_password.py
```

核对校验值，应与仓库中 `SHA256SUMS` 的两行相同：

```bash
sha256sum /data/grafana/panels/tools/panels_check.py /data/grafana/panels/tools/panel2_password.py
```

**回退。** 删除这两个文件：

```bash
rm /data/grafana/panels/tools/panels_check.py /data/grafana/panels/tools/panel2_password.py
```

### 第 2 步：试运行（宿主机）

**做什么。** 用 `folders` 子命令核对文件夹布局，确认脚本能读取 Grafana 的账号文件 `/root/.vllm-pd-grafana.env`。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folders
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

**子命令。**

| 子命令 | 用于 |
|---|---|
| `folders` | 文件夹布局与 Grafana 一致，各提供者和 `cluster.env` 引用的文件夹都在 `folders.yaml` 中 |
| `folder-empty <文件夹 UID>` | 删除文件夹之前：其中没有看板和下级文件夹，没有被引用 |
| `panel1-new <项目> <集群>` | 面板一加集群：启动前核对 `cluster.env`、`inventory.json`、`compose.yaml` 和端口 |
| `panel1 <项目> [<集群>]` | 面板一：生成文件与发布目录一致；看板、数据源和 Prometheus 正常 |
| `panel1-mount <项目> <集群>` | glm53-1 改挂载前后：运行中的 Prometheus 读哪个目录；面板二标记段一致；告警规则已加载 |
| `panel1-removed <项目> <集群>` | 面板一删集群之后：容器、看板、数据源和提供者都已删除 |
| `panel2-removed <面板二项目> <集群>` | 面板二删集群之后：容器、看板、数据源和提供者都已删除 |
| `panel2-datadir <面板二项目> <集群>` | 删除面板二数据目录之前：目录已改名保留，没有容器挂载它；列出文件数和大小 |
| `panel2-ch <面板二项目> <集群>` | 面板二 ClickHouse：容器与主机端口、内存上限、保留天数、口令副本与登录、入库进程、Grafana 数据源 |
| `panel2-passwords <面板二项目> <集群>` | 面板二：五个文件中的口令副本一致（只比较摘要），运行中的容器与文件一致，三个账号能登录 |
| `datasource <项目> <数据源 UID>` | Grafana 数据源：文件中的定义唯一，Grafana 中为预置且与文件一致，连接测试通过 |
| `datasource-unused <数据源 UID>` | 删除数据源之前：Grafana 中没有看板引用它 |
| `datasource-removed <项目> <数据源 UID>` | 删除数据源之后：文件中已删除，Grafana 中已没有 |
| `boards <看板目录>` | 自定义看板：文件合法、UID 不重复，Grafana 中为预置看板且在提供者的文件夹中 |
| `board-removed <看板 UID>` | 自定义看板删除之后：Grafana 和各看板目录中都没有这个 UID |

---

## 第 2 节　面板一：增加集群

为新集群建一个 Prometheus、Prefill 和 Decode 两张看板、一个数据源，看板放在 `<型号文件夹>/<集群>` 文件夹中。

### 第 1 步：建备份目录（宿主机）

**做什么。** 本节不从仓库放置文件，在监控机上新建或修改以下文件：

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 文件夹布局 | 监控机（宿主机） | `/data/grafana/panels/grafana/folders.yaml` | 加一个文件夹 |
| 集群名称与 UID | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/clusters/<集群>/cluster.env` | 新建 |
| 机器清单 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json` | 新建 |
| 项目的容器定义 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/compose.yaml` | 加一个服务和一个数据卷 |

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/panel1-add-<集群>
```

**回退。** 删除备份目录：

```bash
rm -rf /data/grafana/panels/backup/panel1-add-<集群>
```

### 第 2 步：选定端口（宿主机）

**做什么。** 查看各项目端口段的余量。在输出的「新集群端口段」部分找到 `<项目>` 一行，其中的「第一个空闲基址」即 `<基址>`，`<端口>` 为 `<基址>` 加 2。例如基址 18200，端口 18202。

```bash
python3 /data/grafana/panels/tools/port_check.py
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

### 第 3 步：备份要修改的文件（宿主机）

```bash
cp -p /data/grafana/panels/grafana/folders.yaml /data/grafana/panels/projects/<项目>/compose.yaml /data/grafana/panels/backup/panel1-add-<集群>/
```

没有输出。

**回退。** 无需回退。

### 第 4 步：加文件夹（宿主机）

**做什么。** 在 `folders.yaml` 末尾加一行：新文件夹 `<集群>`，UID 为 `folder-<集群>`，上级为型号文件夹。先查看型号文件夹的 UID（`title` 为型号名称、没有 `parent` 的一行）：

```bash
cat /data/grafana/panels/grafana/folders.yaml
```

加一行：

```bash
echo '  - {uid: folder-<集群>, title: <集群>, parent: <型号文件夹 UID>}' >> /data/grafana/panels/grafana/folders.yaml
```

在 Grafana 中建立这个文件夹：

```bash
python3 /data/grafana/panels/tools/grafana_folders.py
```

最后一行应为 `RESULT: OK`，其中一行为「已建立：<集群>（folder-<集群>）」。核对：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folders
```

最后一行应为 `RESULT: OK`。

新型号没有型号文件夹时，先按第 12 节加型号文件夹。

**回退。** 恢复 `folders.yaml`，再按第 13 节第 4 步在网页上删除文件夹 `<集群>`：

```bash
cp -p /data/grafana/panels/backup/panel1-add-<集群>/folders.yaml /data/grafana/panels/grafana/folders.yaml
```

### 第 5 步：写 `cluster.env`（宿主机）

建集群目录：

```bash
mkdir -p /data/grafana/panels/projects/<项目>/clusters/<集群>
```

写 `cluster.env`（七行：看板标题括号中的显示名称、文件夹 UID、两张看板的 UID、数据源名称与 UID、Prometheus 容器名）：

```bash
printf 'DISPLAY_NAME=<集群>\nFOLDER_UID=folder-<集群>\nBOARD_UID_P=<项目>-prefill-<集群>\nBOARD_UID_D=<项目>-decode-<集群>\nDATASOURCE_NAME=<项目>-prometheus-<集群>\nDATASOURCE_UID=<项目>-prometheus-<集群>\nPROMETHEUS_CONTAINER=<项目>-prometheus-<集群>\n' > /data/grafana/panels/projects/<项目>/clusters/<集群>/cluster.env
```

没有输出。

**回退。** 删除集群目录：

```bash
rm -rf /data/grafana/panels/projects/<项目>/clusters/<集群>
```

### 第 6 步：写 `inventory.json`（宿主机）

**做什么。** 以 `<底本集群>` 的清单为底本，改成新集群的 P、D 地址列表、Mooncake master 地址等。各字段的含义见发布目录中的说明 `/data/grafana/panels/releases/<项目>/v1.2/README.md` 的「附录 A：清单字段」。

复制底本：

```bash
cp /data/grafana/panels/projects/<项目>/clusters/<底本集群>/inventory.json /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

编辑：

```bash
vi /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

把 `prefill.api_servers`、`decode.api_servers` 改为新集群各实例 API server 的「地址:端口」，例如 `"10.1.2.11:9000"`；`mooncake_master.address` 改为新集群 Mooncake master 的地址；实例的进程数与底本不同时改 `procs_per_instance`。

**回退。** 同第 5 步的回退。

### 第 7 步：在 `compose.yaml` 中加服务（宿主机）

```bash
vi /data/grafana/panels/projects/<项目>/compose.yaml
```

在顶层 `volumes:` 一行之前（`services:` 下最后一个服务之后）加入以下六行，缩进与其他服务相同：

```yaml
  prometheus-<集群>:
    <<: *prometheus
    container_name: <项目>-prometheus-<集群>
    ports: ["<端口>:9090"]
    volumes:
      - ./clusters/<集群>/prometheus:/etc/prometheus:ro
      - <项目>-prometheus-data-<集群>:/prometheus
```

在顶层 `volumes:` 下最后一行之后加入一行：

```yaml
  <项目>-prometheus-data-<集群>: {name: <项目>-prometheus-data-<集群>}
```

**回退。** 恢复 `compose.yaml`：

```bash
cp -p /data/grafana/panels/backup/panel1-add-<集群>/compose.yaml /data/grafana/panels/projects/<项目>/compose.yaml
```

### 第 8 步：启动前核对（宿主机）

**做什么。** 检查脚本核对：`cluster.env` 已填全，文件夹已在 Grafana 中，看板 UID、数据源和容器名与已有的不重复；`inventory.json` 能按当前版本生成抓取配置；`compose.yaml` 中服务的容器名、端口（在端口段中、为基址加 2、未被占用）、挂载和数据卷正确。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1-new <项目> <集群>
```

最后一行应为 `RESULT: OK`。不通过时按提示改正第 5–7 步的文件，再执行本命令。

**回退。** 只读，无需回退。

### 第 9 步：生成抓取配置和看板（宿主机）

**做什么。** 生成新集群的 `prometheus.yml` 和两张看板；项目的两个预置文件随之加入新集群的提供者和数据源。

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --cluster <集群>
```

每个文件一行：新集群的三个文件为「新建」，`grafana/dashboards.yaml`、`grafana/datasources.yaml` 为「改动」，其他集群的文件不出现。最后一行「下一步」中的 `kill -s SIGHUP` 对新集群不需要执行：容器在第 10 步才启动，启动时即读取配置。

**回退。** 执行本节末尾「整节回退」。

### 第 10 步：启动 Prometheus（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml up -d prometheus-<集群>
```

输出数据卷和容器的 `Created`、`Started`。其他容器不变。

**回退。** 执行本节末尾「整节回退」。

### 第 11 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。之后看板和数据源出现在 Grafana 中。

**回退。** 执行本节末尾「整节回退」。

### 第 12 步：核对（宿主机）

**做什么。** 检查脚本核对：生成文件与发布目录一致；两张看板为预置看板，在文件夹 `folder-<集群>` 中；数据源为预置；Prometheus 由 compose 管理、已加载配置，并列出抓取目标数和在线数。Prometheus 刚启动的几秒内抓取目标数可能为 0；在线数取决于集群是否在服务。两者都不判为不通过。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 <项目> <集群>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

### 整节回退（宿主机）

第 9 步以后需要回退时，依次执行。

删除新集群的容器：

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml rm -sf prometheus-<集群>
```

恢复 `compose.yaml`：

```bash
cp -p /data/grafana/panels/backup/panel1-add-<集群>/compose.yaml /data/grafana/panels/projects/<项目>/compose.yaml
```

把集群目录移到备份目录：

```bash
mv /data/grafana/panels/projects/<项目>/clusters/<集群> /data/grafana/panels/backup/panel1-add-<集群>/cluster
```

重新生成项目的两个预置文件（该集群的数据源移到 `deleteDatasources` 下）：

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目>
```

Grafana 重新读取预置文件，看板和数据源随之删除：

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

删除数据卷：

```bash
docker volume rm <项目>-prometheus-data-<集群>
```

最后按第 4 步的回退恢复 `folders.yaml`、删除文件夹。

---

## 第 3 节　面板一：修改抓取目标

集群的机器或端口变化时，改该集群的 `inventory.json`。只影响这一个集群。

glm53-1 在旧面板二卸载之前不适用本节：它的 Prometheus 仍读取整理前目录 `/data/grafana/vllm-pd-grafana-panel1/glm53-1/prometheus/` 中的抓取配置（其中有旧面板二的告警标记段），不读项目目录中生成的文件。

### 第 1 步：建备份目录，备份清单（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 机器清单 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json` | 修改 |

```bash
mkdir -p /data/grafana/panels/backup/panel1-inventory-<集群>
```

```bash
cp -p /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json /data/grafana/panels/backup/panel1-inventory-<集群>/
```

**回退。** 无需回退。

### 第 2 步：修改清单（宿主机）

```bash
vi /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

字段含义见 `/data/grafana/panels/releases/<项目>/<当前版本>/README.md` 的「附录 A：清单字段」；当前版本即项目 `.env` 中的 `PANEL1_VERSION`。

**回退。** 恢复清单：

```bash
cp -p /data/grafana/panels/backup/panel1-inventory-<集群>/inventory.json /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

### 第 3 步：查看差异（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --cluster <集群> --check
```

只有 `prometheus.yml` 一行为「将改动」，并附差异；最后一行为 `RESULT: 将有 1 个文件变化…`。出现其他文件或报错时，回到第 2 步改正。

**回退。** 只读，无需回退。

### 第 4 步：生成抓取配置（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --cluster <集群>
```

`prometheus.yml` 一行为「改动」。

**回退。** 执行第 2 步的回退后，再执行本步和第 5 步。

### 第 5 步：Prometheus 重新读取配置（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml kill -s SIGHUP prometheus-<集群>
```

输出该容器的 `Killed`（只发送信号，容器继续运行）。

**回退。** 同第 4 步的回退。

### 第 6 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 <项目> <集群>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 4 节　面板一：看板版本升级

把一个项目的全部集群换成面板一的新版本。先升级 `vllm-test-panel1`，确认后再升级 `vllm-panel1`。

旧面板二卸载之前，glm53-1 的 Prometheus 读取整理前目录中的抓取配置：新版本对抓取配置的改动不会作用于 glm53-1，看板的改动照常生效。

### 第 1 步：放置部署包（宿主机）

| 文件 | 机器 | 完整路径 |
|---|---|---|
| 面板一新版本部署包 | 监控机（宿主机） | `/data/grafana/panels/offline/vllm-pd-grafana-panel1-<版本>.tar.gz` |
| 部署包的校验文件 | 监控机（宿主机） | `/data/grafana/panels/offline/vllm-pd-grafana-panel1-<版本>.tar.gz.sha256` |

`offline/` 目录已存在。建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/panel1-upgrade-<项目>-<版本>
```

按现场惯例拷入两个文件后，进入 `offline/`：

```bash
cd /data/grafana/panels/offline
```

核对部署包：

```bash
sha256sum -c vllm-pd-grafana-panel1-<版本>.tar.gz.sha256
```

输出 `vllm-pd-grafana-panel1-<版本>.tar.gz: OK`。

**回退。** 删除两个文件和备份目录：

```bash
rm /data/grafana/panels/offline/vllm-pd-grafana-panel1-<版本>.tar.gz /data/grafana/panels/offline/vllm-pd-grafana-panel1-<版本>.tar.gz.sha256
```

```bash
rm -rf /data/grafana/panels/backup/panel1-upgrade-<项目>-<版本>
```

### 第 2 步：解到发布目录（宿主机）

建发布目录：

```bash
mkdir -p /data/grafana/panels/releases/<项目>/<版本>
```

解开（去掉包中的顶层目录）：

```bash
tar -xzf /data/grafana/panels/offline/vllm-pd-grafana-panel1-<版本>.tar.gz -C /data/grafana/panels/releases/<项目>/<版本> --strip-components 1
```

没有输出。

**回退。** 删除发布目录：

```bash
rm -rf /data/grafana/panels/releases/<项目>/<版本>
```

### 第 3 步：改版本（宿主机）

备份 `.env`：

```bash
cp -p /data/grafana/panels/projects/<项目>/.env /data/grafana/panels/backup/panel1-upgrade-<项目>-<版本>/
```

改版本：

```bash
sed -i 's/^PANEL1_VERSION=.*/PANEL1_VERSION=<版本>/' /data/grafana/panels/projects/<项目>/.env
```

**回退。** 恢复 `.env`：

```bash
cp -p /data/grafana/panels/backup/panel1-upgrade-<项目>-<版本>/.env /data/grafana/panels/projects/<项目>/.env
```

### 第 4 步：查看差异（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --check
```

各文件一行「将改动」或「未变」，并附差异；「版本与 .env 不一致的集群」列出本项目全部集群（尚未生成新版本），最后一行为 `RESULT: 将有 N 个文件变化…`。报「发布目录中没有…」时，回到第 2 步核对解开的位置。

**回退。** 只读，无需回退。

### 第 5 步：生成（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目>
```

每个文件一行；最后一行列出下一步要执行的命令，即第 6、7 步。

**回退。** 执行第 3 步的回退后，再执行本步和第 6、7 步。

### 第 6 步：Prometheus 重新读取配置（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml kill -s SIGHUP
```

输出本项目各容器的 `Killed`（只发送信号，容器继续运行）。

**回退。** 同第 5 步的回退。

### 第 7 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。看板文件的改动约 10 秒内生效。

**回退。** 同第 5 步的回退。

### 第 8 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 <项目>
```

最后一行应为 `RESULT: OK`，第一行写明「按面板一 <版本> 生成」。

**回退。** 只读，无需回退。旧版本的发布目录保留，回退时使用。

---

## 第 5 节　面板一：删除集群

删除一个集群的 Prometheus、两张看板和数据源。Prometheus 的历史数据在数据卷中，第 9 步确认不再需要后才删除。

### 第 1 步：建备份目录（宿主机）

| 文件或目录 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 项目的容器定义 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/compose.yaml` | 删一个服务和一个数据卷 |
| 集群目录 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/clusters/<集群>/` | 移到备份目录 |

```bash
mkdir -p /data/grafana/panels/backup/panel1-remove-<集群>
```

**回退。** 删除备份目录：

```bash
rm -rf /data/grafana/panels/backup/panel1-remove-<集群>
```

### 第 2 步：备份 `compose.yaml`，记下数据卷名（宿主机）

```bash
cp -p /data/grafana/panels/projects/<项目>/compose.yaml /data/grafana/panels/backup/panel1-remove-<集群>/
```

查看该集群的服务，记下挂载到 `/prometheus` 的数据卷名（第 9 步用）：

```bash
grep -A 6 'prometheus-<集群>:' /data/grafana/panels/projects/<项目>/compose.yaml
```

**回退。** 无需回退。

### 第 3 步：删除容器（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml rm -sf prometheus-<集群>
```

输出该容器的 `Stopped`、`Removed`。数据卷保留。

**回退。**

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml up -d prometheus-<集群>
```

### 第 4 步：从 `compose.yaml` 中删除服务（宿主机）

```bash
vi /data/grafana/panels/projects/<项目>/compose.yaml
```

删除 `services:` 下 `prometheus-<集群>:` 一行及其下属的各行（到下一个服务之前），以及顶层 `volumes:` 下第 2 步记下的数据卷一行。

**回退。** 恢复 `compose.yaml`：

```bash
cp -p /data/grafana/panels/backup/panel1-remove-<集群>/compose.yaml /data/grafana/panels/projects/<项目>/compose.yaml
```

### 第 5 步：把集群目录移到备份目录（宿主机）

```bash
mv /data/grafana/panels/projects/<项目>/clusters/<集群> /data/grafana/panels/backup/panel1-remove-<集群>/cluster
```

**回退。**

```bash
mv /data/grafana/panels/backup/panel1-remove-<集群>/cluster /data/grafana/panels/projects/<项目>/clusters/<集群>
```

### 第 6 步：重新生成项目的预置文件（宿主机）

**做什么。** 项目的两个预置文件按剩下的集群重写：该集群的看板提供者删除，数据源移到 `deleteDatasources` 下。

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目>
```

`grafana/dashboards.yaml`、`grafana/datasources.yaml` 两行为「改动」，其他文件为「未变」。

**回退。** 先执行第 5、4 步的回退，再执行本步和第 7 步，然后执行第 3 步的回退。

### 第 7 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。该集群的两张看板和数据源随之删除。

**回退。** 同第 6 步的回退。

### 第 8 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1-removed <项目> <集群>
```

最后一行应为 `RESULT: OK`。回退后的核对改用 `panels_check.py panel1 <项目> <集群>`。

**回退。** 只读，无需回退。

### 第 9 步：删除数据卷和文件夹（宿主机，可选）

确认不再需要该集群的历史数据后，删除第 2 步记下的数据卷。删除后无法恢复：

```bash
docker volume rm <数据卷名>
```

该集群的文件夹已为空，按第 13 节删除。

**回退。** 数据卷删除后无法回退。

---

## 第 6 节　面板二：增加集群

面板二的部署材料按集群提供，在集群各机器上安装诊断补丁和采集进程，在监控机上把集群装入面板二项目。目前有以下几份，路径为 ServingBench 仓库中的位置：

| 集群 | 面板二项目 | 操作单 |
|---|---|---|
| glm53-0、glm53-1、glm53-2 | `vllm-panel2` | `panel2-v4/v4.3/site/glm53_面板二v4.3上线操作单.zh-CN.md`（v4.3，含集群侧和监控机侧，24 步） |
| dsv41-flash-1 … 5 | `vllm-panel2` | `panel2-v4/v4.3/site/dsv41_面板二v4.3监控端配置操作单.zh-CN.md`（v4.3，只有监控机侧，8 步：每个集群的 ClickHouse、建表任务和 Grafana 数据源；不启动入库进程，不加看板） |
| test-glm53 | `vllm-test-panel2` | v4.3 线下测试：`panel2-v4/v4.3/site/test-glm53_面板二v4.3线下测试操作单.zh-CN.md`；现有的 v4.2 部署：`panel2-v4/v4.2/site/test-glm53_面板二部署操作单.zh-CN.md`，第 1–17 步 |

其他集群加面板二目前没有通用材料：部署材料中的项目文件按集群写好了名称和端口，需要另做该集群的材料。只在监控机上为新集群建立 ClickHouse 和数据源时，按 dsv4.1 监控端配置操作单的步骤，换成该集群的名称和端口。ClickHouse 的建库、建账号和建表由什么执行、何时执行，见仓库 `panel2-v4/README.md` 第 1.1 节。

---

## 第 7 节　面板二：删除集群

删除面板二项目中一个集群的 ClickHouse、建表任务、入库进程、看板和数据源。ClickHouse 的数据目录 `/data/<面板二项目>-clickhouse-<集群>/` 在第 10 步改名保留，第 11 步确认不再需要后才删除。集群各机器上的诊断补丁和采集进程不在本节范围。

项目中有多个集群时，各步只删本集群的容器、看板提供者、数据源、集群目录和数据目录，其他集群的条目和容器不动。本节已按面板二 v4.3 的 `compose.yaml` 在实验室中复核（见附录）。

### 第 1 步：建备份目录（宿主机）

| 文件或目录 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 项目的容器定义 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/compose.yaml` | 删该集群的四项 |
| 看板提供者 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/grafana/dashboards.yaml` | 删该集群的一项 |
| 数据源 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/grafana/datasources.yaml` | 该集群的数据源改为删除 |
| 集群目录 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/` | 移到备份目录 |

```bash
mkdir -p /data/grafana/panels/backup/panel2-remove-<集群>/grafana
```

**回退。** 删除备份目录：

```bash
rm -rf /data/grafana/panels/backup/panel2-remove-<集群>
```

### 第 2 步：备份三个文件（宿主机）

```bash
cp -p /data/grafana/panels/projects/<面板二项目>/compose.yaml /data/grafana/panels/backup/panel2-remove-<集群>/
```

```bash
cp -p /data/grafana/panels/projects/<面板二项目>/grafana/dashboards.yaml /data/grafana/panels/projects/<面板二项目>/grafana/datasources.yaml /data/grafana/panels/backup/panel2-remove-<集群>/grafana/
```

**回退。** 无需回退。

### 第 3 步：删除容器（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml rm -sf clickhouse-<集群> init-<集群> ingest-<集群>
```

输出各容器的 `Stopped`、`Removed`。数据目录保留。

**回退。** 只启动本集群的三项。不带服务名的 `up -d` 会创建项目中其他未启动的服务，例如 `vllm-panel2` 中 dsv4.1 的入库进程：

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml up -d clickhouse-<集群> init-<集群> ingest-<集群>
```

### 第 4 步：从 `compose.yaml` 中删除该集群（宿主机）

项目中只有这一个集群时，把 `compose.yaml` 移到备份目录（备份目录中已有同名副本，这里改名保存）：

```bash
mv /data/grafana/panels/projects/<面板二项目>/compose.yaml /data/grafana/panels/backup/panel2-remove-<集群>/compose.yaml.removed
```

项目中还有其他集群时，改为编辑：

```bash
vi /data/grafana/panels/projects/<面板二项目>/compose.yaml
```

删除 `services:` 下 `clickhouse-<集群>`、`init-<集群>`、`ingest-<集群>`、`board-<集群>` 四项，每项从服务名一行到下一个服务之前。

**回退。** 恢复 `compose.yaml`：

```bash
cp -p /data/grafana/panels/backup/panel2-remove-<集群>/compose.yaml /data/grafana/panels/projects/<面板二项目>/compose.yaml
```

### 第 5 步：删除看板提供者（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/grafana/dashboards.yaml
```

删除 `providers:` 下名为 `<面板二项目>-<集群>` 的一项（从 `- name:` 一行到 `path:` 一行）。删除后没有其他项时，`providers:` 一行改为 `providers: []`。

**回退。** 恢复两个预置文件（第 6 步同此）：

```bash
cp -p /data/grafana/panels/backup/panel2-remove-<集群>/grafana/dashboards.yaml /data/grafana/panels/backup/panel2-remove-<集群>/grafana/datasources.yaml /data/grafana/panels/projects/<面板二项目>/grafana/
```

### 第 6 步：数据源改为删除（宿主机）

**做什么。** 只从文件中删去数据源，Grafana 不会删除它；要写进 `deleteDatasources`。

```bash
vi /data/grafana/panels/projects/<面板二项目>/grafana/datasources.yaml
```

删除 `datasources:` 下名为 `<面板二项目>-clickhouse-<集群>` 的一项，其他集群的数据源不动；删除后没有其他项时，`datasources:` 一行改为 `datasources: []`。文件中是 `deleteDatasources: []` 一行时，把它改为以下三行；`deleteDatasources:` 下已有条目时，在已有条目之后追加后两行：

```yaml
deleteDatasources:
  - name: <面板二项目>-clickhouse-<集群>
    orgId: 1
```

文件的属主和权限保持 `root:root`、640。

**回退。** 同第 5 步的回退。

### 第 7 步：把集群目录移到备份目录（宿主机）

```bash
mv /data/grafana/panels/projects/<面板二项目>/clusters/<集群> /data/grafana/panels/backup/panel2-remove-<集群>/cluster
```

**回退。**

```bash
mv /data/grafana/panels/backup/panel2-remove-<集群>/cluster /data/grafana/panels/projects/<面板二项目>/clusters/<集群>
```

### 第 8 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。该集群的看板和数据源随之删除。

**回退。** 依次执行第 7、5、4 步的回退，再执行本步，然后执行第 3 步的回退。回退后核对看板：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py boards /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/boards
```

### 第 9 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-removed <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

### 第 10 步：数据目录改名保留（宿主机）

**做什么。** 数据目录改名，数据仍在原磁盘上，不另占空间；同名集群以后重新装入时不会读到旧数据。

```bash
mv /data/<面板二项目>-clickhouse-<集群> /data/<面板二项目>-clickhouse-<集群>.removed
```

**回退。** 改回原名（整节回退时在第 3 步的回退之前执行）：

```bash
mv /data/<面板二项目>-clickhouse-<集群>.removed /data/<面板二项目>-clickhouse-<集群>
```

### 第 11 步：删除之前取一份副本（宿主机，可选）

**做什么。** 第 12 步删除数据目录之后无法恢复。删除之前可以把数据目录打包成一个文件留作副本，以后需要时按第 12 步的回退恢复。没有容器挂载该目录，打包不需要停止任何服务。先查看目录大小和备份目录所在磁盘的余量，副本是压缩后的大小，不超过目录大小：

```bash
du -sh /data/<面板二项目>-clickhouse-<集群>.removed
```

```bash
df -h /data/grafana/panels/backup
```

余量足够时打包：

```bash
tar -C /data -czf /data/grafana/panels/backup/panel2-remove-<集群>/clickhouse-data.tar.gz <面板二项目>-clickhouse-<集群>.removed
```

**现象。** 打包命令没有输出，数据量大时需要较长时间。

**回退。** 删除副本：

```bash
rm /data/grafana/panels/backup/panel2-remove-<集群>/clickhouse-data.tar.gz
```

### 第 12 步：确认后删除数据目录（宿主机，可选）

确认不再需要该集群的请求数据后执行。先核对：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-datadir <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`；「通过」一行写出该目录的文件数和大小，并确认没有容器挂载它。然后删除，删除后无法恢复：

```bash
rm -rf /data/<面板二项目>-clickhouse-<集群>.removed
```

**回退。** 删除之前随时可按第 10 步的回退恢复。删除之后，只有第 11 步取过副本时可以恢复：解包得到 `.removed` 目录，按第 10 步的回退改回原名，再按第 8 步回退中写明的顺序恢复其余各项。

```bash
tar -C /data -xzf /data/grafana/panels/backup/panel2-remove-<集群>/clickhouse-data.tar.gz
```

---

## 第 8 节　自定义看板：新建看板目录

为一组新的自定义看板（例如其他组件的看板）建看板目录，放在项目 `other-panel1` 中，看板显示在一个新的顶层文件夹里。只在已有目录中加看板时，见第 9 节。

### 第 1 步：放置看板文件（宿主机）

**做什么。** 看板文件是 Grafana 看板的 JSON 定义，文件中的 `uid` 不能与其他看板重复，`title` 为看板标题。

| 文件 | 机器 | 完整路径 |
|---|---|---|
| 看板文件（一个或多个） | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/<目录名>/<看板文件>` |

建看板目录和备份目录：

```bash
mkdir -p /data/grafana/panels/projects/other-panel1/<目录名>
```

```bash
mkdir -p /data/grafana/panels/backup/custom-add-<目录名>
```

按现场惯例把看板文件拷入看板目录。目录中只放看板文件：每个 `.json` 文件都会被 Grafana 当作一张看板。

**回退。** 把看板目录移到备份目录：

```bash
mv /data/grafana/panels/projects/other-panel1/<目录名> /data/grafana/panels/backup/custom-add-<目录名>/boards
```

### 第 2 步：备份要修改的文件（宿主机）

```bash
cp -p /data/grafana/panels/grafana/folders.yaml /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml /data/grafana/panels/backup/custom-add-<目录名>/
```

**回退。** 无需回退。

### 第 3 步：加文件夹（宿主机）

```bash
echo '  - {uid: <文件夹 UID>, title: <文件夹名称>}' >> /data/grafana/panels/grafana/folders.yaml
```

```bash
python3 /data/grafana/panels/tools/grafana_folders.py
```

最后一行应为 `RESULT: OK`，其中一行为「已建立：<文件夹名称>（<文件夹 UID>）」。

**回退。** 恢复 `folders.yaml`，再按第 13 节第 4 步在网页上删除这个文件夹：

```bash
cp -p /data/grafana/panels/backup/custom-add-<目录名>/folders.yaml /data/grafana/panels/grafana/folders.yaml
```

### 第 4 步：加看板提供者（宿主机）

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml
```

在 `providers:` 下最后一项之后加入以下九行（文件中为 `providers: []` 时，先改为 `providers:`）：

```yaml
  - name: other-panel1-<目录名>
    type: file
    folder: "<文件夹名称>"
    folderUid: "<文件夹 UID>"
    allowUiUpdates: false
    updateIntervalSeconds: 10
    options:
      path: /data/grafana/panels/projects/other-panel1/<目录名>
```

**回退。** 恢复提供者文件：

```bash
cp -p /data/grafana/panels/backup/custom-add-<目录名>/dashboards.yaml /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml
```

### 第 5 步：Grafana 重新读取看板提供者（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py --only dashboards
```

最后一行应为 `RESULT: OK`。

**回退。** 执行第 4 步的回退后，再执行本步；看板随之删除。

### 第 6 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py boards /data/grafana/panels/projects/other-panel1/<目录名>
```

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folders
```

两条命令的最后一行都应为 `RESULT: OK`。

**回退。** 只读，无需回退。

看板用到的数据源加在 `projects/other-panel1/grafana/datasources.yaml` 中，步骤见第 19 节。

---

## 第 9 节　自定义看板：增加或修改看板

在已有的看板目录中放入新的看板文件，或修改已有的看板文件。以下以项目 `other-panel1` 的看板目录为例；pypto-test 看板的目录 `/data/grafana/pypto-test` 是指向 `projects/other-panel1/pypto-test` 的链接，经链接操作效果相同，在网页上编辑后导出的方法见本目录中的 [`pypto-test看板修改说明.zh-CN.md`](pypto-test看板修改说明.zh-CN.md) 第 3 节。

### 第 1 步：放置看板文件，备份原文件（宿主机）

| 文件 | 机器 | 完整路径 |
|---|---|---|
| 新的或修改后的看板文件 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/<目录名>/<看板文件>` |

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/custom-<目录名>
```

修改已有的看板时，先备份原文件：

```bash
cp -p /data/grafana/panels/projects/other-panel1/<目录名>/<看板文件> /data/grafana/panels/backup/custom-<目录名>/<看板文件>.$(date +%Y%m%d-%H%M%S)
```

然后按现场惯例把新的看板文件拷入看板目录（覆盖同名文件），或用 `vi` 直接修改。修改已有看板时不要改文件中的 `uid`。

**回退。** 新增的看板：把文件移到备份目录（看板约 15 秒内删除）：

```bash
mv /data/grafana/panels/projects/other-panel1/<目录名>/<看板文件> /data/grafana/panels/backup/custom-<目录名>/
```

修改的看板：把备份复制回来：

```bash
cp -p /data/grafana/panels/backup/custom-<目录名>/<看板文件>.<日期时间> /data/grafana/panels/projects/other-panel1/<目录名>/<看板文件>
```

### 第 2 步：核对（宿主机）

**做什么。** Grafana 约 10 秒后读取文件。检查脚本核对文件是合法的 JSON、UID 不重复，看板为预置、在提供者的文件夹中、标题与文件一致；Grafana 尚未读取时最多重查 30 秒。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py boards /data/grafana/panels/projects/other-panel1/<目录名>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 10 节　自定义看板：删除看板

从看板目录中删除一张看板。目录中只剩这一张时同样适用，看板约 15 秒内删除；要连同目录和文件夹一起删除时，见第 11 节。

### 第 1 步：建备份目录（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 看板文件 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/<目录名>/<看板文件>` | 移到备份目录 |

```bash
mkdir -p /data/grafana/panels/backup/custom-<目录名>
```

**回退。** 无需回退。

### 第 2 步：把看板文件移到备份目录（宿主机）

```bash
mv /data/grafana/panels/projects/other-panel1/<目录名>/<看板文件> /data/grafana/panels/backup/custom-<目录名>/
```

**回退。** 把文件移回，约 15 秒内看板以原 UID 重新出现：

```bash
mv /data/grafana/panels/backup/custom-<目录名>/<看板文件> /data/grafana/panels/projects/other-panel1/<目录名>/
```

### 第 3 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py board-removed <看板 UID>
```

最后一行应为 `RESULT: OK`。回退后的核对改用第 9 节第 2 步的命令。

**回退。** 只读，无需回退。

---

## 第 11 节　自定义看板：删除看板目录

删除一个看板目录中的全部看板和它的看板提供者，看板目录移到备份目录。文件夹为空后按第 13 节删除。

### 第 1 步：建备份目录，备份提供者文件（宿主机）

| 文件或目录 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 看板提供者 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml` | 删一项 |
| 看板目录 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/<目录名>/` | 移到备份目录 |

```bash
mkdir -p /data/grafana/panels/backup/custom-remove-<目录名>
```

```bash
cp -p /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml /data/grafana/panels/backup/custom-remove-<目录名>/
```

**回退。** 无需回退。

### 第 2 步：删除看板提供者（宿主机）

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml
```

删除名为 `other-panel1-<目录名>` 的一项（从 `- name:` 一行到 `path:` 一行）。删除后没有其他项时，`providers:` 一行改为 `providers: []`。

**回退。** 恢复提供者文件：

```bash
cp -p /data/grafana/panels/backup/custom-remove-<目录名>/dashboards.yaml /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml
```

### 第 3 步：Grafana 重新读取看板提供者（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py --only dashboards
```

最后一行应为 `RESULT: OK`。该目录中的看板随之删除，文件夹保留。

**回退。** 执行第 4、2 步的回退后，再执行本步。

### 第 4 步：把看板目录移到备份目录（宿主机）

```bash
mv /data/grafana/panels/projects/other-panel1/<目录名> /data/grafana/panels/backup/custom-remove-<目录名>/boards
```

**回退。**

```bash
mv /data/grafana/panels/backup/custom-remove-<目录名>/boards /data/grafana/panels/projects/other-panel1/<目录名>
```

### 第 5 步：核对（宿主机）

对目录中原有的每一张看板执行一次（看板 UID 见备份目录 `boards/` 中各文件的 `uid`）：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py board-removed <看板 UID>
```

最后一行应为 `RESULT: OK`。回退后的核对改用第 9 节第 2 步的命令。

**回退。** 只读，无需回退。

---

## 第 12 节　文件夹：增加、改名或移动

全部文件夹写在 `grafana/folders.yaml` 中，由 `grafana_folders.py` 按文件建立文件夹、改正名称和上级。看板所在文件夹的 UID 不变，看板的网址不变。

### 第 1 步：备份文件夹布局（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 文件夹布局 | 监控机（宿主机） | `/data/grafana/panels/grafana/folders.yaml` | 修改 |

```bash
mkdir -p /data/grafana/panels/backup/folders
```

```bash
cp -p /data/grafana/panels/grafana/folders.yaml /data/grafana/panels/backup/folders/folders.yaml.$(date +%Y%m%d-%H%M%S)
```

**回退。** 无需回退。

### 第 2 步：修改文件夹布局（宿主机）

```bash
vi /data/grafana/panels/grafana/folders.yaml
```

每个文件夹一行：`  - {uid: <文件夹 UID>, title: <文件夹名称>}`，下级文件夹加 `, parent: <上级的 UID>`。

- 增加：加一行，UID 不与已有的重复；下级文件夹的上级须已在文件中。
- 改名：只改该行的 `title`，不改 `uid`。
- 移动：只改该行的 `parent`（删去 `parent` 即移到顶层），不改 `uid`。

**回退。** 把备份复制回来，再执行第 3 步（Grafana 中的名称和上级随之改回；新增的文件夹不会删除，按第 13 节删除）：

```bash
cp -p /data/grafana/panels/backup/folders/folders.yaml.<日期时间> /data/grafana/panels/grafana/folders.yaml
```

### 第 3 步：执行文件夹布局（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_folders.py
```

每个文件夹一行「已存在」「已建立」「已改名」或「已移动」，最后一行应为 `RESULT: OK`。

**回退。** 同第 2 步的回退。

### 第 4 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folders
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 13 节　文件夹：删除

`grafana_folders.py` 不删除文件夹，删除在 Grafana 网页上进行。只能删除空文件夹：其中有看板时，先按第 5、7、10 或 11 节删除看板。

### 第 1 步：备份文件夹布局（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 文件夹布局 | 监控机（宿主机） | `/data/grafana/panels/grafana/folders.yaml` | 删一行 |

```bash
mkdir -p /data/grafana/panels/backup/folders
```

```bash
cp -p /data/grafana/panels/grafana/folders.yaml /data/grafana/panels/backup/folders/folders.yaml.$(date +%Y%m%d-%H%M%S)
```

**回退。** 无需回退。

### 第 2 步：核对文件夹为空（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folder-empty <文件夹 UID>
```

最后一行应为 `RESULT: OK`。不通过时按提示先删除其中的看板或下级文件夹，或去掉引用。

**回退。** 只读，无需回退。

### 第 3 步：从文件夹布局中删除（宿主机）

```bash
vi /data/grafana/panels/grafana/folders.yaml
```

删除 `uid: <文件夹 UID>` 一行。

**回退。** 把备份复制回来：

```bash
cp -p /data/grafana/panels/backup/folders/folders.yaml.<日期时间> /data/grafana/panels/grafana/folders.yaml
```

### 第 4 步：在网页上删除文件夹（Grafana 网页）

以管理员账号登录 `http://<监控机地址>:3000`，在 Dashboards 页面打开该文件夹，选择右上角的 Folder actions → Delete this folder，在确认框中输入 `Delete`，再点击 Delete。

**回退。** 执行第 3 步的回退后，执行：

```bash
python3 /data/grafana/panels/tools/grafana_folders.py
```

文件夹以原 UID 重新建立。

### 第 5 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py folders
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 14 节　面板一：glm53-1 的 Prometheus 改为读取项目目录

整理后 glm53-1 的 Prometheus 仍挂载整理前目录 `/data/grafana/vllm-pd-grafana-panel1/glm53-1/prometheus/`，因为旧面板二的告警标记段写在这份 `prometheus.yml` 中；项目目录中由 `panel1_render.py` 生成的文件没有被读取，第 3、4 节对 glm53-1 的抓取配置不生效。本节把项目目录中的文件补上标记段，再让容器改为挂载项目目录。

**对服务的影响。** 第 6 步重建 glm53-1 的 Prometheus 容器：数据卷不变，历史数据保留；容器停止到重新就绪约 10 秒（实验室实测 10.4 秒），期间 glm53-1 没有抓取，面板一两张看板上留一段空白，旧面板二的告警规则在容器就绪后重新计算。其他集群不受影响。

**改挂之后。** 旧面板二的工具（更新、卸载）仍改写整理前目录中的文件，改写不再生效。旧面板二的更新放在本节之前做；本节之后旧面板二的工具改写了整理前目录中的文件（包括卸载时去掉标记段），按第 2、3 步把它再复制到项目目录并生成，然后执行第 3 节第 5 步的 `kill -s SIGHUP`。

### 第 1 步：建备份目录，备份两个文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 项目的容器定义 | 监控机（宿主机） | `/data/grafana/panels/projects/vllm-panel1/compose.yaml` | 改 glm53-1 的挂载 |
| glm53-1 的抓取配置 | 监控机（宿主机） | `/data/grafana/panels/projects/vllm-panel1/clusters/glm53-1/prometheus/prometheus.yml` | 补上面板二标记段 |

```bash
mkdir -p /data/grafana/panels/backup/panel1-mount-glm53-1
```

```bash
cp -p /data/grafana/panels/projects/vllm-panel1/compose.yaml /data/grafana/panels/projects/vllm-panel1/clusters/glm53-1/prometheus/prometheus.yml /data/grafana/panels/backup/panel1-mount-glm53-1/
```

**回退。** 无需回退。

### 第 2 步：把运行中读取的抓取配置复制到项目目录（宿主机）

```bash
cp /data/grafana/vllm-pd-grafana-panel1/glm53-1/prometheus/prometheus.yml /data/grafana/panels/projects/vllm-panel1/clusters/glm53-1/prometheus/prometheus.yml
```

**回退。** 恢复项目目录中的文件：

```bash
cp -p /data/grafana/panels/backup/panel1-mount-glm53-1/prometheus.yml /data/grafana/panels/projects/vllm-panel1/clusters/glm53-1/prometheus/prometheus.yml
```

### 第 3 步：重新生成，保留标记段（宿主机）

**做什么。** `panel1_render.py` 按清单重新生成抓取配置，文件中原有的面板二标记段原样保留。

```bash
python3 /data/grafana/panels/tools/panel1_render.py vllm-panel1 --cluster glm53-1
```

`clusters/glm53-1/prometheus/prometheus.yml` 一行为「改动」，其他文件为「未变」。

**回退。** 同第 2 步的回退。

### 第 4 步：改挂载前核对（宿主机）

**做什么。** 检查脚本核对：项目目录中的文件与按清单生成的结果一致；运行中的容器读取的文件与项目目录中的文件有相同的面板二标记段；标记段引用的告警规则已由 Prometheus 加载。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1-mount vllm-panel1 glm53-1
```

最后一行应为 `RESULT: OK`，第二行写明「运行中的容器读取整理前目录」。

**回退。** 只读，无需回退。

### 第 5 步：改 `compose.yaml` 中的挂载（宿主机）

```bash
vi /data/grafana/panels/projects/vllm-panel1/compose.yaml
```

在 `prometheus-glm53-1:` 一项中，把挂载 `- /data/grafana/vllm-pd-grafana-panel1/glm53-1/prometheus:/etc/prometheus:ro` 改为：

```yaml
      - ./clusters/glm53-1/prometheus:/etc/prometheus:ro
```

并删除该项上方说明 glm53-1 继续挂载原目录的注释行。

**回退。** 恢复 `compose.yaml`：

```bash
cp -p /data/grafana/panels/backup/panel1-mount-glm53-1/compose.yaml /data/grafana/panels/projects/vllm-panel1/compose.yaml
```

### 第 6 步：重建容器（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel1/compose.yaml up -d prometheus-glm53-1
```

输出该容器的 `Recreate`、`Recreated`、`Starting`、`Started`。其他容器不变。

**回退。** 执行第 5 步的回退后，再执行本步的命令（再中断约 10 秒）。

### 第 7 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1-mount vllm-panel1 glm53-1
```

最后一行应为 `RESULT: OK`，第二行写明「运行中的容器读取项目目录」。

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 vllm-panel1 glm53-1
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 15 节　面板二 ClickHouse：修改内存上限

ClickHouse 的内存上限写在集群目录的 `clickhouse/config.d/vllm_pd_memory.xml` 中；文件中没有设定时，ClickHouse 按机器内存的比例取值。ClickHouse 约 10 秒内自动重新读取这个文件，不重启，入库和看板查询不中断。`clickhouse.env` 中的 `CLICKHOUSE_MAX_SERVER_MEMORY_MB` 在 v4.2.1 的部署中不被读取，不改（随 v4.2.2 核对）。

### 第 1 步：建备份目录，备份配置文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 内存上限 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/config.d/vllm_pd_memory.xml` | 修改 |

```bash
mkdir -p /data/grafana/panels/backup/panel2-memory-<集群>
```

```bash
cp -p /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/config.d/vllm_pd_memory.xml /data/grafana/panels/backup/panel2-memory-<集群>/
```

**回退。** 无需回退。

### 第 2 步：修改内存上限（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/config.d/vllm_pd_memory.xml
```

文件改为以下三行：

```xml
<clickhouse>
    <max_server_memory_usage><字节数></max_server_memory_usage>
</clickhouse>
```

`<字节数>` 为 MiB 数乘以 1048576：

| 上限 | `<字节数>` |
|---|---|
| 8 GiB | `8589934592` |
| 16 GiB | `17179869184` |
| 32 GiB | `34359738368` |
| 64 GiB | `68719476736` |

取消上限时，删去中间一行，只留 `<clickhouse>` 和 `</clickhouse>` 两行。

**回退。** 恢复文件，ClickHouse 约 10 秒后读取原值：

```bash
cp -p /data/grafana/panels/backup/panel2-memory-<集群>/vllm_pd_memory.xml /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/config.d/vllm_pd_memory.xml
```

### 第 3 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`；「内存上限」一行写出生效的上限。

**回退。** 只读，无需回退。

---

## 第 16 节　面板二 ClickHouse：修改保留天数

请求文档表 `vllm_pd.request_doc` 和状态表 `vllm_pd.status_doc` 中超过保留天数的数据由 ClickHouse 自动删除。天数写在集群目录 `clickhouse.env` 的 `SUMMARY_TTL_DAYS` 中（缺省 30）。建表任务按新天数修改两张表的保留期，ClickHouse 在后台对整张表重算一次，数据量大时占用一段时间的磁盘读写。缩短天数时，超出新天数的数据随之删除；需要保留时，在第 3 步先取一份副本，恢复见本节末尾「从副本恢复」。

### 第 1 步：建备份目录，备份设置文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| ClickHouse 设置 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env` | 修改 `SUMMARY_TTL_DAYS` |

```bash
mkdir -p /data/grafana/panels/backup/panel2-ttl-<集群>
```

```bash
cp -p /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env /data/grafana/panels/backup/panel2-ttl-<集群>/
```

**回退。** 无需回退。

### 第 2 步：修改保留天数（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env
```

`SUMMARY_TTL_DAYS=` 一行改为 `SUMMARY_TTL_DAYS=<天数>`，其他行不动。文件的属主和权限保持 `root:root`、600。

**回退。** 恢复文件后，再执行第 4、5 步：

```bash
cp -p /data/grafana/panels/backup/panel2-ttl-<集群>/clickhouse.env /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env
```

### 第 3 步：取一份副本（宿主机，缩短天数时可选）

**做什么。** 第 4 步之后超出新天数的数据被删除。需要保留时，先停止该集群的入库进程和 ClickHouse，把数据目录打包成一个文件，再启动两者。停止期间该集群的看板查询失败；入库进程启动后从库中已有的最大序号继续读取，采集进程写出队列中的文档不丢失。先查看目录大小和备份目录所在磁盘的余量，副本是压缩后的大小，不超过目录大小：

```bash
du -sh /data/<面板二项目>-clickhouse-<集群>
```

```bash
df -h /data/grafana/panels/backup
```

余量足够时，停止入库进程和 ClickHouse：

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml stop ingest-<集群> clickhouse-<集群>
```

打包：

```bash
tar -C /data -czf /data/grafana/panels/backup/panel2-ttl-<集群>/clickhouse-data.tar.gz <面板二项目>-clickhouse-<集群>
```

启动两者（`--no-deps` 不连带执行建表任务，此时 `clickhouse.env` 已是新天数，建表任务留到第 4 步执行）：

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml up -d --no-deps clickhouse-<集群> ingest-<集群>
```

**现象。** 停止和启动命令输出各容器的 `Stopped`、`Started`；打包命令没有输出。

**回退。** 停止之后、启动之前需要回退时，执行本步最后一条启动命令。打包之后不再需要副本时删除：

```bash
rm /data/grafana/panels/backup/panel2-ttl-<集群>/clickhouse-data.tar.gz
```

### 第 4 步：执行建表任务（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml run --rm init-<集群>
```

输出「已改 vllm_pd.request_doc 的保留天数为 <天数>」「已改 vllm_pd.status_doc 的保留天数为 <天数>」两行，最后一行为 `RESULT: OK`。任务执行完即删除，不留容器。建表任务每次执行都会输出这两行，并在后台重算一次两张表的保留期，天数未变时也是如此（实验室以 `clickhouse/clickhouse-server:26.8.36.3` 观察到）。

**回退。** 同第 2 步的回退。

### 第 5 步：重启入库进程（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml restart ingest-<集群>
```

输出该容器的 `Restarting`、`Started`。

**回退。** 同第 2 步的回退。

### 第 6 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`；「保留天数」一行写出新天数。

**回退。** 只读，无需回退。

### 从副本恢复（宿主机）

第 3 步取过副本、需要恢复缩短之前的数据时执行。恢复后库中的数据回到第 3 步打包时的状态；此后入库的文档中，仍在采集进程写出队列中的，由入库进程重新读取。

停止入库进程和 ClickHouse：

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml stop ingest-<集群> clickhouse-<集群>
```

恢复原天数的设置文件，否则下一次建表任务又会按新天数删除：

```bash
cp -p /data/grafana/panels/backup/panel2-ttl-<集群>/clickhouse.env /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env
```

把现有数据目录改名留存：

```bash
mv /data/<面板二项目>-clickhouse-<集群> /data/<面板二项目>-clickhouse-<集群>.before-restore
```

解包副本：

```bash
tar -C /data -xzf /data/grafana/panels/backup/panel2-ttl-<集群>/clickhouse-data.tar.gz
```

启动 ClickHouse 和入库进程：

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml up -d --no-deps clickhouse-<集群> ingest-<集群>
```

核对（「保留天数」一行为原天数）：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>
```

最后一行为 `RESULT: OK` 后，删除改名留存的目录：

```bash
rm -rf /data/<面板二项目>-clickhouse-<集群>.before-restore
```

---

## 第 17 节　面板二 ClickHouse：更换口令

ClickHouse 有三个账号：管理员 `default`（`<账号>` 为 `admin`，建表任务使用）、写入 `vllm_writer`（`writer`，入库进程使用）、只读 `vllm_reader`（`reader`，Grafana 数据源和生成看板任务使用）。每个口令在以下五个文件中有副本，口令更换脚本先把五个文件复制到备份目录，再一次替换该账号的全部副本，并在 ClickHouse 上生效；文件保持原属主和权限。

| 文件 | 机器 | 完整路径 | 含有的口令 |
|---|---|---|---|
| ClickHouse 设置 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env` | 三个 |
| 看板生成设置 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/grafana.env` | 只读 |
| ClickHouse 容器环境 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/server.env` | 管理员 |
| 账号初始化脚本（数据目录为空时首次启动执行） | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse/initdb/02-users.sql` | 写入、只读 |
| 数据源 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/grafana/datasources.yaml` | 只读（该集群的一项） |

更换管理员口令要重建 ClickHouse 容器；更换写入或只读口令不重建。

### 第 1 步：核对口令副本（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-passwords <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`。不通过时不要继续，带回输出。

**回退。** 只读，无需回退。

### 第 2 步：更换口令（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panel2_password.py change <面板二项目> <集群> <账号> /data/grafana/panels/backup/panel2-password-<集群>-<账号>-$(date +%Y%m%d-%H%M%S)
```

输出「已备份：<备份目录>」、在 ClickHouse 上更换的账号（`admin` 时没有这一行）、「已写入：」各行和「后续：」各行（即本节第 3–5 步中适用于该账号的命令），最后一行应为 `RESULT: OK`。记下 `<备份目录>`，回退时用。

**回退。** 按备份还原（写入和只读口令在 ClickHouse 上同时改回），再执行第 3–5 步中适用于该账号的各步：

```bash
python3 -I -S -B /data/grafana/panels/tools/panel2_password.py restore <面板二项目> <集群> <备份目录>
```

### 第 3 步：重建 ClickHouse 容器（宿主机，只用于 `admin`）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml up -d clickhouse-<集群>
```

输出该容器的 `Recreate`、`Recreated`、`Starting`、`Started`。约 11 秒后 ClickHouse 重新可查询（实验室实测 11.0 秒），其他容器不变。

**回退。** 同第 2 步的回退。

### 第 4 步：重启入库进程（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml restart ingest-<集群>
```

输出该容器的 `Restarting`、`Started`。

**回退。** 同第 2 步的回退。

### 第 5 步：Grafana 重新读取预置文件（宿主机，只用于 `reader`）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

**回退。** 同第 2 步的回退。

### 第 6 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 18 节　面板二 ClickHouse：修改主机端口

ClickHouse 在容器内监听 8123，发布到主机上的端口只供监控机上的查询和检查使用；入库进程、建表任务和 Grafana 经 docker 网络访问容器的 8123，不受端口改动影响。改端口要重建 ClickHouse 容器，约 11 秒不可查询，入库进程自动重试。

### 第 1 步：选定新端口（宿主机）

```bash
python3 /data/grafana/panels/tools/port_check.py
```

最后一行应为 `RESULT: OK`。新端口取该面板二项目一行的「第一个空闲基址」。

**回退。** 只读，无需回退。

### 第 2 步：建备份目录，备份三个文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 项目的容器定义 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/compose.yaml` | 改该集群 ClickHouse 的端口 |
| ClickHouse 设置 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env` | 改 `CLICKHOUSE_HTTP_PORT` |
| 看板生成设置 | 监控机（宿主机） | `/data/grafana/panels/projects/<面板二项目>/clusters/<集群>/grafana.env` | 改 `CLICKHOUSE_HTTP_PORT` |

```bash
mkdir -p /data/grafana/panels/backup/panel2-port-<集群>
```

```bash
cp -p /data/grafana/panels/projects/<面板二项目>/compose.yaml /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/grafana.env /data/grafana/panels/backup/panel2-port-<集群>/
```

**回退。** 无需回退。

### 第 3 步：修改 `compose.yaml`（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/compose.yaml
```

在服务 `clickhouse-<集群>` 中，把 `ports: ["<原端口>:8123"]` 改为 `ports: ["<新端口>:8123"]`，行尾的说明一并改正。其他服务不动。

**回退。** 恢复三个文件后，再执行第 6、7 步：

```bash
cp -p /data/grafana/panels/backup/panel2-port-<集群>/compose.yaml /data/grafana/panels/projects/<面板二项目>/compose.yaml
```

```bash
cp -p /data/grafana/panels/backup/panel2-port-<集群>/clickhouse.env /data/grafana/panels/backup/panel2-port-<集群>/grafana.env /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/
```

### 第 4 步：修改 `clickhouse.env`（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/clickhouse.env
```

`CLICKHOUSE_HTTP_PORT=<原端口>` 改为 `CLICKHOUSE_HTTP_PORT=<新端口>`，其他行不动。

**回退。** 同第 3 步的回退。

### 第 5 步：修改 `grafana.env`（宿主机）

```bash
vi /data/grafana/panels/projects/<面板二项目>/clusters/<集群>/grafana.env
```

`CLICKHOUSE_HTTP_PORT=<原端口>` 改为 `CLICKHOUSE_HTTP_PORT=<新端口>`，其他行不动。

**回退。** 同第 3 步的回退。

### 第 6 步：重建 ClickHouse 容器（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml up -d clickhouse-<集群>
```

输出该容器的 `Recreate`、`Recreated`、`Starting`、`Started`。其他容器不变。

**回退。** 同第 3 步的回退。

### 第 7 步：重启入库进程（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml restart ingest-<集群>
```

输出该容器的 `Restarting`、`Started`。

**回退。** 同第 3 步的回退。

### 第 8 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>
```

最后一行应为 `RESULT: OK`；「ClickHouse 容器与主机端口」一行写出新端口。

**回退。** 只读，无需回退。

---

## 第 19 节　Grafana 数据源：增加

第 19–21 节用于自定义看板的数据源，写在 `projects/other-panel1/grafana/datasources.yaml` 中（属主 `root:root`，权限 640，可以含口令）。面板一项目的数据源由 `panel1_render.py` 生成，面板二各集群的数据源随第 6、7、17 节变化，都不按这三节手改。数据源增加后，看板文件中以 `"datasource": {"type": "<类型>", "uid": "<数据源 UID>"}` 引用它。

### 第 1 步：建备份目录，备份数据源文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 数据源 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/grafana/datasources.yaml` | 加一项 |

```bash
mkdir -p /data/grafana/panels/backup/datasource-add-<数据源 UID>
```

```bash
cp -p /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml /data/grafana/panels/backup/datasource-add-<数据源 UID>/
```

**回退。** 无需回退。

### 第 2 步：加数据源（宿主机）

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

在 `datasources:` 下最后一项之后加一项（文件中是 `datasources: []` 时，先把这一行改为 `datasources:`）。Prometheus 数据源：

```yaml
  - name: <数据源名称>
    uid: <数据源 UID>
    type: prometheus
    access: proxy
    url: http://<地址>:<端口>
    isDefault: false
    editable: false
```

ClickHouse 数据源：

```yaml
  - name: <数据源名称>
    uid: <数据源 UID>
    type: grafana-clickhouse-datasource
    access: proxy
    editable: false
    jsonData: {host: <地址>, port: <端口>, protocol: http, username: <账号名>, defaultDatabase: <数据库>}
    secureJsonData: {password: "<口令>"}
```

缩进用空格，与已有各项对齐。文件的属主和权限保持 `root:root`、640。

**回退。** 已执行第 3 步时，按第 21 节第 2–5 步删除这个数据源；未执行第 3 步时，恢复文件：

```bash
cp -p /data/grafana/panels/backup/datasource-add-<数据源 UID>/datasources.yaml /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

### 第 3 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

**回退。** 同第 2 步的回退。

### 第 4 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource other-panel1 <数据源 UID>
```

最后一行应为 `RESULT: OK`。连接测试不通过时，核对地址、端口和口令，回到第 2 步改正后重新执行第 3 步。

**回退。** 只读，无需回退。

---

## 第 20 节　Grafana 数据源：修改

修改地址、端口、账号、口令等。`name` 和 `uid` 不改：Grafana 按名称对应预置的数据源，看板按 UID 引用；需要新名称或新 UID 时，按第 19 节增加新的数据源，看板改为引用它，再按第 21 节删除旧的。

### 第 1 步：建备份目录，备份数据源文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 数据源 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/grafana/datasources.yaml` | 修改一项 |

```bash
mkdir -p /data/grafana/panels/backup/datasource-<数据源 UID>
```

```bash
cp -p /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml /data/grafana/panels/backup/datasource-<数据源 UID>/
```

**回退。** 无需回退。

### 第 2 步：修改数据源（宿主机）

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

在 `uid: <数据源 UID>` 所在的一项中修改需要改的字段，`name` 和 `uid` 两行不动。文件的属主和权限保持 `root:root`、640。

**回退。** 恢复文件后，再执行第 3 步：

```bash
cp -p /data/grafana/panels/backup/datasource-<数据源 UID>/datasources.yaml /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

### 第 3 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

**回退。** 同第 2 步的回退。

### 第 4 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource other-panel1 <数据源 UID>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 21 节　Grafana 数据源：删除

只从文件中删去数据源，Grafana 不会删除它；要把名称写进 `deleteDatasources`。引用它的看板删除后无法显示，先确认没有看板引用。

### 第 1 步：核对没有看板引用（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource-unused <数据源 UID>
```

最后一行应为 `RESULT: OK`。不通过时，输出列出引用它的看板：先按第 9 节改看板或按第 10 节删除看板，再执行本节。

**回退。** 只读，无需回退。

### 第 2 步：建备份目录，备份数据源文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 数据源 | 监控机（宿主机） | `/data/grafana/panels/projects/other-panel1/grafana/datasources.yaml` | 删一项，写入 `deleteDatasources` |

```bash
mkdir -p /data/grafana/panels/backup/datasource-remove-<数据源 UID>
```

```bash
cp -p /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml /data/grafana/panels/backup/datasource-remove-<数据源 UID>/
```

**回退。** 无需回退。

### 第 3 步：数据源改为删除（宿主机）

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

删除 `datasources:` 下 `uid: <数据源 UID>` 所在的一项（从 `- name:` 一行到下一项之前）；删除后没有其他项时，`datasources:` 一行改为 `datasources: []`。然后写入 `deleteDatasources`：文件中是 `deleteDatasources: []` 一行时，把它改为以下三行；`deleteDatasources:` 下已有条目时，在已有条目之后追加后两行；文件中没有 `deleteDatasources` 时，在文件末尾加以下三行：

```yaml
deleteDatasources:
  - name: <数据源名称>
    orgId: 1
```

文件的属主和权限保持 `root:root`、640。

**回退。** 恢复文件后，再执行第 4 步（数据源以原 UID 重新建立）：

```bash
cp -p /data/grafana/panels/backup/datasource-remove-<数据源 UID>/datasources.yaml /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

### 第 4 步：Grafana 重新读取预置文件（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

最后一行应为 `RESULT: OK`。

**回退。** 同第 3 步的回退。回退后核对：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource other-panel1 <数据源 UID>
```

### 第 5 步：核对（宿主机）

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource-removed other-panel1 <数据源 UID>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 22 节　日常检查：检查脚本的选用

监控机上已有三个只读检查脚本，核对范围各不相同。日常检查按要核对的内容从下表选用；入库进程的运行状态、建表任务的结果和表结构不在三个脚本的范围内，用本节第 1–3 步的命令查看。

| 要核对的内容 | 命令 | 脚本位置与说明 |
|---|---|---|
| 监控机的整体布局与 `site/内网现状.md` 第 1–3 节是否一致：目录、属主与权限、预置文件链接、项目文件、端口 | `python3 -I -S -B /root/panels_probe.py` | 探测脚本，说明见仓库 `monitor/probe/探测脚本使用说明.zh-CN.md`；不连接 ClickHouse，不核对入库进程 |
| 面板一一个集群：生成的文件、看板、数据源、Prometheus | `python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 <项目> <集群>` | 本说明的检查脚本（第 1 节放置），子命令见第 1 节 |
| 面板二一个集群的 ClickHouse：容器与主机端口、内存上限、保留天数、口令副本与登录、入库进程、Grafana 数据源 | `python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel2-ch <面板二项目> <集群>` | 同上 |
| 一个 Grafana 数据源：文件中的定义、Grafana 中的状态、连接测试 | `python3 -I -S -B /data/grafana/panels/tools/panels_check.py datasource <项目> <数据源 UID>` | 同上 |
| 面板二一个集群从采集进程到看板的对接：入库进程已连上采集进程 | `python3 /root/panel2-v4.3/panel2_check.py linked /data/grafana/panels/projects/vllm-panel2 <集群>` | 面板二 v4.3 上线材料中的检查脚本；子命令 `board` 核对看板文件和 Grafana 中的看板，`data` 执行看板的全部查询，见脚本开头的说明。dsv4.1 集群用 `/root/panel2-dsv41-monitor/panel2_check_dsv41.py` |

### 第 1 步：查看入库进程的状态（宿主机）

**做什么。** 入库进程在状态端口上提供 `/status`（JSON）和 `/metrics`（供 Prometheus 抓取）。状态端口为该集群的端口基址加 1，写在集群目录 `clickhouse.env` 的 `INGEST_STATUS_PORT` 中。

```bash
curl -s --noproxy '*' http://127.0.0.1:<状态端口>/status
```

**现象。** 一行 JSON。计数从入库进程本次启动时算起，重启后清零。主要的项：

| 项 | 含义 | 正常值 |
|---|---|---|
| `cluster`、`fetcher_url` | 集群名、采集进程的地址 | 与该集群一致 |
| `docs_request`、`docs_status` | 本次启动以来写入的请求文档数、状态文档数 | 有请求时持续增加 |
| `last_doc_age_seconds` | 最近一份入库文档的时刻距今的秒数 | 有请求时为几秒；没有请求时持续增大 |
| `blocked` | 因接口版本、集群名或不认识的文档而停止读取时，写出原因 | 空 |
| `fetch_failures` | 连续连接采集进程失败的次数 | 0 |
| `fetch_errors`、`ch_errors` | 读取采集进程、写入 ClickHouse 失败的累计次数 | 0；ClickHouse 重启期间会增加，恢复后不再增加 |
| `ingest_gap` | 采集进程写出队列在读取之前丢弃的文档数（序号跳号） | 0 |
| `config_versions` | 已写入 `segment_def` 的段定义版本 | 与集群侧的段定义一致 |

**回退。** 只读，无需回退。

### 第 2 步：查看建表任务的结果（宿主机）

**做什么。** 建表任务 `init-<集群>` 执行完即退出，退出码为 0 表示建表和保留期设置成功。

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml ps -a init-<集群>
```

**现象。** `STATUS` 一列为 `Exited (0) …`。不是 0 时按第 23 节第 2 步查看该任务的日志。

**回退。** 只读，无需回退。

### 第 3 步：核对表结构（宿主机）

**做什么。** 用发布目录中的入库程序核对该集群的表：固定列与 `clickhouse/schema.sql` 一致，`segment_def` 中的每一段在 `request_doc` 中都有列，视图 `request_json` 和版本表都在。只读；以一次性容器执行，完成后删除，不启动其他服务。

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml run --rm --no-deps init-<集群> python3 /app/ingest/pd_ingest.py check --dir /conf
```

**现象。** 最后一行为 `RESULT: OK`。有问题时每项一行 `FAIL …`，最后一行为 `RESULT: FAIL`。

**回退。** 只读，无需回退。

---

## 第 23 节　查看容器状态与日志

本节和第 26 节对监控机上的五类容器写法相同，按下表把 `<compose 文件>` 和 `<服务>` 换成实际值。

| 容器 | `<compose 文件>` | `<服务>` |
|---|---|---|
| 面板二 ClickHouse | `/data/grafana/panels/projects/<面板二项目>/compose.yaml` | `clickhouse-<集群>` |
| 面板二建表任务 | 同上 | `init-<集群>` |
| 面板二入库进程 | 同上 | `ingest-<集群>` |
| 面板一 Prometheus | `/data/grafana/panels/projects/<项目>/compose.yaml` | `prometheus-<集群>` |
| 共用的 Grafana | `/data/grafana/panels/grafana/compose.yaml` | `grafana` |

### 第 1 步：查看一个项目全部容器的状态（宿主机）

```bash
docker compose -f <compose 文件> ps -a
```

**现象。** 每个容器一行。ClickHouse 为 `Up … (healthy)`；入库进程、Prometheus、Grafana 为 `Up …`；建表任务为 `Exited (0) …`。项目 `vllm-panel2` 中 dsv4.1 的入库进程写在 `compose.yaml` 中但没有创建，不出现在列表中。

**回退。** 只读，无需回退。

### 第 2 步：查看容器输出的日志（宿主机）

```bash
docker compose -f <compose 文件> logs --tail 100 <服务>
```

**现象。** 各容器日志中常见的内容：

| 容器 | 常见内容 |
|---|---|
| 入库进程 | 启动时一行「开始运行：采集进程 …，接口 pd_diag/v1，状态端口 …」，随后「核对通过：集群 …」。连接采集进程或 ClickHouse 失败时，每段连续失败只记一行（例如「写 ClickHouse失败，每 5 秒重试」），恢复时记一行「…已恢复」 |
| 建表任务 | 「已改 vllm_pd.request_doc 的保留天数为 …」等行，最后一行 `RESULT: OK` |
| ClickHouse | 只有启动时合并配置文件的几行；服务日志写在数据目录中，见第 3 步 |
| Prometheus | 每行带 `level=`；正常运行时为 `level=INFO` |
| Grafana | 每行带 `level=`；预置文件目录中只有 `datasources/`、`dashboards/` 两个子目录，启动和重新读取时各有一行关于 `provisioning/plugins`、`provisioning/alerting` 目录不存在的 `level=error`，属正常 |

只看 Grafana 一段时间内的报错：

```bash
docker compose -f /data/grafana/panels/grafana/compose.yaml logs --since 1h grafana 2>&1 | grep 'level=error'
```

**回退。** 只读，无需回退。

### 第 3 步：查看 ClickHouse 的服务日志（宿主机）

**做什么。** ClickHouse 把服务日志写在该集群数据目录的 `logs/` 下：`clickhouse-server.log` 为全部日志，`clickhouse-server.err.log` 只有警告和错误。两个文件由 ClickHouse 自行轮转，每个文件到 1000 MB 换一个，最多保留 10 个（镜像自带配置的缺省值）。

```bash
tail -n 50 /data/<面板二项目>-clickhouse-<集群>/logs/clickhouse-server.err.log
```

**现象。** 机器不支持 IPv6 时，每次启动有几行 `Listen [::]:… failed … Address family for hostname not supported` 的警告：集群目录的 `config.d/vllm_pd_listen.xml` 设置了 `listen_try`，ClickHouse 改用 IPv4 监听，属正常。

**回退。** 只读，无需回退。

### 第 4 步：核对 Grafana 和 Prometheus 的健康接口（宿主机）

Grafana：

```bash
curl -s --noproxy '*' http://127.0.0.1:3000/api/health
```

**现象。** 输出中 `"database": "ok"`，`"version"` 为 `12.4.2`。

Prometheus（`<端口>` 为该集群 Prometheus 的主机端口）：

```bash
curl -s --noproxy '*' http://127.0.0.1:<端口>/-/ready
```

**现象。** 输出 `Prometheus Server is Ready.`。

**回退。** 只读，无需回退。

---

## 第 24 节　磁盘占用与数据量

监控机上持续增长的数据有三处：面板二 ClickHouse 的数据目录 `/data/<面板二项目>-clickhouse-<集群>/`，由保留天数限制（第 16 节）；面板一 Prometheus 的数据卷 `vllm-pd-prometheus-data-<集群>`（新集群为 `<项目>-prometheus-data-<集群>`），由保留时间限制（第 28 节）；Grafana 的数据卷 `vllm-pd-grafana-data`，只存 Grafana 自身的数据库和插件。数据卷在 Docker 的数据目录下。本节各步都只读。

### 第 1 步：查看磁盘余量（宿主机）

```bash
df -h /data /var/lib/docker
```

Docker 的数据目录不是 `/var/lib/docker` 时，先查出实际目录，再对它执行 `df -h`：

```bash
docker info -f '{{.DockerRootDir}}'
```

**现象。** 每个文件系统一行，`Use%` 一列为已用比例。

**回退。** 只读，无需回退。

### 第 2 步：查看 Docker 的占用（宿主机）

```bash
docker system df
```

**现象。** 镜像、容器、数据卷、构建缓存四行。`RECLAIMABLE` 一列不作为清理依据：`docker system prune`、`docker volume prune` 列在仓库 `AGENTS.md` 第 5 节的危险命令中，会删除停止的容器和未挂载的数据卷，并影响监控机上的推理容器。

**回退。** 只读，无需回退。

### 第 3 步：查看 ClickHouse 数据目录的大小（宿主机）

```bash
du -sh /data/<面板二项目>-clickhouse-<集群>
```

**回退。** 只读，无需回退。

### 第 4 步：按表查看 ClickHouse 的数据量（宿主机）

**做什么。** 在 ClickHouse 容器中以管理员账号执行一条只读查询。口令取自容器的环境变量 `CLICKHOUSE_PASSWORD`（来自集群目录的 `clickhouse/server.env`），命令行中不出现口令；`--readonly=1` 使这次连接只能读，写入和建表语句都会被拒绝。

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml exec clickhouse-<集群> sh -c 'clickhouse-client --password "$CLICKHOUSE_PASSWORD" --readonly=1 -q "SELECT database, table, sum(rows) AS rows, formatReadableSize(sum(bytes_on_disk)) AS size FROM system.parts WHERE active GROUP BY database, table ORDER BY sum(bytes_on_disk) DESC LIMIT 20"'
```

**现象。** 每张表一行：库、表、行数、占用。`vllm_pd.request_doc` 为请求文档；`system` 库中以 `_log` 结尾的是 ClickHouse 自身的日志表，按集群目录 `config.d/vllm_pd.xml` 保留 3 至 7 天。本步在实验室中以 `clickhouse/clickhouse-server:26.8.36.3` 实测。

**回退。** 只读，无需回退。

### 第 5 步：查看 Prometheus 的数据量与保留时间（宿主机）

数据目录的大小：

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml exec prometheus-<集群> du -sh /prometheus
```

当前生效的保留时间：

```bash
curl -s --noproxy '*' http://127.0.0.1:<端口>/api/v1/status/runtimeinfo
```

**现象。** 第一条输出数据目录的大小；第二条输出的 JSON 中 `"storageRetention"` 为当前保留时间，缺省为 `15d`。修改见第 28 节。

**回退。** 只读，无需回退。

### 第 6 步：查看 Grafana 数据卷的大小（宿主机）

```bash
docker compose -f /data/grafana/panels/grafana/compose.yaml exec grafana du -sh /var/lib/grafana
```

**回退。** 只读，无需回退。

---

## 第 25 节　以只读方式查询面板二 ClickHouse

面板二 ClickHouse 有三个账号：管理员 `default`（建表任务使用）、写入 `vllm_writer`（入库进程使用）、只读 `vllm_reader`（Grafana 和生成看板任务使用），口令的位置见第 17 节。临时查询在 ClickHouse 容器中以管理员账号、只读方式连接，口令取自容器的环境变量，不在命令行和屏幕上出现。库名为 `vllm_pd`，各表的列见仓库 `panel2-v4/interface/pd_diag_db_v1/接口二_数据库接口规范.zh-CN.md`。

### 第 1 步：进入查询界面（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<面板二项目>/compose.yaml exec clickhouse-<集群> sh -c 'clickhouse-client --password "$CLICKHOUSE_PASSWORD" --readonly=1'
```

**现象。** 出现 ClickHouse 的提示符。在提示符下输入 SQL，以分号结束；输入 `exit` 退出。例如：

```sql
SHOW TABLES FROM vllm_pd;
SELECT count() FROM vllm_pd.request_doc FINAL;
SELECT max(ts) FROM vllm_pd.request_doc;
```

第一句列出五项：`db_interface`、`request_doc`、`request_json`、`segment_def`、`status_doc`。`request_doc` 中同一请求可能有多个文档版本，按请求计数时加 `FINAL`。写入、建表、删除等语句返回 `Cannot execute query in readonly mode`。本步在实验室中以 `clickhouse/clickhouse-server:26.8.36.3` 实测。

**回退。** 只读，无需回退。

---

## 第 26 节　重启容器

各容器重启的影响：

| 容器 | 重启期间 | 重启之后 |
|---|---|---|
| 面板二 ClickHouse | 该集群的看板查询失败，入库进程每 5 秒重试；实验室中 20 秒内恢复为 `healthy` | 入库进程自动恢复写入，建表任务不需要重新执行 |
| 面板二入库进程 | 不读取采集进程；文档留在采集进程的写出队列中 | 从库中已有的最大序号继续读取；`/status` 中的计数清零 |
| 面板一 Prometheus | 该集群不抓取，看板上留一段空白 | 已有数据保留在数据卷中 |
| 共用的 Grafana | 全部看板不可用（仓库 `AGENTS.md` 第 5 节列为危险命令，由 role1 执行）；实验室中 2 秒内恢复 | 预置文件出错时无法启动，见 `/data/grafana/panels/grafana/RECOVERY.md` |

入库进程只用本节的 `restart` 重启，不用 `docker compose up -d ingest-<集群>` 或 `docker compose start ingest-<集群>`：这两条命令会先执行一次建表任务（`compose.yaml` 中入库进程依赖建表任务）。项目 `vllm-panel2` 中不执行不带服务名的 `docker compose up -d`：它会创建 `compose.yaml` 中写好但不应启动的 dsv4.1 入库进程。

### 第 1 步：重启前核对预置文件（宿主机，只用于 Grafana）

**做什么。** 重新读取一次预置文件。通过时，各项目的预置文件格式正确、链接有效，重启后能正常启动。

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

**现象。** 最后一行应为 `RESULT: OK`。不是时不要重启，按输出改正预置文件。

**回退。** 无需回退。

### 第 2 步：重启（宿主机）

```bash
docker compose -f <compose 文件> restart <服务>
```

**现象。** 输出该容器的 `Restarting`、`Started`。

**回退。** 无需回退。

### 第 3 步：核对（宿主机）

按容器选用：面板二 ClickHouse 和入库进程用第 22 节表中的 `panels_check.py panel2-ch`；面板一 Prometheus 用 `panels_check.py panel1`；Grafana 用第 23 节第 4 步的健康接口，再执行一次第 1 步的 `grafana_reload.py`。

**回退。** 只读，无需回退。

---

## 第 27 节　监控机重启后的核对

监控机上本方的全部常驻容器（Grafana、各 Prometheus、各 ClickHouse 和入库进程）的重启策略都是 `unless-stopped`：Docker 服务启动后自动启动它们，不需要执行命令。建表任务没有重启策略，开机后不执行，也不需要执行（表在数据目录中）。启动先后没有要求：入库进程先于 ClickHouse 启动时，每 5 秒重试连接，ClickHouse 就绪后自动恢复写入（实验室实测）。重启前用 `docker compose stop` 停止的容器，开机后仍为停止状态。

### 第 1 步：核对 Docker 服务开机自启（宿主机）

```bash
systemctl is-enabled docker
```

**现象。** 输出 `enabled`。本步未在实验室实测（实验室的 Docker 不由 systemd 管理）。

**回退。** 只读，无需回退。

### 第 2 步：核对各项目容器的状态（宿主机）

对五个 compose 文件各执行一次第 23 节第 1 步：`/data/grafana/panels/grafana/compose.yaml`，以及 `/data/grafana/panels/projects/` 下 `vllm-panel1`、`vllm-test-panel1`、`vllm-panel2`、`vllm-test-panel2` 四个项目的 `compose.yaml`。

**现象。** 同第 23 节第 1 步。有容器不是 `Up` 时，按第 23 节第 2 步查看它的日志。

**回退。** 只读，无需回退。

### 第 3 步：查看容器的重启策略（宿主机，状态异常时）

```bash
docker inspect -f '{{.Name}} {{.HostConfig.RestartPolicy.Name}}' $(docker compose -f <compose 文件> ps -aq)
```

**现象。** 每个容器一行；常驻容器为 `unless-stopped`，建表任务为 `no`。

**回退。** 只读，无需回退。

### 第 4 步：核对磁盘和整体布局（宿主机）

依次执行第 24 节第 1 步（磁盘余量）和第 22 节表中的探测脚本 `panels_probe.py`，再对面板二各集群执行 `panels_check.py panel2-ch`。

**回退。** 只读，无需回退。

---

## 第 28 节　面板一 Prometheus：修改保留时间

面板一各集群的 Prometheus 按保留时间删除旧数据，保留时间写在该集群 `inventory.json` 的 `retention` 中（缺省 `15d`），由 `panel1_render.py` 写进 `prometheus.yml` 的 `storage.tsdb.retention.time`。修改后 Prometheus 重新读取配置即生效，不重启。缩短时，超出新保留时间的数据随之删除，无法恢复。

glm53-1 在执行第 14 节之前不适用本节，原因同第 3 节开头。

### 第 1 步：建备份目录，备份清单（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| 机器清单 | 监控机（宿主机） | `/data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json` | 修改 `retention` |

```bash
mkdir -p /data/grafana/panels/backup/panel1-retention-<集群>
```

```bash
cp -p /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json /data/grafana/panels/backup/panel1-retention-<集群>/
```

**回退。** 无需回退。

### 第 2 步：修改保留时间（宿主机）

```bash
vi /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

`"retention"` 一项改为新的保留时间，写法为数字加单位，例如 `"10d"`（10 天）、`"720h"`（720 小时）；没有这一项时，在顶层加上 `"retention": "<保留时间>"`。其他项不动。

**回退。** 恢复清单：

```bash
cp -p /data/grafana/panels/backup/panel1-retention-<集群>/inventory.json /data/grafana/panels/projects/<项目>/clusters/<集群>/inventory.json
```

### 第 3 步：查看差异（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --cluster <集群> --check
```

**现象。** 只有 `prometheus.yml` 一行为「将改动」，差异中只有 `time:` 一行变化。出现其他文件或报错时，回到第 2 步改正。

**回退。** 只读，无需回退。

### 第 4 步：生成抓取配置（宿主机）

```bash
python3 /data/grafana/panels/tools/panel1_render.py <项目> --cluster <集群>
```

**现象。** `prometheus.yml` 一行为「改动」。

**回退。** 执行第 2 步的回退后，再执行本步和第 5 步。

### 第 5 步：Prometheus 重新读取配置（宿主机）

```bash
docker compose -f /data/grafana/panels/projects/<项目>/compose.yaml kill -s SIGHUP prometheus-<集群>
```

**现象。** 输出该容器的 `Killed`（只发送信号，容器继续运行）。

**回退。** 同第 4 步的回退。

### 第 6 步：核对（宿主机）

```bash
curl -s --noproxy '*' http://127.0.0.1:<端口>/api/v1/status/runtimeinfo
```

**现象。** `"storageRetention"` 为新的保留时间。再执行：

```bash
python3 -I -S -B /data/grafana/panels/tools/panels_check.py panel1 <项目> <集群>
```

最后一行应为 `RESULT: OK`。

**回退。** 只读，无需回退。

---

## 第 29 节　Grafana：导出看板、数据源和文件夹

把 Grafana 中现有的看板、数据源和文件夹导出到一个目录，用于改动前留底或核对。只读，不停止 Grafana。数据源的口令不经接口返回，导出文件中没有口令。Grafana 数据卷中不能从预置文件重建的内容见 `/data/grafana/panels/grafana/RECOVERY.md` 第 4 节。

### 第 1 步：导出（宿主机）

```bash
python3 /data/grafana/panels/tools/grafana_export.py --out /data/grafana/panels/backup/grafana-export-$(date +%Y%m%d-%H%M%S)
```

**现象。** 每个对象一行（类型、UID、标题、是否为预置对象、所在文件夹），最后一行为 `RESULT: OK。文件夹 … 个，看板 … 张，数据源 … 个，已写入 <目录>`。目录中的文件：

| 文件 | 内容 |
|---|---|
| `dashboards/<看板 UID>.json` | 看板定义，可经 Grafana 接口重新导入 |
| `dashboards.tsv` | 每张看板一行：UID、标题、是否为预置看板及来源文件、所在文件夹 |
| `datasources.json`、`datasources.tsv` | 全部数据源，不含口令 |
| `folders.json`、`folders.yaml` | 全部文件夹；`folders.yaml` 与 `grafana/folders.yaml` 格式相同 |

**回退。** 只读，无需回退；不再需要时删除该目录。

---

## 第 30 节　Grafana：更换管理员口令

Grafana 管理员账号的口令保存在 Grafana 数据卷的数据库中。`compose.yaml` 中的环境变量 `GF_SECURITY_ADMIN_PASSWORD` 只在数据库首次建立时生效（仓库 `monitor/MIGRATION.zh-CN.md`），修改环境变量并重建容器不会改变现有口令（实验室以 `grafana/grafana:12.4.2` 实测）。本节用 Grafana 自带的命令行工具修改口令，再更新凭据文件 `/root/.vllm-pd-grafana.env`：`tools/` 中访问 Grafana 的脚本、`panels_check.py`、面板二的检查脚本和探测脚本 `panels_probe.py` 都从该文件读取账号，口令改后不同步更新，这些工具都会认证失败。

新口令先写入只有 root 可读的临时文件，命令行和屏幕上都不出现口令。修改不重启 Grafana；网页上已登录的会话是否需要重新登录未实测。

### 第 1 步：建备份目录，备份凭据文件（宿主机）

| 文件 | 机器 | 完整路径 | 改动 |
|---|---|---|---|
| Grafana 凭据文件 | 监控机（宿主机） | `/root/.vllm-pd-grafana.env` | 修改 `GRAFANA_PASSWORD` |

```bash
mkdir -p -m 700 /data/grafana/panels/backup/grafana-admin-password
```

```bash
cp -p /root/.vllm-pd-grafana.env /data/grafana/panels/backup/grafana-admin-password/
```

**回退。** 无需回退。

### 第 2 步：核对凭据文件中的账号（宿主机）

**做什么。** Grafana 的命令行工具修改的是初始管理员账号（用户编号 1，账号名 `admin`）。凭据文件中的账号应为它。

```bash
grep -c '^GRAFANA_USER=admin$' /root/.vllm-pd-grafana.env
```

**现象。** 输出 `1`。输出 `0` 时不要继续：凭据文件使用的是其他账号，本节不适用。

**回退。** 只读，无需回退。

### 第 3 步：生成新口令，写入临时文件（宿主机）

```bash
(umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(18))' > /root/.vllm-pd-grafana.newpw)
```

**现象。** 没有输出；`/root/.vllm-pd-grafana.newpw` 的权限为 600。

**回退。** 删除临时文件：

```bash
rm /root/.vllm-pd-grafana.newpw
```

### 第 4 步：在 Grafana 中修改口令（宿主机）

```bash
docker compose -f /data/grafana/panels/grafana/compose.yaml exec -T grafana grafana cli admin reset-admin-password --password-from-stdin < /root/.vllm-pd-grafana.newpw
```

**现象。** 先输出若干行 `logger=… level=info` 的启动信息，最后一行以 `Admin password changed successfully` 开头。此后旧口令失效，到第 5 步完成之前，`tools/` 中的脚本认证失败。

**回退。** 见本节末尾「整节回退」。

### 第 5 步：更新凭据文件（宿主机）

**做什么。** 把凭据文件中 `GRAFANA_PASSWORD=` 一行换成临时文件中的新口令，其他行不动，文件权限保持 600。

```bash
python3 -I -c 'import os,re,sys;p,n=sys.argv[1],open(sys.argv[2]).read().strip();t=open(p).read();open(p+".tmp","w").write(re.sub(r"(?m)^GRAFANA_PASSWORD=.*$",lambda m:"GRAFANA_PASSWORD="+n,t));os.chmod(p+".tmp",0o600);os.replace(p+".tmp",p)' /root/.vllm-pd-grafana.env /root/.vllm-pd-grafana.newpw
```

**现象。** 没有输出。

**回退。** 见本节末尾「整节回退」。

### 第 6 步：核对（宿主机）

**做什么。** 以凭据文件中的新口令访问 Grafana。

```bash
python3 /data/grafana/panels/tools/grafana_reload.py
```

**现象。** 最后一行为 `RESULT: OK`。

**回退。** 只读，无需回退。

### 第 7 步：删除临时文件（宿主机）

```bash
rm /root/.vllm-pd-grafana.newpw
```

**回退。** 无需回退。

### 整节回退（宿主机）

第 4 步之后需要恢复原口令时，依次执行以下三条命令，再执行第 6 步核对。先把备份中的原口令写入临时文件：

```bash
(umask 077; grep '^GRAFANA_PASSWORD=' /data/grafana/panels/backup/grafana-admin-password/.vllm-pd-grafana.env | cut -d= -f2- > /root/.vllm-pd-grafana.newpw)
```

在 Grafana 中改回原口令：

```bash
docker compose -f /data/grafana/panels/grafana/compose.yaml exec -T grafana grafana cli admin reset-admin-password --password-from-stdin < /root/.vllm-pd-grafana.newpw
```

恢复凭据文件：

```bash
cp -p /data/grafana/panels/backup/grafana-admin-password/.vllm-pd-grafana.env /root/.vllm-pd-grafana.env
```

核对通过后执行第 7 步删除临时文件。

---

## 附录　实验室实测记录

第 7 节、第 15–18 节和第 22–30 节的命令于 2026-12-08 在一次性 Docker 实验室中实测。实验室按面板二 v4.3 的 `compose.yaml`（项目 `vllm-panel2` 的源文件）、共用 Grafana 的 `compose.yaml` 和面板一项目的 `compose.yaml` 搭建，集群 glm53-0 由仓库 `interface/mock_fetcher.py` 提供请求文档。

| 项 | 实验室 | 现场 |
|---|---|---|
| Docker | 29.2.1，compose 5.1.0，linux/arm64 | 未核对 |
| ClickHouse | `clickhouse/clickhouse-server:26.8.36.3` | 相同 |
| 入库进程、建表任务 | `python:3.12.16-slim` | 相同 |
| Grafana | `grafana/grafana:12.4.2`，ClickHouse 插件 4.23.4 | 相同 |
| Prometheus | `prom/prometheus:v3.15.1` | v3.11.2；第 28 节的「重新读取配置后保留时间生效」只在 v3.15.1 上实测 |

与现场的差别和未实测的部分：

- 实验室的路径、容器名前缀和主机端口与现场不同，命令按现场路径写出；`panels_check.py`、`panel2_password.py` 在实验室中用改了根目录和项目名的副本执行。`panels_check.py panel2-ch` 的「主机端口在监听」一项读取 `/proc/net/tcp`，实验室主机没有该文件，这一项未实测。
- 实验室中 ClickHouse 的数据目录放在 Docker 数据卷中：实验室主机的目录挂载不支持 ClickHouse 替换视图时的文件改名，再次执行建表任务会失败，现场的 Linux 文件系统没有这一限制。第 7 节第 11 步、第 16 节第 3 步的打包和恢复命令在实验室中对同样的目录结构执行。
- 第 27 节第 1 步（Docker 服务开机自启）未实测；整机重启以先启动入库进程、再启动 ClickHouse 的方式模拟。
- 第 30 节：网页上已登录的会话在改口令后的表现未实测。
