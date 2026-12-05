#!/usr/bin/env python3
"""Inventory analysis, move plan and run journal for the drive-organizer skill. Standard library only.

Drive itself is only touched through the Drive connector. This script works on an inventory file
(JSON Lines, one file per line) so the analysis is repeatable and nothing depends on memory.

Inventory line keys (extra keys are ignored; missing ones are tolerated):
  id, name, mimeType, size, md5Checksum, path (folder path, "/"-separated), modifiedTime,
  createdTime, owned (bool), canMove (bool)

  dupes     find duplicate clusters (exact, version chains, folder overlap) and choose keepers
  classify  apply deterministic rules to files in inbox-type folders; leftovers go to a review list
  log       append one planned/done move to the journal
  summary   counts for a run
  undo      print the undo plan for a run (newest first)
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

GOOGLE_NATIVE = "application/vnd.google-apps."
SENSITIVE_DEFAULT = ["finance", "tax", "bank", "medical", "health", "legal", "government", "id", "identity", "insurance", "payroll"]
VERSION_NOISE = re.compile(
    r"^(copy of |copia de )+|\s*[-_ ]?\(?(copy|final|draft|new|old|edited|updated|rev(ision)?|v(er(sion)?)?)\s*\d*\)?\s*$|"
    r"\s*\(\d+\)\s*$|\s*[-_ ]v\d{1,2}\s*$|\s*[-_ ](19|20)\d{2}[-_.]?\d{2}[-_.]?\d{2}\s*$", re.I)
STARTER_RULES = {
    "version": 1,
    "inbox_folders": ["99_Inbox"],
    "sensitive_words": SENSITIVE_DEFAULT,
    "rules": [
        {"name": "*w-2*|*w2*|*1099*|*1040*|*tax return*", "to": "10_Finance/Taxes", "why": "tax form name"},
        {"name": "*statement*|*invoice*|*receipt*", "ext": ["pdf"], "to": "10_Finance/Statements & Receipts", "why": "financial document name"},
        {"name": "*resume*|*cv*|*cover letter*", "to": "40_Work/Job Search", "why": "resume or cover letter"},
        {"name": "*syllabus*|*homework*|*hw?*|*lecture*|*midterm*|*final exam*", "to": "70_School", "why": "coursework name"},
        {"mime": ["image/*"], "to": "60_Reference/Photos & Images", "why": "image"},
        {"mime": ["video/*", "audio/*"], "to": "60_Reference/Media", "why": "audio or video"},
        {"ext": ["zip", "tar", "gz", "7z", "rar"], "to": "90_Archive/Archives", "why": "archive file"},
    ],
}


def read_inventory(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                r = json.loads(line)
                r["size"] = int(r.get("size") or 0)
                r["path"] = (r.get("path") or "").strip("/")
                rows.append(r)
    return rows


def stem(name):
    """Name with extension and version noise removed: 'Copy of Report final v2 (1).docx' -> 'report'."""
    base, ext = os.path.splitext(name or "")
    if len(ext) > 6:
        base, ext = name, ""
    prev = None
    while prev != base:
        prev = base
        base = VERSION_NOISE.sub("", base).strip(" -_.")
    return re.sub(r"\s+", " ", base).lower(), ext.lower().lstrip(".")


def is_sensitive(row, words, destination=""):
    """Sensitive if the file's name, its folder or the place a rule would send it says so."""
    text = (row.get("path", "") + "/" + row.get("name", "") + "/" + destination).lower()
    return any(re.search(rf"(^|[^a-z]){re.escape(w)}([^a-z]|$)", text) for w in words)


def keeper_rank(row, inbox):
    """Lower is better: not in an inbox/archive/dupes folder, deeper home, plain name, oldest."""
    p = row.get("path", "").lower()
    noisy = bool(VERSION_NOISE.search(os.path.splitext(row.get("name", ""))[0]))
    return (any(p == f.lower() or p.startswith(f.lower() + "/") for f in inbox) or "_dupes" in p or "trash" in p,
            noisy, -p.count("/"), row.get("createdTime") or row.get("modifiedTime") or "9")


def find_dupes(rows, inbox=()):
    clusters = []
    exact = defaultdict(list)
    for r in rows:
        if r.get("md5Checksum") and r["size"] > 0:
            exact[(r["md5Checksum"], r["size"])].append(r)
    in_exact = set()
    for g in exact.values():
        if len(g) > 1:
            g.sort(key=lambda r: keeper_rank(r, inbox))
            clusters.append({"kind": "exact", "confidence": "certain", "files": g})
            in_exact.update(r["id"] for r in g)
    # version chains: same folder, same cleaned name and extension, not already exact duplicates
    chains = defaultdict(list)
    for r in rows:
        s, ext = stem(r.get("name", ""))
        if s:
            chains[(r["path"], s, ext, r.get("mimeType", "") if not ext else "")].append(r)
    for g in chains.values():
        if len(g) > 1 and not all(r["id"] in in_exact for r in g):
            g.sort(key=lambda r: r.get("modifiedTime") or "", reverse=True)  # newest version first
            clusters.append({"kind": "versions", "confidence": "review", "files": g})
    # native Google files have no checksum: same name + type anywhere is only a possibility
    native = defaultdict(list)
    for r in rows:
        if (r.get("mimeType") or "").startswith(GOOGLE_NATIVE) and not r.get("mimeType", "").endswith("folder"):
            native[(r.get("name", "").lower(), r["mimeType"])].append(r)
    for g in native.values():
        if len(g) > 1 and len({r["path"] for r in g}) > 1:
            g.sort(key=lambda r: keeper_rank(r, inbox))
            clusters.append({"kind": "same-name-google-file", "confidence": "possible", "files": g})
    return clusters


def folder_overlap(rows, min_files=5):
    """Folders whose file contents (by checksum) are a subset of, or equal to, another folder."""
    content = defaultdict(set)
    for r in rows:
        if r.get("md5Checksum"):
            content[r["path"]].add((r["md5Checksum"], r["size"]))
    big = {p: s for p, s in content.items() if len(s) >= min_files}
    out = []
    paths = sorted(big)
    for i, a in enumerate(paths):
        for b in paths[i + 1:]:
            if a.startswith(b + "/") or b.startswith(a + "/"):
                continue
            inter = len(big[a] & big[b])
            if not inter:
                continue
            small, large = (a, b) if len(big[a]) <= len(big[b]) else (b, a)
            share = inter / len(big[small])
            if share >= 0.8:
                kind = "EXACT" if big[a] == big[b] else "SUBSET" if share == 1 else "OVERLAP"
                out.append({"kind": kind, "smaller": small, "larger": large, "shared_files": inter,
                            "smaller_total": len(big[small]), "larger_total": len(big[large])})
    return sorted(out, key=lambda x: -x["shared_files"])


def _match(row, rule):
    name = (row.get("name") or "").lower()
    ext = os.path.splitext(name)[1].lstrip(".")
    if "name" in rule and not any(fnmatch.fnmatch(name, pat.strip().lower()) for pat in rule["name"].split("|")):
        return False
    if "ext" in rule and ext not in [e.lower() for e in rule["ext"]]:
        return False
    if "mime" in rule and not any(fnmatch.fnmatch(row.get("mimeType") or "", m) for m in rule["mime"]):
        return False
    return any(k in rule for k in ("name", "ext", "mime"))


def classify(rows, cfg):
    inbox = cfg.get("inbox_folders", [])
    words = cfg.get("sensitive_words", SENSITIVE_DEFAULT)
    plan, review = [], []
    for r in rows:
        p = r.get("path", "")
        if not any(p == f or p.startswith(f + "/") for f in inbox) or (r.get("mimeType") or "").endswith("folder"):
            continue
        if r.get("canMove") is False:
            review.append((r, "connector cannot move this file; move it by hand"))
            continue
        hit = next((rule for rule in cfg.get("rules", []) if _match(r, rule)), None)
        if is_sensitive(r, words, hit["to"] if hit else ""):
            # sensitive files are never auto-filed and never sent to a model: a person confirms them
            review.append((r, "sensitive: confirm by hand" + (f" (rule suggests {hit['to']})" if hit else "")))
        elif hit:
            plan.append((r, hit["to"], hit.get("why", "rule")))
        else:
            review.append((r, "no rule matched: needs a judgement call"))
    return plan, review


def cmd_dupes(a):
    rows = read_inventory(a.inventory)
    inbox = a.inbox or []
    clusters = find_dupes(rows, inbox)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Cluster", "Kind", "Confidence", "Suggested", "Name", "Folder", "Size", "Modified", "File id"])
        for n, c in enumerate(clusters, 1):
            for i, r in enumerate(c["files"]):
                w.writerow([n, c["kind"], c["confidence"], "KEEP" if i == 0 else "review copy", r.get("name"), r["path"],
                            r["size"], r.get("modifiedTime", ""), r.get("id")])
    kinds = Counter(c["kind"] for c in clusters)
    waste = sum(sum(r["size"] for r in c["files"][1:]) for c in clusters if c["kind"] == "exact")
    print(f"{len(rows)} files; clusters: {dict(kinds)}; space held by exact extra copies: {waste / 1e6:.1f} MB")
    if a.folders:
        ov = folder_overlap(rows)
        with open(a.folders, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["kind", "smaller", "larger", "shared_files", "smaller_total", "larger_total"])
            w.writeheader(); w.writerows(ov)
        print(f"folder pairs with 80%+ shared content: {len(ov)} {dict(Counter(o['kind'] for o in ov))}")
    print("Nothing was changed. Only 'exact' clusters are certain; every cluster needs the user's review.")
    return 0


def cmd_classify(a):
    if a.init:
        with open(a.rules, "x", encoding="utf-8") as fh:
            json.dump(STARTER_RULES, fh, indent=2)
        print(f"wrote starter rules to {a.rules}")
        return 0
    cfg = json.load(open(a.rules, encoding="utf-8"))
    plan, review = classify(read_inventory(a.inventory), cfg)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Decision", "Name", "From folder", "To folder", "Reason", "File id"])
        for r, to, why in plan:
            w.writerow(["move (rule)", r.get("name"), r["path"], to, why, r.get("id")])
        for r, why in review:
            w.writerow(["review", r.get("name"), r["path"], "", why, r.get("id")])
    print(f"rule matches: {len(plan)}; left for review: {len(review)} "
          f"({sum('sensitive' in w for _, w in review)} sensitive, {sum('no rule' in w for _, w in review)} need a judgement call)")
    print("by destination:", dict(Counter(to for _, to, _ in plan).most_common(10)))
    return 0


def cmd_log(a):
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "run": a.run, "file": a.file, "name": a.name or "", "from": a.src,
           "from_id": a.src_id or "", "to": a.dst, "to_id": a.dst_id or "", "status": a.status, "by": a.by,
           "created_folder": bool(a.created_folder)}
    with open(a.journal, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0


def _journal(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError:
        return []


def cmd_summary(a):
    rows = [r for r in _journal(a.journal) if not a.run or r["run"] == a.run]
    last = {}
    for r in rows:
        last[(r["run"], r["file"])] = r
    st = Counter(r["status"] for r in last.values())
    print(f"{len(last)} files in journal" + (f" for run {a.run}" if a.run else "") + f": {dict(st)}")
    stuck = [r for r in last.values() if r["status"] == "planned"]
    if stuck:
        print(f"{len(stuck)} moves were planned but never confirmed; check these first: " + ", ".join(r["name"] or r["file"] for r in stuck[:5]))
    print("by destination:", dict(Counter(r["to"] for r in last.values() if r["status"] == "done").most_common(10)))
    return 0


def cmd_undo(a):
    last = {}
    for r in _journal(a.journal):
        if r["run"] == a.run:
            last[r["file"]] = r
    done = [r for r in last.values() if r["status"] == "done"]
    if not done:
        print(f"no completed moves for run {a.run}")
        return 1
    plan = [{"file": r["file"], "name": r["name"], "move_back_to": r["from"], "move_back_to_id": r["from_id"], "currently_in": r["to"]}
            for r in sorted(done, key=lambda r: r["ts"], reverse=True)]
    created = sorted({r["to"] for r in last.values() if r.get("created_folder")})
    json.dump({"moves": plan, "folders_created_by_run": created}, sys.stdout, indent=1)
    print(f"\n{len(plan)} moves to reverse, newest first. Folders this run created are listed; leave them unless empty and the user agrees.", file=sys.stderr)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("dupes"); p.add_argument("inventory"); p.add_argument("--out", required=True)
    p.add_argument("--folders", help="also write folder-overlap pairs to this CSV"); p.add_argument("--inbox", action="append")
    p.set_defaults(fn=cmd_dupes)
    p = sub.add_parser("classify"); p.add_argument("inventory", nargs="?"); p.add_argument("--rules", required=True)
    p.add_argument("--out", default="move_plan.csv"); p.add_argument("--init", action="store_true"); p.set_defaults(fn=cmd_classify)
    p = sub.add_parser("log"); p.add_argument("journal"); p.add_argument("--run", required=True); p.add_argument("--file", required=True)
    p.add_argument("--name"); p.add_argument("--src", required=True); p.add_argument("--src-id"); p.add_argument("--dst", required=True)
    p.add_argument("--dst-id"); p.add_argument("--status", choices=["planned", "done", "failed", "skipped"], required=True)
    p.add_argument("--by", default="rule"); p.add_argument("--created-folder", action="store_true"); p.set_defaults(fn=cmd_log)
    p = sub.add_parser("summary"); p.add_argument("journal"); p.add_argument("--run"); p.set_defaults(fn=cmd_summary)
    p = sub.add_parser("undo"); p.add_argument("journal"); p.add_argument("--run", required=True); p.set_defaults(fn=cmd_undo)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
