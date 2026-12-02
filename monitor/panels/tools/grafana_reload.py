#!/usr/bin/env python3
"""让 Grafana 重新读取预置文件：数据源和看板提供者两类，不重启 Grafana。

用法：
  grafana_reload.py                        两类都重新加载（先数据源，后看板提供者）
  grafana_reload.py --only datasources     只重新加载数据源
  grafana_reload.py --only dashboards      只重新加载看板提供者

调用 Grafana 管理接口 POST /api/admin/provisioning/<类>/reload，不改动任何文件。
每类打印一行接口返回码；不是 200 时打印 Grafana 日志中最近的报错行，以退出码 1 结束。
Grafana 账号取自环境变量 GRAFANA_URL、GRAFANA_USER、GRAFANA_PASSWORD（或 GRAFANA_TOKEN），
没有时取自凭据文件 /root/.vllm-pd-grafana.env（环境变量 VLLM_PD_GRAFANA_ENV 可指定其他路径）。
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

CREDENTIALS_FILE = "/root/.vllm-pd-grafana.env"
GRAFANA_KEYS = ("GRAFANA_URL", "GRAFANA_USER", "GRAFANA_PASSWORD", "GRAFANA_TOKEN")
GRAFANA_CONTAINER = "vllm-pd-grafana"
KINDS = ("datasources", "dashboards")
NAMES = {"datasources": "数据源", "dashboards": "看板提供者"}


class Stop(Exception):
    pass


def credentials():
    vals = {k: os.environ.get(k, "") for k in GRAFANA_KEYS}
    if vals["GRAFANA_URL"] and (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        return vals
    path = os.environ.get("VLLM_PD_GRAFANA_ENV") or CREDENTIALS_FILE
    if not os.path.isfile(path):
        raise Stop("没有 Grafana 账号：凭据文件 %s 不存在，环境变量 GRAFANA_URL 等也未设置" % path)
    # 凭据文件是 shell 格式（KEY=VALUE，可带引号），用 bash 读取，与现有脚本相同
    script = 'set -a; . "$1" >/dev/null 2>&1; shift; for k in "$@"; do printf "%s=%s\\0" "$k" "${!k}"; done'
    p = subprocess.run(["bash", "-c", script, "_", path] + list(GRAFANA_KEYS),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for item in p.stdout.decode("utf-8", "replace").split("\0"):
        if "=" in item:
            k, v = item.split("=", 1)
            if not vals.get(k):
                vals[k] = v
    if not vals["GRAFANA_URL"] or not (vals["GRAFANA_PASSWORD"] or vals["GRAFANA_TOKEN"]):
        raise Stop("凭据文件 %s 中缺少 GRAFANA_URL 或口令" % path)
    return vals


class Grafana:
    def __init__(self):
        v = credentials()
        self.url = v["GRAFANA_URL"].rstrip("/")
        if v.get("GRAFANA_TOKEN"):
            self.auth = "Bearer " + v["GRAFANA_TOKEN"]
        else:
            raw = "%s:%s" % (v.get("GRAFANA_USER") or "admin", v["GRAFANA_PASSWORD"])
            self.auth = "Basic " + base64.b64encode(raw.encode("utf-8")).decode("ascii")

    def call(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method,
                                     headers={"Authorization": self.auth, "Content-Type": "application/json",
                                              "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise Stop("连不上 Grafana %s：%s" % (self.url, e))


def recent_errors(limit=8):
    p = subprocess.run(["docker", "logs", "--tail", "300", GRAFANA_CONTAINER],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = [x for x in p.stdout.decode("utf-8", "replace").splitlines()
             if "level=error" in x and ("datasource" in x.lower() or "dashboard" in x.lower())]
    return lines[-limit:]


def main():
    ap = argparse.ArgumentParser(description="让 Grafana 重新读取数据源和看板提供者两类预置文件，不重启 Grafana。")
    ap.add_argument("--only", choices=KINDS, help="只重新加载一类；缺省两类都做")
    args = ap.parse_args()
    try:
        g = Grafana()
        failed = False
        for kind in KINDS:
            if args.only and kind != args.only:
                continue
            code, body = g.call("POST", "/api/admin/provisioning/%s/reload" % kind)
            msg = ""
            try:
                msg = json.loads(body).get("message", "")
            except ValueError:
                msg = body.strip()[:200]
            print("%-12s %s（%s）：%d %s" % (kind, NAMES[kind], "重新加载", code, msg))
            if code != 200:
                failed = True
        if failed:
            print("Grafana 日志中最近的报错：")
            for line in recent_errors():
                print("  " + line)
            print("RESULT: FAIL。按报错改正预置文件（或删除失效的链接）后再执行一次；不要在此时重启 Grafana")
            return 1
        print("RESULT: OK")
        return 0
    except Stop as e:
        print("错误：%s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
