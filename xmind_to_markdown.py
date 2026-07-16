#!/usr/bin/env python3
"""
Convert a Feishu Test-Management test-case .xmind export into an indented
Markdown test-case file (heading + nested list, markmap-friendly).

Level mapping (structure-adaptive, name-agnostic):
  L1 # document title (case-set name)
  L2 ## {N}. {module}          grouping nodes above the case
  L3 ### TC-{NNN} {case name}  a node whose subtree is precondition->step->expected
  L4 - precondition   L5   - step   L6     - expected   L7       - priority

Notes:
  - Existing priority leaves (P0/P1/P2) in the source are reused as L7 (no
    duplicates); if absent, a priority is inferred (core=P0, boundary/failure=P1).
  - Node titles containing embedded newlines are split into sibling list items.
  - Roots with a single wrapper child vs. multiple top modules are both handled.

Usage: python xmind_to_markdown.py <xmind> [out.md]
"""
import json
import os
import re
import sys
import zipfile

PRIO_RE = re.compile(r"^\s*(P[0-3])\s*$", re.I)
_LEAD = re.compile(r"^\s*(?:\[[^\]]*\]|\d+(?:\.\d+)*[\.\)、]?)\s*")
P1_PAT = re.compile(r"边界|超出|超范围|拦截|越界|非法|故障排除|回滚|降级")


def kids(n):
    return (n.get("children", {}) or {}).get("attached", []) or []


def set_kids(n, lst):
    if lst:
        n["children"] = {"attached": lst}
    else:
        n.pop("children", None)


def strip_lead(t):
    t = (t or "").strip()
    while True:
        nn = _LEAD.sub("", t)
        if nn == t:
            return t
        t = nn


def collect_prio(node):
    rec = {}

    def walk(n):
        found = set()
        for c in kids(n):
            t = (c.get("title", "") or "").strip()
            if not kids(c) and PRIO_RE.match(t):
                found.add(PRIO_RE.match(t).group(1).upper())
            else:
                found |= walk(c)
        if found:
            rec[id(n)] = min(found)
        return found

    walk(node)
    return rec


def strip_prio_leaves(node):
    newch = []
    for c in kids(node):
        t = (c.get("title", "") or "").strip()
        if not kids(c) and PRIO_RE.match(t):
            continue
        strip_prio_leaves(c)
        newch.append(c)
    set_kids(node, newch)


def subdepth(n):
    ch = kids(n)
    return 1 + max((subdepth(c) for c in ch), default=0) if ch else 0


def infer_priority(module, case):
    return "P1" if P1_PAT.search(module + case) else "P0"


def collect_cases(nodes, path, out):
    for n in nodes:
        if subdepth(n) <= 3:
            out.append((path, n))
        else:
            collect_cases(kids(n), path + [strip_lead(n.get("title", ""))], out)


def emit_lines(title, indent, out):
    lines = [l.strip() for l in re.split(r"\r?\n", title or "") if l.strip()]
    if not lines:
        lines = [(title or "").strip()]
    for l in lines:
        out.append("  " * indent + f"- {l}")


def emit_subtree(node, indent, prio, out):
    for c in kids(node):
        emit_lines(c.get("title", ""), indent, out)
        if kids(c):
            emit_subtree(c, indent + 1, prio, out)
        else:
            out.append("  " * (indent + 1) + f"- {prio}")


def convert(xmind_path):
    with zipfile.ZipFile(xmind_path) as z:
        content = json.loads(z.read("content.json"))
    root = content[0]["rootTopic"]
    top = kids(root)
    if len(top) == 1:
        setnode = top[0]
        doc_title = strip_lead(setnode.get("title", "")) or os.path.basename(xmind_path)
        forest = kids(setnode)
    else:
        doc_title = os.path.splitext(os.path.basename(xmind_path))[0]
        forest = top

    prio_rec = collect_prio(root)
    for n in forest:
        strip_prio_leaves(n)

    cases = []
    collect_cases(forest, [], cases)

    modules, index = [], {}
    for path, case in cases:
        mod = " / ".join(p for p in path if p) or "测试用例"
        if mod not in index:
            index[mod] = len(modules)
            modules.append((mod, []))
        modules[index[mod]][1].append(case)

    out = [f"# {doc_title}", ""]
    tc = p0 = p1 = src = 0
    for mi, (mod, mcases) in enumerate(modules, 1):
        out.append(f"## {mi}. {mod}")
        out.append("")
        for case in mcases:
            tc += 1
            name = strip_lead(case.get("title", ""))
            name = re.sub(r"^\s*TC[-\s]?\d+(?:\.\d+)?[:：.\s、\-]*", "", name).strip() or name
            if id(case) in prio_rec:
                prio = prio_rec[id(case)]; src += 1
            else:
                prio = infer_priority(mod, name)
            p0 += prio == "P0"; p1 += prio == "P1"
            out.append(f"### TC-{tc:03d} {name}")
            emit_subtree(case, 0, prio, out)
            out.append("")
    return "\n".join(out).rstrip() + "\n", tc, p0, p1, src


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        raise SystemExit(1)
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.splitext(src)[0] + "-testcases.md"
    md, tc, p0, p1, srcp = convert(src)
    with open(dst, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"OK {os.path.basename(dst)}  cases={tc} P0={p0} P1={p1} (src-priority {srcp}/{tc})")


if __name__ == "__main__":
    main()
