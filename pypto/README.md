# pypto-serving ServingBench 离线资产

来源：pypto-serving 仓库分支 `servingbench-port-main-20261229` 提交 `5da20605` 的 `tools/servingbench/`。
这些文件不参与 pypto-serving 服务启动，仅用于 ServingBench 看板链路和离线分析。

| 文件 | 用途 |
|---|---|
| `pd_diag_fetcher.py` | 拉取 pypto-serving 的 `/pd_diag/v1/lines`（依赖外部 ServingBench checkout 的 v4.2 `pd_fetcher`） |
| `pd_ingest.py`、`pd_schema.sql` | 把 Fetcher 文档写入 ClickHouse `pypto_pd` |
| `pd_metrics_report.py` | 旧文本日志报告 |
| `servingbench_trace_align.py` | 按 Router 选取对齐 Prefill/Decode trace（依赖已安装的 pypto-serving 包） |
| `config/` | `fetcher.json`、`ingest.json`、`clickhouse.env`、`segments.json` 示例 |
| `dashboards/` | 三份 Grafana 看板 JSON |

pypto-serving 运行时通过 `--servingbench-trace [N]` 导出 trace，并提供 `/pd_diag/v1/lines` 诊断接口；本目录为离线消费端资产。
