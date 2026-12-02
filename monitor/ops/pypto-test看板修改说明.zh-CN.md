# pypto-test 看板修改说明

## 1. 修改方式

修改看板内容不需要改 Grafana 的结构（文件夹、权限、容器），也不需要执行命令：

- **改哪个文件：** 监控机上的看板文件 `/data/grafana/pypto-test/pypto-service.json`；
- **执行什么：** 不需要执行任何命令，保存文件即可；需要确认时可执行第 4 节的检查命令；
- **多久生效：** 保存后约 10 秒，Grafana 自动读取文件并更新看板（实验室中 Grafana 12.4.2 实测 6 秒），刷新网页即可看到。

例外是接入新的数据源：数据源属于 Grafana 的配置，需由 Grafana 管理员添加一次，见第 6 节。

## 2. 文件与名称

| 项 | 值 | 说明 |
|---|---|---|
| 看板文件 | `/data/grafana/pypto-test/pypto-service.json` | 看板的 JSON 定义。可以修改，修改后约 10 秒生效 |
| 看板 UID | `pypto-test-service` | 看板在 Grafana 中的唯一标识，即文件中的 `uid`，决定网址 `http://<监控机地址>:3000/d/pypto-test-service`。不要修改：在 Grafana 12.4.2 中改动已有看板文件的 `uid` 后，新旧两个 UID 的看板都打不开，把 `uid` 改回也不能恢复（实验室验证），只能由监控机维护者（以 root 操作监控机的人员）按第 7 节恢复 |
| 看板标题 | 「pypto 服务侧」 | 文件中的 `title`，可以修改 |
| 文件夹 | `pypto-test`（顶层） | 由看板提供者决定，不能在文件中修改 |
| 看板提供者 | 项目 `other-panel1` 的看板提供者文件 `/data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml` 中名为 `other-panel1-pypto-test` 的一项 | 定义「看板文件所在目录 → 文件夹」的对应关系，由监控机维护者维护，不要修改 |

`/data/grafana/pypto-test` 是一个目录链接，指向项目 `other-panel1` 的看板目录 `/data/grafana/panels/projects/other-panel1/pypto-test/`，Grafana 按上表中的看板提供者从这个目录读取看板文件。经链接修改文件与直接修改原文件效果相同。不要在这个目录中存放备份文件：目录中每个 `.json` 文件都会被 Grafana 当作一张看板读取。

看板在网页上不能保存。网页上的修改只停留在当前页面，离开页面后丢失；要保留修改，必须写回看板文件。

## 3. 修改步骤

**第 1 步：备份当前文件。**

```bash
mkdir -p /data/grafana/pypto-test-backup
cp /data/grafana/pypto-test/pypto-service.json /data/grafana/pypto-test-backup/pypto-service.json.$(date +%Y%m%d-%H%M%S)
```

**第 2 步：修改内容。** 两种方法任选其一。

方法一，在网页上编辑后导出：

1. 打开看板 `http://<监控机地址>:3000/d/pypto-test-service`，选择 Edit，添加或修改面板；
2. 选择 Save dashboard，Grafana 显示「Provisioned dashboard」对话框，说明该看板来自文件、不能在网页上保存；
3. 在对话框中选择 Copy JSON to clipboard（复制完整 JSON）或 Save JSON to file（下载为文件）；
4. 用得到的 JSON 替换监控机上 `/data/grafana/pypto-test/pypto-service.json` 的全部内容。

方法二，直接编辑 JSON 文件：用编辑器修改 `/data/grafana/pypto-test/pypto-service.json`，保持 `uid` 为 `pypto-test-service`。

**第 3 步：等待生效。** 保存约 10 秒后刷新网页，看到新内容即完成。

## 4. 确认是否生效

刷新网页看到新内容即已生效。保存超过 10 秒后网页上仍是上一版时，先在监控机上检查看板文件是否为合法的 JSON：

```bash
python3 -c "import json; json.load(open('/data/grafana/pypto-test/pypto-service.json')); print('JSON 合法')"
```

| 输出 | 含义 |
|---|---|
| 「JSON 合法」 | 文件语法正确；再等 10 秒刷新网页 |
| 最后一行为 `json.decoder.JSONDecodeError: … line N column M …` | 文件有语法错误，N、M 是出错的行号和列号；网页上仍是上一版看板，见第 7 节 |

## 5. 增加或删除看板

- **增加看板：** 在 `/data/grafana/pypto-test/` 中放入新的看板文件（例如 `pypto-other.json`），文件中 `uid` 取一个新值（例如 `pypto-test-other`），约 10 秒后出现在 `pypto-test` 文件夹中。`uid` 不能与其他看板重复。
- **删除看板：** 删除对应的看板文件，约 10 秒后看板从 Grafana 中删除。删除最后一个看板文件后，约 15 秒内看板同样会被删除（实验室中 Grafana 12.4.2 实测）。
- **误删后从备份恢复：** 把第 3 节第 1 步的备份复制回原位置，约 15 秒内看板以原 UID 重新出现在 `pypto-test` 文件夹中：

  ```bash
  cp /data/grafana/pypto-test-backup/pypto-service.json.<日期时间> /data/grafana/pypto-test/pypto-service.json
  ```

## 6. 接入数据源

看板的面板需要从某个数据库或监控系统（例如 Prometheus）读取数据，Grafana 中对应的对象叫数据源（data source）。

数据源写在项目 `other-panel1` 的数据源文件 `/data/grafana/panels/projects/other-panel1/grafana/datasources.yaml` 中，由监控机维护者以 root 添加，不在网页上添加。添加数据源不改动文件夹、现有看板和其他数据源，也不重启 Grafana。每个数据源只需添加一次，之后修改看板仍然只改看板文件。

数据源文件出错时，Grafana 中全部数据源的重新加载都会失败，Grafana 一旦重启就无法启动。因此改之前先留副本，改后立即重新加载，失败时当场恢复。

**第 1 步：备份数据源文件。**

```bash
cp -p /data/grafana/panels/projects/other-panel1/grafana/datasources.yaml /data/grafana/panels/backup/other-panel1-datasources.yaml.$(date +%Y%m%d-%H%M%S)
```

**第 2 步：在数据源文件中加一项。** 名称和 UID 以 `pypto-test` 开头，地址填写 Grafana 容器能访问到的地址。文件中原为 `datasources: []` 时，改为 `datasources:` 后接这一项：

```yaml
apiVersion: 1
datasources:
  - name: "pypto-test Prometheus"
    uid: "pypto-test-prometheus"
    type: "prometheus"
    access: "proxy"
    url: "http://10.1.0.20:9090"
    editable: false
```

需要口令时，在该项中加 `secureJsonData`。文件的属主和权限保持 `root:root`、640；设为 600 时 Grafana 读不到这个文件，同样导致重新加载失败。

**第 3 步：重新加载数据源。**

```bash
python3 /data/grafana/panels/tools/grafana_reload.py --only datasources
```

返回码为 200 即完成，数据源出现在网页 Connections → Data sources 中，标为由预置文件管理。不是 200 时，把第 1 步的副本复制回原位置，再执行一次本步的命令，返回 200 后改正新加的一项再重做。

**第 4 步：在看板中使用。** 按第 3 节方法一编辑面板，在面板的 Data source 中选择该数据源并写查询，导出 JSON 写回看板文件。导出的 JSON 中已包含数据源的 UID，不需要手写。

数据源地址不通时，看板上使用该数据源的面板显示无数据，不影响其他看板。

## 7. 改坏后的恢复

| 情况 | 网页上的表现 | 恢复方法 |
|---|---|---|
| 文件不是合法的 JSON | 看板保持上一版，不变 | 改正语法错误；或把第 3 节第 1 步的备份复制回来 |
| JSON 合法，但面板内容不对 | 看板按错误的内容显示 | 把备份复制回来，约 10 秒后恢复 |
| 误改了 `uid` | 新旧两个网址的看板可能都打不开（HTTP 500），把 `uid` 改回也不一定恢复 | 先把 `uid` 改回 `pypto-test-service`；仍打不开时由维护者按下文重新提供看板 |
| 看板文件被删除 | 约 10 秒后看板被删除 | 把备份复制回来，约 10 秒后看板重新出现 |
| 看板目录被删除 | 看板保持上一版，不再随文件更新 | 重建目录 `/data/grafana/panels/projects/other-panel1/pypto-test/`，把备份复制回来 |

把备份复制回来：

```bash
cp /data/grafana/pypto-test-backup/pypto-service.json.<日期时间> /data/grafana/pypto-test/pypto-service.json
```

**误改 `uid` 后重新提供看板。** 看板由项目 `other-panel1` 的看板提供者文件 `/data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml` 中名为 `other-panel1-pypto-test` 的一项提供。先去掉这一项并重新加载，Grafana 删除 `pypto-test` 文件夹中的看板（文件夹保留）；再恢复这一项并重新加载，看板以文件中的 `uid` 重新出现。由维护者以 root 依次执行：

1. 备份看板提供者文件：

   ```bash
   cp -p /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml /data/grafana/panels/backup/other-panel1-dashboards.yaml.<日期时间>
   ```

2. 在 `dashboards.yaml` 中删除名为 `other-panel1-pypto-test` 的一项（从 `- name:` 一行到 `path:` 一行）。文件中只有这一项时，`providers:` 一行改为 `providers: []`。
3. 重新加载看板提供者：

   ```bash
   python3 /data/grafana/panels/tools/grafana_reload.py --only dashboards
   ```

4. 把第 1 步的副本复制回原位置：

   ```bash
   cp -p /data/grafana/panels/backup/other-panel1-dashboards.yaml.<日期时间> /data/grafana/panels/projects/other-panel1/grafana/dashboards.yaml
   ```

5. 再次重新加载看板提供者：

   ```bash
   python3 /data/grafana/panels/tools/grafana_reload.py --only dashboards
   ```

第 3 步到第 5 步之间，`pypto-test` 文件夹中的看板短时不存在。完成后打开 `http://<监控机地址>:3000/d/pypto-test-service`，看到看板即恢复完成。
