# panel2-v4/：按文件划分

本目录是新面板二的监控机侧。文件按下表划分。

| 归属 | 标准 |
|---|---|
| role1 | 用于部署、迁移、卸载的文件，以及会改动共用资源的文件（注册表、共用 Grafana 及其插件、面板一的 Prometheus） |
| role3 | 其余文件：在 test-glm53 上运行不影响共用资源和线上集群；进入线上只经 role1 打标记的版本 |

## 归 role1 的文件

| 文件 | 原因 |
|---|---|
| `AGENTS.md`、`CLAUDE.md` | 本目录的划分规则 |
| `bin/panel2_cluster.sh`、`bin/lib.sh`、`scripts/cluster_files.py` | 部署入口和公共函数；写三份配置文件和注册表 |
| `scripts/names.py` | 注册表的格式、锁和端口分配；与 `panel1/`、`panel2-v3/` 中的两份逐字节相同 |
| `bin/migrate_deploy_env.sh` | glm53-1 的迁移；`drop-old-tables` 不可恢复 |
| `bin/monitor_down.sh`、`bin/uninstall_old.sh`、`scripts/uninstall_old.py` | 卸载；`--last` 卸载共用 Grafana 的插件并重启 Grafana |
| `bin/grafana_plugin.sh`、`bin/fetch_offline.sh`、`scripts/grafana_api.py` | 共用 Grafana 的插件、文件夹查找、数据源和看板的导入与删除 |
| `bin/prometheus_job.sh`、`scripts/prometheus_merge.py` | 线上集群写的是面板一的 Prometheus |
| `scripts/safety.py`、`bin/make_pack.sh` | 升级安全检查；出包时写出它核对的 `SHA256SUMS` |
| `bin/check_cpu.sh` | 首装前的监控机预检 |

## 归 role3 的文件

| 部分 | 文件 |
|---|---|
| 入库进程 | `ingest/pd_ingest.py`、`bin/ingest.sh` |
| ClickHouse 与接口二 | `clickhouse/`、`bin/clickhouse_up.sh`、`bin/clear_data.sh`、`interface/pd_diag_db_v1/` |
| 看板 | `grafana/`、`scripts/generate.py`、`scripts/segdef.py`、`bin/grafana_board.sh`、`bin/has_value.sh` |
| 告警规则与判定 | `prometheus/pd-ingest-rules.yml`、`scripts/criteria.py` |
| 检查与诊断 | `bin/verify.sh`、`scripts/verify_panel2.py`、`bin/postdeploy_check.sh`、`scripts/postdeploy.py`、`bin/coverage.sh`、`scripts/coverage.py`、`bin/diag.sh`、`scripts/diag.py`、`docs/` |
| 版本与说明 | `VERSION`、`README.md`、`.gitignore` |

`README.md` 第 4 节中 role1 文件的命令说明和第 7 节（迁移），由 role1 修改。

## role3 在内网

| 可以做 | 不能做 |
|---|---|
| 在 test-glm53 的集群目录执行本目录的命令：部署、升级、删除重装 | 在线上集群执行本目录的任何命令 |
| 经共用注册表登记 test-glm53 | 改动注册表中 test-glm53 以外的条目 |
| — | 改 test-glm53 的节点、proxy 和采集进程 |

需要改 role1 的文件时，在 PR 说明里写明原因，由 role1 审阅。其余见根目录 `AGENTS.md`。
