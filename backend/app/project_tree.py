"""工程封装层次树：父工程实例 -> 源工程 -> 子封装。"""
from __future__ import annotations

from typing import Any

from .modules import list_modules


def build_tree(store, root_pid: str | None = None) -> dict[str, Any]:
    projects = {str(p.get("id")): p for p in store.list()}
    mods = {str(m.get("id")): m for m in list_modules() if m.get("id")}
    # 旧模块没有 source_project_id：按模块名/工程名做一次只读匹配。
    by_name = {str(p.get("name", "")).strip().lower(): str(p.get("id"))
               for p in projects.values()}
    for mid, m in mods.items():
        if not m.get("source_project_id"):
            m["source_project_id"] = by_name.get(str(m.get("name", "")).strip().lower())

    def project_doc(pid: str):
        try:
            return store.project_for(pid)
        except Exception:  # noqa: BLE001
            return None

    # 递归构建节点；stack 防循环封装。
    # 旧模块没有 source_project_id 时，只做名称弱匹配；匹配不到会标记 orphan。
    def node(pid: str, inst_name: str = "", count: int = 1,
             stack: tuple[str, ...] = ()) -> dict[str, Any] | None:
        meta = projects.get(pid)
        if not meta:
            return None
        proj = project_doc(pid)
        checked = meta.get("checked_version") == meta.get("version")
        children: list[dict[str, Any]] = []
        if proj and pid not in stack:
            groups: dict[str, list[Any]] = {}
            for d in proj.doc.devices:
                if d.type != "BLOCK":
                    continue
                key = d.block_module or d.block_name or "unknown"
                groups.setdefault(str(key), []).append(d)
            for key, devs in groups.items():
                m = mods.get(key) or next((x for x in mods.values()
                                           if x.get("name") == key), None)
                cpid = (m or {}).get("source_project_id")
                if cpid and cpid in projects:
                    child = node(str(cpid), devs[0].block_name or key, len(devs),
                                 stack + (pid,))
                    if child:
                        children.append(child)
                else:
                    children.append({
                        "project_id": None, "name": devs[0].block_name or key,
                        "instance_name": devs[0].block_name or key,
                        "count": len(devs), "checked": None, "orphan": True,
                        "children": [],
                    })
        child_dirty = any((not c.get("checked")) for c in children
                          if c.get("project_id"))
        return {
            "project_id": pid, "name": meta.get("name") or pid,
            "instance_name": inst_name or meta.get("name") or pid,
            "count": count, "version": meta.get("version", 0),
            "checked": checked, "checked_version": meta.get("checked_version"),
            "own_dirty": not checked, "child_dirty": child_dirty,
            "children": children,
        }

    if root_pid:
        return {"root": node(root_pid), "projects": len(projects), "modules": len(mods)}
    # 没有指定根时，列出所有“没有被其它工程引用”的根。
    referenced = set()
    for m in mods.values():
        if m.get("source_project_id"):
            # 无法从模块本身判断谁引用它；保守列出全部工程。
            pass
    return {"roots": [node(pid) for pid in list(projects)[:80]],
            "projects": len(projects), "modules": len(mods)}
