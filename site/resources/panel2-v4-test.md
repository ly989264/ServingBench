# 内网资源清单：role3

本清单由 role3 维护，列出本角色在内网建的资源。部署或删除资源后更新。只写占位符，不写现场地址、个人目录和口令。

test-glm53 的新面板二：已部署 v4.2（项目 `vllm-test-panel2`），待按增量更新操作单升级到 v4.2.1。源码见 `panel2-v4/v4.2/`。

| 资源类型 | 名称 | 端口 | 所在目录或数据卷 | 部署的版本或提交 | 更新日期 |
|---|---|---|---|---|---|
| 容器 | `vllm-test-panel2-clickhouse-test-glm53` | 18190（ClickHouse HTTP） | 数据 `/data/vllm-test-panel2-clickhouse-test-glm53/` | v4.2 | 2026-12-02 |
| 容器 | `vllm-test-panel2-ingest-test-glm53`（入库进程） | 18191（状态端口） | 发布目录 `/data/grafana/panels/releases/vllm-test-panel2/v4.2/`，只读挂载 | v4.2 | 2026-12-02 |
| 容器 | `vllm-test-panel2-init-test-glm53`（建表任务，执行完退出） | — | 同上 | v4.2 | 2026-12-02 |
| compose 服务 | `board-test-glm53`（生成看板任务，`docker compose run --rm` 执行，不常驻） | — | 同上 | v4.2 | 2026-12-02 |
| 数据卷 | 无（数据在主机目录） | | | | 2026-12-02 |
| 目录 | 项目目录 `/data/grafana/panels/projects/vllm-test-panel2/`；发布目录 `/data/grafana/panels/releases/vllm-test-panel2/v4.2/` | | | v4.2 | 2026-12-02 |
| 目录（集群侧） | 各 vLLM 容器内 `/data/pd-diag/`（节点文件、安装备份）；proxy 容器内 `/data/pd-diag/fetcher/`（采集进程，端口 9300） | 9300 | | v4.2 | 2026-12-02 |
| 看板 | `vllm-test-panel2-request-test-glm53`「面板二：请求时延拆解（P / D）（test-glm53）」，由预置文件读取 | | `clusters/test-glm53/boards/` | v4.2 | 2026-12-02 |
| 数据源 | `vllm-test-panel2-clickhouse-test-glm53`，由预置文件读取 | | `grafana/datasources.yaml` | v4.2 | 2026-12-02 |
| Grafana 文件夹 | `GLM-5.3-test` | | | — | 2026-12-02 |
| Prometheus 抓取任务 | 无 | | | — | 2026-12-02 |
