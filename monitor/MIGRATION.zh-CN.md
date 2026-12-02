# 监控机面板整理操作单

本操作单把监控机上现有的面板整理为《内网面板部署方案（按项目组织）》（以下称「方案」）规定的五个项目，对应方案附录 I.1 的第 0–5 步。整理只改变文件的存放位置和管理方式：看板的网址、文件夹、标题、数据源名称和历史数据都不变。glm53-1 的旧面板二不动，`vllm-panel2` 和 `vllm-test-panel2` 整理后为空。

## 约定

- 全部命令以 root 在监控机上执行，按顺序执行。
- 每一步执行一条命令，只看最后一行：
  - `RESULT: OK`：该步完成，做下一步；
  - `RESULT: FAIL：…`：停下，不做下一步，带回屏幕上以「不通过」开头的行。
- 整理由整理脚本 `migrate.py` 完成，每一步对应一个子命令。全部核对和比较都由脚本完成：每项核对打印一行「通过」或「不通过：原因」；有一项不通过即停止，不做后续改动。各工具的完整输出写到记录目录的 `logs/` 下，供查找原因。
- 第 0 步建立记录目录 `/data/grafana/panels/backup/<日期时间>-migration/`（以下称「记录目录」）。以后各步需要的现场值，例如端口、文件夹 UID、原容器的参数，都由脚本从记录目录读取。
- 每一步可以单独回退，回退只撤销该步。回退后重做该步，再执行该步的命令即可。
- 整理包 `panels-migration.tar.gz` 先拷到监控机的 `/root/`。包中内容：

| 路径 | 内容 |
|---|---|
| `MIGRATION.zh-CN.md` | 本操作单 |
| `panels/tools/` | 整理脚本 `migrate.py`、五个日常工具和说明 `README.md`（方案附录 F） |
| `panels/grafana/` | Grafana 的 `compose.yaml`、`.env`、`folders.yaml` 模板、恢复步骤 `RECOVERY.md` |
| `panels/projects/` | 五个项目的骨架：`.env`、两个内容为空的预置文件；两个面板一项目另有 `compose.yaml` 模板 |
| `panels/offline/` | 面板一 v1.2 部署包 `vllm-pd-grafana-panel1-v1.2.tar.gz` 及其 SHA-256 校验文件 |
| `panels/releases/`、`panels/backup/` | 空目录 |

## 需要人工决定的情况

脚本遇到以下情况时停下，「不通过」一行写明原因，按下表处理。其他「不通过」一律带回，不自行处理。

| 「不通过」的内容 | 处理 |
|---|---|
| 第 0 步：没有 docker compose 命令，或版本低于 v2 | 把官方 compose 插件（一个文件）拷到 `/usr/local/lib/docker/cli-plugins/docker-compose` 并加执行权限；然后按「不通过」一行的提示把记录目录移到别处，重新执行第 0 步 |
| 第 0 步：Grafana 版本不是 12.4.2 | 停止整理 |
| 第 0 步：环境变量含口令 | 带回，先确定口令的存放方式，再继续整理 |
| 第 4 步：有定时任务使用旧工具 | 用 `crontab -e` 删除列出的任务，再执行第 4 步的命令 |
| 第 5 步：数据源有口令 | 按第 5 步中的说明填入口令，再执行第 5 步的命令 |
| 第 5 步：`grafana/provisioning/datasources/` 中的文件内容无法识别，或其中的数据源不由任何项目提供，或要删除的数据源目前存在 | 带回，确定该文件归属的项目后再继续整理 |

## 第 0 步　只读记录与核对

**做什么。** 解开整理包；记录现有容器的参数和挂载、Grafana 的环境变量和预置文件目录，导出 Grafana 中的全部看板、数据源和文件夹，记录旧部署的残留；然后核对：docker compose 和 Grafana 的版本，预期的容器都在，Grafana 的设置都能写进 `compose.yaml`，pypto-test 链接，旧面板二的告警标记段只在 glm53-1，每个集群的两张看板和数据源，pypto-test 看板用到的数据源。本步不改动任何内容。

解开整理包：

```bash
tar -xzf /root/panels-migration.tar.gz -C /root/
```

记录并核对：

```bash
python3 /root/panels-migration/panels/tools/migrate.py record
```

**应看到。** 最后一行 `RESULT: OK`。

**网页上看到什么。** 没有变化。

**回退。** 不需要。

## 第 1 步　建立目录

**做什么。** 把整理包内容复制到 `/data/grafana/panels/`，属主改为 `root:root`；校验面板一 v1.2 部署包并解到两个面板一项目的发布目录；由第 0 步导出的文件夹写 `grafana/folders.yaml` 并与 Grafana 核对；在预置文件目录中建立五个项目的十个链接；按第 0 步记录的端口填写两个面板一项目的 `compose.yaml`，并核对容器名、端口、数据卷与原容器相同；端口核对。本步不影响运行中的容器。

```bash
python3 /root/panels-migration/panels/tools/migrate.py prepare
```

**应看到。** 最后一行 `RESULT: OK`。

**网页上看到什么。** 没有变化。

**回退。** 先把记录目录所在的 `backup/` 移出，再删除新目录：

```bash
mv /data/grafana/panels/backup /root/panels-backup
```

```bash
rm -rf /data/grafana/panels
```

重做本步前，把 `backup/` 移回：

```bash
mkdir -p /data/grafana/panels
```

```bash
mv /root/panels-backup /data/grafana/panels/backup
```

## 第 2 步　Grafana 改由 compose 管理

**做什么。** 核对原 Grafana 容器的设置都能写进 `grafana/compose.yaml`，镜像 ID 与原容器相同，然后给镜像加版本标签 `grafana/grafana:12.4.2`；把原预置文件目录和看板目录复制到 `grafana/provisioning/` 和 `grafana/legacy-dashboards/`；按第 0 步的记录写 `compose.yaml` 的环境变量、重启策略和用户，核对与原容器相同；删除原容器，由 `docker compose up -d` 重建；把链接 `/data/grafana/pypto-test` 改指向副本；重新加载、导出，核对看板、数据源和数量与第 0 步相同。

环境变量 `GF_SECURITY_ADMIN_PASSWORD` 不写入 `compose.yaml`：它只在 Grafana 数据库首次建立时生效，现有数据卷中的管理员账号不受影响，凭据文件 `/root/.vllm-pd-grafana.env` 仍然有效。

```bash
python3 /data/grafana/panels/tools/migrate.py grafana
```

**应看到。** 最后一行 `RESULT: OK`。

**网页上看到什么。** 重建期间（实验室约 1.5 秒）网页无法打开或提示连接失败；之后 Dashboards 页面的文件夹和看板与整理前相同。需要重新登录时用原账号。

**回退。** 停止由 compose 管理的 Grafana，按第 0 步记录的参数重建原容器，链接改回原指向，然后核对挂载、看板和数据源与第 0 步相同：

```bash
python3 /data/grafana/panels/tools/migrate.py grafana-rollback
```

应看到最后一行 `RESULT: OK`。原容器重建所用的 `docker run` 参数写在记录目录的 `logs/docker-run-vllm-pd-grafana.txt`（口令显示为 `***`）。回退期间在原目录中所做的修改，重做本步时随之复制到新目录。

## 第 3 步　接管两个面板一项目的集群

**做什么。** 为 `vllm-panel1` 的 8 个集群和 `vllm-test-panel1` 的 test-glm53 按现有名称写 `cluster.env`，复制原清单 `inventory.json`；用 `panel1_render.py` 生成看板、`prometheus.yml` 和预置文件，核对 18 张看板与第 0 步导出的相同、9 份抓取配置与原有的相同；然后重新加载，看板和数据源以相同 UID 改由文件管理，核对接管后的文件夹和导出数量与第 0 步相同；逐个集群删除原 Prometheus 容器，由 `docker compose` 重建，数据卷不变；最后核对端口，以及生成结果与文件一致。glm53-1 的 Prometheus 仍读原目录中的文件，旧面板二的告警标记段照常生效。

```bash
python3 /data/grafana/panels/tools/migrate.py panel1
```

**应看到。** 最后一行 `RESULT: OK`。看板或抓取配置与现有的不同时，脚本在重新加载之前停止，Grafana 和容器都未改动。

**网页上看到什么。** 文件夹、看板标题和网址都不变。看板变为预置看板后，在网页上修改并保存时，Grafana 提示该看板由文件提供、不能保存。各集群的图表在 Prometheus 重建的数秒内没有新数据点。

**回退。** 以项目为单位：把该项目的集群目录移到 `backup/`，删除该项目的看板和数据源，用第 0 步导出的文件经接口重新导入，按第 0 步记录的参数重建原 Prometheus 容器，然后核对看板、数据源和容器挂载与第 0 步相同。下面以 `vllm-test-panel1` 为例；回退 `vllm-panel1` 时把项目名换掉：

```bash
python3 /data/grafana/panels/tools/migrate.py panel1-rollback vllm-test-panel1
```

应看到最后一行 `RESULT: OK`。看板从删除到重新导入之间不可用，约 20 秒。回退后重做该项目：

```bash
python3 /data/grafana/panels/tools/migrate.py panel1 vllm-test-panel1
```

## 第 4 步　退役旧的面板一工具

**做什么。** 第 3 步之后，面板一的看板由文件管理，经接口写入会被拒绝；旧的面板一工具 `panel1_cluster.sh`、`panel1_upgrade.py`、`arrange_boards.py` 不再使用，面板一的增删集群、升级和文件夹整理改用方案附录 G.1 的操作。本步核对没有定时执行这些工具的任务；工具的目录在第三项工作中清理，本步不移动。

```bash
python3 /data/grafana/panels/tools/migrate.py old-tools
```

**应看到。** 最后一行 `RESULT: OK`。

**网页上看到什么。** 没有变化。

**回退。** 不需要；需要时按原方式执行这些工具前，先回退第 3 步。

## 第 5 步　转换原有看板和 pypto-test

**做什么。** 原有提供者文件 `vllm-pd.yaml` 和 `pypto-test.yaml` 从预置文件目录移到记录目录，重新加载后核对它们的看板已删除；看板文件移到 `other-panel1`，由 `other-panel1` 的提供者以相同 UID、在原文件夹中重新提供；pypto-test 看板用到的、同事在网页上添加的数据源写入 `other-panel1` 的数据源文件，由文件接管；链接 `/data/grafana/pypto-test` 改指向 `projects/other-panel1/pypto-test`；`grafana/provisioning/datasources/` 中链接以外的数据源文件，其中的数据源都已由项目文件提供、要删除的数据源第 0 步已不存在时，移到记录目录，重新加载后核对数据源与移走前、与第 0 步相同；最后核对看板、文件夹和数量与第 0 步相同，这些看板和数据源都已改由文件管理，预置文件目录中只剩十个链接。

`vllm-pd.yaml` 设置了 `disableDeletion: true`，只移走其中一个看板文件时 Grafana 不删除该看板，因此整个提供者文件一次移走。第 0 步没有找到由原有提供者提供的看板时（例如 `vllm-pd.yaml` 所指的路径在容器内不存在），原看板目录中的文件不移动，留在 `grafana/legacy-dashboards/` 中，由第三项工作清理时处理。

```bash
python3 /data/grafana/panels/tools/migrate.py legacy
```

**应看到。** 最后一行 `RESULT: OK`。

**数据源有口令时。** 「不通过」一行为「数据源有口令」时，脚本只写了数据源文件，其他内容未改动。打开该文件，把每个 `<口令>` 换成向同事索取的口令，保存后再执行一次本步的命令：

```bash
vi /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml
```

**网页上看到什么。** 原有看板和 pypto-test 的看板在两次重新加载之间（约 30 秒）不在列表中，之后回到原文件夹，网址不变。修改 `/data/grafana/pypto-test/` 中的看板文件后约 10 秒，网页上的看板随之更新（实验室实测在 12 秒内）。

**回退。** 清空 `other-panel1` 的提供者文件，把看板文件、两个原有提供者文件和移走的数据源文件放回原处，链接改回 `grafana/provisioning/pypto-test`，然后核对这些看板与第 0 步相同。同事添加的数据源保留在 `other-panel1` 的数据源文件中，照常可用：

```bash
python3 /data/grafana/panels/tools/migrate.py legacy-rollback
```

应看到最后一行 `RESULT: OK`。

## 整理完成后的状态

| 对象 | 状态 |
|---|---|
| Grafana | 由 `grafana/compose.yaml` 管理，镜像 `grafana/grafana:12.4.2`；预置文件目录为 `grafana/provisioning/`，其中只有五个项目的十个链接 |
| `vllm-panel1`、`vllm-test-panel1` | 9 个集群的 Prometheus、看板和数据源由项目文件管理；glm53-1 的 Prometheus 仍挂载原目录 |
| `vllm-panel2`、`vllm-test-panel2` | 两个预置文件为空；glm53-1 的旧面板二仍由旧工具管理 |
| `other-panel1` | pypto-test 看板、原有看板（第 0 步找到时）、pypto-test 看板用到的同事添加的数据源；未由原提供者提供的原看板目录文件留在 `grafana/legacy-dashboards/`，由第三项工作清理时处理 |
| 记录目录 | `backup/<日期时间>-migration/`，保留到第三项工作完成之后 |
