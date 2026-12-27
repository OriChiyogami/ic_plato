"""Strict full-deck SPICE import with a lossless source-deck representation."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .library import LibraryRegistry
from .model import CircuitDoc, Device, Layout, ModelRef, SimSettings, new_id


@dataclass
class LogicalLine:
    number: int
    text: str


@dataclass
class Subckt:
    name: str
    ports: list[str]
    body: list[LogicalLine]
    path: str
    line: int


@dataclass
class ParsedDeck:
    doc: CircuitDoc
    source_path: str
    source_sha256: str
    source_lines: int
    includes: list[dict[str, str]] = field(default_factory=list)
    top_level_elements: int = 0
    expanded_elements: int = 0
    subckts: int = 0
    x_instances: int = 0
    mutual_couplings: int = 0


class DeckImportError(ValueError):
    def __init__(self, diagnostics: list[dict[str, Any]]) -> None:
        self.diagnostics = diagnostics
        super().__init__("; ".join(d["message"] for d in diagnostics[:8]))


def _logical_lines(text: str, *, skip_title: bool = False) -> list[LogicalLine]:
    result: list[LogicalLine] = []
    for number, raw in enumerate(text.splitlines(), 1):
        if skip_title and number == 1:
            continue
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith(("*", "$")):
            continue
        if line.startswith("+"):
            if result:
                result[-1].text += " " + line[1:].strip()
            else:
                result.append(LogicalLine(number, line))
            continue
        result.append(LogicalLine(number, line))
    return result


def _path_from_include(token: str, parent: Path) -> Path:
    value = os.path.expandvars(token.strip().strip('"\''))
    p = Path(value)
    if not p.is_absolute():
        p = parent / p
    return p.resolve()


def _subckt_ports(value: str) -> list[str]:
    return re.split(r"\bparams:\s*", value, maxsplit=1, flags=re.I)[0].split()


def _params(tokens: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for token in tokens:
        if "=" in token:
            key, value = token.split("=", 1)
            out[key.lower()] = value
    return out


def _pin_names(letter: str, node_count: int) -> list[str]:
    if letter == "M":
        return ["D", "G", "S", "B"]
    if letter == "V" or letter == "I":
        return ["p", "n"]
    if letter in "RCL":
        return ["1", "2"]
    return [f"P{i + 1}" for i in range(node_count)]


def _source(line: str, name: str) -> tuple[list[str], str]:
    parts = line.split(None, 3)
    if len(parts) < 4:
        raise ValueError(f"{name} 缺少源表达式")
    return [parts[1], parts[2]], parts[3].strip()


def parse_deck(path: str | Path, project_name: str, registry: LibraryRegistry,
               include_dirs: list[str | Path] | None = None) -> ParsedDeck:
    source = Path(path).resolve()
    if not source.is_file():
        raise DeckImportError([{"file": str(source), "line": 0, "statement": "", "message": f"网表文件不存在: {source}"}])
    raw_bytes = source.read_bytes()
    try:
        raw_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        raise DeckImportError([{"file": str(source), "line": 0, "statement": "", "message": "网表必须是 UTF-8 编码；未改写源文件"}]) from None

    search_dirs = [Path(d).resolve() for d in (include_dirs or [])]
    diagnostics: list[dict[str, Any]] = []
    includes: list[dict[str, str]] = []
    subckts: dict[str, Subckt] = {}
    included_paths: set[Path] = set()
    top_lines = _logical_lines(raw_text, skip_title=True)
    top_level_records: list[LogicalLine] = []
    control_lines: list[LogicalLine] = []
    in_control = False
    in_subckt: Subckt | None = None
    top_options: list[str] = []
    initial_conditions: list[str] = []
    measures: list[str] = []
    control_commands: list[str] = []
    source_lines = raw_text.splitlines()

    def diag(owner: Path, line: LogicalLine | None, statement: str, reason: str) -> None:
        diagnostics.append({"file": str(owner), "line": line.number if line else 0,
                            "statement": statement, "message": reason})

    def scan_include_file(p: Path, stack: tuple[Path, ...] = ()) -> None:
        p = p.resolve()
        if p in stack:
            diagnostics.append({"file": str(p), "line": 0, "statement": ".include",
                                "message": f"模型库 include 循环: {' -> '.join(map(str, (*stack, p)))}"})
            return
        if p in included_paths:
            return
        if not p.is_file():
            diagnostics.append({"file": str(source), "line": 0, "statement": f'.include "{p}"',
                                "message": f"include 文件不存在: {p}"})
            return
        included_paths.add(p)
        data = p.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        includes.append({"path": str(p), "sha256": digest})
        try:
            included_text = data.decode("utf-8")
        except UnicodeDecodeError:
            diagnostics.append({"file": str(p), "line": 0, "statement": ".include",
                                "message": "include 文件不是 UTF-8，无法检查子电路定义"})
            return
        current: Subckt | None = None
        control = False
        for item in _logical_lines(included_text, skip_title=True):
            low = item.text.lower()
            if low == ".control":
                control = True
                continue
            if low == ".endc":
                control = False
                continue
            if control:
                continue
            if low.startswith(".include") or low.startswith(".inc "):
                m = re.match(r"^\.(?:include|inc)\s+(.+?)\s*$", item.text, re.I)
                if m:
                    scan_include_file(_path_from_include(m.group(1), p.parent), (*stack, p))
                continue
            sm = re.match(r"^\.subckt\s+(\S+)(?:\s+(.*))?$", item.text, re.I)
            if sm:
                current = Subckt(sm.group(1), _subckt_ports(sm.group(2) or ""), [], str(p), item.number)
                subckts[current.name.lower()] = current
                continue
            if re.match(r"^\.ends(?:\s+\S+)?\s*$", item.text, re.I):
                current = None
                continue
            if current:
                current.body.append(item)

    def include_directive(line: LogicalLine, owner: Path) -> None:
        match = re.match(r"^\.(?:include|inc)\s+(.+?)\s*$", line.text, re.I)
        if not match:
            diag(owner, line, line.text, "无法解析 .include 文件路径")
            return
        token = os.path.expandvars(match.group(1).strip().strip("\"'"))
        candidate = Path(token)
        candidates = [candidate] if candidate.is_absolute() else [owner.parent / candidate, *(d / candidate for d in search_dirs)]
        included = next((p.resolve() for p in candidates if p.is_file()), candidates[0].resolve())
        scan_include_file(included)

    for line in top_lines:
        text = line.text
        low = text.lower()
        if text.startswith("*") or text.startswith("$"):
            continue
        if low == ".control":
            if in_control:
                diag(source, line, text, "重复的 .control")
            in_control = True
            continue
        if low == ".endc":
            if not in_control:
                diag(source, line, text, ".endc 没有对应的 .control")
            in_control = False
            continue
        if in_control:
            command = text.split(None, 1)[0].lower()
            if command == "quit":
                continue
            if command in {"set", "save", "tran", "wrdata", "meas", ".meas", ".measure", "let", "echo"}:
                control_lines.append(line)
                control_commands.append(text)
            else:
                diag(source, line, text, f"暂不支持 .control 命令 {command!r}")
            continue
        if low.startswith(".include") or low.startswith(".inc "):
            include_directive(line, source)
            continue
        sm = re.match(r"^\.subckt\s+(\S+)(?:\s+(.*))?$", text, re.I)
        if sm:
            if in_subckt:
                diag(source, line, text, "不支持嵌套 .subckt 定义")
            else:
                in_subckt = Subckt(sm.group(1), _subckt_ports(sm.group(2) or ""), [], str(source), line.number)
                subckts[in_subckt.name.lower()] = in_subckt
            continue
        if re.match(r"^\.ends(?:\s+\S+)?\s*$", text, re.I):
            if not in_subckt:
                diag(source, line, text, ".ends 没有对应的 .subckt")
            in_subckt = None
            continue
        if in_subckt:
            in_subckt.body.append(line)
            continue
        if low.startswith(".options"):
            top_options.append(text.partition(" ")[2].strip())
        elif low.startswith(".ic"):
            initial_conditions.append(text)
        elif low.startswith(".meas") or low.startswith(".measure"):
            measures.append(text)
        elif low.startswith(".model") or low.startswith(".param") or low.startswith(".temp") or low.startswith(".lib ") or low.startswith(".end ") or low == ".end":
            continue
        elif low.startswith(".tran") or low.startswith(".ac") or low.startswith(".op"):
            control_lines.append(line)
        elif text.startswith("."):
            diag(source, line, text, f"不支持的 SPICE 指令 {text.split()[0]}")
        else:
            top_level_records.append(line)
    if in_control:
        diag(source, LogicalLine(len(source_lines), ".control"), ".control", "缺少 .endc")
    if in_subckt:
        diag(source, LogicalLine(in_subckt.line, f".subckt {in_subckt.name}"),
             f".subckt {in_subckt.name}", "缺少对应的 .ends")

    # The listed source deck uses subcircuits from cells.lib. Load their definitions
    # before expanding any X instance; original include directives remain untouched.
    flat: list[dict[str, Any]] = []
    x_count = 0
    top_x_count = 0
    device_name_set: set[str] = set()
    inductor_names: set[str] = set()
    coupling_records: list[dict[str, Any]] = []

    def unique_name(name: str, owner: str, item: LogicalLine) -> str:
        if name.lower() not in device_name_set:
            device_name_set.add(name.lower())
            return name
        diag(Path(owner), item, item.text,
             f"展開後器件名 {name!r} 重复；为避免改变原始 SPICE 语义，拒绝自动改名")
        return name

    def parse_element(item: LogicalLine, owner: str, node_map: dict[str, str],
                      path_stack: tuple[str, ...], instance_path: tuple[str, ...],
                      local_inductors: dict[str, str]) -> None:
        nonlocal x_count
        text = item.text
        toks = text.split()
        if not toks:
            return
        name = toks[0]
        letter = name[0].upper()

        def node(n: str) -> str:
            if n == "0":
                return "0"
            return node_map.get(n.lower(), f"{'.'.join(instance_path)}:{n}" if instance_path else n)

        if letter == "X":
            nonlocal top_x_count
            model_idx = next((i for i in range(len(toks) - 1, 0, -1)
                              if toks[i].lower() in subckts), None)
            if model_idx is None:
                diag(Path(owner), item, text, f"X 實例找不到對應的 .subckt 定義: {name}")
                return
            sub = subckts[toks[model_idx].lower()]
            trailing = toks[model_idx + 1:]
            if any("=" not in token for token in trailing):
                diag(Path(owner), item, text, f"X 实例 {name} 在子电路名后含未支持的尾缀 {trailing}")
                return
            actual_nodes = toks[1:model_idx]
            if len(actual_nodes) != len(sub.ports):
                diag(Path(owner), item, text,
                     f"X 實例 {name} 連接 {len(actual_nodes)} 個節點，但 .subckt {sub.name} 定義 {len(sub.ports)} 個端口")
                return
            if sub.name.lower() in path_stack:
                diag(Path(sub.path), LogicalLine(sub.line, text), text,
                     f"遞迴子電路循環: {' -> '.join((*path_stack, sub.name))}")
                return
            x_count += 1
            if not instance_path:
                top_x_count += 1
            actual = {port.lower(): node(n) for port, n in zip(sub.ports, actual_nodes)}
            child_path = (*instance_path, name)
            child_local_l: dict[str, str] = {}
            for child in sub.body:
                ct = child.text.split()
                if ct and ct[0][0].upper() == "L":
                    child_local_l[ct[0].lower()] = f"{ct[0]}__{'_'.join(child_path)}"
            for child in sub.body:
                parse_element(child, sub.path, actual, (*path_stack, sub.name), child_path, child_local_l)
            return

        pin_names: list[str]
        mapped_nodes: list[str]
        params: dict[str, str] = {}
        model_ref: dict[str, str] | None = None
        source_expr: str | None = None
        spice_name = name if not instance_path else f"{name}__{'_'.join(instance_path)}"
        spice_name = unique_name(spice_name, owner, item)
        if letter == "M":
            if len(toks) < 6:
                diag(Path(owner), item, text, "M 行要求 name D G S B model，至少 6 个字段")
                return
            pin_names = ["D", "G", "S", "B"]
            mapped_nodes = [node(n) for n in toks[1:5]]
            model = toks[5]
            info = registry.find_model(model)
            if not info:
                diag(Path(owner), item, text, f"MOS 模型 {model!r} 未在已注册模型库中找到")
                return
            model_ref = {"library_id": info[0].id, "model": model}
            params = _params(toks[6:])
        elif letter in "RCL":
            if len(toks) < 4:
                diag(Path(owner), item, text, f"{letter} 行要求 name node1 node2 value")
                return
            pin_names = ["1", "2"]
            mapped_nodes = [node(toks[1]), node(toks[2])]
            params = {({"R": "r", "C": "c", "L": "l"}[letter]): toks[3]}
            if letter == "L":
                inductor_names.add(spice_name.lower())
        elif letter == "E":
            if len(toks) < 6:
                diag(Path(owner), item, text, "E 行要求 name out+ out- ctrl+ ctrl- gain")
                return
            pin_names = ["out_p", "out_n", "ctrl_p", "ctrl_n"]
            mapped_nodes = [node(n) for n in toks[1:5]]
            params = {"gain": toks[5]}
        elif letter in "VI":
            try:
                nodes, source_expr = _source(text, name)
            except ValueError as e:
                diag(Path(owner), item, text, str(e))
                return
            pin_names = ["p", "n"]
            mapped_nodes = [node(n) for n in nodes]
            params = {"waveform": "raw", "source_expr": source_expr}
        elif letter == "K":
            if len(toks) < 4:
                diag(Path(owner), item, text, "K 互感行要求 name L1 L2 coefficient")
                return
            l1 = local_inductors.get(toks[1].lower(), toks[1])
            l2 = local_inductors.get(toks[2].lower(), toks[2])
            coupling_records.append({"name": spice_name, "l1": l1, "l2": l2,
                                    "coefficient": toks[3], "file": owner, "line": item.number})
            pin_names = []
            mapped_nodes = []
            params = {"l1": l1, "l2": l2, "k": toks[3]}
        else:
            diag(Path(owner), item, text,
                 f"不支持的器件前缀 {letter!r}；支持 M/R/C/L/V/I/E/K/X，未跳过该语句")
            return

        flat.append({"name": spice_name, "letter": letter, "pins": pin_names,
                     "nodes": mapped_nodes, "params": params, "model": model_ref,
                     "source_expr": source_expr, "raw_spice": text,
                     "origin_file": owner, "origin_line": item.number,
                     "hierarchy": list(instance_path)})

    for item in top_level_records:
        toks = item.text.split()
        if toks and toks[0][0].upper() == "L":
            inductor_names.add(toks[0].lower())
    top_local_l = {item.text.split()[0].lower(): item.text.split()[0]
                   for item in top_level_records if item.text.split() and item.text.split()[0][0].upper() == "L"}
    for item in top_level_records:
        parse_element(item, str(source), {}, (), (), top_local_l)

    for coupling in coupling_records:
        if coupling["l1"].lower() not in inductor_names or coupling["l2"].lower() not in inductor_names:
            diagnostics.append({"file": coupling["file"], "line": coupling["line"],
                                "statement": coupling["name"],
                                "message": f"K 互感引用的电感不存在: {coupling['l1']} / {coupling['l2']}"})

    if diagnostics:
        raise DeckImportError(diagnostics)

    cols = 18
    devices: list[Device] = []
    expanded_k = 0
    for index, item in enumerate(flat):
        letter = item["letter"]
        dtype = {"M": ("NMOS" if item["model"] and
                        registry.find_model(item["model"]["model"])[1]["type"] == "nmos" else "PMOS"),
                 "R": "R", "C": "C", "L": "L", "V": "V", "I": "I", "E": "E", "K": "K"}[letter]
        model = ModelRef(**item["model"]) if item["model"] else None
        spice_nodes = dict(zip(item["pins"], item["nodes"]))
        params = dict(item["params"])
        if letter in "VI":
            params.pop("source_expr", None)
        devices.append(Device(
            id=new_id("dev"), type=dtype, name=item["name"], params=params, model=model,
            layout=Layout(x=120.0 + (index % cols) * 150.0, y=120.0 + (index // cols) * 100.0),
            locked=True, comment=f"Imported from {Path(item['origin_file']).name}:{item['origin_line']}",
            spice_nodes=spice_nodes, source_expr=item["source_expr"], raw_spice=item["raw_spice"],
        ))
        if letter == "K":
            expanded_k += 1

    wrdata_vectors: list[str] = []
    tran_args: list[str] = []
    settings = SimSettings(extra_options=" ".join(top_options) if top_options else "")
    for line in control_lines:
        text = line.text
        words = text.split()
        command = words[0].lower() if words else ""
        if command == "tran" or command == ".tran":
            tran_args = words[1:]
        elif command == "wrdata" and len(words) >= 3:
            wrdata_vectors = words[2:]
        elif command in ("meas", ".meas", ".measure"):
            measures.append(text)
    if tran_args:
        settings.analysis = "tran"
        if len(tran_args) >= 2:
            settings.tran_step, settings.tran_stop = tran_args[0], tran_args[1]
        if len(tran_args) >= 3:
            settings.tran_start = tran_args[2]
    settings.measures = measures

    source_hash = hashlib.sha256(raw_bytes).hexdigest()
    doc_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    meta = {
        "source_path": str(source), "source_sha256": source_hash,
        "raw_spice_sha256": doc_hash,
        "source_lines": len(source_lines), "source_bytes": len(raw_bytes),
        "includes": includes, "subckt_definitions": len(subckts),
        "top_level_elements": len(top_level_records), "top_level_x_instances": top_x_count,
        "expanded_x_instances": x_count, "expanded_elements": len(devices),
        "mutual_couplings": expanded_k, "wrdata_vectors": wrdata_vectors,
        "control": control_commands,
        "initial_conditions": initial_conditions,
        "complete": True,
    }
    doc = CircuitDoc(name=project_name, devices=devices, sim=settings,
                     raw_spice=raw_text, raw_spice_sha256=doc_hash,
                     spice_import=meta, notes=f"Lossless SPICE import: {source}")
    return ParsedDeck(doc=doc, source_path=str(source), source_sha256=source_hash,
                      source_lines=len(source_lines), includes=includes,
                      top_level_elements=len(top_level_records), expanded_elements=len(devices),
                      subckts=len(subckts), x_instances=x_count, mutual_couplings=expanded_k)
