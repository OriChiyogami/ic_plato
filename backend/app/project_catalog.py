"""Project membership and archive state, separate from circuit revisions."""
from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable

from .store import _atomic_write

UNFILED = "unfiled"
FORMAT = "ic_plato.workspace/1"


class ProjectCatalog:
    def __init__(self, root: Path, circuits: Callable[[], list[dict[str, Any]]], lock) -> None:
        self.path = root / "workspace.json"
        self._circuits = circuits
        self._lock = lock

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"format": FORMAT, "projects": {}, "circuits": {}}
        if data.get("format") != FORMAT:
            raise ValueError(f"不支持的项目目录索引版本：{self.path}")
        return data

    @contextmanager
    def _edit(self):
        with self._lock:
            data = self._read()
            yield data
            _atomic_write(self.path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    @staticmethod
    def _project(data, group_id):
        if group_id not in data["projects"]:
            raise FileNotFoundError(group_id)
        return data["projects"][group_id]

    @staticmethod
    def _check_destination(data, group_id):
        if group_id != UNFILED and ProjectCatalog._project(data, group_id)["archived"]:
            raise ValueError("请先恢复项目再添加电路图")

    def check_destination(self, group_id: str) -> None:
        self._check_destination(self._read(), group_id)

    def tree(self, *, include_archived: bool = False) -> list[dict[str, Any]]:
        data = self._read()
        projects = {gid: {"id": gid, **p, "circuits": []}
                    for gid, p in data["projects"].items() if include_archived or not p["archived"]}
        projects[UNFILED] = {"id": UNFILED, "name": "未归类", "archived": False, "circuits": []}
        for circuit in self._circuits():
            entry = data["circuits"].get(circuit["id"], {})
            gid = entry.get("group_id", UNFILED)
            archived = entry.get("archived", False)
            if gid in projects and (include_archived or not archived):
                projects[gid]["circuits"].append({**circuit, "archived": archived})
        return list(projects.values())

    def create_project(self, name: str) -> dict[str, Any]:
        with self._edit() as data:
            name = self._name(data, name)
            gid = "group_" + uuid.uuid4().hex[:8]
            project = {"name": name, "archived": False}
            data["projects"][gid] = project
        return {"id": gid, **project}

    @staticmethod
    def _name(data, name, exclude=None):
        clean = name.strip()
        if not clean:
            raise ValueError("项目名称不能为空")
        if clean == "未归类" or any(gid != exclude and p["name"].casefold() == clean.casefold()
                                for gid, p in data["projects"].items()):
            raise ValueError(f"项目名“{clean}”已存在")
        return clean

    def update_project(self, group_id: str, *, name: str | None = None,
                       archived: bool | None = None) -> dict[str, Any]:
        with self._edit() as data:
            project = self._project(data, group_id)
            if name is not None:
                project["name"] = self._name(data, name, group_id)
            if archived is not None:
                project["archived"] = archived
        return {"id": group_id, **project}

    def update_circuit(self, circuit_id: str, *, group_id: str | None = None,
                       archived: bool | None = None) -> None:
        with self._edit() as data:
            if not any(p["id"] == circuit_id for p in self._circuits()):
                raise FileNotFoundError(circuit_id)
            if group_id is not None:
                self._check_destination(data, group_id)
            entry = data["circuits"].setdefault(circuit_id, {"group_id": UNFILED, "archived": False})
            if group_id is not None:
                entry["group_id"] = group_id
            if archived is not None:
                entry["archived"] = archived

    def remove_circuit(self, circuit_id: str) -> None:
        with self._lock:
            if circuit_id in self._read()["circuits"]:
                with self._edit() as data:
                    del data["circuits"][circuit_id]

    def delete_project(self, group_id: str) -> None:
        with self._edit() as data:
            self._project(data, group_id)
            del data["projects"][group_id]
            for entry in data["circuits"].values():
                if entry["group_id"] == group_id:
                    entry["group_id"] = UNFILED
