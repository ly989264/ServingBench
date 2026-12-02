#!/usr/bin/env python3
"""把 Grafana 中现有的看板、数据源和文件夹导出成文件，只读，不改动 Grafana。

用法：
  grafana_export.py --out <目录>                  导出全部
  grafana_export.py --out <目录> --folder <UID>   只导出该文件夹（含下级文件夹）中的看板
  grafana_export.py --out <目录> --uid <看板 UID>  只导出一张看板

<目录> 中写入：
  dashboards/<看板 UID>.json    看板定义（Grafana 接口返回的 dashboard 部分，可经接口重新导入）
  dashboards.tsv                每张看板一行：UID、标题、是否为预置看板及来源文件、所在文件夹路径、文件夹 UID
  datasources.json              全部数据源；Grafana 接口不返回口令，所以不含口令
  datasources.tsv               每个数据源一行：UID、名称、类型、是否为预置数据源、地址
  folders.json                  全部文件夹：UID、名称、上级 UID、路径
  folders.yaml                  同一内容，写成 grafana/folders.yaml 的格式，供迁移时参考
屏幕上每个对象打印一行：类型、UID、标题、是否为预置对象、所在文件夹。
Grafana 账号的取法与 grafana_reload.py 相同（凭据文件 /root/.vllm-pd-grafana.env）。
"""
import argparse
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from grafana_reload import Grafana, Stop  # noqa: E402


def get_json(g, path):
    code, body = g.call("GET", path)
    if code != 200:
        raise Stop("读取 %s 失败：%d %s" % (path, code, body[:200]))
    return json.loads(body)


def all_folders(g):
    """逐级读取文件夹：{uid: {uid, title, parentUid, path}}，按从上到下的顺序。"""
    out, queue = {}, [("", "")]
    while queue:
        parent, ppath = queue.pop(0)
        q = "/api/folders?limit=1000" + ("&parentUid=" + urllib.parse.quote(parent) if parent else "")
        for f in get_json(g, q):
            path = (ppath + "/" if ppath else "") + f["title"]
            out[f["uid"]] = {"uid": f["uid"], "title": f["title"], "parentUid": parent, "path": path}
            queue.append((f["uid"], path))
    return out


def subtree(folders, root):
    keep, changed = {root}, True
    while changed:
        changed = False
        for uid, f in folders.items():
            if f["parentUid"] in keep and uid not in keep:
                keep.add(uid)
                changed = True
    return keep


def yq(s):
    return '"%s"' % s.replace('"', '\\"') if any(c in s for c in ":#{},[]'\"") or s != s.strip() else s


def main():
    ap = argparse.ArgumentParser(description="把现有看板、数据源和文件夹导出成文件；只读。")
    ap.add_argument("--out", required=True, help="导出目录（不存在时建立）")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--folder", help="只导出该文件夹（含下级）中的看板")
    grp.add_argument("--uid", help="只导出这一张看板")
    args = ap.parse_args()
    try:
        g = Grafana()
        os.makedirs(os.path.join(args.out, "dashboards"), exist_ok=True)
        folders = all_folders(g)
        with open(os.path.join(args.out, "folders.json"), "w", encoding="utf-8") as f:
            json.dump(list(folders.values()), f, ensure_ascii=False, indent=2)
        with open(os.path.join(args.out, "folders.yaml"), "w", encoding="utf-8") as f:
            f.write("# 由 grafana_export.py 从 Grafana 读出的现有文件夹\nfolders:\n")
            for x in folders.values():
                f.write("  - {uid: %s, title: %s%s}\n" % (x["uid"], yq(x["title"]),
                                                         ", parent: %s" % x["parentUid"] if x["parentUid"] else ""))
        for x in folders.values():
            print("文件夹\t%s\t%s\t上级 %s" % (x["uid"], x["path"], x["parentUid"] or "顶层"))

        if args.uid:
            uids = [args.uid]
        else:
            hits = get_json(g, "/api/search?type=dash-db&limit=5000")
            keep = subtree(folders, args.folder) if args.folder else None
            uids = [h["uid"] for h in hits if keep is None or h.get("folderUid", "") in keep]
        rows = []
        for uid in sorted(uids):
            d = get_json(g, "/api/dashboards/uid/%s" % urllib.parse.quote(uid))
            meta, dash = d.get("meta", {}), d.get("dashboard", {})
            with open(os.path.join(args.out, "dashboards", "%s.json" % uid), "w", encoding="utf-8") as f:
                json.dump(dash, f, ensure_ascii=False, indent=2)
                f.write("\n")
            prov = "预置:%s" % (meta.get("provisionedExternalId") or "是") if meta.get("provisioned") else "否"
            fpath = folders.get(meta.get("folderUid", ""), {}).get("path") or meta.get("folderTitle") or "General"
            rows.append((uid, dash.get("title", ""), prov, fpath, meta.get("folderUid", "")))
            print("看板\t%s\t%s\t%s\t%s" % rows[-1][:4])
        with open(os.path.join(args.out, "dashboards.tsv"), "w", encoding="utf-8") as f:
            f.write("uid\ttitle\tprovisioned\tfolder\tfolder_uid\n")
            for r in rows:
                f.write("\t".join(r) + "\n")

        dss = get_json(g, "/api/datasources")
        for ds in dss:
            ds.pop("secureJsonData", None)
        with open(os.path.join(args.out, "datasources.json"), "w", encoding="utf-8") as f:
            json.dump(dss, f, ensure_ascii=False, indent=2)
            f.write("\n")
        with open(os.path.join(args.out, "datasources.tsv"), "w", encoding="utf-8") as f:
            f.write("uid\tname\ttype\tprovisioned\turl\n")
            for ds in dss:
                row = (ds.get("uid", ""), ds.get("name", ""), ds.get("type", ""),
                       "预置" if ds.get("readOnly") else "否", ds.get("url", ""))
                f.write("\t".join(row) + "\n")
                print("数据源\t%s\t%s\t%s\t%s\t%s" % row)
        print("RESULT: OK。文件夹 %d 个，看板 %d 张，数据源 %d 个，已写入 %s" % (len(folders), len(rows), len(dss), args.out))
        return 0
    except Stop as e:
        print("错误：%s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
