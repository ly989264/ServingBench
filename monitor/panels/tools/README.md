# tools

监控机上位于 `/data/grafana/panels/tools/`。五个脚本只用 Python 标准库，以 root 执行，都有 `--help`，能重复执行，结果相同。访问 Grafana 的三个脚本从凭据文件 `/root/.vllm-pd-grafana.env` 读取 `GRAFANA_URL`、`GRAFANA_USER`、`GRAFANA_PASSWORD`（或 `GRAFANA_TOKEN`）。

| 脚本 | 作用 | 会改动什么 |
|---|---|---|
| `grafana_reload.py [--only datasources\|dashboards]` | 让 Grafana 重新读取数据源和看板提供者两类预置文件，不重启 Grafana | Grafana 中的数据源和提供者（按预置文件） |
| `grafana_folders.py [--check]` | 按 `grafana/folders.yaml` 建立缺少的文件夹，改正名称和上级 | Grafana 中的文件夹，不删除 |
| `panel1_render.py <项目> [--cluster <集群>] [--check]` | 按项目 `.env` 中的 `PANEL1_VERSION` 读发布目录，生成各集群的 `prometheus.yml`、两张看板和项目的两个预置文件；`--check` 只显示差异，并列出版本与 `.env` 不一致的集群 | 项目目录中的生成文件 |
| `grafana_export.py --out <目录> [--folder <UID> \| --uid <UID>]` | 把现有看板、数据源和文件夹导出成文件 | 只读 |
| `port_check.py [端口或范围 …]` | 检查各项目声明的主机端口是否被占用、是否重复，各项目端口段的余量 | 只读 |

整理脚本 `migrate.py` 只在迁移时使用，按整理操作单 `MIGRATION.zh-CN.md` 的第 0–5 步分为子命令（`record`、`prepare`、`grafana`、`panel1`、`old-tools`、`legacy`，以及第 2、3、5 步的回退子命令）；`migrate.py --help` 列出全部子命令。

退出码：0 成功；1 发现问题（重新加载失败、文件夹不一致、端口冲突）；2 读取出错或参数错误。
