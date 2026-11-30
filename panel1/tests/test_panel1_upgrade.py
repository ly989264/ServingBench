#!/usr/bin/env python3
"""Test-only: panel1_upgrade.py against a throwaway Grafana 12.4.2.

    python3 test_panel1_upgrade.py <panel1_upgrade.py> <panel-1 pack dir> <work dir> <grafana url> <password file>
Imports one registered cluster (P and D dashboards) and one unregistered dashboard with the same title prefix, all in
the v1.1 form (the v1.2 dashboards of the pack without descriptions). Checks that apply upgrades only the registered
dashboards, that undo writes them back, and where the Grafana values come from: the environment, --env-from,
role1's credentials file (VLLM_PD_GRAFANA_ENV). Prints one line per check and a RESULT line.
"""
import base64, copy, json, os, shutil, subprocess, sys, tarfile, urllib.error, urllib.request

UP, P1, WORK, URL, PWF = sys.argv[1:6]
PW = open(PWF).read().strip()
HOME = os.path.join(WORK, "home")
TOOLS = os.path.join(WORK, "tools")
REG = os.path.join(WORK, "registry.json")
CRED = os.path.join(WORK, "grafana-credentials.env")
NOCRED = os.path.join(WORK, "no-such-credentials.env")
ENV = {k: v for k, v in os.environ.items() if not k.startswith("GRAFANA_") and k != "VLLM_PD_GRAFANA_ENV"}
ENV.update(HOME=HOME, VLLM_PD_REGISTRY=REG)
fails = []


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)[:900]))
    if not ok:
        fails.append(name)


def up(*args, **env):
    p = subprocess.run([sys.executable, os.path.join(TOOLS, "panel1_upgrade.py")] + list(args), stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, env=dict(ENV, **env))
    return p.returncode, p.stdout.decode("utf-8", "replace")


def api(method, path, body=None):
    req = urllib.request.Request(URL + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Basic " + base64.b64encode(("admin:" + PW).encode()).decode()})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:200]


def strip_descriptions(panels):
    for p in panels:
        p.pop("description", None)
        strip_descriptions(p.get("panels") or [])


def v11(side, uid, title):
    d = json.load(open(os.path.join(P1, "grafana", "dashboards", "vllm-pd-%s.json" % side), encoding="utf-8"))
    d = copy.deepcopy(d)
    strip_descriptions(d["panels"])
    d.update(uid=uid, title=title, id=None, version=None)
    return d


def board(uid):
    c, b = api("GET", "/api/dashboards/uid/" + uid)
    return b["dashboard"] if c == 200 else None


shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(HOME)
os.makedirs(TOOLS)
shutil.copy(UP, TOOLS)
with tarfile.open(os.path.join(TOOLS, "vllm-pd-grafana-panel1.tar.gz"), "w:gz") as t:
    for side in ("prefill", "decode"):
        t.add(os.path.join(P1, "grafana", "dashboards", "vllm-pd-%s.json" % side),
              "vllm-pd-grafana-panel1/grafana/dashboards/vllm-pd-%s.json" % side)
open(CRED, "w").write("GRAFANA_URL=%s\nGRAFANA_USER=admin\nGRAFANA_PASSWORD=%s\n" % (URL, PW))

BOARDS = {"vllm-pd-prefill-c1": ("prefill", "vLLM 服务侧监控面板 - Prefill实例（c1）"),
          "vllm-pd-decode-c1": ("decode", "vLLM 服务侧监控面板 - Decode实例（c1）"),
          "other-prefill-x": ("prefill", "vLLM 服务侧监控面板 - Prefill实例（other）")}
for uid in BOARDS:
    api("DELETE", "/api/dashboards/uid/" + uid)
for uid, (side, title) in BOARDS.items():
    c, r = api("POST", "/api/dashboards/db", {"dashboard": v11(side, uid, title), "folderUid": "", "overwrite": True})
    check("import %s" % uid, c == 200, r)
json.dump({"format": "vllm-pd-clusters", "clusters": {"c1": {"model_group": "c1", "panel1": {"values": {
    "PANEL1_P_UID": "vllm-pd-prefill-c1", "PANEL1_D_UID": "vllm-pd-decode-c1", "PROMETHEUS_DS_UID": "prometheus-c1"}}}}},
          open(REG, "w"))
other_before = board("other-prefill-x")

# where the Grafana values come from
rc, out = up("check", VLLM_PD_GRAFANA_ENV=CRED)
check("credentials file: check without --env-from logs in", rc == 0 and "c1：P v1.1" in out, out)
check("check lists the unregistered dashboard and says apply leaves it", "（未登记）：看板 v1.1" in out and "未登记，apply 不处理" in out, out)
rc, out = up("check", VLLM_PD_GRAFANA_ENV=NOCRED)
check("neither a credentials file nor --env-from: FAIL naming the credentials file", rc == 2 and NOCRED in out, out)
rc, out = up("check", VLLM_PD_GRAFANA_ENV=CRED, GRAFANA_URL="http://127.0.0.1:9")
check("the environment wins over the credentials file", rc != 0 and "c1：P" not in out, out)
rc, out = up("check", "--env-from", CRED, VLLM_PD_GRAFANA_ENV=NOCRED)
check("--env-from works without a credentials file", rc == 0 and "c1：P v1.1" in out, out)

# apply upgrades only the registered dashboards
rc, out = up("apply", VLLM_PD_GRAFANA_ENV=CRED)
check("apply: the registered P and D upgraded", rc == 0 and "已改 c1 P" in out and "已改 c1 D" in out and "改了 2 张" in out, out)
check("apply: the unregistered dashboard skipped and named", "跳过 other-prefill-x：未登记，没有动" in out, out)
other_after = board("other-prefill-x")
check("apply: the unregistered dashboard is unchanged", other_after == other_before,
      "version %s -> %s" % ((other_before or {}).get("version"), (other_after or {}).get("version")))
rc, out = up("check", VLLM_PD_GRAFANA_ENV=CRED)
check("check after apply: c1 P and D v1.2, the unregistered one still v1.1",
      "c1：P v1.2" in out and "D v1.2" in out and "（未登记）：看板 v1.1" in out, out)
rc, out2 = up("apply", VLLM_PD_GRAFANA_ENV=CRED)
check("apply again: nothing to change", rc == 0 and "没有要改的看板" in out2 and "跳过 other-prefill-x" in out2, out2)

# undo writes the registered dashboards back
bdir = os.path.join(HOME, "vllm-pd-panel1-v1.2-backup")
backups = sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []
check("one backup made", len(backups) == 1, backups)
if backups:
    rc, out = up("undo", os.path.join(bdir, backups[0]), VLLM_PD_GRAFANA_ENV=CRED)
    rc2, chk = up("check", VLLM_PD_GRAFANA_ENV=CRED)
    check("undo: c1 back to v1.1", rc == 0 and "c1：P v1.1" in chk and "D v1.1" in chk, out + chk)
    check("undo: the unregistered dashboard still unchanged", board("other-prefill-x") == other_before)

for uid in BOARDS:
    api("DELETE", "/api/dashboards/uid/" + uid)
print("RESULT: %s（%d 项不通过）" % ("OK" if not fails else "FAIL", len(fails)))
sys.exit(1 if fails else 0)
