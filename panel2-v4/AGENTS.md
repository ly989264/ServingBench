# panel2-v4/：按文件划分

本目录是新面板二。现行版本 v4.3 的源码在 `v4.3/`，含监控机侧和集群侧；`v4.2/` 是已被取代的 v4.2.x；两者以外的文件是 v4.0-extra，已被取代，只作参考。文件按下表划分，`v4.3/`、`v4.2/` 中的文件按同一标准归属（见「`v4.3/`、`v4.2/` 中的文件」）。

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
| ClickHouse 与接口二 | `clickhouse/`、`bin/clickhouse_up.sh`、`bin/clear_data.sh`、`interface/pd_diag_db_v1/`（以上为 v4.0-extra；v4.3 的建库与建账号文件在 `v4.3/monitor/`、`v4.3/dsv41-monitor/` 各集群目录的 `clickhouse/initdb/` 中，归属见下节） |
| 看板 | `grafana/`、`scripts/generate.py`、`scripts/segdef.py`、`bin/grafana_board.sh`、`bin/has_value.sh` |
| 告警规则与判定 | `prometheus/pd-ingest-rules.yml`、`scripts/criteria.py` |
| 检查与诊断 | `bin/verify.sh`、`scripts/verify_panel2.py`、`bin/postdeploy_check.sh`、`scripts/postdeploy.py`、`bin/coverage.sh`、`scripts/coverage.py`、`bin/diag.sh`、`scripts/diag.py`、`docs/` |
| 版本与说明 | `VERSION`、`README.md`、`.gitignore` |

## `v4.3/`、`v4.2/` 中的文件

| 归属 | 文件 |
|---|---|
| role1（`v4.3/`） | `site/`（集群侧脚本、`lib/node_agent.py`、`node.conf.example`、上线、看板标题修改、dsv4.1 监控端配置与线下测试四份操作单、`old_panel2_cleanup.py`）；`pd-diag-fetcher/`；`vllm-pd-grafana-panel2/node/`、`vllm-pd-grafana-panel2/profiles/`；`monitor/vllm-panel2/`、`monitor/rollback-vllm-panel2/`、`monitor/vllm-test-panel2/`、`monitor/rollback/`；`vllm-pd-grafana-panel2/scripts/fill_cluster.py`；`dsv41-monitor/`；`link-probe/`、`env-probe/`、`batch/`、`patch-precheck/`、`local-check/`；`tests/v43/make_panel2_release.sh` |
| role3（`v4.3/`） | `vllm-pd-grafana-panel2/ingest/`、`vllm-pd-grafana-panel2/clickhouse/`、`vllm-pd-grafana-panel2/scripts/generate.py`、`segdef.py`、`board_names.py`、`vllm-pd-grafana-panel2/grafana/`；`monitor/panel2_check.py`；`functest/` |
| role1（`v4.2/`） | `site/`（集群侧脚本、`lib/node_agent.py`、`node.conf.example`、两份操作单）；`pd-diag-fetcher/`（采集进程，运行在 proxy 容器中）；`vllm-pd-grafana-panel2/node/`、`vllm-pd-grafana-panel2/profiles/`（节点文件和段定义，装入 vLLM 容器）；`monitor/vllm-test-panel2/`、`monitor/rollback/`（项目文件）；`vllm-pd-grafana-panel2/scripts/fill_cluster.py`；`tests/v42/make_panel2_release.sh`（出包） |
| role3（`v4.2/`） | `vllm-pd-grafana-panel2/ingest/`、`vllm-pd-grafana-panel2/clickhouse/`、`vllm-pd-grafana-panel2/scripts/generate.py`、`segdef.py`、`board_names.py`、`vllm-pd-grafana-panel2/grafana/`；`monitor/panel2_check.py`；`functest/` |

`v4.2/pd-diag-fetcher/interface/pd_diag_v1/` 与仓库根目录的 `interface/pd_diag_v1/` 逐字节相同；`v4.3/` 中的副本只在采集进程目录一行（`/data/pd-diag-new/fetcher/`）及其校验和上不同。两者随接口一由 role1 修改。

`README.md` 第 5.4 节中 role1 文件的命令说明和第 5.7 节（迁移），由 role1 修改。

## role3 在内网

| 可以做 | 不能做 |
|---|---|
| 在 test-glm53 的集群目录执行本目录的命令：部署、升级、删除重装 | 在线上集群执行本目录的任何命令 |
| 经共用注册表登记 test-glm53 | 改动注册表中 test-glm53 以外的条目 |
| — | 改 test-glm53 的节点、proxy 和采集进程 |

需要改 role1 的文件时，在 PR 说明里写明原因，由 role1 审阅。其余见根目录 `AGENTS.md`。
