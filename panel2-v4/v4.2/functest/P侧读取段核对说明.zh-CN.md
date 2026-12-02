# test-glm53 P 侧 KV 读取段核对脚本使用说明

## 用途

面板二看板「P 侧分段时延分布」「P 侧分段明细」中，start_load_kv 下的 wait_for_transfer 没有值时，用核对脚本 `panel2_pload_check.py` 逐层确认这个值在哪一层缺失。wait_for_transfer 的值依次经过四层：

| 层 | 组件 | 本层应有的内容 |
|---|---|---|
| 1 | P 实例的诊断记录接口 `/pd_diag/v1/lines`：vLLM API 服务进程在内存中保存本实例的诊断记录，供采集进程读取 | 缓存池读取任务记录 `pool_task[operation=load]` 带有 Mooncake 读取调用的时长 `associated_stages.backend_mooncake_get.duration_ns` |
| 2 | 采集进程 `pd_fetcher.py`：运行在 proxy 容器中，按段定义 `segments.json` 把诊断记录合成请求文档 | 段定义中 P 侧 wait_for_transfer 的取值规则为上述字段；P 侧 start_load_kv 有值的请求文档中 wait_for_transfer 也有值 |
| 3 | ClickHouse：入库进程把请求文档写入请求文档表 `vllm_pd.request_doc`，把段定义写入段定义表 `vllm_pd.segment_def` | 段定义表中 wait_for_transfer 有取值规则；请求文档表的列 `p_start_load_kv_wait_for_transfer_ms` 有值 |
| 4 | 看板：生成看板任务按段定义表生成的 Grafana 看板 | P 侧两张分段表的查询引用列 `p_start_load_kv_wait_for_transfer_ms` |

脚本只读：不写文件，不启动、停止或重启任何容器和进程，不发业务请求。读取诊断记录接口与采集进程使用同一只读接口，不影响采集进程的读取进度；不经宿主机上设置的 HTTP 代理；不打印口令。

## 放置

| 文件 | 机器 | 宿主机上的完整路径 |
|---|---|---|
| `panel2_pload_check.py` | P 机器 | `/root/pd-diag/panel2_pload_check.py` |
| `panel2_pload_check.py` | proxy 所在机器（与 P 机器为同一台时只放一份） | `/root/pd-diag/panel2_pload_check.py` |
| `panel2_pload_check.py` | 监控机 | `/root/panel2-pload/panel2_pload_check.py` |

监控机上先建目录：

```bash
mkdir -p /root/panel2-pload
```

## 执行

三条命令都在宿主机上以 root 执行，统计最近 30 分钟的数据。在看板上 wait_for_transfer 为空、集群有流量的时间段内执行；三条命令的执行时间相隔不超过几分钟。

**第一层：P 机器。** `<P 机器地址>` 为集群配置文件 `/root/pd-diag/test-glm53.conf` 中 P 机器的地址：

```bash
python3 -I -S -B /root/pd-diag/panel2_pload_check.py node /root/pd-diag/test-glm53.conf --node <P 机器地址>
```

**第二层：proxy 所在机器。**

```bash
python3 -I -S -B /root/pd-diag/panel2_pload_check.py fetcher /root/pd-diag/test-glm53.conf
```

**第三、四层：监控机。** Grafana 账号取自部署时写好的凭据文件 `/root/.vllm-pd-grafana.env`：

```bash
python3 -I -S -B /root/panel2-pload/panel2_pload_check.py monitor /data/grafana/panels/projects/vllm-test-panel2 test-glm53
```

每条命令逐项打印「通过」「不通过：原因」或「信息」，最后一行为 `RESULT`，括号中写本层的结论。三条命令的完整输出都带回。

## 判读

按层的顺序看，第一个不通过的层就是缺失的位置：

| 结论（RESULT 括号中的内容） | 含义 | 后续处理 |
|---|---|---|
| P 机器：没有缓存池读取任务 | 这段时间 P 没有从缓存池读取 KV（请求的前缀已在 P 本机的前缀缓存中，或缓存池中没有）。start_load_kv、submit、wait_for_transfer 三行都为空，属正常 | 在 P 有缓存池命中的时间段内重新执行，或加 `--minutes 120` 扩大统计范围 |
| P 机器：异步加载，缺读取任务记录 | P 为异步加载，后台读取线程的读取任务记录没有到达诊断记录接口 | 带回输出，由开发侧分析诊断补丁 |
| P 机器：读取任务记录缺 wait_for_transfer 的来源 | 读取任务记录中没有 Mooncake 读取调用的时长。输出中「associated_stages 的各项」一行列出记录中实际有的项 | 带回输出，由开发侧分析诊断补丁 |
| 采集进程：请求文档中没有 start_load_kv | 第一层通过而本层没有值：读取任务记录没有被采集进程读到或没有对应到请求 | 带回两层的输出 |
| 采集进程的取值规则不是 `associated_stages.backend_mooncake_get.duration_ns` | 采集进程用的不是 v4.2.1 起的段定义 | 按「test-glm53 面板二 v4.2 → v4.2.1 增量更新操作单」第 4 步在 proxy 所在机器上重新更新段定义和采集进程 |
| 采集进程：请求文档缺 wait_for_transfer | start_load_kv 有值的请求文档中部分或全部没有 wait_for_transfer | 带回输出 |
| 监控机：段定义表或请求文档表不通过 | 入库进程没有写入新的段定义或这一列 | 带回输出 |
| 监控机：看板的查询没有引用列 | 看板是按 wait_for_transfer 没有取值规则的段定义生成的 | 按 v4.2.1 增量更新操作单第 9 步重新生成看板文件 |
| 四层都通过 | 数据完整。看板上为空时，核对看板右上角的时间范围是否覆盖 P 有缓存池读取的时间段 | 无 |
