# glm53 面板二 v4.3 看板标题修改操作单

**内容。** 线上 glm53-0、glm53-1、glm53-2 三个集群的面板二看板标题由「面板二：请求时延拆解（P / D）（<集群名>）」改为「vLLM 请求时延拆解（<集群名>）」。看板的 UID、数据源、面板和段定义不变，已有的看板链接继续可用。项目中已放入 dsv41-flash-1 至 dsv41-flash-5 的集群目录时，这些集群的看板生成设置文件中的标题行一并改为「vLLM 请求时延拆解（<集群名>）」，以后生成看板时使用新标题。

只在监控机上执行，不需要变更窗口。集群各机器、vLLM 容器、采集进程、ClickHouse 和入库进程都不受影响，没有容器重建或重启；Grafana 不重启。

## 总览

看板标题由各集群目录中看板生成设置文件的一行决定：

| 名称 | 说明 |
|---|---|
| 看板生成设置文件 | 监控机上的 `/data/grafana/panels/projects/vllm-panel2/clusters/<集群名>/grafana.env`，上线操作单第 12、13 步放入并填写。其中 `GRAFANA_BOARD_TITLE` 一行是看板标题，其余各行（ClickHouse 地址与只读口令、数据源、看板 UID）本操作单不改 |
| 生成看板任务 `board-<集群名>` | 项目 `vllm-panel2` 的一次性任务：读取看板生成设置文件和库中的段定义，写出看板文件 `clusters/<集群名>/boards/vllm-panel2-request-<集群名>.json`。看板文件中的标题取自 `GRAFANA_BOARD_TITLE`；发布目录中 `grafana/board_style.json` 的标题会被这一行替换，不出现在看板上 |
| 看板提供者 | Grafana 每 10 秒读取一次看板目录，按看板 UID 更新已有的看板 |

| 步 | 做什么 |
|---|---|
| 1 | 只读核对三个集群当前的标题行和看板文件 |
| 2 | 备份三个集群的看板生成设置文件和看板文件 |
| 3 | 修改三个集群的标题行 |
| 4 | 已有 dsv4.1 集群目录时，修改这些集群的标题行（只改文件，不生成看板） |
| 5 | 重新生成三个集群的看板文件 |
| 6 | 核对看板文件、Grafana 中的看板和查询 |

## 前提

| 项 | 要求 |
|---|---|
| 面板二 | glm53-0、glm53-1、glm53-2 已按上线操作单完成第 22 步，看板在 Grafana 中 |
| 检查脚本 | 上线时的材料目录中的 `/root/panel2-v4.3/panel2_check.py` 仍在（第 6 步使用） |
| 账号 | 监控机 root |

## 第 1 步：核对现状

**做什么。** 只读查看三个集群的标题行和看板文件。

```bash
grep -H '^GRAFANA_BOARD_TITLE=' /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env
```

```bash
ls -l /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/boards/ /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/boards/ /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/boards/
```

**现象。** 第一条命令输出三行，每行为 `<文件路径>:GRAFANA_BOARD_TITLE='面板二：请求时延拆解（P / D）（<集群名>）'`。第二条命令在每个集群的 `boards/` 下列出看板文件 `vllm-panel2-request-<集群名>.json`，权限 `-rw-r--r--`。某个集群的标题已是新标题时，该集群跳过第 2、3、5 步。

**回退。** 只读，不需要回退。

## 第 2 步：备份

**做什么。** 把三个集群的看板生成设置文件和看板文件复制到备份目录 `/data/grafana/panels/backup/v4.3-panel2-title/<集群名>/`，保留权限和属主（看板生成设置文件含只读口令，权限 600）。

```bash
mkdir -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-0 /data/grafana/panels/backup/v4.3-panel2-title/glm53-1 /data/grafana/panels/backup/v4.3-panel2-title/glm53-2
```

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/boards/vllm-panel2-request-glm53-0.json /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/
```

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/boards/vllm-panel2-request-glm53-1.json /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/
```

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/boards/vllm-panel2-request-glm53-2.json /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/
```

```bash
ls -l /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/ /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/ /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/
```

**现象。** 前四条命令没有输出。最后一条命令在每个集群的备份目录下列出两个文件：`grafana.env`（权限 `-rw-------`）和 `vllm-panel2-request-<集群名>.json`（权限 `-rw-r--r--`），大小与第 1 步看到的相同。

**回退。** 备份目录不影响任何服务，保留到第 6 步核对通过之后。

## 第 3 步：修改标题行

**做什么。** 每个集群只替换 `GRAFANA_BOARD_TITLE` 一行，文件的其余各行、权限和属主不变。随后与备份比较，确认只有这一行不同。此时 Grafana 中的看板没有变化。

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（glm53-0）'/" /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（glm53-1）'/" /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（glm53-2）'/" /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env
```

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env
```

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env
```

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env
```

```bash
ls -l /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env
```

**现象。** 三条 `sed` 命令没有输出。每条 `diff` 命令输出一组改动，只涉及标题行，例如 glm53-0：

```text
9c9
< GRAFANA_BOARD_TITLE='面板二：请求时延拆解（P / D）（glm53-0）'
---
> GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（glm53-0）'
```

最后一条命令列出的三个文件权限为 `-rw-------`，属主与第 2 步备份中的相同。

**回退。** 从备份恢复看板生成设置文件（本步尚未改动看板文件）：

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/grafana.env
```

## 第 4 步：dsv4.1 集群的标题行

**做什么。** dsv41-flash-1 至 dsv41-flash-5 尚未生成看板。按 dsv4.1 监控端配置操作单放入项目的集群目录中，看板生成设置文件的标题行为旧标题。本步把已有的这些文件的标题行改为「vLLM 请求时延拆解（<集群名>）」，以后生成这些集群的看板时即使用新标题。本步只改文件，不生成看板，Grafana 没有变化。

先列出项目中已有的 dsv4.1 集群目录：

```bash
ls -d /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-*
```

输出已有的集群目录，每行一个。输出 `No such file or directory` 时项目中没有 dsv4.1 集群目录，跳过本步其余命令。没有列出的集群，跳过下面该集群的命令。

建备份目录：

```bash
mkdir -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-1 /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-2 /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-3 /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-4 /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-5
```

逐个集群备份看板生成设置文件，再替换标题行：

dsv41-flash-1（目录存在时）：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-1/grafana.env /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-1/
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（dsv41-flash-1）'/" /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-1/grafana.env
```

dsv41-flash-2（目录存在时）：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-2/grafana.env /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-2/
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（dsv41-flash-2）'/" /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-2/grafana.env
```

dsv41-flash-3（目录存在时）：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-3/grafana.env /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-3/
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（dsv41-flash-3）'/" /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-3/grafana.env
```

dsv41-flash-4（目录存在时）：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-4/grafana.env /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-4/
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（dsv41-flash-4）'/" /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-4/grafana.env
```

dsv41-flash-5（目录存在时）：

```bash
cp -p /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-5/grafana.env /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-5/
```

```bash
sed -i "s/^GRAFANA_BOARD_TITLE=.*/GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（dsv41-flash-5）'/" /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-5/grafana.env
```

核对：

```bash
grep -H '^GRAFANA_BOARD_TITLE=' /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-*/grafana.env
```

**现象。** `mkdir`、`cp`、`sed` 命令没有输出。最后一条命令为每个已有的集群输出一行 `<文件路径>:GRAFANA_BOARD_TITLE='vLLM 请求时延拆解（<集群名>）'`。项目中的容器和 Grafana 都没有变化。

**回退。** 对已改的集群，从备份恢复看板生成设置文件：

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-1/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-1/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-2/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-2/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-3/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-3/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-4/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-4/grafana.env
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/dsv41-flash-5/grafana.env /data/grafana/panels/projects/vllm-panel2/clusters/dsv41-flash-5/grafana.env
```

## 第 5 步：重新生成看板文件

**做什么。** 逐个集群执行生成看板任务。任务在一次性容器中运行，结束后容器即删除；它只读取 ClickHouse，只写该集群的看板文件，不启动、不重建项目中的其他容器。Grafana 在 10 秒内读到新的看板文件，按看板 UID 更新标题。

glm53-0：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml run --rm board-glm53-0
```

glm53-1：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml run --rm board-glm53-1
```

glm53-2：

```bash
docker compose -f /data/grafana/panels/projects/vllm-panel2/compose.yaml run --rm board-glm53-2
```

**现象。** 每条命令的最后一行为看板的段数、panel 数和文件名，与上线操作单第 22 步生成看板时的一行相同，例如 `段定义 <版本>：P <n> 段，D <n> 段；看板 <n> 个 panel，写到 vllm-panel2-request-glm53-0.json`。

**回退。** 先按第 3 步的回退恢复看板生成设置文件，再从备份恢复看板文件，Grafana 在 10 秒内恢复原标题：

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/vllm-panel2-request-glm53-0.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/boards/vllm-panel2-request-glm53-0.json
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/vllm-panel2-request-glm53-1.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/boards/vllm-panel2-request-glm53-1.json
```

```bash
cp -p /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/vllm-panel2-request-glm53-2.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/boards/vllm-panel2-request-glm53-2.json
```

## 第 6 步：核对

**做什么。** 与备份的看板文件比较，确认只有标题一行不同；再用上线时的检查脚本核对看板文件、数据源、看板所在的文件夹和看板的全部查询，与上线操作单第 22 步的核对相同。

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-0/vllm-panel2-request-glm53-0.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-0/boards/vllm-panel2-request-glm53-0.json
```

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-1/vllm-panel2-request-glm53-1.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-1/boards/vllm-panel2-request-glm53-1.json
```

```bash
diff /data/grafana/panels/backup/v4.3-panel2-title/glm53-2/vllm-panel2-request-glm53-2.json /data/grafana/panels/projects/vllm-panel2/clusters/glm53-2/boards/vllm-panel2-request-glm53-2.json
```

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-panel2 glm53-0
```

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-panel2 glm53-0
```

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-panel2 glm53-1
```

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-panel2 glm53-1
```

```bash
python3 /root/panel2-v4.3/panel2_check.py board /data/grafana/panels/projects/vllm-panel2 glm53-2
```

```bash
python3 /root/panel2-v4.3/panel2_check.py data /data/grafana/panels/projects/vllm-panel2 glm53-2
```

**现象。**
- 每条 `diff` 命令只输出标题一行的改动，例如 glm53-0：

  ```text
  3c3
  <  "title": "面板二：请求时延拆解（P / D）（glm53-0）",
  ---
  >  "title": "vLLM 请求时延拆解（glm53-0）",
  ```

  还有其他行不同时，说明库中的段定义在上次生成看板之后有过更新，看板按新的段定义生成；看板文件的 UID 和数据源不受影响。
- 六条检查命令的最后一行都应为 `RESULT: OK`。
- 在 Grafana 网页上，文件夹 `GLM-5.3/<集群名>` 中的看板显示为「vLLM 请求时延拆解（<集群名>）」，地址中的看板 UID 仍为 `vllm-panel2-request-<集群名>`；改标题之前保存的看板链接打开的是同一看板。

**回退。** 按第 5 步的回退执行。

核对通过后，备份目录 `/data/grafana/panels/backup/v4.3-panel2-title/` 可以保留，也可以删除。

## 对校验和与检查脚本的影响

| 对象 | 影响 |
|---|---|
| 发布目录 `/data/grafana/panels/releases/vllm-panel2/v4.3/` 及其 `SHA256SUMS` | 不改动，校验仍然通过。其中 `grafana/board_style.json` 的标题不出现在看板上，不需要修改 |
| 材料目录 `/root/panel2-v4.3/` | 不改动 |
| `panel2_check.py` 的 `board`、`data`、`linked`、`up` | 不核对看板标题，结果不受影响 |
| `panel2_check.py` 的 `files` | 比较项目文件与材料目录中的文件，只在上线操作单第 12 步与第 13 步之间使用。第 13 步填写口令之后看板生成设置文件已与材料不同，改标题不改变这一点 |
| 以后再次执行生成看板任务 | 读取修改后的标题行，生成的看板使用新标题；dsv4.1 各集群以后首次生成看板时同样使用新标题 |
