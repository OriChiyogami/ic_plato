"""工艺库注册、解析与库描述文件（descriptor）。

三类东西必须区分清楚，不允许混为一谈：
  1. `.model` 工艺模型卡      -> kind="model"，可作为 MOS 的 model 引用
  2. `.subckt` 器件封装/单元   -> kind="subckt"，是可实例化的单元，不是工艺模型
  3. 具体电路网表              -> 不是库，不允许注册成库

库文件只读：本模块只解析和引用，永不写回原文件。
实例参数存在 Device.params 里；模型参数留在 .model 卡里，两者分开管理。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

Nature = Literal[
    "predictive_model",   # 预测性/解析模型（非 foundry）
    "equivalent_model",   # 等效/行为级模型
    "foundry_pdk",        # 真实代工厂 PDK（需用户显式声明来源）
    "user_model",         # 自建模型
    "unknown",
]

NATURE_LABEL = {
    "predictive_model": "预测性模型（非代工厂 PDK）",
    "equivalent_model": "等效模型（非代工厂 PDK）",
    "foundry_pdk": "代工厂 PDK",
    "user_model": "用户自建模型",
    "unknown": "性质未声明",
}


def _read_text(p: Path) -> str:
    raw = p.read_bytes()
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _logical_lines(text: str) -> list[str]:
    """合并 SPICE 的 '+' 续行，去掉整行注释。"""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+"):
            if out:
                out[-1] += " " + line[1:].strip()
            continue
        # 行尾注释（不在引号内的 $ 或 ;）
        out.append(line)
    return out


_MODEL_RE = re.compile(r"^\.model\s+(\S+)\s+(\S+)(.*)$", re.I)
_SUBCKT_RE = re.compile(r"^\.subckt\s+(\S+)(.*)$", re.I)
_INCLUDE_RE = re.compile(r"^\.(include|inc|lib)\s+(.+)$", re.I)
_PARAM_RE = re.compile(r"([A-Za-z_][\w]*)\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)")


def parse_lib_file(path: Path) -> dict[str, Any]:
    text = _read_text(path)
    models: list[dict[str, Any]] = []
    subckts: list[dict[str, Any]] = []
    includes: list[str] = []

    in_subckt: str | None = None
    cur_ports: list[str] = []
    cur_body: list[str] = []

    for line in _logical_lines(text):
        m = _INCLUDE_RE.match(line)
        if m and m.group(1).lower() in ("include", "inc"):
            includes.append(m.group(2).strip().strip('"'))

        m = _MODEL_RE.match(line)
        if m:
            name, typ, rest = m.group(1), m.group(2).lower(), m.group(3)
            body = rest.strip()
            if body.startswith("(") and body.endswith(")"):
                body = body[1:-1]
            params = {k.lower(): v.strip('"\'') for k, v in _PARAM_RE.findall(body)}
            models.append({
                "name": name,
                "type": typ,
                "level": params.get("level", ""),
                "params": params,
            })
            continue

        m = _SUBCKT_RE.match(line)
        if m:
            in_subckt = m.group(1)
            cur_ports = m.group(2).split()
            cur_body = []
            continue

        if re.match(r"^\.ends", line, re.I):
            if in_subckt:
                subckts.append({"name": in_subckt, "ports": cur_ports, "body": cur_body})
            in_subckt, cur_ports, cur_body = None, [], []
            continue

        if in_subckt is not None:
            cur_body.append(line)

    kind = "model" if models else ("subckt" if subckts else "unknown")
    return {
        "models": models,
        "subckts": [{k: v for k, v in s.items() if k != "body"} for s in subckts],
        "includes": includes,
        "kind": kind,
        "line_count": len(text.splitlines()),
    }


@dataclass
class Library:
    id: str
    name: str
    path: str
    kind: str
    nature: str
    nature_note: str = ""
    source_note: str = ""
    models: list[dict[str, Any]] = field(default_factory=list)
    subckts: list[dict[str, Any]] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    sha256: str = ""
    descriptor_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        d["nature_label"] = NATURE_LABEL.get(self.nature, self.nature)
        return d

    @property
    def resolved_path(self) -> Path:
        p = Path(self.path)
        if p.is_absolute():
            return p
        return (Path(__file__).resolve().parents[2] / p).resolve()


class LibraryRegistry:
    """registry.json + 每个库一个 *.devlib.json 描述文件。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.file = self.root / "registry.json"
        self.libs: dict[str, Library] = {}
        self.load()

    # ---- 持久化 ----
    def load(self) -> None:
        self.libs = {}
        if not self.file.exists():
            return
        data = json.loads(self.file.read_text(encoding="utf-8"))
        for item in data.get("libraries", []):
            self.libs[item["id"]] = Library(**item)

    def save(self) -> None:
        payload = {"libraries": [
            {k: v for k, v in lib.__dict__.items() if k != "includes"} | {"includes": lib.includes}
            for lib in self.libs.values()
        ]}
        self.file.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---- 注册 ----
    def register(self, path: str | Path, *, nature: str = "unknown", name: str | None = None,
                 nature_note: str = "", source_note: str = "") -> Library:
        p = Path(path)
        if not p.is_absolute():
            p = (Path(__file__).resolve().parents[2] / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"模型文件不存在: {p}")
        parsed = parse_lib_file(p)
        if parsed["kind"] == "unknown":
            raise ValueError(
                f"{p.name} 里没有找到 .model 或 .subckt 定义，看起来不像工艺库/模型文件；"
                "普通电路网表不允许注册为库"
            )
        lib_id = "lib_" + re.sub(r"\W+", "_", p.stem)[:40]
        lib = Library(
            id=lib_id,
            name=name or p.stem,
            path=str(p).replace("\\", "/"),
            kind=parsed["kind"],
            nature=nature,
            nature_note=nature_note or NATURE_LABEL.get(nature, ""),
            source_note=source_note,
            models=parsed["models"],
            subckts=parsed["subckts"],
            includes=parsed["includes"],
            sha256=_sha_file(p),
            descriptor_id=f"desc_{lib_id}",
        )
        self.libs[lib_id] = lib
        self.save()
        if not self._descriptor_path(lib).exists():
            self.write_descriptor(lib_id, self.default_descriptor(lib))
        return lib

    # ---- 描述文件 ----
    def _descriptor_path(self, lib: Library) -> Path:
        return self.root / f"{lib.id}.devlib.json"

    def read_descriptor(self, lib_id: str) -> dict[str, Any]:
        lib = self.libs[lib_id]
        p = self._descriptor_path(lib)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return self.default_descriptor(lib)

    def write_descriptor(self, lib_id: str, desc: dict[str, Any]) -> dict[str, Any]:
        lib = self.libs[lib_id]
        desc["library_id"] = lib_id
        desc.setdefault("nature", lib.nature)
        desc.setdefault("nature_note", lib.nature_note)
        self._descriptor_path(lib).write_text(
            json.dumps(desc, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        return desc

    def default_descriptor(self, lib: Library) -> dict[str, Any]:
        """按库内容自动生成一份可用的库描述（用户可再编辑）。"""
        devices: list[dict[str, Any]] = []
        for m in lib.models:
            if m["type"] not in ("nmos", "pmos"):
                continue
            devices.append({
                "entry_id": m["name"],
                "display": f"{m['type'].upper()} {m['name']}",
                "symbol": "NMOS" if m["type"] == "nmos" else "PMOS",
                "model": m["name"],
                "model_kind": m["type"],
                "params": {"w": "1u", "l": "30n"},
                "note": f"level={m.get('level') or '?'}",
            })
        for s in lib.subckts:
            devices.append({
                "entry_id": s["name"],
                "display": f"SUBCKT {s['name']}",
                "symbol": "SUBCKT",
                "model": s["name"],
                "ports": s["ports"],
                "model_kind": "subckt",
                "params": {},
                "note": f"{len(s['ports'])} 端口",
            })
        return {
            "id": lib.descriptor_id,
            "library_id": lib.id,
            "name": lib.name,
            "nature": lib.nature,
            "nature_note": lib.nature_note,
            "corners": [{"name": "default", "include": Path(lib.path).name, "section": None}],
            "devices": devices,
        }

    # ---- 供仿真使用 ----
    def netlist_include_lines(self, lib_id: str, corner: str | None) -> list[str]:
        lib = self.libs[lib_id]
        desc = self.read_descriptor(lib_id)
        corners = desc.get("corners") or []
        chosen = None
        for c in corners:
            if corner and c.get("name") == corner:
                chosen = c
                break
        if chosen is None and corners:
            chosen = corners[0]
        if chosen is None:
            return [f'.include "{lib.resolved_path.as_posix()}"']
        fname = chosen.get("include") or chosen.get("file") or ""
        cand = (lib.resolved_path.parent / fname)
        if not cand.exists():
            cand = Path(fname)
            if not cand.is_absolute():
                cand = lib.resolved_path.parent / fname
        if not cand.exists():
            raise FileNotFoundError(f"工艺角 {chosen.get('name')} 的文件不存在: {fname}")
        if chosen.get("section"):
            return [f'.lib "{cand.as_posix()}" {chosen["section"]}']
        return [f'.include "{cand.as_posix()}"']

    def corner_names(self, lib_id: str) -> list[str]:
        desc = self.read_descriptor(lib_id)
        return [c.get("name", "?") for c in (desc.get("corners") or [])]

    def entry(self, lib_id: str, model_name: str) -> dict[str, Any] | None:
        desc = self.read_descriptor(lib_id)
        for e in desc.get("devices", []):
            if e.get("model") == model_name:
                return e
        return None

    def find_model(self, model_name: str) -> tuple[Library, dict[str, Any]] | None:
        for lib in self.libs.values():
            for m in lib.models:
                if m["name"].lower() == model_name.lower():
                    return lib, m
        return None
