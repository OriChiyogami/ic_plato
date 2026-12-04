"""Plan a batch connection as ordinary scalar, pin-anchored net labels."""
from __future__ import annotations

import re

from .connectivity import build_view
from .model import Label, new_id
from .units import sanitize_node


def _indices(text: str) -> range:
    m = re.fullmatch(r"\s*(\d+)\s*(?::\s*(\d+)\s*)?", text)
    if not m:
        raise ValueError("下标须写成 7:0、0:7 或单个下标")
    first, last = int(m[1]), int(m[2] or m[1])
    if abs(first - last) >= 256:
        raise ValueError("单次最多连接 256 位")
    step = 1 if first <= last else -1
    return range(first, last + step, step)


def _vector(text: str) -> list[str]:
    m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\[([^\[\]]+)\]", text.strip())
    if not m:
        raise ValueError("总线须写成 DATA[7:0] 或 DATA[0]")
    return [f"{m[1]}[{i}]" for i in _indices(m[2])]


def _pins(doc, endpoint):
    if not isinstance(endpoint, dict) or bool(endpoint.get("array_id")) == bool(endpoint.get("device_id")):
        raise ValueError("每组端点须指定一个 array_id 或 device_id")
    if endpoint.get("array_id"):
        array = next((a for a in doc.arrays if a.id == endpoint["array_id"]), None)
        if not array:
            raise ValueError(f"找不到阵列 {endpoint['array_id']}")
        members = {}
        for i, did in enumerate(array.device_ids):
            dev = doc.device(did)
            if dev:
                index = dev.array_index if dev.array_index is not None else i
                if index in members:
                    raise ValueError(f"{array.name} 有重复下标 {index}")
                members[index] = dev
        pins = []
        for i in _indices(str(endpoint.get("indices", ""))):
            if i not in members:
                raise ValueError(f"{array.name} 缺少成员 [{i}]")
            pins.append((members[i], endpoint.get("pin")))
    else:
        dev = doc.device(endpoint["device_id"])
        if not dev:
            raise ValueError(f"找不到器件 {endpoint['device_id']}")
        names = endpoint.get("pins")
        if isinstance(names, str):
            names = _vector(names)
        if not isinstance(names, list) or not names or not all(isinstance(p, str) for p in names):
            raise ValueError("器件引脚须写成 A[7:0] 或有序的引脚名列表")
        pins = [(dev, p) for p in names]
    for dev, pin in pins:
        if dev.type in ("BUSTAP", "K") or not isinstance(pin, str) or pin not in dev.pin_positions():
            raise ValueError(f"{dev.name}.{pin} 不是可批量连接的标量引脚")
    return pins


def _members(net, label_ids):
    return ({("pin", p.device_id, p.pin) for p in net.pins}
            | {("wire", w) for w in net.wire_ids}
            | {("label", l) for l in net.label_ids if l in label_ids})


def plan_bus(doc, op):
    """Return ordered (bit, pin captions) rows and validated new labels, without edits."""
    names = _vector(str(op.get("bus", "")))
    ends = [_pins(doc, op.get("from"))]
    if op.get("to") is not None:
        ends.append(_pins(doc, op["to"]))
    if any(len(pins) != len(names) for pins in ends):
        raise ValueError(f"位宽不匹配：网名 {len(names)} 位，引脚 " + " / ".join(str(len(pins)) for pins in ends) + " 位")

    view = build_view(doc)
    old_labels = {l.id: l.text.strip() for l in doc.labels}
    groups = {n.id: _members(n, old_labels) for n in view.nets}
    nets = {n.id: n for n in view.nets}
    by_name, explicit = {}, {}
    for n in view.nets:
        labels = {old_labels[l] for l in n.label_ids}
        if not re.fullmatch(r"n\d+", n.name):
            labels.add(n.name)
        explicit[n.id] = labels
        for label in labels:
            by_name.setdefault(sanitize_node(label).casefold(), set()).add(n.id)

    rows, labels, claimed, merged = [], [], {}, []
    for bit, pins in zip(names, zip(*ends)):
        spice = sanitize_node(bit)
        ids = set(by_name.get(spice.casefold(), ()))
        anchors = {}
        for dev, pin in pins:
            nid = view.pin_net[f"{dev.id}:{pin}"]
            ids.add(nid)
            anchors.setdefault(nid, (dev, pin))
        for nid in ids:
            if nid in claimed:
                raise ValueError(f"{bit} 和 {claimed[nid]} 已共用同一网络，不能分成独立位")
            claimed[nid] = bit
            if nets[nid].is_ground or explicit[nid] - {bit}:
                raise ValueError(f"{bit} 会与已有网名 {nets[nid].name} 冲突，请检查该位接线")
        for nid, (dev, pin) in anchors.items():
            if bit not in explicit[nid]:
                x, y = dev.pin_positions()[pin]
                labels.append(Label(id=new_id("lbl"), text=bit, x=x, y=y,
                                    anchor_device_id=dev.id, anchor_pin=pin))
        merged.append(set().union(*(groups[nid] for nid in ids)))
        rows.append((bit, [f"{dev.name}.{pin}" for dev, pin in pins]))

    updated = build_view(doc.model_copy(update={"labels": [*doc.labels, *labels]}))
    actual = {frozenset(_members(n, old_labels)) for n in updated.nets} - {frozenset()}
    expected = {frozenset(group) for group in [*merged, *(groups[n] for n in groups if n not in claimed)] if group}
    updated_names = {n.name: n.spice_name for n in updated.nets}
    if actual != expected or any(updated_names.get(bit) != sanitize_node(bit) for bit in names):
        raise ValueError("批量连线会改变预览之外的连接，未应用任何改动")
    return rows, labels
