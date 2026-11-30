# panel1/：只由 role1 修改

- 本目录对应线上 8 个集群在用的面板一 v1.2，只由 role1 修改。
- role2 把本目录复制到仓库根目录下的新目录再改，并按下表取值。

| 项 | 取值 |
|---|---|
| 注册表 | 自己的注册表文件：执行部署命令前设置 `VLLM_PD_REGISTRY=<自己的注册表文件>` |
| 端口 | 副本 `scripts/names.py` 中的自动分配范围 `PORT_FIRST, PORT_LAST, PORT_STEP` 改为从 20000 起 |
| Prometheus | 自己的容器。面板一的 Prometheus 只作为数据源读取，不向它的 `prometheus.yml` 加抓取任务。读取时建自己的数据源：UID 用自己的前缀并带集群名，地址为 `vllm-pd-prometheus-<集群>:9090`；看板不引用 role1 的数据源 UID `prometheus-<集群>` |
| Grafana 文件夹 | 自己的顶层文件夹：`--model-group` 写这个文件夹的名称，部署包按名称在顶层查找，没有时新建 |
| 工具 | 不使用 `tools/arrange_boards.py`、`tools/panel1_upgrade.py` |

- 其余见根目录 `AGENTS.md`。
