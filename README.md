# ServingBench：vLLM P/D 集群的监控面板

本仓库是内网 vLLM P/D 分离集群监控面板的维护仓库，记录内网环境的现状，并存放三套面板的源码：面板一（服务侧 Prefill / Decode 看板，Prometheus）、旧面板二（请求时延拆解，节点写文件、监控机拉取）、新面板二（请求时延拆解，采集进程 + 入库进程）。全部面板装在内网一台监控机上，放在 `/data/grafana/panels/` 下按项目组织，共用一个由 compose 管理的 Grafana。

仓库里的改动不会自动到达内网：由 role1 出包，在内网执行。本仓库公开，现场的地址、目录、账号都不写进来（见 [`AGENTS.md`](AGENTS.md)）。

## 常见操作

| 操作 | 见 |
|---|---|
| 首次使用操作说明前放置检查脚本 | [`monitor/ops/监控机Grafana面板操作说明.zh-CN.md`](monitor/ops/监控机Grafana面板操作说明.zh-CN.md) 第 1 节 |
| 面板一：增加集群 | 同上，第 2 节 |
| 面板一：修改抓取目标（清单） | 同上，第 3 节 |
| 面板一：看板版本升级 | 同上，第 4 节 |
| 面板一：删除集群 | 同上，第 5 节 |
| 面板一：glm53-1 的 Prometheus 改为读取项目目录 | 同上，第 14 节 |
| 面板二：增加集群 | test-glm53 见 [`panel2-v4/`](panel2-v4/)；glm53-0、glm53-1、glm53-2 按 v4.3 上线操作单，dsv41-flash-1 … 5 的监控机侧按 dsv4.1 监控端配置操作单（`panel2-v4/` 第 4 节）；其他集群目前没有通用材料（操作说明第 6 节） |
| 面板二：删除集群（含 ClickHouse 和数据目录，删除前可取副本） | 操作说明第 7 节（已按面板二 v4.3 复核） |
| 自定义看板：新建看板目录、增加或修改看板、删除看板、删除看板目录 | 操作说明第 8–11 节 |
| pypto-test 看板：网页上编辑后导出、增加看板、接入数据源 | [`monitor/ops/pypto-test看板修改说明.zh-CN.md`](monitor/ops/pypto-test看板修改说明.zh-CN.md) |
| Grafana 文件夹：增加、改名、移动 | 操作说明第 12 节 |
| Grafana 文件夹：删除 | 操作说明第 13 节 |
| 面板二 ClickHouse：增加 | 随面板二集群增加，见上面「面板二：增加集群」；只建 ClickHouse 和数据源时按 dsv4.1 监控端配置操作单的步骤（操作说明第 6 节） |
| 面板二 ClickHouse：建库、建账号与建表的执行方式；初始化之后怎样修改 | [`panel2-v4/README.md`](panel2-v4/README.md) 第 1.1 节 |
| 面板二 ClickHouse：修改内存上限、保留天数（缩短前可取副本）、口令、主机端口 | 操作说明第 15–18 节（已按面板二 v4.3 复核） |
| 面板二 ClickHouse：以只读方式查询 | 操作说明第 25 节 |
| Grafana 数据源：增加、修改、删除 | 操作说明第 19–21 节 |
| 日常检查：检查脚本的选用，入库进程状态、建表任务结果、表结构 | 操作说明第 22 节 |
| 查看容器状态与日志（ClickHouse、建表任务、入库进程、Prometheus、Grafana） | 操作说明第 23 节 |
| 磁盘占用与数据量 | 操作说明第 24 节 |
| 重启容器；监控机重启后的核对 | 操作说明第 26、27 节 |
| 面板一 Prometheus：修改保留时间 | 操作说明第 28 节 |
| Grafana：导出看板、数据源和文件夹；更换管理员口令 | 操作说明第 29、30 节 |
| Grafana：启动失败的恢复；数据卷中不能从文件重建的内容 | [`monitor/panels/grafana/RECOVERY.md`](monitor/panels/grafana/RECOVERY.md) |
| 核对监控机现状 | [`monitor/probe/`](monitor/probe/) |
| 工具的用法 | [`monitor/panels/tools/README.md`](monitor/panels/tools/README.md) |

## 现状（2026-12-01 面板整理后；2026-12-04 面板二 v4.3 上线后；2026-12-05 dsv4.1 面板二监控机侧配置后）

监控机已按面板整理操作单（[`monitor/MIGRATION.zh-CN.md`](monitor/MIGRATION.zh-CN.md)）整理为五个项目：

| 项目 | 内容 | 面板源码 | 版本 | 状态 |
|---|---|---|---|---|
| `vllm-panel1` | 线上集群的面板一：glm53-0、glm53-1、glm53-2、dsv41-flash-1 … 5（8 个） | [`panel1/`](panel1/) | v1.2 | 线上在用 |
| `vllm-test-panel1` | 测试集群 test-glm53 的面板一 | [`panel1/`](panel1/) | v1.2 | 在用 |
| `vllm-panel2` | 线上集群的面板二：glm53-0、glm53-1、glm53-2；dsv41-flash-1 … 5 只有监控机侧 | [`panel2-v4/`](panel2-v4/) | v4.3 | glm53 线上在用（2026-12-04 上线，用户告知）；dsv4.1 的 ClickHouse 和数据源已配置，入库进程未启动，没有看板（2026-12-05，用户告知） |
| `vllm-test-panel2` | test-glm53 的新面板二 | [`panel2-v4/`](panel2-v4/) | 见 `panel2-v4/` | 新面板二已部署到 test-glm53，见 [`panel2-v4/`](panel2-v4/) |
| `other-panel1` | 其他组件的面板（pypto-test 看板） | — | — | 在用 |

| 不属于项目的部署 | 源码 | 状态 |
|---|---|---|
| glm53-1 旧面板二（`v3.4-extra-t53`） | [`panel2-v3/`](panel2-v3/) | 2026-12-04 按 v4.3 上线操作单第 15、17 步卸载；冻结，只作参考 |
| 新面板二的采集接口（接口一，pd_diag_v1） | [`interface/`](interface/) | 随新面板二 |

同类面板部署到内网后，由 role1 在本表加一行，指向它的目录和 [`site/resources/`](site/resources/) 中的清单。

监控机的目录、项目、端口、容器、看板和数据源见 [`site/内网现状.md`](site/内网现状.md)；每个目录改动后影响内网哪里，见 [`site/改动影响表.md`](site/改动影响表.md)。

## 角色与目录

三个角色：role1、role2、role3。各角色能改什么、在内网能做什么，见 [`AGENTS.md`](AGENTS.md)。

| 目录 | 修改者 | 其他角色 |
|---|---|---|
| `site/` | role1；`site/resources/` 下的清单由各角色维护自己的一份 | 只读 |
| `monitor/` | role1 | 只读 |
| `interface/` | role1 | 只读 |
| `panel1/` | role1 | role2 只读，复制到新目录另建 |
| `panel2-v3/` | role1（冻结） | 只读 |
| `panel2-v4/` | 按文件划分：部署、迁移、卸载和改动共用资源的文件归 role1，其余归 role3（见 [`panel2-v4/AGENTS.md`](panel2-v4/AGENTS.md)） | role1 审阅、打线上版本标记、在线上集群执行 |
| 同类面板的新目录 | role2 | 只读 |

## 阅读顺序

按 [`AGENTS.md`](AGENTS.md) 第 2 节的角色表。

## 新面板二的上线顺序

由 role1 在内网执行，每一步通过后再做下一步。线上集群只用 role1 在 test-glm53 复核后打过标记 `panel2-v4-online-<VERSION>` 的版本。

1. **test-glm53 验收。** 新面板二已部署到项目 `vllm-test-panel2`，用真实请求验收，见 [`panel2-v4/`](panel2-v4/)。
2. **glm53-0、glm53-1、glm53-2 上线 v4.3。** 2026-12-04 按 v4.3 上线操作单完成（用户告知）：诊断补丁装在新建的 vLLM 容器中，旧容器保留用于回退；三个集群装入项目 `vllm-panel2`（端口基址 21000、21010、21020），各用独立的 ClickHouse 数据目录、自己的看板和数据源，面板一保留；glm53-1 的旧面板二按操作单第 15、17 步卸载。操作单见 [`panel2-v4/`](panel2-v4/) 第 4 节。
3. **验收与清理分开。** 旧面板二的 ClickHouse 数据目录 `/data/clickhouse-glm53-1/`、卸载时移到备份目录的旧目录和各集群的旧容器在回退期内保留，删除由 role1 单独决定。

## 目录

| 目录 | 内容 |
|---|---|
| `site/` | 内网现状（文档与 YAML）、改动影响表、整理前的只读检测脚本 `check_site_state.py`（随旧面板二卸载退役）及其说明和测试、各角色的内网资源清单（`resources/`） |
| `monitor/` | 监控机 `/data/grafana/panels/` 的布局源文件：`tools/` 中的工具、共用 Grafana 的 compose 文件、五个项目的骨架、整理操作单；只读探测脚本 `panels_probe.py` |
| `interface/` | 接口一：采集进程对入库进程提供的 HTTP 接口规范、JSON Schema、样例、模拟采集进程、接口校验脚本 |
| `panel1/` | 面板一 v1.2 部署包源码（监控机上的发布目录由它打包）、测试；`tools/` 中的升级、加集群和整理文件夹的工具已在现场退役 |
| `panel2-v3/` | 旧面板二部署包（glm53-1 曾用的版本，已卸载） |
| `panel2-v4/` | 新面板二：`v4.3/` 为线上版本的源码（监控机侧与集群侧）、操作单和工具；`v4.2/` 和其余文件为已取代的版本 |

历史版本（旧部署包、补丁、现场手册）不在当前目录中，见 git 历史和 GitHub Release。集群侧的补丁与本仓库无关，不放在这里。
