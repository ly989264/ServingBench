#!/usr/bin/env python3
"""The cluster-side install of the fetcher, run on the proxy host: from the cluster inventory (cluster.example.json) it
puts the fetcher's code, segments.json and fetcher.json into /data/pd-diag-new/fetcher/ and creates the fixed folders
(spool/, summary/) and the proxy socket folder. The fetcher is not started (the start command is printed).

  python3 install.py --inventory <集群清单> --segments <与各节点同一版本的 segments.json> [--dest /data/pd-diag-new/fetcher]
  python3 install.py --inventory <集群清单> --check      only checks the inventory; writes nothing

An existing fetcher.json keeps its tuning values; only cluster and instances are replaced from the inventory, and the
earlier file is kept as fetcher.json.before-<时刻>. Files whose content is unchanged are not rewritten. A running fetcher
keeps running with what it loaded: restart it to take a new fetcher.json (segments.json is reread within 2 seconds).
Standard library only; Python 3.9 and later.
"""
import argparse
import hashlib
import ipaddress
import json
import os
import re
import shutil
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = ("pd_fetcher.py", "collector.py", "pdcalc.py", "mcmatch.py", "segtree.py", "fetcher_check.py")
sys.path.insert(0, HERE)
from pd_fetcher import DEFAULTS  # noqa: E402

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
CLUSTER_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def check_inventory(inv):
    """The problems of a cluster inventory, as a list of lines."""
    bad = []
    if not CLUSTER_RE.match(str(inv.get("cluster", ""))):
        bad.append("cluster 必填，只用小写字母、数字和 -：%r" % inv.get("cluster"))
    try:
        ipaddress.IPv4Address(str(inv.get("proxy_host", "")))
    except ValueError:
        bad.append("proxy_host 应为 proxy 宿主机的 IPv4 地址：%r" % inv.get("proxy_host"))
    insts = inv.get("instances")
    if not isinstance(insts, list) or not insts:
        return bad + ["instances 必填，每个实例一项"]
    names, urls = set(), set()
    for i, x in enumerate(insts):
        where = "instances[%d]" % i
        if not isinstance(x, dict):
            bad.append("%s 应为 {name, role, url}" % where)
            continue
        if not NAME_RE.match(str(x.get("name", ""))):
            bad.append("%s 的 name 应为实例名，例如 P0、D17：%r" % (where, x.get("name")))
        elif x["name"] in names:
            bad.append("实例名 %s 出现两次" % x["name"])
        names.add(x.get("name"))
        if x.get("role") not in ("prefill", "decode"):
            bad.append("%s 的 role 应为 prefill 或 decode：%r" % (where, x.get("role")))
        u = urllib.parse.urlparse(str(x.get("url", "")))
        try:
            ok = u.scheme == "http" and u.port and ipaddress.IPv4Address(u.hostname or "") and u.path in ("", "/")
        except ValueError:
            ok = False
        if not ok:
            bad.append("%s 的 url 应为 http://<IPv4 地址>:<端口>：%r" % (where, x.get("url")))
        elif x["url"].rstrip("/") in urls:
            bad.append("地址 %s 出现两次" % x["url"])
        urls.add(str(x.get("url", "")).rstrip("/"))
    extra = sorted(set(inv) - {"cluster", "proxy_host", "instances"})
    if extra:
        bad.append("集群清单里有不认识的字段：%s" % "、".join(extra))
    return bad


def sha(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write_if_changed(path, data):
    """Writes bytes atomically when they differ from the file's; returns whether it wrote."""
    if os.path.exists(path):
        with open(path, "rb") as f:
            if f.read() == data:
                return False
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True


def fetcher_json(inv, old):
    """fetcher.json: the earlier file's values (or the defaults), cluster and instances from the inventory; the proxy
    source off."""
    out = {"cluster": inv["cluster"], "instances": [{"name": x["name"], "role": x["role"], "url": x["url"].rstrip("/")}
                                                    for x in inv["instances"]]}
    base = json.loads(json.dumps(DEFAULTS))
    for k, v in (old or {}).items():
        if k not in ("cluster", "instances"):
            base[k] = v
    out.update(base)
    # v4.3: the cluster side does not read the proxy (no proxy patch is deployed); requests close as no_proxy
    out["proxy_source"] = dict(out.get("proxy_source") or {}, enabled=False)
    return out


def main():
    ap = argparse.ArgumentParser(description="集群端安装：采集进程与 fetcher.json")
    ap.add_argument("--inventory", required=True, help="集群清单（JSON）")
    ap.add_argument("--segments", help="与各节点同一版本的 segments.json")
    ap.add_argument("--dest", default="/data/pd-diag-new/fetcher")
    ap.add_argument("--check", action="store_true", help="只检查集群清单")
    a = ap.parse_args()
    try:
        with open(a.inventory, encoding="utf-8") as f:
            inv = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit("读不了集群清单 %s：%s" % (a.inventory, e))
    bad = check_inventory(inv)
    for b in bad:
        print("FAIL " + b)
    if bad:
        print("RESULT: FAIL（集群清单有 %d 处问题，什么都没有写）" % len(bad))
        sys.exit(1)
    n_p = sum(1 for x in inv["instances"] if x["role"] == "prefill")
    print("OK   集群清单：集群 %s，proxy 宿主机 %s，P 实例 %d 个、D 实例 %d 个" % (inv["cluster"], inv["proxy_host"], n_p, len(inv["instances"]) - n_p))
    if a.check:
        print("RESULT: OK")
        return
    if not a.segments:
        raise SystemExit("要 --segments：与各节点同一版本的 segments.json")
    with open(a.segments, "rb") as f:
        seg_bytes = f.read()
    try:
        seg = json.loads(seg_bytes.decode("utf-8"))
    except ValueError as e:
        raise SystemExit("segments.json 不是合法的 JSON：%s" % e)
    import pdcalc
    try:
        pdcalc.Rules(seg, inv["cluster"])
    except (SystemExit, Exception) as e:  # noqa: BLE001
        raise SystemExit("segments.json 采集进程加载不了：%s" % e)
    dest = os.path.abspath(a.dest)
    os.makedirs(dest, exist_ok=True)
    wrote = []
    for name in CODE:
        with open(os.path.join(HERE, name), "rb") as f:
            if write_if_changed(os.path.join(dest, name), f.read()):
                wrote.append(name)
    if write_if_changed(os.path.join(dest, "segments.json"), seg_bytes):
        wrote.append("segments.json")
    cfg_path = os.path.join(dest, "fetcher.json")
    old = None
    if os.path.exists(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            old = json.load(f)
    new = fetcher_json(inv, old)
    data = (json.dumps(new, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if old is not None and json.dumps(old, sort_keys=True) != json.dumps(new, sort_keys=True):
        shutil.copy2(cfg_path, cfg_path + ".before-" + time.strftime("%Y%m%d-%H%M%S"))
    if write_if_changed(cfg_path, data):
        wrote.append("fetcher.json")
    for d in (os.path.join(dest, "spool"), os.path.join(dest, "summary")):
        os.makedirs(d, exist_ok=True)
    print("OK   %s：%s" % (dest, "写入 " + "、".join(wrote) if wrote else "内容不变，没有改写"))
    print("OK   segments.json sha256 %s" % sha(os.path.join(dest, "segments.json"))[:16])
    print("采集进程没有启动。启动（容器名按现场填写）：")
    print("  docker exec -d <proxy 容器> python3 %s --config %s" % (os.path.join(dest, "pd_fetcher.py"), cfg_path))
    print("查看状态：python3 %s --url http://%s:%d" % (os.path.join(HERE, "fetcher_check.py"), inv["proxy_host"], int(new["listen_port"])))
    print("RESULT: OK")


if __name__ == "__main__":
    main()
