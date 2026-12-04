#!/usr/bin/env python3
"""The cluster's names in the generated request board: its UID, title, the data source variable and the two links at the
top to panel one. Used by generate.py (the board file Grafana reads) and grafana_api.py."""
import json
import re

PLUGIN = "grafana-clickhouse-datasource"
# The two links at the top of the generated dashboard, by title, and the grafana.env key of the panel 1 dashboard each opens.
PANEL1 = {"面板一·P": "PANEL1_P_UID", "面板一·D": "PANEL1_D_UID"}


def js_regex_escape(s):
    return re.sub(r"[.*+?^${}()|\[\]\\/]", lambda m: "\\" + m.group(0), s)


def rewrite_board(board, uid, title, ds_uid, ds_name, panel1_links):
    """The generated dashboard with this cluster's names: its UID, title, the data source variable (regex and current
    value), any panel naming the data source by UID, the links that open the same dashboard for one request, and the
    two links at the top (panel1_links: link title -> panel 1 UID, or None to leave the link out). Returns a new dict."""
    old_uid = board["uid"]
    text = json.dumps(board, ensure_ascii=False)
    # The links to the same dashboard: /d/<uid>/<slug>?..., written with the generated UID as both.
    text = text.replace("/d/%s/%s?" % (old_uid, old_uid), "/d/%s/%s?" % (uid, uid))
    text = re.sub(r"/d/%s(?=[/?\"])" % re.escape(old_uid), lambda m: "/d/" + uid, text)
    board = json.loads(text)
    board.pop("id", None)
    board["uid"], board["title"] = uid, title
    old_ds = set()
    for v in (board.get("templating") or {}).get("list") or []:
        if v.get("type") == "datasource" and v.get("query") == PLUGIN:
            old_ds.add((v.get("current") or {}).get("value"))
            # Only this cluster's data source matches. If it is missing the dashboard says so instead of using another one.
            v["regex"] = "/^%s$/" % js_regex_escape(ds_name)
            v["current"] = {"text": ds_name, "value": ds_uid}

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == PLUGIN and x.get("uid") in old_ds:
                x["uid"] = ds_uid
            for y in x.values():
                walk(y)
        elif isinstance(x, list):
            for y in x:
                walk(y)
    walk(board.get("panels"))
    links = []
    for link in board.get("links", []):
        if link.get("title") in panel1_links:
            target = panel1_links[link["title"]]
            if not target:
                continue
            link["url"] = "/d/" + target
        links.append(link)
    board["links"] = links
    return board
