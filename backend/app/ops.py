"""电路操作层（人类界面与 AI 接口共用的唯一修改入口）。

任何修改都必须落成一串显式操作，一次性校验、一次性应用（要么全成、要么全不成）。
不允许绕过本模块直接改网表或改 JSON。

操作分三类，权限策略按类处理：
  param    —— 改实例参数（W/L/R/C/源值/模型/名称），可自动应用
  topology —— 增删器件/导线/标签、连线，默认需人工审阅
  meta     —— 改工程名、仿真设置等
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any

from .arrays import (
    ArrayExprError,
    evaluate_params,
    format_param,
    member_name,
)
from .connectivity import build_view
from .library import LibraryRegistry
from .model import (
    ArrayRule,
    Bundle,
    CircuitDoc,
    Device,
    DeviceArray,
    Label,
    Layout,
    ModelRef,
    Probe,
    SimSettings,
    Wire,
    new_id,
    parse_tap_groups,
)
from .keepout import (DEVICE_GAP, _seg_hits, device_envelope, keepout_rect,
                      obstacles, path_clear, placement_rect, route_points)
from .symbols import SYMBOLS, pin_dirs, rotate_vec
from .units import parse_value


def _pin_dirs(dev: Device) -> dict[str, tuple[float, float]]:
    """引脚朝外方向；模块实例按引脚所在边推导。"""
    if dev.type == "BLOCK":
        side_dir = {"left": (-1.0, 0.0), "right": (1.0, 0.0),
                    "top": (0.0, -1.0), "bottom": (0.0, 1.0)}
        out = {}
        for p in dev.block_pins:
            dx, dy = side_dir.get(str(p.get("side", "left")), (-1.0, 0.0))
            out[p["name"]] = rotate_vec(dx, dy, dev.layout.rot, dev.layout.mirror)
        return out
    return pin_dirs(dev.type, dev.layout.model_dump())

GRID = 10.0
PIN_ATTACH_TOL = 12.0  # 导线端点距引脚一格左右，视为已经接上（防止旧图/手画端点差一格就断线）


class OpError(ValueError):
    def __init__(self, index: int, op: str, message: str) -> None:
        super().__init__(f"操作 #{index} ({op}) 失败: {message}")
        self.index = index
        self.op = op
        self.message = message


@dataclass
class AppliedOps:
    doc: CircuitDoc
    classes: set[str] = field(default_factory=set)
    created: dict[str, str] = field(default_factory=dict)
    summary: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"classes": sorted(self.classes), "created": self.created,
                "summary": self.summary}


def _snap(v: float) -> float:
    return round(float(v) / GRID) * GRID


def _param_text(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(str(x) for x in value)
    return str(value)


def _cls_of(op: dict[str, Any]) -> str:
    name = op.get("op")
    if name in ("toggle_array", "add_bundle", "update_bundle", "delete_bundle",
                "add_bus", "update_bus", "delete_bus",
                "add_probe", "update_probe", "delete_probe",
                "set_sim", "set_policy", "set_name", "load_sim_setup"):
        return "meta"
    if name in ("create_array", "update_array", "delete_array", "detach_array_member",
                "import_raw_spice", "add_block", "add_device", "delete_device",
                "add_wire", "delete_wire", "update_wire", "split_wire",
                "connect_pins", "relink_block", "paste_selection", "add_label", "delete_label",
                "update_label", "delete_selection"):
        return "topology"
    return "param"


def _next_name(doc: CircuitDoc, prefix: str) -> str:
    used = {d.name.lower() for d in doc.devices}
    i = 1
    while f"{prefix}{i}".lower() in used:
        i += 1
    return f"{prefix}{i}"


_BUS_SPEC = {
    "prefix": "BN",
    "params": {
        "bundle": {"label": "线束名", "default": "Q"},
        "members": {"label": "成员网名（逗号分隔）", "default": "Q[0], Q[1], Q[2], Q[3]"},
        "start": {"label": "起始下标（未列成员时）", "default": "0"},
        "count": {"label": "根数（未列成员时）", "default": "4"},
    },
}


def _check_params(dev_type: str, params: dict[str, str]) -> None:
    if dev_type == "BLOCK":
        return
    if dev_type == "BUSTAP":
        bundle = str(params.get("bundle") or params.get("bus") or "").strip()
        if not bundle or not bundle[0].isalpha():
            raise ValueError("线束名必须以字母开头")
        raw = str(params.get("members") or "").strip()
        members = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
        if not members:
            try:
                count = int(float(params.get("count", "4")))
                start = int(float(params.get("start", "0")))
            except ValueError:
                raise ValueError("分线器 count/start 必须是整数") from None
            if not 1 <= count <= 128:
                raise ValueError("分线器根数必须在 1…128 之间")
            if start < 0:
                raise ValueError("分线器起始下标不能为负")
        else:
            if len(members) > 128:
                raise ValueError("分线器最多 128 根")
            if len(set(members)) != len(members):
                raise ValueError("分线器成员名不能重复")
        return
    spec = SYMBOLS[dev_type].get("params", {})
    for k, v in params.items():
        if k == "waveform":
            choices = spec.get("waveform", {}).get("choices") or ["dc", "pulse", "sin"]
            if v not in choices:
                raise ValueError(f"waveform 只能是 {'/'.join(choices)}，收到 {v}")
            continue
        if v == "" or v is None:
            continue
        if k not in spec:
            raise ValueError(f"{dev_type} 不支持参数 {k}（支持: {', '.join(spec) or '无'}）")
        if k == "pwl":
            toks = str(v).split()
            if len(toks) < 4 or len(toks) % 2:
                raise ValueError("pwl 必须是成对的 t v 数值（个数为偶数、至少两组）")
            try:
                for t in toks:
                    float(t)
            except ValueError:
                raise ValueError("pwl 里出现了非数字") from None
            continue
        try:
            num = float(v)
        except ValueError:
            from .units import check_param
            _n, err = check_param(k, str(v))
            if err:
                raise ValueError(f"{k}={v}: {err}") from None
            continue
        if num <= 0 and k in ("w", "l", "r", "c", "l", "m", "nf"):
            raise ValueError(f"{k} 必须为正（收到 {v}）")


def apply_ops(
    doc: CircuitDoc,
    ops: list[dict[str, Any]],
    registry: LibraryRegistry,
    *,
    strict: bool = False,
) -> AppliedOps:
    if doc.raw_spice:
        raise OpError(0, "raw_spice_locked", "该工程以完整原始 SPICE 网表为权威内容；当前版本禁止所有电路操作，避免原理图与网表分叉")
    if not isinstance(ops, list) or not ops:
        raise OpError(0, "batch", "操作列表为空")

    work = doc.model_copy(deep=True)
    out = AppliedOps(doc=work)

    for i, op in enumerate(ops):
        if not isinstance(op, dict) or "op" not in op:
            raise OpError(i, "?", "每个操作必须是带 op 字段的对象")
        name = op["op"]
        out.classes.add(_cls_of(op))
        try:
            if name == "import_raw_spice":
                imported = op.get("doc")
                if not isinstance(imported, dict):
                    raise ValueError("缺少解析完成的 CircuitDoc")
                parsed = CircuitDoc.model_validate(imported)
                if doc.devices or doc.wires or doc.labels:
                    raise ValueError("原始 SPICE 全 deck 导入只允许写入全新空工程，拒绝覆盖现有电路")
                if not parsed.raw_spice or not parsed.spice_import or not parsed.spice_import.get("complete"):
                    raise ValueError("原始网表导入数据不完整")
                work.name = parsed.name
                work.devices = parsed.devices
                work.wires = parsed.wires
                work.labels = parsed.labels
                work.notes = parsed.notes
                work.sim = parsed.sim
                work.raw_spice = parsed.raw_spice
                work.raw_spice_sha256 = parsed.raw_spice_sha256
                work.spice_import = parsed.spice_import
                out.summary.append(f"导入完整 SPICE 网表（{len(parsed.devices)} 个对象）")
            elif name == "add_block":
                _add_block(work, op, out, i)
            elif name == "update_block":
                _update_block(work, op, i)
            elif name == "add_device":
                _add_device(work, op, registry, out, i)
            elif name == "relink_block":
                _relink_block(work, op)
            elif name == "paste_selection":
                _paste_selection(work, op, out)
            elif name == "delete_device":
                _delete_device(work, op, i)
            elif name == "update_device":
                _update_device(work, op, registry, i)
            elif name == "move_device":
                _move_device(work, op, i)
            elif name == "add_wire":
                _add_wire(work, op, i, out)
            elif name == "update_wire":
                _update_wire(work, op, i)
            elif name == "delete_wire":
                wid = op.get("wire_id")
                if not work.wire(wid):
                    raise ValueError(f"导线 {wid} 不存在")
                work.wires = [w for w in work.wires if w.id != wid]
                out.summary.append(f"删除导线 {wid}")
            elif name == "connect_pins":
                _connect_pins(work, op, i, out)
            elif name == "add_label":
                _add_label(work, op, i, out)
            elif name == "update_label":
                _update_label(work, op, i)
            elif name == "delete_label":
                lid = op.get("label_id")
                if not work.label(lid):
                    raise ValueError(f"标签 {lid} 不存在")
                work.labels = [l for l in work.labels if l.id != lid]
                out.summary.append(f"删除标签 {lid}")
            elif name == "delete_selection":
                _delete_selection(work, op, out)
            elif name == "split_wire":
                _split_wire(work, op, out)
            elif name in ("add_bundle", "add_bus"):
                _add_bundle(work, op, out)
            elif name in ("update_bundle", "update_bus"):
                _update_bundle(work, op)
            elif name in ("delete_bundle", "delete_bus"):
                _delete_bundle(work, op, out)
            elif name == "add_probe":
                _add_probe(work, op, out)
            elif name == "update_probe":
                _update_probe(work, op)
            elif name == "delete_probe":
                pid = op.get("probe_id")
                if not next((p for p in work.probes if p.id == pid), None):
                    raise ValueError(f"探针 {pid} 不存在")
                work.probes = [p for p in work.probes if p.id != pid]
                out.summary.append("移除探针")
            elif name == "create_array":
                _create_array(work, op, out)
            elif name == "update_array":
                _update_array(work, op)
            elif name == "delete_array":
                for arr in work.arrays:
                    if arr.id == op.get("array_id"):
                        for did in arr.device_ids:
                            member = work.device(did)
                            if member:
                                member.array_index = None
                                member.array_offsets = {}
                work.arrays = [a for a in work.arrays if a.id != op.get("array_id")]
            elif name == "detach_array_member":
                _detach_array_member(work, op, out)
            elif name == "toggle_array":
                _toggle_array(work, op)
            elif name == "set_sim":
                _set_sim(work, op)
                out.summary.append("修改仿真设置")
            elif name == "set_name":
                nm = str(op.get("name", "")).strip()
                if not nm:
                    raise ValueError("工程名不能为空")
                work.name = nm
                out.summary.append(f"工程名改为 {nm}")
            elif name == "set_param_batch":
                _set_param_batch(work, op, i)
            else:
                raise ValueError(f"未知操作 {name}")
        except OpError:
            raise
        except Exception as e:  # noqa: BLE001
            raise OpError(i, name, str(e)) from None

    view = build_view(work)
    if strict:
        before = {(d.level, d.code, d.device_id, d.net_id) for d in build_view(doc).diagnostics if d.level == "error"}
        new_errs = [
            d for d in view.diagnostics
            if d.level == "error" and (d.level, d.code, d.device_id, d.net_id) not in before
        ]
        if new_errs:
            raise OpError(len(ops) - 1, "validate",
                          "修改会引入错误: " + "; ".join(d.message for d in new_errs[:4]))
    return out


# ---------------------------------------------------------------------------
# 各操作实现
# ---------------------------------------------------------------------------

def _add_device(doc: CircuitDoc, op: dict[str, Any], registry: LibraryRegistry,
                out: AppliedOps, idx: int) -> None:
    if doc.raw_spice:
        raise ValueError("原始 SPICE 工程需先解除原始网表鎖定")
    dtype = op.get("type")
    if dtype == "BUSTAP":
        spec = _BUS_SPEC
    elif dtype in SYMBOLS:
        spec = SYMBOLS[dtype]
    else:
        raise ValueError(f"不支持的器件类型 {dtype}")
    name = str(op.get("name") or "").strip() or _next_name(doc, spec.get("prefix", "X"))
    if not name[0].isalpha():
        raise ValueError(f"器件名 {name} 必须以字母开头")
    if doc.device_by_name(name):
        raise ValueError(f"器件名 {name} 已存在")

    params = {k: _param_text(v) for k, v in (op.get("params") or {}).items()}
    # 补默认值（只补缺失的，不覆盖调用者给的）
    for k, ps in spec.get("params", {}).items():
        if k not in params and ps.get("default") is not None and not ps.get("group"):
            params[k] = ps["default"]
    _check_params(dtype, params)

    model = None
    if spec.get("needs_model"):
        m = op.get("model")
        if not m or not m.get("library_id") or not m.get("model"):
            raise ValueError(f"{dtype} 需要指定 model:{{library_id, model}}")
        lib = registry.libs.get(m["library_id"])
        if lib is None:
            raise ValueError(f"工艺库 {m['library_id']} 未注册")
        names = {mm["name"].lower() for mm in lib.models}
        if m["model"].lower() not in names:
            raise ValueError(f"模型 {m['model']} 不在库 {lib.name} 中（该库模型: {', '.join(sorted(names)) or '无'}）")
        entry = registry.entry(m["library_id"], m["model"])
        if entry and entry.get("model_kind") == "subckt":
            raise ValueError(f"{m['model']} 是 .subckt 单元，不是 .model 工艺模型，第一版不支持直接实例化")
        model = ModelRef(library_id=m["library_id"], model=m["model"],
                         entry_id=(entry or {}).get("entry_id"))

    lay = op.get("layout") or {}
    layout = Layout(
        x=_snap(lay.get("x", 0)), y=_snap(lay.get("y", 0)),
        rot=int(lay.get("rot", 0)) % 360, mirror=bool(lay.get("mirror", False)),
    )
    dev = Device(id=new_id("dev"), type=dtype, name=name, params=params,
                 model=model, layout=layout)
    _ensure_device_spacing(doc, dev)
    doc.devices.append(dev)
    out.created[dev.id] = dev.name
    out.summary.append(f"放置 {name} ({dtype})")


def _add_block(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps, idx: int) -> None:
    """放置一个模块实例（电路封装后的黑盒）。

    可以传完整 module 对象，也可以只传 module_id（从模块库读取）。
    """
    mod = op.get("module")
    module_id = op.get("module_id")
    if isinstance(mod, str):
        module_id = mod
        mod = None
    if not mod and module_id:
        from .modules import load_module
        mod = load_module(str(module_id))
        if not mod:
            raise ValueError(f"模块库中不存在 {module_id}")
    mod = mod or {}
    pins = mod.get("pins") or []
    if not pins:
        raise ValueError("模块没有引脚，无法放置")
    raw = str(op.get("name") or "").strip()
    if raw:
        name = raw if raw[:1].upper() == "X" else f"X{raw}"
    else:
        used = {d.name.lower() for d in doc.devices}
        k = 1
        while f"x{k}" in used:
            k += 1
        name = f"X{k}"
    if doc.device_by_name(name):
        raise ValueError(f"器件名 {name} 已存在")
    lay = op.get("layout") or {}
    dev = Device(
        id=new_id("dev"), type="BLOCK", name=name,
        layout=Layout(x=_snap(lay.get("x", 0)), y=_snap(lay.get("y", 0)),
                      rot=int(lay.get("rot", 0)) % 360, mirror=bool(lay.get("mirror", False))),
        block_module=mod.get("id"),
        block_name=mod.get("name"),
        block_pins=[dict(p) for p in pins],
        block_shapes=[dict(s) for s in (mod.get("shapes") or [])],
        block_subckt=mod.get("subckt"),
        block_dependencies=list(mod.get("dependencies") or []),
        block_libs=list(mod.get("libs") or []),
        block_source_project_id=mod.get("source_project_id"),
        block_source_version=mod.get("source_version"),
        block_source_hash=mod.get("source_hash"),
    )
    _ensure_device_spacing(doc, dev)
    doc.devices.append(dev)
    out.created[dev.id] = dev.name
    out.summary.append(f"放置模块 {mod.get('name')}（{len(pins)} 引脚）")


def _update_block(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    dev = doc.device(op.get("device_id"))
    if not dev or dev.type != "BLOCK":
        raise ValueError("不是模块实例")
    if "shapes" in op:
        dev.block_shapes = [dict(s) for s in (op["shapes"] or [])]
    if "pins" in op:
        pins = [dict(p) for p in (op["pins"] or [])]
        if not pins:
            raise ValueError("模块至少要有一个引脚")
        names = [p["name"] for p in pins]
        if len(set(names)) != len(names):
            raise ValueError("引脚名重复")
        from .symbols import transform_point
        lay = dev.layout
        old = {p["name"]: transform_point(float(p.get("x", 0)), float(p.get("y", 0)),
                                          lay.x, lay.y, lay.rot, lay.mirror)
               for p in dev.block_pins}
        dev.block_pins = pins
        new = {p["name"]: transform_point(float(p.get("x", 0)), float(p.get("y", 0)),
                                          lay.x, lay.y, lay.rot, lay.mirror)
               for p in pins}
        # 符号改形状/引脚后，原来连在旧位置上的导线端点跟着搬过去，避免断线
        for w in doc.wires:
            for i, pt in enumerate(w.points):
                for name, ov in old.items():
                    if name in new and abs(pt[0] - ov[0]) < 0.6 and abs(pt[1] - ov[1]) < 0.6:
                        w.points[i] = [round(new[name][0], 3), round(new[name][1], 3)]


def _relink_block(doc: CircuitDoc, op: dict[str, Any]) -> None:
    dev = doc.device(op.get("device_id"))
    if not dev or dev.type != "BLOCK":
        raise ValueError("不是模块实例")
    mod = op.get("module")
    if isinstance(mod, str):
        mod = None
        module_id = op.get("module_id") or op.get("module")
        if module_id:
            from .modules import load_module
            mod = load_module(str(module_id))
    if not mod or not mod.get("pins") or not mod.get("subckt"):
        raise ValueError("模块文件无效：需要 pins 和 subckt")
    from .symbols import transform_point
    lay = dev.layout
    old = {p["name"]: transform_point(float(p.get("x", 0)), float(p.get("y", 0)),
                                      lay.x, lay.y, lay.rot, lay.mirror)
           for p in dev.block_pins}
    dev.block_module = mod.get("id")
    dev.block_name = mod.get("name")
    dev.block_pins = [dict(p) for p in mod["pins"]]
    dev.block_shapes = [dict(s) for s in (mod.get("shapes") or [])]
    dev.block_subckt = mod.get("subckt")
    dev.block_dependencies = list(mod.get("dependencies") or [])
    dev.block_libs = list(mod.get("libs") or [])
    dev.block_source_project_id = mod.get("source_project_id")
    dev.block_source_version = mod.get("source_version")
    dev.block_source_hash = mod.get("source_hash")
    new = {p["name"]: transform_point(float(p.get("x", 0)), float(p.get("y", 0)),
                                      lay.x, lay.y, lay.rot, lay.mirror)
           for p in dev.block_pins}
    for w in doc.wires:
        for i, pt in enumerate(w.points):
            for name, ov in old.items():
                if name in new and abs(pt[0] - ov[0]) < 0.6 and abs(pt[1] - ov[1]) < 0.6:
                    w.points[i] = [round(new[name][0], 3), round(new[name][1], 3)]


def _paste_selection(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    dx = float(op.get("dx", 20) or 0)
    dy = float(op.get("dy", 20) or 0)
    id_map: dict[str, str] = {}
    for raw in op.get("devices") or []:
        try:
            dev = Device.model_validate(raw)
        except Exception:  # noqa: BLE001
            continue
        old_id = dev.id
        dev.id = new_id("dev")
        dev.name = _unique_name(doc, f"{dev.name}_copy")
        dev.layout = Layout(x=_snap(dev.layout.x + dx), y=_snap(dev.layout.y + dy),
                            rot=dev.layout.rot, mirror=dev.layout.mirror)
        dev.locked = False
        dev.array_index = None
        dev.array_offsets = {}
        doc.devices.append(dev)
        id_map[old_id] = dev.id
        out.created[dev.id] = dev.name
    for raw in op.get("wires") or []:
        try:
            w = Wire.model_validate(raw)
        except Exception:  # noqa: BLE001
            continue
        w.id = new_id("wire")
        w.points = [[_snap(p[0] + dx), _snap(p[1] + dy)] for p in w.points]
        doc.wires.append(w)
        out.created[w.id] = "导线"
    for raw in op.get("bundles") or []:
        try:
            b = Bundle.model_validate(raw)
        except Exception:  # noqa: BLE001
            continue
        b.id = new_id("bnd")
        b.points = [[_snap(p[0] + dx), _snap(p[1] + dy)] for p in b.points]
        doc.bundles.append(b)
        out.created[b.id] = b.name
    for raw in op.get("labels") or []:
        try:
            lb = Label.model_validate(raw)
        except Exception:  # noqa: BLE001
            continue
        lb.id = new_id("lbl")
        lb.x = _snap(lb.x + dx)
        lb.y = _snap(lb.y + dy)
        if lb.anchor_device_id:
            lb.anchor_device_id = id_map.get(lb.anchor_device_id)
        doc.labels.append(lb)
        out.created[lb.id] = lb.text
    for raw in op.get("probes") or []:
        try:
            pr = Probe.model_validate(raw)
        except Exception:  # noqa: BLE001
            continue
        pr.id = new_id("probe")
        target = dict(pr.target or {})
        if target.get("device_id"):
            target["device_id"] = id_map.get(str(target["device_id"]), target["device_id"])
        pr.target = target
        doc.probes.append(pr)
        out.created[pr.id] = pr.label
    out.summary.append(f"粘贴 {len(id_map)} 个器件")


def _delete_device(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    did = op.get("device_id")
    dev = doc.device(did)
    if not dev:
        raise ValueError(f"器件 {did} 不存在")
    if dev.locked:
        raise ValueError(f"{dev.name} 已锁定，不能删除")
    doc.labels = [l for l in doc.labels if l.anchor_device_id != did]
    doc.probes = [p for p in doc.probes if (p.target or {}).get("device_id") != did]
    for array in doc.arrays:
        array.device_ids = [member_id for member_id in array.device_ids if member_id != did]
    doc.arrays = [array for array in doc.arrays if len(array.device_ids) >= 2]
    doc.devices = [d for d in doc.devices if d.id != did]


def _offset_value(param: str, value: str, offset: str) -> str:
    """阵列值 + 自身偏移；无法解析时保持阵列值。"""
    if not offset:
        return value
    try:
        return format_param(param, parse_value(value) + parse_value(offset))
    except (ValueError, TypeError):
        return value


def _array_index_of(doc: CircuitDoc, array: DeviceArray, dev: Device) -> int:
    if dev.array_index is not None:
        return int(dev.array_index)
    try:
        return array.device_ids.index(dev.id)
    except ValueError:
        return 0


def _array_effective_params(doc: CircuitDoc, array: DeviceArray, dev: Device) -> dict[str, str]:
    base = doc.device(array.base_device_id) or dev
    index = _array_index_of(doc, array, dev)
    # 基准器件自己的偏移不属于阵列值；先扣掉，避免把基准的 offset 复制给全组。
    base_values = dict(base.params)
    for key, off in base.array_offsets.items():
        if key in base_values:
            try:
                base_values[key] = format_param(
                    key, parse_value(base_values[key]) - parse_value(off))
            except (ValueError, TypeError):
                pass
    try:
        base_values.update(evaluate_params(array.rule.param_exprs, index))
    except ArrayExprError as e:
        raise ValueError(str(e)) from None
    for key, off in dev.array_offsets.items():
        if key in base_values:
            base_values[key] = _offset_value(key, base_values[key], off)
    return base_values


def _apply_array_member(doc: CircuitDoc, array: DeviceArray, dev: Device) -> None:
    merged = dict(dev.params)
    merged.update(_array_effective_params(doc, array, dev))
    _check_params(dev.type, merged)
    dev.params = merged


def _sync_array_member(doc: CircuitDoc, device_id: str, *,
                       params: dict[str, str] | None = None,
                       changed_keys: set[str] | None = None,
                       model: ModelRef | None = None,
                       sync_model: bool = False,
                       offsets: dict[str, str | None] | None = None) -> None:
    array = doc.array_of(device_id)
    if not array:
        return
    if offsets is not None:
        dev = doc.device(device_id)
        if not dev:
            return
        for key, value in offsets.items():
            if key not in array.rule.param_exprs:
                raise ValueError(f"{key} 不是由阵列规则控制的参数，不能设自身偏移")
            if value is None or str(value).strip() == "":
                dev.array_offsets.pop(key, None)
            else:
                dev.array_offsets[key] = str(value).strip()
        _apply_array_member(doc, array, dev)
        return
    if params is not None and changed_keys:
        governed = sorted(k for k in changed_keys if k in array.rule.param_exprs)
        if governed:
            raise ValueError(
                f"{', '.join(governed)} 由阵列表达式控制；请修改阵列规则（i 表达式），不要单独改成员")
    for sibling_id in array.device_ids:
        if sibling_id == device_id:
            continue
        sibling = doc.device(sibling_id)
        if not sibling:
            continue
        if sibling.locked:
            raise ValueError(f"阵列成员 {sibling.name} 已锁定，不能联动修改")
        if params is not None and changed_keys:
            for key in changed_keys:
                if key in params:
                    sibling.params[key] = params[key]
                else:
                    sibling.params.pop(key, None)
        if sync_model:
            sibling.model = model.model_copy(deep=True) if model else None


def _update_device(doc: CircuitDoc, op: dict[str, Any], registry: LibraryRegistry, idx: int) -> None:
    dev = doc.device(op.get("device_id"))
    if not dev:
        raise ValueError(f"器件 {op.get('device_id')} 不存在")
    if dev.locked and not op.get("force"):
        raise ValueError(f"{dev.name} 已锁定")

    if "name" in op:
        nm = str(op["name"]).strip()
        if not nm or not nm[0].isalpha():
            raise ValueError(f"非法器件名 {nm}")
        other = doc.device_by_name(nm)
        if other and other.id != dev.id:
            raise ValueError(f"器件名 {nm} 已被占用")
        dev.name = nm

    if "params" in op:
        patch = op["params"] or {}
        merged = dict(dev.params)
        for k, v in patch.items():
            if v is None:
                merged.pop(k, None)
            else:
                merged[k] = _param_text(v)
        _check_params(dev.type, merged)
        dev.params = merged
        if (dev.type == "BUSTAP"
                and any(k in patch for k in ("left_groups", "right_groups"))):
            lg = parse_tap_groups(str(dev.params.get("left_groups") or ""))
            rg = parse_tap_groups(str(dev.params.get("right_groups") or ""))
            members = []
            for g in lg + rg:
                for m in g["members"]:
                    if m not in members:
                        members.append(m)
            if members:
                dev.params["members"] = ", ".join(members)
                dev.params["count"] = str(len(members))
                if not dev.params.get("bundle"):
                    dev.params["bundle"] = (lg + rg)[0]["name"]
        if (dev.type == "BUSTAP" and "members" not in patch
                and any(k in patch for k in ("count", "start", "bundle", "bus"))):
            name = str(merged.get("bundle") or merged.get("bus") or "Q").strip() or "Q"
            try:
                start = int(float(merged.get("start", "0") or 0))
                count = max(1, min(128, int(float(merged.get("count", "4") or 4))))
            except (TypeError, ValueError):
                start, count = 0, 4
            dev.params["members"] = ", ".join(f"{name}[{start + i}]" for i in range(count))
        _sync_array_member(doc, dev.id, params=merged, changed_keys=set(patch))

    if "array_offsets" in op:
        _sync_array_member(doc, dev.id, offsets=op["array_offsets"] or {})

    if "model" in op:
        m = op["model"]
        if m is None:
            if dev.symbol.get("needs_model"):
                raise ValueError(f"{dev.name} 必须绑定模型")
            dev.model = None
        else:
            lib = registry.libs.get(m.get("library_id"))
            if lib is None:
                raise ValueError(f"工艺库 {m.get('library_id')} 未注册")
            names = {mm["name"].lower() for mm in lib.models}
            if str(m.get("model", "")).lower() not in names:
                raise ValueError(f"模型 {m.get('model')} 不在库 {lib.name} 中")
            dev.model = ModelRef(library_id=m["library_id"], model=m["model"],
                                entry_id=m.get("entry_id"))
        _sync_array_member(doc, dev.id, model=dev.model, sync_model=True)

    if "locked" in op:
        dev.locked = bool(op["locked"])
    if "comment" in op:
        dev.comment = str(op["comment"])
    if "layout" in op:
        lay = op["layout"] or {}
        dev.layout = Layout(
            x=_snap(lay.get("x", dev.layout.x)), y=_snap(lay.get("y", dev.layout.y)),
            rot=int(lay.get("rot", dev.layout.rot)) % 360,
            mirror=bool(lay.get("mirror", dev.layout.mirror)),
        )


def _net_signature(doc: CircuitDoc) -> frozenset:
    """网络连接签名：忽略网名，只比"哪些引脚在同一网络"。"""
    view = build_view(doc)
    return frozenset(
        frozenset((p.device_name, p.pin) for p in n.pins)
        for n in view.nets if len(n.pins) > 1
    )


def _r(v: float) -> float:
    return round(v, 3)


def _host_segments_for_point(doc: CircuitDoc, q: list[float], exclude_id: str):
    """q 落在哪些导线段上；返回 (a, b, t, wire, seg_index)。"""
    out = []
    for other in doc.wires:
        if other.id == exclude_id:
            continue
        for seg_index, (a, b) in enumerate(zip(other.points, other.points[1:])):
            t = _point_on_seg(q[0], q[1], a, b)
            if t is not None:
                out.append((a, b, t, other, seg_index))
    return out


def _wire_endpoints_at(doc: CircuitDoc, q: list[float], exclude_id: str):
    out = []
    for other in doc.wires:
        if other.id == exclude_id or len(other.points) < 2:
            continue
        for idx in (0, len(other.points) - 1):
            p = other.points[idx]
            if abs(p[0] - q[0]) < 0.6 and abs(p[1] - q[1]) < 0.6:
                out.append((other, idx))
    return out


def _remap_wires(doc: CircuitDoc, old: dict[str, tuple[float, float]],
                 new: dict[str, tuple[float, float]],
                 ignore_ids: set[str] | None = None) -> int:
    """器件移动/旋转后，把接在它引脚上的导线端点跟过去。

    - 端点搬到新位置；如果另一端是 T 结点，让 T 点沿宿主导线滑动，分支保持原方向
    - 如果另一端是两条线的共享拐角，两个端点一起搬，避免只动一条线造成脱开
    - 其余情况插入拐点，让相邻线段保持水平/垂直（不会把另一端拽跑）
    - 落在这段导线上的网名标签跟着同样的位移走，否则会悬空、网络丢名字
    """
    moves = []
    for name, ov in old.items():
        nv = new.get(name)
        if nv and (abs(ov[0] - nv[0]) > 1e-6 or abs(ov[1] - nv[1]) > 1e-6):
            moves.append((name, ov, nv))
    if not moves:
        return 0
    all_new = list(new.values())

    def hits_pin(pts: list[list[float]], own_pin: tuple[float, float]) -> bool:
        for i in range(len(pts) - 1):
            for px, py in all_new:
                if abs(px - own_pin[0]) < 0.6 and abs(py - own_pin[1]) < 0.6:
                    continue
                if _point_on_seg(px, py, pts[i], pts[i + 1]) is not None:
                    return True
        return False

    touched = 0
    obs_all = obstacles(doc, ignore_ids or ())
    for w in doc.wires:
        old_pts = [list(p) for p in w.points]
        if len(old_pts) < 2:
            continue
        pts = [list(p) for p in old_pts]
        deltas: dict[str, list[float]] = {}
        changed = False

        # 先处理“引脚—T 结点”的简单两段线：让 T 点沿宿主导线滑动，
        # 分支保持原来的水平/垂直方向，而不是在引脚一侧硬加一个拐角。
        pin_points = {(round(x, 3), round(y, 3))
                      for x, y in list(old.values()) + list(new.values())}
        if len(pts) == 2:
            for end_index, other_index in ((0, 1), (1, 0)):
                p0, q = pts[end_index], pts[other_index]
                for _name, ov, nv in moves:
                    if abs(p0[0] - ov[0]) > PIN_ATTACH_TOL or abs(p0[1] - ov[1]) > PIN_ATTACH_TOL:
                        continue
                    if (round(q[0], 3), round(q[1], 3)) in pin_points:
                        continue  # 另一端也是引脚：器件对器件，保持原逻辑
                    hosts = _host_segments_for_point(doc, q, w.id)
                    if not hosts:
                        continue
                    vertical = abs(p0[0] - q[0]) < 0.6
                    horizontal = abs(p0[1] - q[1]) < 0.6
                    slid = None
                    for a, b, t, _hw, _si in hosts:
                        at_end = t <= 1e-6 or t >= 1 - 1e-6
                        if vertical and abs(a[1] - b[1]) < 0.6 and abs(q[1] - a[1]) < 0.6:
                            nt = [round(nv[0], 3), q[1]]
                            if at_end or min(a[0], b[0]) - 1e-6 <= nt[0] <= max(a[0], b[0]) + 1e-6:
                                slid = nt
                                break
                        if horizontal and abs(a[0] - b[0]) < 0.6 and abs(q[0] - a[0]) < 0.6:
                            nt = [q[0], round(nv[1], 3)]
                            if at_end or min(a[1], b[1]) - 1e-6 <= nt[1] <= max(a[1], b[1]) + 1e-6:
                                slid = nt
                                break
                    if slid is None:
                        continue
                    pts[end_index] = [round(nv[0], 3), round(nv[1], 3)]
                    pts[other_index] = slid
                    # 如果 q 正好是另一条线的端点（端对端拐角），把共享这个点的
                    # 端点一起搬过去，避免只动一条线造成脱开。
                    for hw2, idx2 in _wire_endpoints_at(doc, q, w.id):
                        hw2.points[idx2] = list(slid)
                    for lb in doc.labels:
                        if (not lb.anchor_device_id
                                and abs(lb.x - q[0]) < 0.6 and abs(lb.y - q[1]) < 0.6):
                            lb.x, lb.y = slid
                    changed = True
                    break
                if changed:
                    break

        endpoints = (((0, 1, "first"), (len(pts) - 1, len(pts) - 2, "last"))
                     if not changed else ())
        for end_index, nb, key in endpoints:
            p0, q = pts[end_index], pts[nb]
            for _name, ov, nv in moves:
                if abs(p0[0] - ov[0]) > PIN_ATTACH_TOL or abs(p0[1] - ov[1]) > PIN_ATTACH_TOL:
                    continue
                newp = [round(nv[0], 3), round(nv[1], 3)]
                vertical = abs(p0[0] - q[0]) < 0.6
                horizontal = abs(p0[1] - q[1]) < 0.6
                tail = pts[nb + (1 if end_index == 0 else -1):] if False else None

                def build(corner: list[float]) -> list[list[float]]:
                    if end_index == 0:
                        return [newp, corner] + [list(x) for x in pts[1:]]
                    return [list(x) for x in pts[:-1]] + [corner, newp]

                cand: list[list[float]] | None = None
                if vertical:
                    c1 = [newp[0], q[1]]
                    if not hits_pin(build(c1), (newp[0], newp[1])):
                        cand = build(c1)
                    else:
                        c2 = [q[0], newp[1]]
                        if not hits_pin(build(c2), (newp[0], newp[1])):
                            cand = build(c2)
                elif horizontal:
                    c1 = [q[0], newp[1]]
                    if not hits_pin(build(c1), (newp[0], newp[1])):
                        cand = build(c1)
                    else:
                        c2 = [newp[0], q[1]]
                        if not hits_pin(build(c2), (newp[0], newp[1])):
                            cand = build(c2)
                if cand is None:
                    # 两种都不行，就用侧移 20 的 Z 形绕开
                    for dx in (20, -20, 40, -40):
                        c1 = [newp[0] + dx, newp[1]]
                        c2 = [newp[0] + dx, q[1]]
                        trial = ([newp, c1, c2] + [list(x) for x in pts[1:]] if end_index == 0
                                 else [list(x) for x in pts[:-1]] + [c2, c1, newp])
                        if not hits_pin(trial, (newp[0], newp[1])):
                            cand = trial
                            break
                if cand is None:
                    cand = build([newp[0], q[1]] if vertical else [q[0], newp[1]])

                pts = [list(x) for x in cand]
                deltas[key] = [newp[0] - p0[0], newp[1] - p0[1]]
                changed = True
                break

        if not changed:
            continue

        for lb in doc.labels:
            for key, seg in (("first", (old_pts[0], old_pts[1])),
                             ("last", (old_pts[-1], old_pts[-2]))):
                d = deltas.get(key)
                if d and _point_on_seg(lb.x, lb.y, list(seg[0]), list(seg[1])) is not None:
                    lb.x = round(lb.x + d[0], 3)
                    lb.y = round(lb.y + d[1], 3)
                    break

        other_segs = []
        for ow in doc.wires:
            if ow.id == w.id:
                continue
            for a, b in zip(ow.points, ow.points[1:]):
                other_segs.append(((float(a[0]), float(a[1])),
                                   (float(b[0]), float(b[1])), ow.id))
        if len(pts) >= 2 and not path_clear(pts, obs_all, 6.0, other_segs):
            routed = route_points(pts, obs_all, clearance=8.0, wire_obs=other_segs)
            if path_clear(routed, obs_all, 4.0, other_segs):
                pts = routed
        w.points = _clean_points(_dedupe(pts))
        touched += 1
    return touched


def _rect_overlap(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> bool:
    return (min(a[2], b[2]) - max(a[0], b[0]) > 1.0
            and min(a[3], b[3]) - max(a[1], b[1]) > 1.0)


# ---------------------------------------------------------------------------
# 几何/放置约束
# - placement_rect 包含完整符号（含引脚/腿），用于器件-器件最小间距；
# - keepout_rect 只用于走线避障；
# - 两者不要混用，否则器件会互相压住或线无法接引脚。
# ---------------------------------------------------------------------------
def _ensure_device_spacing(doc: CircuitDoc, dev: Device,
                           ignore: set[str] | None = None) -> None:
    """器件完整外沿（含引脚）之间至少留 DEVICE_GAP；避免引脚/腿重叠。"""
    skip = set(ignore or ())
    rect = placement_rect(dev)
    for other in doc.devices:
        if other.id == dev.id or other.id in skip:
            continue
        if _rect_overlap(rect, placement_rect(other)):
            raise ValueError(
                f"{dev.name} 与 {other.name} 的引脚/本体间距不足（至少 {DEVICE_GAP:g} px），请拉开")


def _rect_overlap_area(a: tuple[float, float, float, float],
                       b: tuple[float, float, float, float]) -> float:
    dx = min(a[2], b[2]) - max(a[0], b[0])
    dy = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, dx) * max(0.0, dy)


def _orthogonalize_wire(w: Wire) -> None:
    """把移动后可能产生的斜线补成直角折线。"""
    pts = [list(p) for p in w.points]
    out: list[list[float]] = [pts[0]]
    for b in pts[1:]:
        a = out[-1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        if abs(dx) > 0.6 and abs(dy) > 0.6:
            # 选一个不会让折点落在端点附近的直角
            corner = [b[0], a[1]] if abs(dx) >= abs(dy) else [a[0], b[1]]
            if abs(corner[0] - a[0]) + abs(corner[1] - a[1]) > 0.6:
                out.append(corner)
        out.append(b)
    w.points = _clean_points(_dedupe(out))


def _orthogonalize_points(points: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = [list(points[0])]
    for b in points[1:]:
        a = out[-1]
        if abs(a[0] - b[0]) > 0.6 and abs(a[1] - b[1]) > 0.6:
            corner = [b[0], a[1]] if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else [a[0], b[1]]
            if abs(corner[0] - a[0]) + abs(corner[1] - a[1]) > 0.6:
                out.append(corner)
        out.append(list(b))
    return out


def _prepare_wire_points(doc: CircuitDoc, raw: Any) -> list[list[float]]:
    """AI/API 画线也走和 UI 一样的几何规则：吸附引脚、正交、不能穿器件本体。"""
    pts = _clean_points(raw)
    # 端点误差在 2 单位内就吸附到最近引脚，避免“看起来接上、实际没接”。
    pins = [(px, py) for d in doc.devices for px, py in d.pin_positions().values()]
    for i in (0, len(pts) - 1):
        best = None
        for px, py in pins:
            dist = math.hypot(px - pts[i][0], py - pts[i][1])
            if dist <= 2.0 and (best is None or dist < best[0]):
                best = (dist, px, py)
        if best:
            pts[i] = [best[1], best[2]]
    pts = _orthogonalize_points(pts)
    # 端点不能落在器件本体内；线段也不能穿过器件本体。
    for d in doc.devices:
        rect = keepout_rect(d)
        dpins = list(d.pin_positions().values())
        for a, b in zip(pts, pts[1:]):
            if _seg_hits((a[0], a[1]), (b[0], b[1]), rect, 0.0):
                at_pin = (any(abs(a[0] - px) < 0.6 and abs(a[1] - py) < 0.6 for px, py in dpins)
                          or any(abs(b[0] - px) < 0.6 and abs(b[1] - py) < 0.6 for px, py in dpins))
                if not at_pin:
                    raise ValueError(f"导线不能穿过或终止在 {d.name} 的器件本体内")
    return _clean_points(_dedupe(pts))


def _repair_moved_topology(doc: CircuitDoc, dev: Device,
                           old: dict[str, tuple[float, float]],
                           new: dict[str, tuple[float, float]]) -> None:
    """移动/旋转后做局部拓扑修复。

    只检查被移动器件旧/新引脚附近的导线端点：如果端点悬空，就近吸附到当前引脚。
    这样大电路不会每次全量扫描，也不会把远处的线误连。
    """
    if not old and not new:
        return
    anchors = list(old.values()) + list(new.values())
    radius = 24.0
    # 附近器件的引脚（含自己）作为候选；只取包围盒附近的，避免全图。
    xs = [p[0] for p in anchors]
    ys = [p[1] for p in anchors]
    x0, x1 = min(xs) - 80, max(xs) + 80
    y0, y1 = min(ys) - 80, max(ys) + 80
    candidates: list[tuple[float, float]] = []
    for other in doc.devices:
        if other.id != dev.id and not (x0 - 80 <= other.layout.x <= x1 + 80
                                       and y0 - 80 <= other.layout.y <= y1 + 80):
            continue
        candidates.extend(other.pin_positions().values())
    if not candidates:
        return
    for w in doc.wires:
        if any(abs(w.points[i][0] - a[0]) <= radius
               and abs(w.points[i][1] - a[1]) <= radius
               for i in (0, len(w.points) - 1) for a in anchors):
            _orthogonalize_wire(w)
        changed = False
        for idx in (0, len(w.points) - 1):
            pt = w.points[idx]
            # 只修“原本就接在旧引脚上”的端点；不要因为线刚好路过就把别的 net 吸过来。
            if not any(abs(pt[0] - a[0]) <= 2.0 and abs(pt[1] - a[1]) <= 2.0
                       for a in old.values()):
                continue
            if not any(abs(pt[0] - a[0]) <= radius and abs(pt[1] - a[1]) <= radius
                       for a in anchors):
                continue
            if any(abs(pt[0] - q[0]) < 0.6 and abs(pt[1] - q[1]) < 0.6
                   for q in candidates):
                continue
            nearest = min(candidates, key=lambda q: math.hypot(q[0] - pt[0], q[1] - pt[1]))
            if math.hypot(nearest[0] - pt[0], nearest[1] - pt[1]) > radius:
                continue
            w.points[idx] = [round(nearest[0], 3), round(nearest[1], 3)]
            changed = True
        if changed:
            _orthogonalize_wire(w)


def _move_device(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    dev = doc.device(op.get("device_id"))
    if not dev:
        raise ValueError(f"器件 {op.get('device_id')} 不存在")
    if dev.locked:
        raise ValueError(f"{dev.name} 已锁定")
    old_layout = dev.layout.model_copy(deep=True)
    old_placement = placement_rect(dev)
    before = dev.pin_positions()
    if "x" in op:
        dev.layout.x = _snap(op["x"])
    if "y" in op:
        dev.layout.y = _snap(op["y"])
    if "rot" in op:
        dev.layout.rot = int(op["rot"]) % 360
    if "mirror" in op:
        dev.layout.mirror = bool(op["mirror"])
    after = dev.pin_positions()
    # 排斥区规则：器件本体不能压到别的器件/导线/线束。
    # 成组拖动时 ignore_devices 里的成员会一起移动，不能把它们当成障碍。
    if not op.get("force"):
        ignore_ids = set(op.get("ignore_devices") or [])
        rect = keepout_rect(dev)
        placement = placement_rect(dev)
        for other in doc.devices:
            if other.id == dev.id or other.id in ignore_ids:
                continue
            other_rect = placement_rect(other)
            if _rect_overlap(placement, other_rect):
                # 已重叠的旧电路允许“往外挪”：只要本步重叠面积变小，就不阻止用户分开。
                if (_rect_overlap(old_placement, other_rect)
                        and _rect_overlap_area(placement, other_rect)
                        < _rect_overlap_area(old_placement, other_rect) - 1.0):
                    continue
                dev.layout = old_layout
                raise ValueError(
                    f"{dev.name} 与 {other.name} 的引脚/本体间距不足（至少 {DEVICE_GAP:g} px）")
        ignore_wires = set(op.get("ignore_wires") or [])
        ignore_bundles = set(op.get("ignore_bundles") or [])
        for ow in doc.wires:
            if ow.id in ignore_wires:
                continue
            # 接到本器件引脚上的线会跟着重布，不算占位冲突。
            if any(abs(p[0] - q[0]) < 12 and abs(p[1] - q[1]) < 12
                   for p in ow.points for q in list(before.values()) + list(after.values())):
                continue
            for a, b in zip(ow.points, ow.points[1:]):
                if _seg_hits((a[0], a[1]), (b[0], b[1]), rect, 0.0):
                    dev.layout = old_layout
                    raise ValueError(f"{dev.name} 的排斥区会压到导线 {ow.id}")
        for ob in doc.bundles:
            if ob.id in ignore_bundles:
                continue
            for a, b in zip(ob.points, ob.points[1:]):
                if _seg_hits((a[0], a[1]), (b[0], b[1]), rect, 0.0):
                    dev.layout = old_layout
                    raise ValueError(f"{dev.name} 的排斥区会压到线束 {ob.name}")
    # 移动/旋转就是把旧连线从引脚处断开，再按新引脚位置重新接上。
    # 不做"会短路就拒绝移动"的限制；用户可以看到结果再调整。
    _remap_wires(doc, before, after, ignore_ids={dev.id})
    _repair_moved_topology(doc, dev, before, after)
    for lb in doc.labels:
        if lb.anchor_device_id == dev.id and lb.anchor_pin in after:
            lb.x, lb.y = after[lb.anchor_pin]


def _clean_points(points: list[Any]) -> list[list[float]]:
    pts: list[list[float]] = []
    for p in points or []:
        if not isinstance(p, (list, tuple)) or len(p) < 2:
            raise ValueError("导线点必须是 [x, y]")
        q = [_snap(p[0]), _snap(p[1])]
        if not pts or (abs(pts[-1][0] - q[0]) > 1e-9 or abs(pts[-1][1] - q[1]) > 1e-9):
            pts.append(q)
    if len(pts) < 2:
        raise ValueError("导线至少需要两个不同的点")
    return pts


def _add_wire(doc: CircuitDoc, op: dict[str, Any], idx: int, out: AppliedOps) -> None:
    pts = _prepare_wire_points(doc, op.get("points"))
    for existing in doc.wires:
        if len(existing.points) != len(pts):
            continue
        if all(abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6
               for a, b in zip(existing.points, pts)) or \
           all(abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6
               for a, b in zip(existing.points, reversed(pts))):
            raise ValueError("这两点之间已经有相同的导线，不重复绘制")
    w = Wire(id=new_id("wire"), points=pts)
    doc.wires.append(w)
    out.created[w.id] = f"wire({len(pts)}pts)"
    out.summary.append(f"新增导线（{len(pts)} 点）")


def _update_wire(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    w = doc.wire(op.get("wire_id"))
    if not w:
        raise ValueError(f"导线 {op.get('wire_id')} 不存在")
    if "points" in op:
        old = [list(p) for p in w.points]
        new = _clean_points(op["points"])
        # 只拖一根线时，原本钉在引脚/别的线上的端点不能被拖走；否则会断。
        # 成组拖动（器件也选中）时由 canvas 传 preserve_pins=False，让端点跟器件一起走。
        if op.get("preserve_pins", True) and len(old) == len(new) and old:
            for i in (0, len(new) - 1):
                op_old = old[i]
                attached = None
                for d in doc.devices:
                    for px, py in d.pin_positions().values():
                        if abs(px - op_old[0]) < 0.6 and abs(py - op_old[1]) < 0.6:
                            attached = [px, py]
                            break
                    if attached:
                        break
                if attached is None:
                    # 也保留落在别的导线中间（T 结点）的端点，避免拖线时从 T 点脱开。
                    if _host_segments_for_point(doc, op_old, w.id):
                        attached = [op_old[0], op_old[1]]
                    else:
                        for ow in doc.wires:
                            if ow.id == w.id:
                                continue
                            if any(abs(p[0] - op_old[0]) < 0.6 and abs(p[1] - op_old[1]) < 0.6
                                   for p in (ow.points[0], ow.points[-1])):
                                attached = [op_old[0], op_old[1]]
                                break
                if attached is not None:
                    new[i] = attached
        w.points = new
        _orthogonalize_wire(w)
        w.points = _prepare_wire_points(doc, w.points)
        # 单独拖动导线也不能穿过器件本体；避开后如果仍然不行就保留原路径，
        # 由画布的落线检查提示用户。
        obs = obstacles(doc)
        if len(w.points) >= 2 and not path_clear(w.points, obs, 6.0):
            segs = []
            for ow in doc.wires:
                if ow.id == w.id:
                    continue
                for a, b in zip(ow.points, ow.points[1:]):
                    segs.append(((float(a[0]), float(a[1])),
                                 (float(b[0]), float(b[1])), ow.id))
            routed = route_points(w.points, obs, clearance=8.0, wire_obs=segs)
            if path_clear(routed, obs, 4.0, segs):
                w.points = routed


def _resolve_device(doc: CircuitDoc, ref: Any) -> Device | None:
    """接受 {"device_id": ...} 或 {"device": "M1"} 两种引用方式。"""
    if not isinstance(ref, dict):
        return None
    if ref.get("device_id"):
        return doc.device(ref["device_id"])
    if ref.get("device"):
        return doc.device_by_name(str(ref["device"]))
    return None


def _dedupe(pts: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for p in pts:
        q = [round(float(p[0]), 3), round(float(p[1]), 3)]
        if not out or abs(out[-1][0] - q[0]) > 1e-9 or abs(out[-1][1] - q[1]) > 1e-9:
            out.append(q)
    # 去掉共线中间点
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if (abs(a[0] - b[0]) < 1e-9 and abs(b[0] - c[0]) < 1e-9) or \
           (abs(a[1] - b[1]) < 1e-9 and abs(b[1] - c[1]) < 1e-9):
            out.pop(i)
        else:
            i += 1
    return out


def _path_hits_pin(pts: list[list[float]], px: float, py: float, tol: float = 0.6) -> bool:
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        dx, dy = bx - ax, by - ay
        L2 = dx * dx + dy * dy
        if L2 < 1e-12:
            continue
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
        if ((ax + t * dx - px) ** 2 + (ay + t * dy - py) ** 2) ** 0.5 <= tol:
            return True
    return False


def _orthogonalize(pts: list[list[float]]) -> list[list[float]]:
    """在两点之间插入正交折点（横或纵），保证走线只有水平/垂直线段。"""
    out: list[list[float]] = [list(pts[0])]
    for nxt in pts[1:]:
        prev = out[-1]
        if abs(prev[0] - nxt[0]) > 1e-6 and abs(prev[1] - nxt[1]) > 1e-6:
            if abs(nxt[0] - prev[0]) >= abs(nxt[1] - prev[1]):
                out.append([nxt[0], prev[1]])
            else:
                out.append([prev[0], nxt[1]])
        out.append(list(nxt))
    return _dedupe(out)


def _overlap_len(pts: list[list[float]], wires: list[Wire]) -> float:
    """新走线与已有导线共线重叠的长度（越短越好，重叠会造成视觉歧义）。"""
    total = 0.0
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        for w in wires:
            for j in range(len(w.points) - 1):
                cx, cy = w.points[j]
                dx, dy = w.points[j + 1]
                # 同为水平或同为垂直才可能共线
                if abs(ay - by) < 1e-6 and abs(cy - dy) < 1e-6 and abs(ay - cy) < 0.6:
                    lo = max(min(ax, bx), min(cx, dx))
                    hi = min(max(ax, bx), max(cx, dx))
                    total += max(0.0, hi - lo)
                elif abs(ax - bx) < 1e-6 and abs(cx - dx) < 1e-6 and abs(ax - cx) < 0.6:
                    lo = max(min(ay, by), min(cy, dy))
                    hi = min(max(ay, by), max(cy, dy))
                    total += max(0.0, hi - lo)
    return total


def _body_hits(doc: CircuitDoc, pts: list[list[float]], skip: set[str]) -> int:
    """走线穿过器件本体（而不是从外侧绕过）的次数。"""
    boxes = []
    half = {"R": (12, 26), "C": (18, 12), "L": (12, 22), "V": (17, 17), "I": (17, 17),
            "NMOS": (10, 22), "PMOS": (10, 22), "GND": (16, 26), "BLOCK": (56, 72)}
    for dev in doc.devices:
        if dev.id in skip:
            continue
        hw, hh = half.get(dev.type, (14, 24))
        if dev.type == "BLOCK":
            xs, ys = [], []
            for sh in dev.block_shapes:
                if sh.get("k") in ("line", "poly"):
                    xs += [pt[0] for pt in sh["pts"]]
                    ys += [pt[1] for pt in sh["pts"]]
                elif sh.get("k") == "rect":
                    xs += [sh["x"], sh["x"] + sh["w"]]
                    ys += [sh["y"], sh["y"] + sh["h"]]
            if xs:
                hw = max(abs(v) for v in xs)
                hh = max(abs(v) for v in ys)
        boxes.append((dev.layout, hw, hh))
    hits = 0
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        for k in (0.25, 0.5, 0.75):
            sx = ax + (bx - ax) * k
            sy = ay + (by - ay) * k
            for lay, hw, hh in boxes:
                dx = sx - lay.x
                dy = sy - lay.y
                th = math.radians(-lay.rot)
                lx = dx * math.cos(th) - dy * math.sin(th)
                ly = dx * math.sin(th) + dy * math.cos(th)
                if lay.mirror:
                    lx = -lx
                if abs(lx) < hw * 0.75 and abs(ly) < hh * 0.75:
                    hits += 1
                    break
    return hits


def _route(doc: CircuitDoc, p1: tuple[float, float], d1: tuple[float, float],
           p2: tuple[float, float], d2: tuple[float, float],
           waypoints: list[list[float]], skip: set[str]) -> tuple[list[list[float]], int]:
    """正交布线：两端先沿引脚朝外方向引出 20，再在中间折。返回 (点列, 穿过其它引脚数)。"""
    STUB = 20.0
    s1 = [round(p1[0] + d1[0] * STUB, 3), round(p1[1] + d1[1] * STUB, 3)]
    s2 = [round(p2[0] + d2[0] * STUB, 3), round(p2[1] + d2[1] * STUB, 3)]
    foreign = [
        (px, py) for dev in doc.devices
        for pname, (px, py) in dev.pin_positions().items()
        if f"{dev.id}:{pname}" not in skip
    ]
    if waypoints:
        # 指定了折点也要先从引脚朝外引出，避免走线贴着/穿过器件本体
        return _orthogonalize([list(p1), s1, *waypoints, s2, list(p2)]), 0
    # 引脚已经对齐时优先直连，但若中途穿过别的引脚则改走折线
    if abs(p1[0] - p2[0]) < 1e-6 or abs(p1[1] - p2[1]) < 1e-6:
        straight = [list(p1), list(p2)]
        if not any(_path_hits_pin(straight, x, y) for (x, y) in foreign):
            return _clean_points(straight), 0
    cands = [
        [list(p1), s1, [s2[0], s1[1]], s2, list(p2)],   # 先横后纵
        [list(p1), s1, [s1[0], s2[1]], s2, list(p2)],   # 先纵后横
    ]
    # 直连会撞到别的引脚时，允许"侧向让开"的走法
    for off in (40, -40, 80, -80, 120, -120):
        cands.append([list(p1), s1, [p1[0] + off, s1[1]], [p1[0] + off, s2[1]], s2, list(p2)])
        cands.append([list(p1), s1, [s1[0], p1[1] + off], [s2[0], p1[1] + off], s2, list(p2)])
    best, best_score, best_hits = None, 1e18, 0
    for c in cands:
        pts = _dedupe(c)
        hits = sum(1 for (px, py) in foreign if _path_hits_pin(pts, px, py))
        length = sum(abs(pts[i + 1][0] - pts[i][0]) + abs(pts[i + 1][1] - pts[i][1])
                     for i in range(len(pts) - 1))
        score = (hits * 1000
                 + _body_hits(doc, pts, {s.split(":")[0] for s in skip}) * 400
                 + _overlap_len(pts, doc.wires) * 8
                 + length)
        if score < best_score:
            best, best_score, best_hits = pts, score, hits
    return (best or _clean_points([list(p1), list(p2)])), best_hits


def _seg_intersect(a1: list[float], a2: list[float], b1: list[float], b2: list[float]) -> list[float] | None:
    """两线段交点（含端点接触）；平行/共线返回 None。"""
    x1, y1 = a1
    x2, y2 = a2
    x3, y3 = b1
    x4, y4 = b2
    d = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
    if abs(d) < 1e-9:
        return None
    t = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / d
    u = ((x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1)) / d
    if -1e-6 <= t <= 1 + 1e-6 and -1e-6 <= u <= 1 + 1e-6:
        return [round(x1 + t * (x2 - x1), 3), round(y1 + t * (y2 - y1), 3)]
    return None


def _point_on_seg(px: float, py: float, a: list[float], b: list[float],
                  tol: float = 0.6) -> float | None:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    if L2 < 1e-12:
        return 0.0 if (abs(px - a[0]) <= tol and abs(py - a[1]) <= tol) else None
    t = ((px - a[0]) * dx + (py - a[1]) * dy) / L2
    if t < -0.001 or t > 1.001:
        return None
    t = max(0.0, min(1.0, t))
    if ((px - (a[0] + t * dx)) ** 2 + (py - (a[1] + t * dy)) ** 2) ** 0.5 <= tol:
        return t
    return None


def _truncate_at_existing(doc: CircuitDoc, pts: list[list[float]]) -> tuple[list[list[float]], bool]:
    """走线若与已有导线相交，就止于第一个交点（形成 T 型接点），避免重叠走线。"""
    if not doc.wires:
        return pts, False
    cands: list[tuple[float, list[float], int]] = []
    acc = 0.0
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        L = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        for w in doc.wires:
            for j in range(len(w.points) - 1):
                p = _seg_intersect(a, b, w.points[j], w.points[j + 1])
                if p is not None:
                    d = acc + ((p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2) ** 0.5
                    if d > 1.0:
                        cands.append((d, p, i))
            # 已有导线的折点落在新走线上（共线/贴边的情况）
            for vp in w.points:
                t = _point_on_seg(vp[0], vp[1], a, b)
                if t is None:
                    continue
                d = acc + t * (((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5)
                if d > 1.0:
                    cands.append((d, [round(vp[0], 3), round(vp[1], 3)], i))
        acc += L
    if not cands:
        return pts, False
    cands.sort(key=lambda c: c[0])
    _d, vp, seg_i = cands[0]
    if abs(vp[0] - pts[-1][0]) < 1e-6 and abs(vp[1] - pts[-1][1]) < 1e-6:
        return pts, False
    return _dedupe(pts[: seg_i + 1] + [vp]), True


def _would_connect(doc: CircuitDoc, pts: list[list[float]], da: Device, pa: str,
                   db: Device, pb: str) -> bool:
    trial = doc.model_copy(deep=True)
    trial.wires.append(Wire(id="wire_probe", points=pts))
    v = build_view(trial)
    na = v.pin_net.get(f"{da.id}:{pa}")
    nb = v.pin_net.get(f"{db.id}:{pb}")
    return na is not None and na == nb


def _connect_pins(doc: CircuitDoc, op: dict[str, Any], idx: int, out: AppliedOps) -> None:
    a = op.get("from") or {}
    b = op.get("to") or {}
    da = _resolve_device(doc, a)
    db = _resolve_device(doc, b)
    if not da or not db:
        raise ValueError("connect_pins 需要有效的 from/to 器件（device_id 或 device 名）")
    pa, pb = a.get("pin"), b.get("pin")
    posa = da.pin_positions()
    posb = db.pin_positions()
    if pa not in posa:
        raise ValueError(f"{da.name} 没有引脚 {pa}（可用: {', '.join(posa)}）")
    if pb not in posb:
        raise ValueError(f"{db.name} 没有引脚 {pb}（可用: {', '.join(posb)}）")
    p1, p2 = posa[pa], posb[pb]
    if abs(p1[0] - p2[0]) < 1e-9 and abs(p1[1] - p2[1]) < 1e-9:
        raise ValueError(f"{da.name}.{pa} 与 {db.name}.{pb} 坐标重合，无需导线")

    d1 = _pin_dirs(da)[pa]
    d2 = _pin_dirs(db)[pb]
    waypoints = [[_snap(p[0]), _snap(p[1])] for p in (op.get("waypoints") or [])]
    pts, hits = _route(doc, p1, d1, p2, d2, waypoints, {f"{da.id}:{pa}", f"{db.id}:{pb}"})
    full = _clean_points(_dedupe(pts))
    short, truncated = _truncate_at_existing(doc, full)
    # 截短只有在"确实把两个引脚并到同一个网络"时才采用，否则保持完整走线
    if truncated and _would_connect(doc, short, da, pa, db, pb):
        pts = _clean_points(short)
    else:
        pts = full
        truncated = False
    if len(pts) < 2:
        raise ValueError(f"{da.name}.{pa} 已通过已有导线连通，无需重复连线")
    w = Wire(id=new_id("wire"), points=pts)
    doc.wires.append(w)
    out.created[w.id] = f"{da.name}.{pa} -> {db.name}.{pb}"
    out.summary.append(
        f"连接 {da.name}.{pa} — {db.name}.{pb}" + ("（接入已有导线）" if truncated else "")
    )
    if hits:
        out.summary.append(f"提示：该走线穿过 {hits} 个其它引脚（不构成连接，可手动调整走线）")


def _add_label(doc: CircuitDoc, op: dict[str, Any], idx: int, out: AppliedOps) -> None:
    text = str(op.get("text", "")).strip()
    if not text:
        raise ValueError("网名不能为空")
    did = op.get("device_id") or op.get("anchor_device_id")
    pin = op.get("pin") or op.get("anchor_pin")
    x, y = _snap(op.get("x", 0)), _snap(op.get("y", 0))
    if did and pin:
        dev = doc.device(str(did))
        if not dev:
            raise ValueError(f"器件 {did} 不存在")
        pos = dev.pin_positions().get(str(pin))
        if not pos:
            raise ValueError(f"{dev.name} 没有引脚 {pin}")
        x, y = pos
    lb = Label(id=new_id("lbl"), text=text, x=x, y=y,
               rot=int(op.get("rot", 0)) % 360,
               kind="bus" if "[" in text and "]" in text else "net",
               anchor_device_id=str(did) if did and pin else None,
               anchor_pin=str(pin) if did and pin else None)
    doc.labels.append(lb)
    out.created[lb.id] = text
    out.summary.append(f"标签 {text}" + (f"（钉在 {pin}）" if did and pin else ""))


def _update_label(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    lb = doc.label(op.get("label_id"))
    if not lb:
        raise ValueError(f"标签 {op.get('label_id')} 不存在")
    if "text" in op:
        t = str(op["text"]).strip()
        if not t:
            raise ValueError("网名不能为空")
        lb.text = t
    if "x" in op:
        lb.x = _snap(op["x"])
    if "y" in op:
        lb.y = _snap(op["y"])
    if "device_id" in op or "pin" in op:
        did = op.get("device_id") or lb.anchor_device_id
        pin = op.get("pin") or lb.anchor_pin
        if did and pin:
            dev = doc.device(str(did))
            pos = dev.pin_positions().get(str(pin)) if dev else None
            if not pos:
                raise ValueError("标签锚点已失效")
            lb.anchor_device_id, lb.anchor_pin = dev.id, str(pin)
            lb.x, lb.y = pos
        else:
            lb.anchor_device_id = lb.anchor_pin = None


def _delete_selection(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    dids = set(op.get("device_ids") or [])
    wids = set(op.get("wire_ids") or [])
    lids = set(op.get("label_ids") or [])
    bids = set(op.get("bundle_ids") or op.get("bus_ids") or [])
    pids = set(op.get("probe_ids") or [])
    aids = set(op.get("array_ids") or [])
    for d in doc.devices:
        if d.id in dids and d.locked:
            raise ValueError(f"{d.name} 已锁定")
    doc.devices = [d for d in doc.devices if d.id not in dids]
    doc.wires = [w for w in doc.wires if w.id not in wids]
    doc.labels = [l for l in doc.labels if l.id not in lids and l.anchor_device_id not in dids]
    doc.bundles = [b for b in doc.bundles if b.id not in bids]
    doc.probes = [p for p in doc.probes if p.id not in pids
                  and (p.target or {}).get("device_id") not in dids]
    for array in doc.arrays:
        array.device_ids = [did for did in array.device_ids if did not in dids]
    doc.arrays = [array for array in doc.arrays
                  if array.id not in aids and len(array.device_ids) >= 2]
    out.summary.append(
        f"删除 {len(dids)} 器件 / {len(wids)} 导线 / {len(lids)} 标签 / "
        f"{len(bids)} 线束 / {len(pids)} 探针")


def _remove_device_artifacts(doc: CircuitDoc, did: str) -> None:
    dev = doc.device(did)
    if not dev:
        return
    pins = set(dev.pin_positions().values())
    doc.wires = [
        w for w in doc.wires
        if not (len(w.points) >= 2 and (
            (round(w.points[0][0], 3), round(w.points[0][1], 3)) in
            {(round(p[0], 3), round(p[1], 3)) for p in pins}
            or (round(w.points[-1][0], 3), round(w.points[-1][1], 3)) in
            {(round(p[0], 3), round(p[1], 3)) for p in pins}
        ))
    ]
    doc.labels = [l for l in doc.labels if l.anchor_device_id != did]
    doc.probes = [p for p in doc.probes
                  if not (p.target or {}).get("device_id") == did]


def _unique_name(doc: CircuitDoc, wanted: str, reserved: set[str] | None = None,
                 ignore_ids: set[str] | None = None) -> str:
    ignore = ignore_ids or set()
    used = {d.name.lower() for d in doc.devices if d.id not in ignore}
    used |= {x.lower() for x in (reserved or set())}
    name = wanted
    k = 2
    while name.lower() in used:
        name = f"{wanted}_{k}"
        k += 1
    return name


def _identity(device: Device) -> tuple[Any, ...]:
    model = tuple(sorted(device.model.model_dump(mode="json").items())) if device.model else None
    return (device.type, tuple(sorted(device.params.items())), model,
            device.source_expr, device.raw_spice, tuple(sorted(device.spice_nodes.items())),
            device.block_name, device.block_subckt, tuple(device.block_dependencies),
            tuple(device.block_libs))


# 阵列也必须遵守完整外沿 + DEVICE_GAP，不能只校验中心距。
def _validate_array_pitch(base: Device, rule: ArrayRule) -> None:
    env = device_envelope(base)
    dx = env[2] - env[0]
    dy = env[3] - env[1]
    if abs(rule.pitch_x) > 1e-9 and abs(rule.pitch_x) < dx + DEVICE_GAP:
        raise ValueError(
            f"阵列 X 间距 {abs(rule.pitch_x):g} px 太小；该器件外沿宽 {dx:g} px，"
            f"至少需要 {dx + DEVICE_GAP:g} px")
    if abs(rule.pitch_y) > 1e-9 and abs(rule.pitch_y) < dy + DEVICE_GAP:
        raise ValueError(
            f"阵列 Y 间距 {abs(rule.pitch_y):g} px 太小；该器件外沿高 {dy:g} px，"
            f"至少需要 {dy + DEVICE_GAP:g} px")


def _validate_rule(rule: ArrayRule) -> None:
    if not 2 <= rule.count <= 256:
        raise ValueError("阵列数量必须在 2…256 之间")
    if abs(rule.pitch_x) < 1e-9 and abs(rule.pitch_y) < 1e-9:
        raise ValueError("阵列间距不能同时为 0")
    for i in range(rule.count):
        try:
            evaluate_params(rule.param_exprs, i)
        except ArrayExprError as e:
            raise ValueError(str(e)) from None
    member_name(rule.name_pattern, "M1", 0)


def _create_array(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    base_id = op.get("device_id") or op.get("base_device_id")
    if not base_id:
        _group_existing_array(doc, op, out)
        return
    base = doc.device(str(base_id))
    if not base:
        raise ValueError(f"基准器件 {base_id} 不存在")
    if doc.array_of(base.id):
        raise ValueError(f"{base.name} 已在其它阵列中")
    if base.type == "BUSTAP":
        raise ValueError("束线器不能编成阵列")

    rule = ArrayRule(**(op.get("rule") or {}))
    if "count" in op:
        rule.count = int(op["count"])
    if "pitch_x" in op:
        rule.pitch_x = float(op["pitch_x"])
    if "pitch_y" in op:
        rule.pitch_y = float(op["pitch_y"])
    if "name_pattern" in op:
        rule.name_pattern = str(op["name_pattern"])
    exprs = op.get("param_exprs")
    if exprs is None:
        exprs = (op.get("rule") or {}).get("param_exprs")
    if exprs is not None:
        rule.param_exprs = {str(k): str(v) for k, v in exprs.items() if str(v).strip()}
    _validate_rule(rule)
    _validate_array_pitch(base, rule)

    base.array_index = 0
    base.array_offsets = dict(base.array_offsets)
    try:
        params0 = dict(base.params)
        params0.update(evaluate_params(rule.param_exprs, 0))
    except ArrayExprError as e:
        raise ValueError(str(e)) from None
    _check_params(base.type, params0)
    base.params = params0

    members = [base.id]
    reserved: set[str] = set()
    for i in range(1, rule.count):
        wanted = member_name(rule.name_pattern, base.name, i)
        name = _unique_name(doc, wanted, reserved)
        reserved.add(name)
        copy = base.model_copy(deep=True)
        copy.id = new_id("dev")
        copy.name = name
        copy.array_index = i
        copy.array_offsets = {}
        copy.params = dict(base.params)
        try:
            copy.params.update(evaluate_params(rule.param_exprs, i))
        except ArrayExprError as e:
            raise ValueError(str(e)) from None
        _check_params(copy.type, copy.params)
        copy.layout = Layout(
            x=_snap(base.layout.x + i * rule.pitch_x),
            y=_snap(base.layout.y + i * rule.pitch_y),
            rot=base.layout.rot, mirror=base.layout.mirror,
        )
        doc.devices.append(copy)
        members.append(copy.id)

    aid = "arr_" + uuid.uuid4().hex[:10]
    array_name = str(op.get("name") or f"{base.name}_阵列").strip() or f"{base.name}_阵列"
    array = DeviceArray(id=aid, name=array_name, base_device_id=base.id,
                        base_name=base.name, device_ids=members, collapsed=bool(op.get("collapsed", False)),
                        rule=rule)
    doc.arrays.append(array)
    # 基准器件已有的自身偏移要保留，用统一规则重算一遍。
    for did in members:
        dev = doc.device(did)
        if dev:
            _apply_array_member(doc, array, dev)
    out.created[aid] = array.name
    out.summary.append(f"创建阵列 {array.name}（{len(members)} 个器件，按 i 规则生成）")


def _group_existing_array(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    """兼容旧用法：把已经存在的多个相同器件编为一组。"""
    ids = list(dict.fromkeys(str(x) for x in (op.get("device_ids") or [])))
    if len(ids) < 2:
        raise ValueError("阵列至少需要两个器件")
    devices = [doc.device(did) for did in ids]
    if any(d is None for d in devices):
        raise ValueError("阵列成员包含不存在的器件")
    actual = [d for d in devices if d is not None]
    if len(set(_identity(device) for device in actual)) != 1:
        raise ValueError("阵列成员必须是同类型、同模型、同源/模块定义且参数一致的器件")
    if any(any(did in a.device_ids for a in doc.arrays) for did in ids):
        raise ValueError("器件已属于其它阵列")
    aid = "arr_" + uuid.uuid4().hex[:10]
    array_name = str(op.get("name") or "器件阵列").strip() or "器件阵列"
    array = DeviceArray(
        id=aid, name=array_name, base_device_id=ids[0], base_name=actual[0].name,
        device_ids=ids,
        collapsed=bool(op.get("collapsed", False)),
        rule=ArrayRule(count=len(ids), pitch_x=120.0, param_exprs={}),
    )
    for i, did in enumerate(ids):
        dev = doc.device(did)
        if dev:
            dev.array_index = i
            dev.array_offsets = {}
    doc.arrays.append(array)
    out.created[aid] = array.name
    out.summary.append(f"创建阵列 {array.name}（{len(ids)} 个器件）")


def _update_array(doc: CircuitDoc, op: dict[str, Any]) -> None:
    array = next((a for a in doc.arrays if a.id == op.get("array_id")), None)
    if not array:
        raise ValueError("阵列不存在")
    if "name" in op:
        name = str(op["name"]).strip()
        if not name:
            raise ValueError("阵列名称不能为空")
        array.name = name

    rule_patch = op.get("rule") or {}
    for key in ("count", "pitch_x", "pitch_y", "name_pattern"):
        if key in op:
            setattr(array.rule, key, op[key])
        elif key in rule_patch:
            setattr(array.rule, key, rule_patch[key])
    exprs = op.get("param_exprs", rule_patch.get("param_exprs"))
    if exprs is not None:
        array.rule.param_exprs = {str(k): str(v) for k, v in exprs.items() if str(v).strip()}
    array.rule.count = int(array.rule.count)
    _validate_rule(array.rule)

    members = [doc.device(did) for did in array.device_ids]
    members = [d for d in members if d is not None]
    if not members:
        raise ValueError("阵列没有有效成员")
    base = doc.device(array.base_device_id) if array.base_device_id else members[0]
    if base is None:
        base = members[0]
        array.base_device_id = base.id
    _validate_array_pitch(base, array.rule)

    # 统一按每个成员的原始 i 重算“阵列值 + 自身偏移”。
    for dev in members:
        _apply_array_member(doc, array, dev)

    count = array.rule.count
    indexed = [( _array_index_of(doc, array, d), d) for d in members]
    keep = [(i, d) for i, d in indexed if i < count]
    drop = [d for i, d in indexed if i >= count]
    for dev in drop:
        _remove_device_artifacts(doc, dev.id)
        array.device_ids = [x for x in array.device_ids if x != dev.id]
        doc.devices = [d for d in doc.devices if d.id != dev.id]

    existing = {i for i, _d in keep}
    for i in range(count):
        if i in existing:
            continue
        wanted = member_name(array.rule.name_pattern, base.name, i)
        name = _unique_name(doc, wanted, set())
        copy = base.model_copy(deep=True)
        copy.id = new_id("dev")
        copy.name = name
        copy.array_index = i
        copy.array_offsets = {}
        copy.params = dict(base.params)
        _apply_array_member(doc, array, copy)
        copy.layout = Layout(
            x=_snap(base.layout.x + i * array.rule.pitch_x),
            y=_snap(base.layout.y + i * array.rule.pitch_y),
            rot=base.layout.rot, mirror=base.layout.mirror,
        )
        doc.devices.append(copy)
        array.device_ids.append(copy.id)
    array.device_ids.sort(
        key=lambda did: (_array_index_of(doc, array, doc.device(did))
                         if doc.device(did) else 0))


def _detach_array_member(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    dev = doc.device(str(op.get("device_id") or ""))
    if not dev:
        raise ValueError("器件不存在")
    array = doc.array_of(dev.id)
    if not array:
        raise ValueError(f"{dev.name} 不属于任何阵列")
    renumber = bool(op.get("renumber", True))
    array.device_ids = [x for x in array.device_ids if x != dev.id]
    dev.array_index = None
    dev.array_offsets = {}

    remaining = [doc.device(x) for x in array.device_ids]
    remaining = [d for d in remaining if d is not None]
    if len(remaining) < 2:
        for d in remaining:
            d.array_index = None
            d.array_offsets = {}
        doc.arrays = [a for a in doc.arrays if a.id != array.id]
        out.summary.append(f"{dev.name} 脱离阵列；成员不足 2 个，阵列已解散")
        return

    if array.base_device_id == dev.id:
        array.base_device_id = min(remaining, key=lambda d: d.array_index if d.array_index is not None else 0).id

    if renumber:
        remaining.sort(key=lambda d: d.array_index if d.array_index is not None else 0)
        base = doc.device(array.base_device_id) or remaining[0]
        base_name = array.base_name or base.name
        new_names = []
        reserved: set[str] = set()
        for i, _d in enumerate(remaining):
            name = _unique_name(doc, member_name(array.rule.name_pattern, base_name, i),
                                reserved, {d.id for d in remaining})
            reserved.add(name)
            new_names.append(name)
        for i, d in enumerate(remaining):
            d.array_index = i
            d.name = new_names[i]
            _apply_array_member(doc, array, d)
        array.rule.count = len(remaining)
        array.device_ids = [d.id for d in remaining]
        out.summary.append(f"{dev.name} 脱离阵列，其余 {len(remaining)} 个自动补位")
    else:
        max_index = max((d.array_index if d.array_index is not None else 0) for d in remaining)
        array.rule.count = max_index + 1
        out.summary.append(f"{dev.name} 脱离阵列，其余成员保持原序号")


def _toggle_array(doc: CircuitDoc, op: dict[str, Any]) -> None:
    array = next((a for a in doc.arrays if a.id == op.get("array_id")), None)
    if not array:
        raise ValueError("阵列不存在")
    array.collapsed = bool(op.get("collapsed", not array.collapsed))


def _member_list(op: dict[str, Any], name: str) -> list[str]:
    raw = op.get("members")
    if isinstance(raw, str):
        members = [x.strip() for x in raw.replace(";", ",").split(",") if x.strip()]
    elif isinstance(raw, list):
        members = [str(x).strip() for x in raw if str(x).strip()]
    else:
        members = []
    if not members:
        start = int(op.get("start", 0))
        end = int(op.get("end", start))
        if end < start:
            start, end = end, start
        if end - start > 255:
            raise ValueError("线束最多 256 根")
        members = [f"{name}[{k}]" for k in range(start, end + 1)]
    if not members:
        raise ValueError("线束至少需要一根成员线")
    if len(members) > 256:
        raise ValueError("线束最多 256 根")
    if len(set(members)) != len(members):
        raise ValueError("线束成员名不能重复")
    return members


def _add_bundle(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    name = str(op.get("bundle") or op.get("name") or "Q").strip()
    if not name or not name[0].isalpha():
        raise ValueError("线束名必须以字母开头")
    members = _member_list(op, name)
    pts = _clean_points(op.get("points"))
    bundle = Bundle(id=new_id("bnd"), name=name, members=members, points=pts,
                    origin=str(op.get("origin") or "user"))
    doc.bundles.append(bundle)
    out.created[bundle.id] = f"{name}（{len(members)} 根）"
    out.summary.append(f"绘制线束 {name}（{len(members)} 根彼此独立的线）")


def _update_bundle(doc: CircuitDoc, op: dict[str, Any]) -> None:
    bundle = doc.bundle(str(op.get("bundle_id") or op.get("bus_id")))
    if not bundle:
        raise ValueError("线束不存在")
    if "name" in op:
        name = str(op["name"]).strip()
        if not name or not name[0].isalpha():
            raise ValueError("线束名必须以字母开头")
        bundle.name = name
    if "members" in op:
        bundle.members = _member_list(op, bundle.name)
    if "points" in op:
        bundle.points = _clean_points(op["points"])


def _delete_bundle(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    bid = str(op.get("bundle_id") or op.get("bus_id"))
    if not doc.bundle(bid):
        raise ValueError("线束不存在")
    doc.bundles = [b for b in doc.bundles if b.id != bid]
    out.summary.append("删除线束（成员网络保持独立）")


def _resolve_net_from_target(doc: CircuitDoc, target: dict[str, Any]) -> str | None:
    view = build_view(doc)
    if target.get("net_id"):
        return str(target["net_id"])
    wid = target.get("wire_id")
    if wid:
        for net in view.nets:
            if wid in net.wire_ids:
                return net.id
    return None


def _add_probe(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    kind = str(op.get("kind") or "voltage")
    if kind not in ("voltage", "current"):
        raise ValueError("探针类型只能是 voltage / current")
    target = dict(op.get("target") or {})
    if kind == "voltage":
        net_id = _resolve_net_from_target(doc, target)
        if not net_id:
            raise ValueError("电压探针必须指向一条导线或一个网络")
        target["net_id"] = net_id
        target["kind"] = "net"
    else:
        did = target.get("device_id")
        pin = target.get("pin")
        dev = doc.device(str(did)) if did else None
        if not dev or pin not in dev.pin_positions():
            raise ValueError("电流探针必须指向一个有效器件引脚")
        target["kind"] = "device"
    label = str(op.get("label") or "").strip()
    if not label:
        if kind == "voltage":
            label = "V(探针)"
        else:
            dev = doc.device(str(target["device_id"]))
            label = f"I({dev.name}.{target['pin']})" if dev else "I(探针)"
    probe = Probe(id=new_id("prb"), kind=kind, label=label,
                  expr=str(op.get("expr") or ""), target=target,
                  color=str(op.get("color") or "#dc2626"))
    doc.probes.append(probe)
    out.created[probe.id] = label
    out.summary.append(f"添加探针 {label}")


def _update_probe(doc: CircuitDoc, op: dict[str, Any]) -> None:
    probe = next((p for p in doc.probes if p.id == op.get("probe_id")), None)
    if not probe:
        raise ValueError("探针不存在")
    if "label" in op:
        probe.label = str(op["label"]).strip() or probe.label
    if "color" in op:
        probe.color = str(op["color"])


def _split_wire(doc: CircuitDoc, op: dict[str, Any], out: AppliedOps) -> None:
    """在导线内部插入一个结点，把它拆成两段（用于显式 T 接点）。"""
    w = doc.wire(str(op.get("wire_id")))
    if not w:
        raise ValueError("导线不存在")
    px, py = _snap(op.get("x", 0)), _snap(op.get("y", 0))
    for i in range(len(w.points) - 1):
        a, b = w.points[i], w.points[i + 1]
        t = _point_on_seg(px, py, a, b)
        if t is None:
            continue
        if t <= 1e-6 or t >= 1 - 1e-6:
            raise ValueError("结点不能放在导线端点上")
        left = Wire(id=new_id("wire"), width=w.width,
                    points=[list(p) for p in w.points[:i + 1]] + [[px, py]])
        right = Wire(id=new_id("wire"), width=w.width,
                     points=[[px, py]] + [list(p) for p in w.points[i + 1:]])
        doc.wires = [x for x in doc.wires if x.id != w.id] + [left, right]
        out.created[left.id] = "wire(left)"
        out.created[right.id] = "wire(right)"
        out.summary.append(f"在 ({px:g}, {py:g}) 插入导线结点")
        return
    raise ValueError("结点不在该导线上")


SIM_FIELDS = set(SimSettings.model_fields.keys())


def _set_sim(doc: CircuitDoc, op: dict[str, Any]) -> None:
    patch = op.get("sim") or op
    data = doc.sim.model_dump()
    for k, v in patch.items():
        if k in SIM_FIELDS and k != "op":
            data[k] = v
        elif k == "op" and v in ("op", "tran", "ac"):
            data["analysis"] = v
    try:
        doc.sim = SimSettings(**data)
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"仿真设置不合法: {e}") from None


def _set_param_batch(doc: CircuitDoc, op: dict[str, Any], idx: int) -> None:
    """批量改参数：{"op":"set_param_batch","items":[{"device":"M1","params":{"w":"2u"}}]}"""
    items = op.get("items") or []
    if not items:
        raise ValueError("items 为空")
    for it in items:
        dev = doc.device(it.get("device_id")) if it.get("device_id") else doc.device_by_name(str(it.get("device", "")))
        if not dev:
            raise ValueError(f"器件 {it.get('device') or it.get('device_id')} 不存在")
        merged = dict(dev.params)
        changed_keys = set(it.get("params") or {})
        for k, v in (it.get("params") or {}).items():
            if v is None:
                merged.pop(k, None)
            else:
                merged[k] = _param_text(v)
        _check_params(dev.type, merged)
        dev.params = merged
        _sync_array_member(doc, dev.id, params=merged, changed_keys=changed_keys)
