# 给 agent 的指引

本仓库维护内网 vLLM P/D 集群的监控面板，并记录内网现状。仓库公开。

## 1. 角色

开始工作前确认你替哪个角色工作。对话里没有说明时先问；确认之前不改文件，不在内网执行命令。

| 角色 | 工作内容 |
|---|---|
| role1 | 维护面板一、旧面板二、接口一、`site/`、`monitor/`，以及 `panel2-v4/` 中用于部署、迁移、卸载和改动共用资源的文件；管理监控机的共用资源，执行线上集群的全部部署，为新面板二的线上版本打标记 |
| role2 | 参照面板一为其他服务新建同类面板，维护仓库根目录下自己的新目录和 `site/resources/similar-panels.md`，自己部署到内网 |
| role3 | 开发新面板二的入库进程、ClickHouse 和看板，维护 `panel2-v4/` 中其余的文件和 `site/resources/panel2-v4-test.md`，自己部署到 test-glm53 |

## 2. 阅读顺序与可改的文件

| 角色 | 阅读顺序 | 可改的文件 |
|---|---|---|
| role1 | `README.md` → `site/内网现状.md` → `site/改动影响表.md` → 各目录 `README.md` | 全部 |
| role2 | `README.md` → `site/内网现状.md` → `site/改动影响表.md` → `panel1/AGENTS.md` → `panel1/README.md` 第 7 节 | 仓库根目录下自己的新目录；`site/resources/similar-panels.md` |
| role3 | `README.md` → `site/内网现状.md` → `site/改动影响表.md` → `interface/README.md` → `panel2-v4/AGENTS.md` → `panel2-v4/README.md` | `panel2-v4/AGENTS.md` 中归本角色的文件；`site/resources/panel2-v4-test.md` |

其余文件不改，发现缺陷报给 role1。

## 3. 内网操作

| 角色 | 可以做 | 不能做 |
|---|---|---|
| role1 | 全部；执行第 5 节的命令前先做只读核对 | — |
| role2 | 在项目 `other-panel1` 中部署、升级、删除带自己前缀的资源：看板文件放进 `projects/other-panel1/<自己的目录>/`，看板提供者和数据源写进该项目的两个预置文件，执行 `tools/grafana_reload.py`；把面板一的 Prometheus 作为数据源读取：建自己的数据源，UID 用自己的前缀并带集群名，地址为该集群的 Prometheus 容器名加 `:9090` | 改其他项目的文件和 `grafana/provisioning/`；改面板一 Prometheus 的配置；在看板中引用 role1 的数据源 UID；向其他文件夹放看板；使用 `other-panel1` 端口段 20000–20990 以外的端口；执行第 5 节的命令 |
| role3 | test-glm53 监控机一侧的部署、升级、删除重装，只动项目 `vllm-test-panel2` 中 test-glm53 的文件 | 在线上集群执行 `panel2-v4/` 的命令；改 test-glm53 的节点、proxy 和采集进程；使用 18190–18199 以外的端口；执行第 5 节的命令 |

- test-glm53 由三个角色共用，可以删除重装。它的面板一在项目 `vllm-test-panel1`，新面板二在项目 `vllm-test-panel2`。
- 线上集群：glm53-0、glm53-1、glm53-2、dsv41-flash-1 至 dsv41-flash-5。
- 监控机上全部面板在 `/data/grafana/panels/` 下，按项目组织，共用一个由 compose 管理的 Grafana；布局、项目和端口段见 `site/内网现状.md` 第 2、3 节，工具见 `monitor/`。
- Grafana 共用一个账号，读自凭据文件 `/root/.vllm-pd-grafana.env`。该文件已在监控机上建好，由 root 所有、权限 600，只由 role1 维护，role2 和 role3 只读。

## 4. 命名与端口

| 项 | role1 | role2 | role3 |
|---|---|---|---|
| 资源名称（容器、数据卷、目录、看板 UID、数据源 UID） | 整理前已有的沿用原名（`vllm-pd-` 开头，面板一数据源 UID `prometheus-<集群>`）；新增的以项目名开头（`site/内网现状.md` 第 3 节） | 自己的前缀并带集群名，不用左列各种形式 | test-glm53 新面板二部署材料生成的名称，以 `vllm-test-panel2-` 开头、含 `test-glm53`。这些资源是例外，归本角色 |
| 看板标题 | 「vLLM 服务侧监控面板 …」「vLLM 请求侧拆解面板」 | 不以「vLLM 服务侧监控面板」开头，不与两种面板二标题相同 | 部署包生成的标题 |
| Grafana 文件夹 | `GLM-5.3`、`dsv4.1-flash` 及其子文件夹；全部文件夹写在 `grafana/folders.yaml` | 自己的顶层文件夹，名称不与已有的顶层文件夹相同，由 role1 加入 `folders.yaml` | `GLM-5.3-test` |
| 端口 | 已有集群沿用 18100–18192 中的原端口；新增集群用项目的端口段：`vllm-panel1` 18200–18990、`vllm-test-panel1` 19000–19990、`vllm-panel2` 21000–21990、`vllm-test-panel2` 22000–22990 | `other-panel1` 的端口段 20000–20990，每个集群 10 个，用 `tools/port_check.py` 确认空闲 | 18190–18199 |
| 注册表 | 不再使用：glm53-1 旧面板二卸载后没有工具读取 `/root/.vllm-pd-clusters.json`，新集群不登记 | 不写 `/root/.vllm-pd-clusters.json` | 不写 `/root/.vllm-pd-clusters.json` |

## 5. 危险命令

role1 执行前先做只读核对；role2、role3 不执行。

| 命令或操作 | 后果 |
|---|---|
| `docker system prune`、`docker volume prune`、重启 docker | 影响监控机上的推理容器；删除数据卷 |
| 重启、停止、重建 `vllm-pd-grafana`（含在 `grafana/` 中执行 `docker compose down`、`up --force-recreate`）；删除或重建 docker 网络 `vllm-pd-monitor` | 全部线上看板不可用 |
| 往 `grafana/provisioning/` 放文件；预置文件改错后不恢复；含口令的数据源文件权限改为 600 | 全部数据源或提供者的重新加载失败，Grafana 重启时无法启动 |
| 插件尚未安装时执行 `bin/grafana_plugin.sh`；`bin/monitor_down.sh --last` | 重启共用 Grafana；`--last` 还卸载线上面板二所用的 ClickHouse 插件 |
| 注册表中没有其他面板二集群时执行 `bin/panel2_cluster.sh remove` | 自动加 `--last`，后果同上 |
| 执行已退役的旧面板一工具 `panel1_cluster.sh`、`panel1_upgrade.py`、`arrange_boards.py` | 看板已由预置文件管理，经接口写入被拒绝；可能改动面板一 Prometheus 和文件夹 |
| `tools/migrate.py` 的任一子命令 | 整理已完成；重跑会改动预置文件、容器和文件夹 |
| `migrate_deploy_env.sh` 的任一子命令 | 迁移线上面板二；`drop-old-tables` 不可恢复 |
| 改动 `/data/vllm-panel2-clickhouse-<集群>/`、节点和容器中的 `/data/pd-diag-new/`、`/data/grafana/vllm-pd-grafana-panel1/glm53-1/prometheus/`；删除 `/data/clickhouse-glm53-1` 和旧面板二卸载时移出的目录（`backup/<日期时间>-old-panel2/`、glm53-1 节点的 `/data/pd-diag-old-panel2-<日期时间>/`） | 线上面板二、glm53-1 面板一或其告警失效；旧面板二的数据和回退所需的目录丢失 |
| 经 Grafana API 删除或移动不属于自己的看板、数据源、文件夹 | 线上看板丢失 |

## 6. 交付方式

1. 改动经分支和 PR 合入 main，不直接推送 main。
2. PR 说明写明：改了哪些文件；是否涉及 role1 的文件；本地或 test-glm53 上的检查结果。role3 另写两项：是否改了表的固定列（改了附 `ALTER TABLE` 语句）；接口二主版本是否变化。
3. 在内网部署或删除资源后，更新 `site/resources/` 下自己的清单。
4. 新面板二用于线上的版本，由 role1 在 test-glm53 复核后打标记 `panel2-v4-online-<VERSION>`。线上集群只用打过标记的版本。
5. 仓库里的改动不会自动到达内网。

## 7. 通用规则

1. 面板二的段严格等于 role1 的 L1/L2/L3 名单。段的增减只经接口一到达，看板不自行加段。
2. 只显示数据里有的内容：不推断、不分摊、不补算，没有的段留空。
3. 段名单、显示项和范围由 role1 决定；实现上的取舍写进对应目录的 `README.md`。
4. 面板一的看板、数据源和抓取配置由 `monitor/panels/tools/panel1_render.py` 按项目 `.env` 中的版本生成，不手改生成的文件；文件夹只经 `grafana/folders.yaml` 和 `grafana_folders.py` 调整。
5. 升级脚本只按升级安全设闸，不按测试数据或模拟数据的准确性设闸。
6. 看板的布局：
   - 图例放在图下方；
   - 只有一个实例下拉框，名称为 P0..Pn、D0..Dm；
   - P 看板不设 D 过滤，D 看板不设 P 过滤；
   - 不放解释性文字。
7. ClickHouse 内存上限 `CLICKHOUSE_MAX_SERVER_MEMORY_MB` 不低于 1500。
8. 现场值不写进仓库，包括内网地址、主机名、个人目录、工号、口令。
   - 新写的示例地址只用 10.1.x.x；`panel1/`、`panel2-v3/` 交付件中原有的实验室地址保持原样。
   - 提交前检查改动里没有现场值、本机路径和邮箱。

## 8. 参考

| 需要 | 查阅 |
|---|---|
| 改一个文件会影响内网哪里 | `site/改动影响表.md` |
| 接口变更流程 | `interface/README.md` |
| 现场真实值的查法 | `site/内网现状.md` 附录 A |
