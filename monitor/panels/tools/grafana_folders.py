#!/usr/bin/env python3
"""按 grafana/folders.yaml 建立 Grafana 中缺少的文件夹，改正名称和上级文件夹；不删除文件夹。

用法：
  grafana_folders.py            按 folders.yaml 改正 Grafana
  grafana_folders.py --check    只比较，不改动；有不一致时退出码为 1

folders.yaml 位于本脚本上一级目录的 grafana/ 下（监控机上为 /data/grafana/panels/grafana/folders.yaml），
每个文件夹一行，形如：
  folders:
    - {uid: abc123, title: GLM-5.3}
    - {uid: def456, title: glm53-0, parent: abc123}
上级文件夹写在下级之前。# 之后为注释。
每个文件夹打印一行：已存在、已建立、已改名、已移动，--check 时为「不一致：…」。
Grafana 账号的取法与 grafana_reload.py 相同（凭据文件 /root/.vllm-pd-grafana.env）。
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from grafana_reload import Grafana, Stop  # noqa: E402

import json  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEM = re.compile(r"^\s*-\s*\{(.*)\}\s*$")
UID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def strip_comment(line):
    out, quote = [], None
    for ch in line:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#":
            break
        out.append(ch)
    return "".join(out).rstrip()


def unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def load_folders(path):
    if not os.path.isfile(path):
        raise Stop("找不到 %s" % path)
    folders, seen = [], {}
    with open(path, encoding="utf-8") as f:
        for no, raw in enumerate(f, 1):
            line = strip_comment(raw)
            if not line.strip() or line.strip() == "folders:":
                continue
            m = ITEM.match(line)
            if not m:
                raise Stop("%s 第 %d 行格式不对，应为 - {uid: …, title: …[, parent: …]}：%s" % (path, no, raw.strip()))
            item = {}
            for part in m.group(1).split(","):
                if ":" not in part:
                    raise Stop("%s 第 %d 行缺少「键: 值」：%s" % (path, no, part.strip()))
                k, v = part.split(":", 1)
                item[k.strip()] = unquote(v)
            if set(item) - {"uid", "title", "parent"} or not item.get("uid") or not item.get("title"):
                raise Stop("%s 第 %d 行只能有 uid、title、parent 三个键，且 uid、title 不能为空" % (path, no))
            if not UID_RE.match(item["uid"]) or "<" in item["uid"]:
                raise Stop("%s 第 %d 行的 UID %s 不合法（还没有填入实际值？）" % (path, no, item["uid"]))
            if item["uid"] in seen:
                raise Stop("%s 第 %d 行：UID %s 与第 %d 行重复" % (path, no, item["uid"], seen[item["uid"]]))
            if item.get("parent") and item["parent"] not in seen:
                raise Stop("%s 第 %d 行：上级 %s 要写在本行之前" % (path, no, item["parent"]))
            seen[item["uid"]] = no
            folders.append(item)
    return folders


def get_folder(g, uid):
    code, body = g.call("GET", "/api/folders/%s" % uid)
    if code == 404:
        return None
    if code != 200:
        raise Stop("读取文件夹 %s 失败：%d %s" % (uid, code, body[:200]))
    return json.loads(body)


def main():
    ap = argparse.ArgumentParser(description="按 grafana/folders.yaml 建立缺少的文件夹，改正名称和上级；不删除文件夹。")
    ap.add_argument("--check", action="store_true", help="只比较，不改动")
    args = ap.parse_args()
    path = os.path.join(ROOT, "grafana", "folders.yaml")
    try:
        folders = load_folders(path)
        g = Grafana()
        bad = 0
        for item in folders:
            uid, title, parent = item["uid"], item["title"], item.get("parent", "")
            label = "%s（%s）" % (title, uid)
            cur = get_folder(g, uid)
            if cur is None:
                if args.check:
                    print("不一致：%s 不存在" % label)
                    bad += 1
                    continue
                body = {"uid": uid, "title": title}
                if parent:
                    body["parentUid"] = parent
                code, text = g.call("POST", "/api/folders", body)
                if code != 200:
                    raise Stop("建立文件夹 %s 失败：%d %s" % (label, code, text[:300]))
                print("已建立：%s" % label)
                continue
            notes = []
            if cur.get("title") != title:
                if args.check:
                    notes.append("名称为 %s" % cur.get("title"))
                else:
                    code, text = g.call("PUT", "/api/folders/%s" % uid,
                                        {"title": title, "version": cur.get("version"), "overwrite": True})
                    if code != 200:
                        raise Stop("文件夹 %s 改名失败：%d %s" % (label, code, text[:300]))
                    print("已改名：%s（原名称 %s）" % (label, cur.get("title")))
            if (cur.get("parentUid") or "") != parent:
                if args.check:
                    notes.append("上级为 %s" % (cur.get("parentUid") or "顶层"))
                else:
                    code, text = g.call("POST", "/api/folders/%s/move" % uid, {"parentUid": parent})
                    if code != 200:
                        raise Stop("文件夹 %s 移动失败：%d %s" % (label, code, text[:300]))
                    print("已移动：%s（原上级 %s）" % (label, cur.get("parentUid") or "顶层"))
            if notes:
                print("不一致：%s %s" % (label, "，".join(notes)))
                bad += 1
            elif args.check or (cur.get("title") == title and (cur.get("parentUid") or "") == parent):
                print("已存在：%s" % label)
        if args.check:
            print("RESULT: OK" if not bad else "RESULT: 发现 %d 处不一致；不带 --check 执行一次即改正" % bad)
            return 1 if bad else 0
        print("RESULT: OK")
        return 0
    except Stop as e:
        print("错误：%s" % e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
