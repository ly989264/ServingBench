# 给 agent 的指引

本仓库维护内网 vLLM P/D 集群的监控面板，并记录内网现状。仓库公开。

## 1. 角色

开始工作前确认你替哪个角色工作。对话里没有说明时先问；确认之前不改文件，不在内网执行命令。

| 角色 | 工作内容 |
|---|---|
| role1 | 维护面板一、旧面板二、接口一、`site/`，以及 `panel2-v4/` 中用于部署、迁移、卸载和改动共用资源的文件；管理监控机的共用资源，执行线上集群的全部部署，为新面板二的线上版本打标记 |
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
| role2 | 部署、升级、删除带自己前缀的资源；经 Grafana API 向自己的顶层文件夹导入看板和数据源；把面板一的 Prometheus 作为数据源读取：建自己的数据源，UID 用自己的前缀并带集群名，地址为 `vllm-pd-prometheus-<集群>:9090` | 写共用注册表；改面板一 Prometheus 的配置；在看板中引用 role1 的数据源 UID `prometheus-<集群>`；向其他文件夹放看板；使用 18100–19990 的端口；执行第 5 节的命令 |
| role3 | test-glm53 监控机一侧的部署、升级、删除重装，经共用注册表登记，只动 test-glm53 一条 | 在线上集群执行 `panel2-v4/` 的命令；改 test-glm53 的节点、proxy 和采集进程；使用 18190–18199 以外的端口；执行第 5 节的命令 |

- test-glm53 由三个角色共用，可以删除重装。删除前确认注册表里仍有 glm53-1 的面板二条目，删除命令不带 `--last`。
- 线上集群：glm53-0、glm53-1、glm53-2、dsv41-flash-1 至 dsv41-flash-5。
- Grafana 共用一个账号，读自凭据文件 `/root/.vllm-pd-grafana.env`。该文件由 root 所有、权限 600，只由 role1 维护，role2 和 role3 只读。凭据文件建好之前，用 `/data/grafana/vllm-pd-grafana-panel2/glm53-1/deploy.env`。

## 4. 命名与端口

| 项 | role1 | role2 | role3 |
|---|---|---|---|
| 资源名称（容器、数据卷、目录、看板 UID、数据源 UID） | 以 `vllm-pd-` 开头；面板一的数据源 UID 为 `prometheus-<集群>` | 自己的前缀并带集群名，不用左列两种形式 | test-glm53 上部署包生成的名称，以 `vllm-pd-` 开头、含 `test-glm53`。这些资源是例外，归本角色 |
| 看板标题 | 「vLLM 服务侧监控面板 …」「vLLM 请求侧拆解面板」 | 不以「vLLM 服务侧监控面板」开头，不与两种面板二标题相同 | 部署包生成的标题 |
| Grafana 文件夹 | `GLM-5.3`、`dsv4.1-flash` 及其子文件夹 | 自己的顶层文件夹，名称不与已有的顶层文件夹相同 | `GLM-5.3-test` |
| 端口 | 18100–19990（部署包自动分配的范围） | 从 20000 起，每个集群 10 个，部署前确认空闲 | 18190–18199 |
| 注册表 | `/root/.vllm-pd-clusters.json` | 自己的注册表文件，由 `VLLM_PD_REGISTRY` 指定 | 共用注册表中的 test-glm53 条目 |

## 5. 危险命令

role1 执行前先做只读核对；role2、role3 不执行。

| 命令或操作 | 后果 |
|---|---|
| `docker system prune`、`docker volume prune`、重启 docker | 影响监控机上的推理容器；删除数据卷 |
| 重启、停止、重建 `vllm-pd-grafana`；删除或重建 docker 网络 `vllm-pd-monitor` | 全部线上看板不可用 |
| 插件尚未安装时执行 `bin/grafana_plugin.sh`；`bin/monitor_down.sh --last` | 重启共用 Grafana；`--last` 还卸载线上面板二所用的 ClickHouse 插件 |
| 注册表中没有其他面板二集群时执行 `bin/panel2_cluster.sh remove` | 自动加 `--last`，后果同上 |
| 手工修改 `/root/.vllm-pd-clusters.json` | 部署脚本和整理脚本读错 |
| 对 role1 的集群执行 `panel1_cluster.sh add`、`panel1_upgrade.py apply`、`arrange_boards.py apply` | 改动线上看板、文件夹和面板一 Prometheus 的配置 |
| `migrate_deploy_env.sh` 的任一子命令 | 迁移线上面板二；`drop-old-tables` 不可恢复 |
| 改动 `/data/clickhouse-glm53-1`、`/data/grafana/vllm-timing/`、Grafana 的 provisioning 挂载目录、节点的 `/data/pd-diag/` | 线上面板二或 Grafana 失效 |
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
4. role1 对已登记集群执行 add、update、rollback 之后，执行一次 `panel1/tools/arrange_boards.py apply`。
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
