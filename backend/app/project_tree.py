"""工程封装层次树：父工程实例 -> 源工程 -> 子封装。"""
from __future__ import annotations

from collections import defaultdict

from .model import CircuitDoc
from .modules import list_modules


def source_project_id(projects, module, *, instance_id=None, name=""):
    explicit = instance_id or module.get("source_project_id")
    if explicit:
        return explicit if any(p["id"] == explicit for p in projects) else None
    # Older packages have a human-readable source project, not the module's name.
    hint = (module.get("source") or {}).get("project") or module.get("name") or name
    candidates = [p["id"] for p in projects if hint and p["name"].strip().casefold() == hint.strip().casefold()]
    return candidates[0] if len(candidates) == 1 else None


def block_module(device, modules):
    linked = next((m for m in modules if device.block_module and m.get("id") == device.block_module), None)
    if linked:
        return linked
    named = [m for m in modules if device.block_name and m.get("name") == device.block_name]
    return named[0] if len(named) == 1 else {}


def resolve_block(device, projects, modules):
    mod = block_module(device, modules)
    pid = source_project_id(projects, mod, instance_id=device.block_source_project_id,
                            name=device.block_name or "")
    wid = device.block_source_worktree_id
    if not wid and pid and pid == mod.get("source_project_id"):
        wid = mod.get("source_worktree_id")
    return {"project_id": pid, "worktree_id": wid, "module_id": mod.get("id"),
            "has_definition": bool(device.block_subckt or mod.get("subckt"))}


def worktree_document(proj, wid):
    if not wid or wid == proj.active_worktree_id:
        return proj.doc, proj.active_worktree()
    return (CircuitDoc.model_validate_json(proj.worktree_file(wid).read_text(encoding="utf-8")),
            proj.worktrees[wid])


def build_tree(store, root_pid: str | None = None, *, check=None):
    projects = store.list()
    modules = list_modules()
    by_id = {p["id"]: p for p in projects}
    inspected = {}

    def node(pid, wid=None, stack=()):
        if pid not in by_id:
            return None
        try:
            proj = store.project_for(pid)
        except (OSError, KeyError, ValueError):
            return None
        wid = wid or proj.active_worktree_id
        key = pid, wid
        if key not in inspected:
            try:
                doc, worktree = worktree_document(proj, wid)
            except (OSError, KeyError, ValueError):
                return None
            checked = worktree.get("checked_version") == worktree.get("version")
            errors = check(doc) if not checked and check else []
            state = "checked" if checked else "issues" if errors else "valid" if check else "draft"
            inspected[key] = doc, worktree, checked, errors, state
        doc, worktree, checked, errors, state = inspected[key]
        children = []
        if key not in stack:
            groups = defaultdict(list)
            for d in doc.devices:
                if d.type == "BLOCK":
                    groups[d.block_module or d.block_name, d.block_source_project_id,
                           d.block_source_worktree_id].append(d)
            for devs in groups.values():
                dev = devs[0]
                link = resolve_block(dev, projects, modules)
                child = node(link["project_id"], link["worktree_id"], (*stack, key))
                child = child or {"project_id": None, "name": dev.block_name or dev.name,
                                  "checked": None, "children": [], "orphan": True,
                                  "status": "embedded" if link["has_definition"] else "missing"}
                child.update({"parent_project_id": pid, "parent_worktree_id": wid,
                              "device_id": dev.id, "module_id": link["module_id"],
                              "instance_name": dev.block_name or dev.name,
                              "instances": [d.name for d in devs], "count": len(devs)})
                children.append(child)
        child_dirty = any(c["status"] not in ("checked", "valid") or c.get("child_dirty") for c in children)
        return {
            "project_id": pid, "name": proj.name, "instance_name": proj.name,
            "count": 1, "version": worktree["version"],
            "worktree_id": wid, "worktree_name": worktree.get("name", wid),
            "checked": checked, "checked_version": worktree.get("checked_version"),
            "status": state, "errors": errors, "cyclic": key in stack,
            "own_dirty": not checked, "child_dirty": child_dirty,
            "children": children,
        }

    counts = {"projects": len(projects), "modules": len(modules)}
    if root_pid:
        return {"root": node(root_pid), **counts}
    return {"roots": [node(pid) for pid in list(by_id)[:80]], **counts}
