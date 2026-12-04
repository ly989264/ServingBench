#!/bin/bash
# Builds the panel-two release (in the lab, never on site): panel2-<版本>.tar with one folder <版本>/, unpacked on the
# monitoring machine as /data/grafana/panels/releases/<项目>/<版本>/ and on every cluster machine as the material of
# the cluster side:
#   VERSION, MANIFEST.txt, SHA256SUMS (every file)
#   ingest/pd_ingest.py                     the ingest process and the table setup (compose services ingest-, init-)
#   scripts/generate.py, segdef.py, board_names.py, grafana/board_style.json   the board generator (service board-)
#   scripts/fill_cluster.py                 fills a new cluster's values (version, images, proxy address, folder, passwords)
#   clickhouse/schema.sql, users.sql, config.d/vllm_pd.xml, vllm_pd_listen.xml  tables, the two accounts, server config
#   cluster/                                the cluster side, run on each machine: pd_diag_node.py, lib/node_agent.py,
#                                           node.conf.example, patch-kit/, mooncake-kit/, node/, fetcher/, SHA256SUMS
#
#   tests/v43/make_panel2_release.sh <patch-kit 目录> <替换库> <Mooncake 预检脚本> <输出目录> [<版本，默认 v4.3>]
set -eu
WT=$(cd "$(dirname "$0")/../.." && pwd)
KIT=$1 MCLIB=$2 MCPRE=$3 OUT=$4 VER=${5:-v4.3}
P2=$WT/vllm-pd-grafana-panel2
S=$OUT/$VER C=$OUT/$VER/cluster
mkdir -p "$OUT"
[ -z "$(ls -A "$OUT")" ] || { echo "输出目录 $OUT 不是空的"; exit 2; }
(cd "$KIT" && shasum -a 256 -c --quiet SHA256SUMS) || { echo "patch-kit 与它的 SHA256SUMS 不符"; exit 1; }
mkdir -p "$S/ingest" "$S/scripts" "$S/grafana" "$S/clickhouse/config.d" \
  "$C/lib" "$C/mooncake-kit/lib" "$C/mooncake-kit/precheck/dist" "$C/node" "$C/fetcher"
echo "$VER" > "$S/VERSION"
cp "$P2/ingest/pd_ingest.py" "$S/ingest/"
cp "$P2/scripts/generate.py" "$P2/scripts/segdef.py" "$P2/scripts/board_names.py" "$P2/scripts/fill_cluster.py" "$S/scripts/"
cp "$P2/grafana/board_style.json" "$S/grafana/"
cp "$P2/clickhouse/schema.sql" "$P2/clickhouse/users.sql" "$S/clickhouse/"
cp "$P2/clickhouse/config.d/vllm_pd.xml" "$P2/clickhouse/config.d/vllm_pd_listen.xml" "$S/clickhouse/config.d/"
cp "$WT/site/pd_diag_node.py" "$WT/site/node.conf.example" "$C/"
cp "$WT/site/lib/node_agent.py" "$C/lib/"
(cd "$KIT" && COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata -cf - --exclude=./.work .) | (mkdir -p "$C/patch-kit" && cd "$C/patch-kit" && tar -xf -)
cp "$MCLIB" "$C/mooncake-kit/lib/libmooncake_store.so"
cp "$MCPRE" "$C/mooncake-kit/precheck/dist/mooncake_precheck.py"
cp "$P2/node/pd_diag_logfilter.py" "$P2/node/pd_diag_logging.json" "$C/node/"
cp "$P2/profiles/glm53/segments.json" "$C/node/segments.json"
(cd "$WT/pd-diag-fetcher" && COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata -cf - --exclude=__pycache__ --exclude=.DS_Store .) \
  | (cd "$C/fetcher" && tar -xf -)
sums() {   # <folder>: SHA256SUMS of every file under it
  python3 -I - "$1" <<'EOF'
import hashlib, os, sys
root = sys.argv[1]
names = sorted(n for n in (os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)
               if os.path.basename(n) != "SHA256SUMS" or os.path.dirname(n) not in ("", "."))
with open(os.path.join(root, "SHA256SUMS"), "w", encoding="utf-8") as out:
    for n in names:
        out.write("%s  %s\n" % (hashlib.sha256(open(os.path.join(root, n), "rb").read()).hexdigest(), n))
EOF
}
sums "$C"
cat > "$S/MANIFEST.txt" <<EOF
面板二 $VER 发布内容

监控机：解到 /data/grafana/panels/releases/<项目>/$VER/，由项目 compose.yaml 中的服务以只读方式挂载为 /app。
  ingest/pd_ingest.py           入库进程（服务 ingest-<集群>）和建表任务（服务 init-<集群>）
  scripts/generate.py           生成看板任务（服务 board-<集群>）：按库中的段定义写出看板文件；依赖 segdef.py、board_names.py、grafana/board_style.json
  scripts/fill_cluster.py       新增集群时填写项目文件：版本与镜像、采集进程地址、文件夹 UID、三个 ClickHouse 口令
  clickhouse/schema.sql         表结构，建表任务读取
  clickhouse/users.sql          写入、只读两个账号的 SQL 模板，填入口令后作为集群目录 clickhouse/initdb/02-users.sql
  clickhouse/config.d/vllm_pd.xml  ClickHouse 服务配置（系统日志表的保留期），复制到集群目录 clickhouse/config.d/
  clickhouse/config.d/vllm_pd_listen.xml  ClickHouse 的监听地址（同一 docker 网络中的其他容器可以连接），复制到集群目录 clickhouse/config.d/

集群各机器：cluster/ 为集群侧材料，解到 /data/pd-diag-new/release/$VER/cluster/，在每台机器上本地执行 cluster/pd_diag_node.py。
本版本在集群各机器和各容器中只使用 /data/pd-diag-new，不读写 /data/pd-diag。
  cluster/pd_diag_node.py       集群侧安装脚本：precheck、install、start-fetcher、stop-fetcher、check、rollback、update-segments
  cluster/node.conf.example     集群配置文件的模板
  cluster/lib/node_agent.py     在各 vLLM 容器中执行的安装与还原程序
  cluster/patch-kit/            诊断补丁（vLLM、vllm-ascend、Mooncake 连接器）、补丁预检
  cluster/mooncake-kit/         Mooncake 替换库 v4 与换库前核对脚本
  cluster/node/                 节点文件：日志过滤器、日志配置、段定义 segments.json（安装到容器内 /data/pd-diag-new/conf/）
  cluster/fetcher/              采集进程
  cluster/SHA256SUMS            cluster/ 下各文件的 SHA-256，pd_diag_node.py precheck 核对
EOF
sums "$S"
# owner root:root (uid and gid 0) for every member, so that root unpacking keeps no build-machine uid
COPYFILE_DISABLE=1 tar --no-xattrs --no-mac-metadata --uid 0 --gid 0 --uname root --gname root -C "$OUT" -cf "$OUT/panel2-$VER.tar" "$VER"
(cd "$OUT" && shasum -a 256 "panel2-$VER.tar" > "panel2-$VER.tar.sha256")
echo "$OUT/panel2-$VER.tar $(cut -c1-16 "$OUT/panel2-$VER.tar.sha256")；$(wc -l < "$S/SHA256SUMS" | tr -d ' ') 个文件"
