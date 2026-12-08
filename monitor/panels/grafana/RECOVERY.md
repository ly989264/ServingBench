# Grafana 启动失败的恢复步骤

适用情况：Grafana 容器 `vllm-pd-grafana` 启动后立即退出，或 `docker ps` 中显示为 `Restarting`。最常见的原因是某个预置文件格式错误，或预置文件目录中的链接指向的文件已不存在。全部命令以 root 在监控机上执行。

## 1. 查看报错

```
docker logs --tail 50 vllm-pd-grafana 2>&1 | grep -i error
```

报错分两种：

- 写出了文件路径，例如 `open /etc/grafana/provisioning/datasources/vllm-panel1.yaml: no such file or directory`：链接失效。
- 只给出 YAML 行号，例如 `yaml: line 12: did not find expected key`：某个预置文件格式错误。

## 2. 移走出错的文件

链接失效时，删除报错中的那个链接（容器内路径 `/etc/grafana/provisioning/` 对应监控机上的 `/data/grafana/panels/grafana/provisioning/`）：

```
rm /data/grafana/panels/grafana/provisioning/datasources/<项目>.yaml
```

格式错误时，找出最近改动的数据源文件和提供者文件，把最近改动的那个移到 `backup/`：

```
ls -lt /data/grafana/panels/projects/*/grafana/*.yaml | head -5
mkdir -p /data/grafana/panels/backup/$(date +%Y%m%d-%H%M)-recovery
mv <最近改动的文件> /data/grafana/panels/backup/$(date +%Y%m%d-%H%M)-recovery/
```

移走的是某个项目的 `datasources.yaml` 或 `dashboards.yaml` 时，链接随之失效，还要按上一种情况删除对应的链接。

## 3. 启动 Grafana 并通知

```
docker start vllm-pd-grafana
docker ps --filter name=vllm-pd-grafana --format '{{.Status}}'
```

状态为 `Up` 后，通知该文件所属项目的操作者：该项目的数据源或看板在文件改正之前不可用。改正后放回文件、重建链接，执行 `tools/grafana_reload.py`，两类都返回 200 即恢复。

## 4. 数据卷中的内容

Grafana 的数据卷 `vllm-pd-grafana-data` 挂载为容器内的 `/var/lib/grafana`。其中的内容分两类：

- 可以从文件重建：数据源和看板提供者来自各项目 `grafana/` 下的预置文件，看板来自各看板目录中的文件，由 `tools/grafana_reload.py` 重新读取；文件夹按 `grafana/folders.yaml` 由 `tools/grafana_folders.py` 建立。
- 只在数据卷中：Grafana 自身的数据库 `grafana.db`，其中有管理员账号与口令、其他用户、标注、服务账号与令牌；以及安装在 `/var/lib/grafana/plugins/` 下的插件，包括面板二使用的 ClickHouse 插件。

环境变量 `GF_SECURITY_ADMIN_PASSWORD` 只在数据库首次建立时生效，现场的 `compose.yaml` 不写这个变量（`monitor/MIGRATION.zh-CN.md` 第 2 步）。数据卷丢失后，Grafana 以新建的数据库启动，凭据文件 `/root/.vllm-pd-grafana.env` 中的口令随之失效，ClickHouse 插件需要重新安装。更换管理员口令见操作说明第 30 节。
