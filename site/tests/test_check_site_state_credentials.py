#!/usr/bin/env python3
"""Test-only, offline: where check_site_state.py takes the Grafana account and glm53-1's ClickHouse password from.

    python3 test_check_site_state_credentials.py <check_site_state.py> <work dir>
Grafana: role1's credentials file first, then the earlier deploy.env, then grafana.env; a stand-in HTTP server on
127.0.0.1 accepts one account only. ClickHouse: deploy.env (before the migration), else clickhouse.env (after it).
Checks that no password is printed. Prints one line per check and a RESULT line.
"""
import base64, contextlib, http.server, importlib.util, io, os, shutil, sys, threading

CS, WORK = sys.argv[1:3]
fails = []


def check(name, ok, detail=""):
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)[:600]))
    if not ok:
        fails.append(name)


spec = importlib.util.spec_from_file_location("check_site_state", CS)
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)

GOOD = "Basic " + base64.b64encode(b"admin:good-secret").decode()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == GOOD
        body = b"[]" if ok else b'{"message":"invalid username or password"}'
        self.send_response(200 if ok else 401)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = "http://127.0.0.1:%d" % srv.server_port

shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(WORK)


def write(name, text):
    path = os.path.join(WORK, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, "w").write(text)
    return path


cred = write("cred/grafana.env", "GRAFANA_URL=%s\nGRAFANA_USER=admin\nGRAFANA_PASSWORD=good-secret\n" % URL)
bad = write("old/deploy.env", "GRAFANA_URL=%s\nGRAFANA_USER=admin\nGRAFANA_PASSWORD=bad-secret\n" % URL)
good_old = write("old2/deploy.env", "GRAFANA_URL=%s\nGRAFANA_USER=admin\nGRAFANA_PASSWORD=good-secret\n" % URL)
missing = os.path.join(WORK, "none", "grafana.env")

out = io.StringIO()
with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
    g1 = cs.Grafana([cred, bad])
    g2 = cs.Grafana([missing, good_old])
    g3 = cs.Grafana([missing, bad])
check("the credentials file is used first", g1.err is None and g1.src == cred, g1.err)
check("no credentials file: the earlier deploy.env is used", g2.err is None and g2.src == good_old, g2.err)
check("no usable file: an error, Grafana not read", g3.err is not None and g3.url is None, g3.err)
printed = out.getvalue() + str(g3.err)
check("no password printed", "good-secret" not in printed and "bad-secret" not in printed, printed)

d_old = os.path.dirname(write("p2/glm53-1/deploy.env", "CLUSTER=glm53-1\nCH_ADMIN_PASSWORD=pw-before\n"))
d_new = os.path.dirname(write("p2m/glm53-1/clickhouse.env", "CH_ADMIN_PASSWORD=pw-after\n"))
write("p2m/glm53-1/deploy.env.before-migration", "CH_ADMIN_PASSWORD=pw-stale\n")
d_none = os.path.dirname(write("p2n/glm53-1/ingest.json", "{}\n"))
check("ClickHouse password from deploy.env before the migration", cs.ch_admin_password(d_old) == "pw-before")
check("ClickHouse password from clickhouse.env after the migration", cs.ch_admin_password(d_new) == "pw-after")
check("no ClickHouse password: empty", cs.ch_admin_password(d_none) == "")

srv.shutdown()
print("RESULT: %s（%d 项不通过）" % ("OK" if not fails else "FAIL", len(fails)))
sys.exit(1 if fails else 0)
