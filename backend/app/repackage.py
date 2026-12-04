"""重新封装：引脚对比、父工程同步、保留/自动符号。"""
from __future__ import annotations

from typing import Any

from .model import Device


def _pin_map(mod: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(p.get("name")): dict(p) for p in (mod.get("pins") or [])}


def preview(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    a, b = _pin_map(old), _pin_map(new)
    common = sorted(set(a) & set(b))
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    # 同名但位置/侧别改变也提示
    moved = sorted(n for n in common
                   if (float(a[n].get("x", 0)), float(a[n].get("y", 0)),
                       a[n].get("side", "left")) !=
                      (float(b[n].get("x", 0)), float(b[n].get("y", 0)),
                       b[n].get("side", "left")))
    return {"same": not added and not removed,
            "common": common, "added": added, "removed": removed,
            "moved": moved, "before_count": len(a), "after_count": len(b)}


def update_block(dev: Device, new_mod: dict[str, Any], symbol_mode: str = "auto") -> bool:
    """更新一个实例；返回是否发生引脚集合变化。

    symbol_mode=preserve 只在引脚集合完全相同时保留旧坐标/形状；
    引脚变化时使用新模块的默认符号，避免旧引线缺失。
    """
    old_pins = _pin_map({"pins": dev.block_pins})
    new_pins = _pin_map(new_mod)
    pin_changed = set(old_pins) != set(new_pins)
    preserve = symbol_mode in ("preserve", "keep") and not pin_changed
    if preserve:
        pins = []
        for p in new_mod.get("pins") or []:
            old = old_pins.get(str(p.get("name")))
            pins.append(dict(old) if old else dict(p))
        shapes = dev.block_shapes
    else:
        pins = [dict(p) for p in (new_mod.get("pins") or [])]
        shapes = [dict(s) for s in (new_mod.get("shapes") or [])]
    dev.block_pins = pins
    dev.block_shapes = shapes
    dev.block_subckt = new_mod.get("subckt")
    dev.block_dependencies = list(new_mod.get("dependencies") or [])
    dev.block_libs = list(new_mod.get("libs") or [])
    dev.block_name = new_mod.get("name")
    dev.block_module = new_mod.get("id") or dev.block_module
    dev.block_source_project_id = new_mod.get("source_project_id") or dev.block_source_project_id
    dev.block_source_worktree_id = new_mod.get("source_worktree_id") or dev.block_source_worktree_id
    dev.block_source_version = new_mod.get("source_version") or dev.block_source_version
    dev.block_source_hash = new_mod.get("source_hash") or dev.block_source_hash
    return pin_changed


def apply_to_projects(store, old_id: str, old_name: str,
                      new_mod: dict[str, Any], symbol_mode: str = "auto") -> dict[str, Any]:
    """扫描所有工程，更新同一 module 的 BLOCK；父工程标记未 check。

    注意：这是跨工程写操作，没有事务回滚；重构时应先 dry-run + 备份。
    删除/改名引脚不会自动删除旧导线端点，父工程会保留悬空供人工处理。
    """
    affected: list[dict[str, Any]] = []
    for meta in store.list():
        pid = str(meta.get("id"))
        try:
            proj = store.project_for(pid)
        except Exception:  # noqa: BLE001
            continue
        changed = 0
        pin_changed = False
        for dev in proj.doc.devices:
            if dev.type != "BLOCK":
                continue
            if dev.block_module not in {old_id, None} and dev.block_name != old_name:
                continue
            if dev.block_module is None and dev.block_name != old_name:
                continue
            pc = update_block(dev, new_mod, symbol_mode)
            pin_changed = pin_changed or pc
            changed += 1
        if changed:
            # 父工程必须先重新检查；保留当前电路和连线，不自动删除悬空端点。
            proj.checked_version = None
            proj.checked_hash = ""
            proj.check_errors = ["子封装引脚变更，父工程需要重新 check"]
            proj.save_doc()
            affected.append({"project_id": pid, "name": proj.name,
                             "instances": changed, "pin_changed": pin_changed,
                             "dirty": True})
    return {"affected": affected, "count": len(affected)}
