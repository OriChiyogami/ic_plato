"""由电路文档生成 SPICE 网表。

唯一来源原则：网表不手工维护，永远由 CircuitDoc + 库描述 生成。
因此"原理图看起来什么"和"仿真跑什么"不可能脱节。
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from .connectivity import build_view
from .library import LibraryRegistry
from .model import CircuitDoc, CircuitView, Device, SimSettings
from .units import check_param, parse_value

MAX_NODES_WARN = 3000


class NetlistError(ValueError):
    pass


@dataclass
class NetlistBundle:
    text: str
    body: str
    node_map: dict[str, str] = field(default_factory=dict)
    vectors: list[dict[str, str]] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors


def _natkey(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def _node_of(view: CircuitView, dev: Device, pin: str) -> str:
    nid = view.pin_net.get(f"{dev.id}:{pin}")
    if nid is None:
        raise NetlistError(f"{dev.name}.{pin} 没有连接")
    for n in view.nets:
        if n.id == nid:
            return n.spice_name
    raise NetlistError(f"{dev.name}.{pin} 的网络丢失")


def _fmt_params(dev: Device, names: list[str]) -> str:
    out = []
    for n in names:
        v = dev.params.get(n)
        if v not in (None, ""):
            out.append(f"{n.upper()}={v}")
    return (" " + " ".join(out)) if out else ""


def ordered_subckt_definitions(definitions: list[str]) -> list[str]:
    by_name: dict[str, str] = {}
    for definition in definitions:
        text = definition.strip()
        match = re.search(r"(?im)^\s*\.subckt\s+(\S+)", text)
        if not match:
            raise NetlistError("模块依赖缺少有效的 .subckt 定义")
        key = match.group(1).lower()
        previous = by_name.get(key)
        if previous is not None:
            if "\n".join(previous.split()).lower() != "\n".join(text.split()).lower():
                raise NetlistError(f"同名 .subckt 定义冲突: {match.group(1)}")
            continue
        by_name[key] = text

    dependencies: dict[str, set[str]] = {}
    for key, text in by_name.items():
        refs: set[str] = set()
        inside = False
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("*"):
                continue
            if re.match(r"(?i)^\.subckt\b", stripped):
                inside = True
                continue
            if re.match(r"(?i)^\.ends\b", stripped):
                inside = False
                continue
            if inside and stripped[0].lower() == "x":
                tokens = stripped.split()
                if len(tokens) > 2 and tokens[-1].lower() in by_name:
                    refs.add(tokens[-1].lower())
        dependencies[key] = refs

    ordered: list[str] = []
    state: dict[str, int] = {}

    def visit(key: str) -> None:
        mark = state.get(key, 0)
        if mark == 1:
            raise NetlistError(f"模块定义存在循环依赖: {key}")
        if mark == 2:
            return
        state[key] = 1
        for child in sorted(dependencies[key]):
            visit(child)
        state[key] = 2
        ordered.append(by_name[key])

    for key in by_name:
        visit(key)
    return ordered


def device_line(dev: Device, view: CircuitView) -> str:
    t = dev.type
    name = dev.name
    if dev.raw_spice:
        return dev.raw_spice
    if t == "K":
        return f"{name} {dev.params['l1']} {dev.params['l2']} {dev.params['k']}"
    if t in ("GND", "BUSTAP"):
        # 地符号不产生器件行；分线器/线束只是画线组织方式，n 根成员线各自独立。
        return ""

    if t in ("R", "C", "L"):
        key = {"R": "r", "C": "c", "L": "l"}[t]
        val = dev.params.get(key)
        if not val:
            raise NetlistError(f"{name} 缺少 {key} 值")
        n1 = dev.spice_nodes.get("1") or _node_of(view, dev, "1")
        n2 = dev.spice_nodes.get("2") or _node_of(view, dev, "2")
        return f"{name} {n1} {n2} {val}"

    if t in ("V", "I"):
        if dev.source_expr is not None:
            p = dev.spice_nodes.get("p") or _node_of(view, dev, "p")
            n = dev.spice_nodes.get("n") or _node_of(view, dev, "n")
            return f"{name} {p} {n} {dev.source_expr}"
        p = _node_of(view, dev, "p")
        n = _node_of(view, dev, "n")
        wf = (dev.params.get("waveform") or "dc").lower()
        if wf == "pulse":
            need = ["v1", "v2", "td", "tr", "tf", "pw", "per"]
            vals = [dev.params.get(k) for k in need]
            if any(v in (None, "") for v in vals):
                raise NetlistError(f"{name} 的 PULSE 参数不完整（需要 v1 v2 td tr tf pw per）")
            base = f"{name} {p} {n} PULSE({vals[0]} {vals[1]} {vals[2]} {vals[3]} {vals[4]} {vals[5]} {vals[6]})"
        elif wf == "pwl":
            pts = (dev.params.get("pwl") or "").strip()
            if not pts:
                raise NetlistError(f"{name} 选择了 PWL 但没有点列（t v t v …）")
            base = f"{name} {p} {n} PWL({pts})"
        elif wf == "sin":
            vo = dev.params.get("vo", "0")
            va = dev.params.get("va", "1")
            fr = dev.params.get("freq", "1k")
            base = f"{name} {p} {n} SIN({vo} {va} {fr})"
        else:
            base = f"{name} {p} {n} DC {dev.params.get('dc', '0')}"
        if dev.params.get("ac"):
            try:
                if float(parse_value(dev.params["ac"])) != 0:
                    base += f" AC {dev.params['ac']}"
            except Exception:  # noqa: BLE001
                base += f" AC {dev.params['ac']}"
        return base

    if t == "E":
        pins = [dev.spice_nodes.get(pin) or _node_of(view, dev, pin)
                for pin in ("out_p", "out_n", "ctrl_p", "ctrl_n")]
        gain = dev.params.get("gain")
        if not gain:
            raise NetlistError(f"{name} 缺少 gain 值")
        return f"{name} {' '.join(pins)} {gain}"

    if t == "BLOCK":
        if not dev.block_name or not dev.block_pins:
            raise NetlistError(f"{name} 是模块实例但缺少模块定义")
        nodes = [_node_of(view, dev, p["name"]) for p in dev.block_pins]
        return f"{name} " + " ".join(nodes) + f" {dev.block_name}"

    if t in ("NMOS", "PMOS"):
        if not dev.model:
            raise NetlistError(f"{name} 没有绑定模型")
        d = dev.spice_nodes.get("D") or _node_of(view, dev, "D")
        g = dev.spice_nodes.get("G") or _node_of(view, dev, "G")
        s = dev.spice_nodes.get("S") or _node_of(view, dev, "S")
        b = dev.spice_nodes.get("B") or _node_of(view, dev, "B")
        extra = _fmt_params(dev, ["w", "l", "m", "nf", "ad", "as", "pd", "ps"])
        return f"{name} {d} {g} {s} {b} {dev.model.model}{extra}"

    raise NetlistError(f"不支持的器件类型 {t}")


_PIN_CURRENT = {"D": "id", "G": "ig", "S": "is", "B": "ib"}


def _probe_vector(probe, doc: CircuitDoc, view: CircuitView) -> tuple[str | None, str, dict[str, str]]:
    """把探针解析成 ngspice 表达式；解析不到返回 None。"""
    target = dict(probe.target or {})
    if probe.kind == "voltage":
        nid = target.get("net_id")
        net = next((n for n in view.nets if n.id == nid), None)
        if not net:
            return None, "", {}
        return f"v({net.spice_name})", probe.label or f"V({net.name})", {"net_id": net.id}
    dev = doc.device(str(target.get("device_id") or ""))
    if not dev:
        return None, "", {}
    pin = str(target.get("pin") or "")
    low = dev.name.lower()
    if dev.type in ("V", "I"):
        expr = f"i({low})"
    elif dev.type in ("R", "L", "C"):
        expr = f"@{low}[i]"
    elif dev.type in ("NMOS", "PMOS"):
        expr = f"@{low}[{_PIN_CURRENT.get(pin, 'id')}]"
    elif dev.type == "BLOCK":
        expr = f"@{low}[{pin}]"
    else:
        return None, "", {}
    return expr, probe.label or f"I({dev.name}.{pin})", {"device_id": dev.id}


def build_deck(
    doc: CircuitDoc,
    registry: LibraryRegistry,
    settings: SimSettings | None = None,
    *,
    view: CircuitView | None = None,
    title: str | None = None,
) -> NetlistBundle:
    if doc.raw_spice:
        actual = hashlib.sha256(doc.raw_spice.encode("utf-8")).hexdigest()
        ok = bool(doc.spice_import and doc.spice_import.get("complete")
                  and doc.raw_spice_sha256 == actual)
        errors = [] if ok else ["原始 SPICE 网表完整性校验失败"]
        if ok:
            for item in (doc.spice_import or {}).get("includes", []):
                path = item.get("path", "")
                expected_include = item.get("sha256")
                try:
                    current = hashlib.sha256(open(path, "rb").read()).hexdigest()
                except OSError:
                    current = ""
                if current != expected_include:
                    errors.append(f"include 模型库完整性校验失败: {path}")
        vectors = []
        for expr in (doc.spice_import or {}).get("wrdata_vectors", []):
            lower = expr.lower()
            if lower.startswith("v(") or re.search(r"\[(?:vds|vgs|vbs|vbd|vdsat|vth)\]$", lower):
                kind = "voltage"
            elif lower.startswith("i(") or re.search(r"\[(?:id|ib|is|ig)\]$", lower):
                kind = "current"
            else:
                kind = "other"
            vectors.append({"expr": expr, "label": expr, "kind": kind})
        return NetlistBundle(text=doc.raw_spice, body=doc.raw_spice,
                             includes=[x.get("path", "") for x in (doc.spice_import or {}).get("includes", [])],
                             vectors=vectors, errors=errors)
    st = settings or doc.sim
    view = view or build_view(doc)
    errors: list[str] = []
    warnings: list[str] = []

    for d in view.diagnostics:
        if d.level == "error":
            errors.append(d.message)
        elif d.level == "warning":
            warnings.append(d.message)

    # ---- 参数合法性 ----
    for dev in doc.devices:
        for pname, pval in dev.params.items():
            if pname in ("waveform", "pwl") or not isinstance(pval, str) or pval == "":
                continue
            if pname in ("m", "nf"):
                try:
                    if float(pval) <= 0:
                        errors.append(f"{dev.name}.{pname} 必须为正")
                except ValueError:
                    errors.append(f"{dev.name}.{pname} 不是数字: {pval}")
                continue
            _v, err = check_param(pname, pval)
            if err:
                errors.append(f"{dev.name}.{pname}: {err}")

    # ---- 库引用 ----
    lib_ids: list[str] = []
    for dev in doc.devices:
        if dev.model and dev.model.library_id not in lib_ids:
            lib_ids.append(dev.model.library_id)
        if dev.type == "BLOCK":
            for lid in dev.block_libs:
                if lid not in lib_ids:
                    lib_ids.append(lid)
    includes: list[str] = []
    for lid in lib_ids:
        if lid not in registry.libs:
            errors.append(f"引用的工艺库 {lid} 未注册")
            continue
        try:
            lines = registry.netlist_include_lines(lid, st.corner)
        except Exception as e:  # noqa: BLE001
            errors.append(str(e))
            continue
        for ln in lines:
            if ln not in includes:
                includes.append(ln)
        # 模型名必须真的在库里
        lib = registry.libs[lid]
        known = {m["name"].lower() for m in lib.models}
        for dev in doc.devices:
            if dev.model and dev.model.library_id == lid:
                if dev.model.model.lower() not in known:
                    errors.append(
                        f"{dev.name} 引用的模型 {dev.model.model} 不在库 {lib.name} 中"
                    )

    # 同一模型名出现在多个库 -> 网表里会重复定义
    seen_models: dict[str, str] = {}
    for dev in doc.devices:
        if not dev.model:
            continue
        key = dev.model.model.lower()
        if key in seen_models and seen_models[key] != dev.model.library_id:
            warnings.append(f"模型 {dev.model.model} 被多个库定义，网表可能出现重复 .model")
        seen_models[key] = dev.model.library_id

    # ---- 器件行 ----
    lines: list[str] = []
    for dev in sorted(doc.devices, key=lambda d: _natkey(d.name)):
        try:
            ln = device_line(dev, view)
        except NetlistError as e:
            errors.append(str(e))
            continue
        if ln:
            lines.append(ln)

    if len(view.nets) > MAX_NODES_WARN:
        warnings.append(f"节点数 {len(view.nets)} 较多，仿真可能较慢")

    header = [
        f"* {title or doc.name} — generated by ic_plato",
        f"* circuit hash: {doc.electrical_hash()[:16]}",
        f"* corner: {st.corner or 'default'}   temp: {st.temperature} C",
        "* 本网表由原理图数据生成，请勿手工编辑（改动会在下次生成时丢失）",
    ]
    definitions = [
        definition
        for dev in doc.devices if dev.type == "BLOCK"
        for definition in [*dev.block_dependencies, *([dev.block_subckt] if dev.block_subckt else [])]
    ]
    try:
        subckts = ordered_subckt_definitions(definitions)
    except NetlistError as e:
        errors.append(str(e))
        subckts = []
    if subckts:
        body_parts_extra = ["", "".join(x + "\n\n" for x in subckts).rstrip()]
    else:
        body_parts_extra = []

    body_parts = header + includes + body_parts_extra + [
        f".options {st.extra_options}" if st.extra_options else "",
        f".temp {st.temperature}",
        "",
    ]
    body_parts += lines
    body = "\n".join(body_parts).rstrip() + "\n"

    # ---- 观测量：有探针就只存探针，避免大规模电路把每个节点都写进数据文件 ----
    vectors: list[dict[str, str]] = []
    if st.extra_vectors:
        for item in st.extra_vectors:
            expr = str((item or {}).get("expr") or "").strip()
            if expr:
                vectors.append({
                    "expr": expr,
                    "label": str(item.get("label") or expr),
                    "kind": str(item.get("kind") or "voltage"),
                })
    elif st.analysis == "noise":
        vectors = [
            {"expr": "onoise_spectrum", "label": "输出噪声", "kind": "noise"},
            {"expr": "inoise_spectrum", "label": "输入等效噪声", "kind": "noise"},
        ]
    elif st.analysis == "xf":
        vectors = [
            {"expr": "transfer_function", "label": "传输函数", "kind": "transfer"},
            {"expr": "output_impedance", "label": "输出阻抗", "kind": "impedance"},
            {"expr": "input_impedance", "label": "输入阻抗", "kind": "impedance"},
        ]
    elif doc.probes:
        for probe in doc.probes:
            expr, label, target = _probe_vector(probe, doc, view)
            if not expr:
                errors.append(f"探针 {probe.label or probe.id} 的目标已失效")
                continue
            vectors.append({"expr": expr, "label": label or probe.label,
                            "kind": probe.kind, **target})
    else:
        for n in view.nets:
            if n.is_ground:
                continue  # v(0) 在 ngspice 里非法，地节点恒为 0V
            vectors.append({
                "expr": f"v({n.spice_name})",
                "label": f"V({n.name})",
                "kind": "voltage",
                "net_id": n.id,
            })
    if not doc.probes and not st.extra_vectors:
        for dev in sorted(doc.devices, key=lambda d: _natkey(d.name)):
            # ngspice 的 @dev[param] 引用区分大小写，统一用小写器件名
            low = dev.name.lower()
            if dev.type == "V":
                vectors.append({"expr": f"i({low})", "label": f"I({dev.name})",
                                "kind": "current", "device_id": dev.id})
            elif dev.type in ("R", "L"):
                vectors.append({"expr": f"@{low}[i]", "label": f"I({dev.name})",
                                "kind": "current", "device_id": dev.id})
            elif dev.type in ("NMOS", "PMOS"):
                vectors.append({"expr": f"@{low}[id]", "label": f"Id({dev.name})",
                                "kind": "current", "device_id": dev.id})

    # OP 额外工作点量（只在 OP 请求，避免瞬态/AC 里出现不存在的向量）
    if st.analysis == "op":
        have = {v["expr"] for v in vectors}
        for extra in op_annotation_vectors(doc):
            if extra["expr"] not in have:
                extra = dict(extra)
                extra["metric"] = extra["expr"].split("[")[-1].rstrip("]")
                vectors.append(extra)
                have.add(extra["expr"])

    expr_line = " ".join(v["expr"] for v in vectors)
    # 前置设置必须在 tran/ac/... 之前；否则 set num_threads/save/tmax 不生效。
    pre = []
    if st.num_threads:
        pre.append(f"set num_threads={int(st.num_threads)}")
    pre += [c.strip() for c in st.pre_control if c.strip()]
    ctrl_lines = pre
    ctrl_lines += list(st.analyses())
    ctrl_lines += [m.strip() for m in st.measures if m.strip()]
    ctrl_lines += [c.strip() for c in st.extra_control if c.strip()]
    ctrl = "\n".join(ctrl_lines)
    data_name = "sim.dat"
    deck = (
        body
        + ".control\n"
        + "set wr_singlescale\nset wr_vecnames\n"
        + ctrl + "\n"
        + f"wrdata {data_name} {expr_line}\n"
        + ".endc\n.end\n"
    )

    node_map = {n.id: n.spice_name for n in view.nets}
    return NetlistBundle(
        text=deck, body=body, node_map=node_map, vectors=vectors,
        includes=includes, warnings=warnings, errors=sorted(set(errors)),
    )


def op_annotation_vectors(doc: CircuitDoc) -> list[str]:
    """OP 叠加标注额外需要的器件工作点量（可选，缺失不算错）。"""
    out = []
    for dev in sorted(doc.devices, key=lambda d: _natkey(d.name)):
        low = dev.name.lower()
        if dev.type in ("NMOS", "PMOS"):
            out += [
                {"expr": f"@{low}[vgs]", "label": f"Vgs({dev.name})", "kind": "op", "device_id": dev.id},
                {"expr": f"@{low}[vds]", "label": f"Vds({dev.name})", "kind": "op", "device_id": dev.id},
                {"expr": f"@{low}[vth]", "label": f"Vth({dev.name})", "kind": "op", "device_id": dev.id},
                {"expr": f"@{low}[gm]", "label": f"gm({dev.name})", "kind": "op", "device_id": dev.id},
            ]
        if dev.type in ("V", "I"):
            out.append({"expr": f"i({low})", "label": f"I({dev.name})", "kind": "op", "device_id": dev.id})
    return out
