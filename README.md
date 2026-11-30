# ServingBench：vLLM P/D 集群的监控面板

本仓库是内网 vLLM P/D 分离集群监控面板的维护仓库，记录内网环境的现状，并存放三套面板的源码：面板一（服务侧 Prefill / Decode 看板，Prometheus）、旧面板二（请求时延拆解，节点写文件、监控机拉取）、新面板二（请求时延拆解，采集进程 + 入库进程）。全部面板装在内网一台监控机上，共用一个 Grafana。

仓库里的改动不会自动到达内网：由 role1 出包，在内网执行。本仓库公开，现场的地址、目录、账号都不写进来（见 [`AGENTS.md`](AGENTS.md)）。

## 现状（2026-11-28）

| 面板 | 目录 | 集群 | 版本 | 状态 |
|---|---|---|---|---|
| 面板一 | [`panel1/`](panel1/) | glm53-0、glm53-1、glm53-2、dsv41-flash-1 … 5（8 个） | v1.2 | 线上在用 |
| 旧面板二 | [`panel2-v3/`](panel2-v3/) | glm53-1 | v3.4-extra-t53 | 线上在用，冻结 |
| 新面板二 | [`panel2-v4/`](panel2-v4/) | test-glm53（线下测试集群） | v4.0-extra | 已部署、待验收；本仓库内容的本地全链路运行（模拟采集进程 → ClickHouse → 入库进程 → 看板）已跑通，见 [`interface/README.md`](interface/README.md) 6.1 节 |
| 新面板二的采集接口（接口一） | [`interface/`](interface/) | test-glm53 的采集进程 | pd_diag_v1 | 随新面板二 |

同类面板部署到内网后，由 role1 在本表加一行，指向它的目录和 [`site/resources/`](site/resources/) 中的清单。

内网的端口、目录、容器、看板和数据源清单见 [`site/内网现状.md`](site/内网现状.md)；每个目录改动后影响内网哪里，见 [`site/改动影响表.md`](site/改动影响表.md)。

## 角色与目录

三个角色：role1、role2、role3。各角色能改什么、在内网能做什么，见 [`AGENTS.md`](AGENTS.md)。

| 目录 | 修改者 | 其他角色 |
|---|---|---|
| `site/` | role1；`site/resources/` 下的清单由各角色维护自己的一份 | 只读 |
| `interface/` | role1 | 只读 |
| `panel1/` | role1 | role2 只读，复制到新目录另建 |
| `panel2-v3/` | role1（冻结） | 只读 |
| `panel2-v4/` | 按文件划分：部署、迁移、卸载和改动共用资源的文件归 role1，其余归 role3（见 [`panel2-v4/AGENTS.md`](panel2-v4/AGENTS.md)） | role1 审阅、打线上版本标记、在线上集群执行 |
| 同类面板的新目录 | role2 | 只读 |

## 阅读顺序

按 [`AGENTS.md`](AGENTS.md) 第 2 节的角色表。

## 新面板二的上线顺序

由 role1 在内网执行，每一步通过后再做下一步。线上集群只用 role1 在 test-glm53 复核后打过标记 `panel2-v4-online-<VERSION>` 的版本。

1. **test-glm53 验收。** 用真实请求复核第 6 步的失败项，确认采集进程的状态文档持续入库、请求可查、四条告警已加载（[`site/内网现状.md`](site/内网现状.md) 第 9 节第 3、7 项）。三个脚本已于 11-30 在现场替换，Grafana 凭据文件 `/root/.vllm-pd-grafana.env` 已建好（[`site/内网现状.md`](site/内网现状.md) 第 9 节第 9 项）：`panel1/tools/arrange_boards.py` 的修复版能读新面板二的集群目录（[`panel1/README.md`](panel1/README.md) 第 6 节）；面板一升级、`arrange_boards.py` 和检测脚本改从凭据文件读 Grafana 账号，迁移 glm53-1 时 `deploy.env` 改名不再影响它们。
2. **glm53-0、glm53-2 首装。** 两套目前只有面板一。各用注册表里已有的端口基数、独立的 ClickHouse 数据目录、自己的看板和数据源，面板一保留。装完一套，核对抓取和告警、执行 `arrange_boards.py apply`，再装下一套。
3. **glm53-1 迁移。** 最后做，先演练回退。迁移替换的内容和回退要恢复的内容见下表。
4. **验收与清理分开。** 每套确认面板一没有退化、新面板二持续入库后，再由 role1 单独决定删除旧表（`drop-old-tables`）和旧诊断文件；回退期内不删。旧表的保留期（`phase_line` 30 天、`diag_event` 15 天）在此期间照常生效。

| glm53-1 迁移的步骤（`panel2-v4/bin/`） | 替换或删除的内容 | 回退时恢复 |
|---|---|---|
| `migrate_deploy_env.sh split` | `deploy.env` 改名为 `deploy.env.before-t62`；集群目录的脚本和 `inventory.json` 打包进 `pack-before-t62.tar.gz`，换成新包的脚本 | 改回 `deploy.env`，从 `pack-before-t62.tar.gz` 解回脚本和 `inventory.json` |
| 节点 | 诊断补丁换成新方案（节点不再写诊断文件），proxy 上启动采集进程 | 旧补丁和节点的 `/data/pd-diag/conf`；停采集进程 |
| `migrate_deploy_env.sh retire-old` | 停拉取程序，删 Vector 容器，删旧告警规则文件 | 用 `panel2-v3/` 的部署包重新启动拉取程序和 Vector，恢复告警规则 |
| `panel2_cluster.sh add` | 同 UID 覆盖看板 `vllm-pd-request-glm53-1` 和数据源 `vllm-pd-clickhouse-glm53-1`；替换 `vllm-pd-prometheus-glm53-1` 中本集群的标记段；启动入库进程 | 停入库进程；用 `panel2-v3/` 的部署包重新导入看板、数据源和标记段 |
| 建表（`clickhouse/schema.sql`） | 新增四个表；`CREATE OR REPLACE VIEW vllm_pd.request_json` 替换旧方案的同名视图 | 用 `panel2-v3/` 的部署包重建旧视图 |
| `migrate_deploy_env.sh drop-old-tables --yes` | 删除旧方案的 9 个表和视图及 Vector 的数据卷 | 不可恢复，只在回退期结束后执行 |

回退完成后执行一次 `arrange_boards.py apply`。旧表还在，不等于旧服务能原样恢复：以上各项都恢复后，旧面板二才回到迁移前的状态。

## 目录

| 目录 | 内容 |
|---|---|
| `site/` | 内网现状（文档与 YAML）、改动影响表、只读检测脚本 `check_site_state.py` 及其说明和测试、各角色的内网资源清单（`resources/`） |
| `interface/` | 接口一：采集进程对入库进程提供的 HTTP 接口规范、JSON Schema、样例、模拟采集进程、接口校验脚本 |
| `panel1/` | 面板一 v1.2 部署包源码、升级脚本、加集群和整理文件夹的工具、测试 |
| `panel2-v3/` | 旧面板二部署包（线上 glm53-1 的版本） |
| `panel2-v4/` | 新面板二的监控机侧：入库进程、ClickHouse 建表、看板生成、告警规则、接口二 |

历史版本（旧部署包、补丁、现场手册）不在当前目录中，见 git 历史和 GitHub Release。集群侧的补丁与本仓库无关，不放在这里。
