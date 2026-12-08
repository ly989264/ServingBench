# monitor/：监控机面板的目录布局、工具与探测脚本

监控机上的全部面板放在 `/data/grafana/panels/` 下，按项目组织，共用一个由 compose 管理的 Grafana。本目录存放这套布局的源文件：

| 路径 | 内容 | 监控机上的位置 |
|---|---|---|
| [`panels/tools/`](panels/tools/) | 日常工具 `panel1_render.py`、`grafana_reload.py`、`grafana_folders.py`、`grafana_export.py`、`port_check.py`，整理脚本 `migrate.py`，说明 [`README.md`](panels/tools/README.md) | `/data/grafana/panels/tools/` |
| [`panels/grafana/`](panels/grafana/) | 共用 Grafana 的 `compose.yaml`（compose 项目 `vllm-grafana`）、`.env`（镜像与 ClickHouse 插件版本）、文件夹布局模板 `folders.yaml`、Grafana 无法启动时的恢复步骤 `RECOVERY.md` | `/data/grafana/panels/grafana/` |
| [`panels/projects/`](panels/projects/) | 五个项目的骨架：`.env`、两个预置文件；两个面板一项目另有 `compose.yaml` 模板（端口由整理第 0 步的记录填入） | `/data/grafana/panels/projects/` |
| [`MIGRATION.zh-CN.md`](MIGRATION.zh-CN.md) | 面板整理操作单（第 0–5 步及回退），已在现场执行完毕，作为记录保留 | — |
| [`ops/`](ops/) | 监控机 Grafana 面板操作说明（面板一、面板二删除、面板二 ClickHouse 改设置、自定义看板、Grafana 数据源、文件夹；日常检查、容器状态与日志、磁盘占用、ClickHouse 只读查询、重启、Prometheus 保留时间、Grafana 导出与管理员口令；每步带回退）、pypto-test 看板修改说明、附带的只读检查脚本 `panels_check.py`、口令更换脚本 `panel2_password.py`、`SHA256SUMS`、实验室走查记录 | 两个脚本放到 `/data/grafana/panels/tools/` |
| [`probe/`](probe/) | 只读探测脚本 `panels_probe.py`、[使用说明](probe/探测脚本使用说明.zh-CN.md)、`SHA256SUMS`：逐项核对监控机现状 | 监控机 `/root/panels_probe.py` |

整理包中的面板一 v1.2 离线部署包 `vllm-pd-grafana-panel1-v1.2.tar.gz`（sha256 前 16 位 `55847494eb65fe81`）不放在本目录：它是 [`panel1/pack/`](../panel1/pack/) 的打包结果，监控机上在 `/data/grafana/panels/offline/`，解到 `releases/<项目>/v1.2/` 后由 `panel1_render.py` 读取其中的看板模板和抓取配置生成程序。

目录、项目、端口段和各集群的位置见 [`site/内网现状.md`](../site/内网现状.md)；改动影响见 [`site/改动影响表.md`](../site/改动影响表.md)。
