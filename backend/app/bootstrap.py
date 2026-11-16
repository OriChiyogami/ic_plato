"""一次性初始化：注册工程自带的模型库与单元库，并写入库描述文件。

库的"性质"在这里显式标注，避免把预测性模型当成真实代工厂 PDK：
  predictive28.lib  -> predictive_model（非 foundry PDK，不可签核）
  cells_28nm.lib    -> user_model（自建 .subckt 单元封装，不是工艺模型）
"""
from __future__ import annotations

import json
from pathlib import Path

from .library import LibraryRegistry

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    reg = LibraryRegistry(ROOT / "libraries")

    p28 = reg.register(
        "libraries/predictive28.lib",
        nature="predictive_model",
        name="predictive28",
        nature_note="28nm HPC 预测性 BSIM4（level=54）模型，由解析式标定得到，非 TSMC/GF 等代工厂 PDK，不可用于签核",
        source_note="源自现有 SerDes 复现工程的 02_设计库/process/predictive28.lib（副本）",
    )
    desc = reg.read_descriptor(p28.id)
    desc["name"] = "predictive28 (28nm HPC, predictive)"
    desc["nature"] = "predictive_model"
    desc["nature_note"] = p28.nature_note
    desc["corner_note"] = "工艺角通过切换 .include 的模型文件实现，模型名在三个角中保持一致"
    desc["corners"] = [
        {"name": "tt", "include": "predictive28.lib", "section": None,
         "note": "typical，VTH0 标定值"},
        {"name": "ff", "include": "predictive28_ff.lib", "section": None,
         "note": "fast-fast，VTH 下移"},
        {"name": "ss", "include": "predictive28_ss.lib", "section": None,
         "note": "slow-slow，VTH 上移"},
    ]
    # 只保留 nmos/pmos 的 .model 条目；补充更友好的显示名
    pretty = {
        "nch28": "NMOS nch28 (core)", "pch28": "PMOS pch28 (core)",
        "nch28_lvt": "NMOS nch28_lvt (low-Vt)", "pch28_lvt": "PMOS pch28_lvt (low-Vt)",
        "nch28_hvt": "NMOS nch28_hvt (high-Vt)", "pch28_hvt": "PMOS pch28_hvt (high-Vt)",
        "nch28_io": "NMOS nch28_io (thick ox, 1.8V)", "pch28_io": "PMOS pch28_io (thick ox, 1.8V)",
    }
    for e in desc["devices"]:
        e["display"] = pretty.get(e["model"], e.get("display", e["model"]))
        if e["model"] in ("nch28_io", "pch28_io"):
            e["params"] = {"w": "2u", "l": "150n"}
    reg.write_descriptor(p28.id, desc)

    cells = reg.register(
        "libraries/cells_28nm.lib",
        nature="user_model",
        name="cells_28nm",
        nature_note="自建 28nm 数字单元库（.subckt 封装，inv/nand2/nor2/tg/mux2/latch/dff），"
                    "本身不是工艺模型；其晶体管引用 predictive28 的 nch28/pch28",
        source_note="源自现有 SerDes 复现工程的 02_设计库/cells/cells.lib（副本，仅导入用）",
    )
    cdesc = reg.read_descriptor(cells.id)
    cdesc["name"] = "cells_28nm (用户自建单元库)"
    cdesc["corners"] = [{"name": "tt", "include": "cells_28nm.lib", "section": None}]
    cdesc["note"] = "第一版不直接实例化 .subckt；导入时展开为晶体管级（见导入功能）"
    reg.write_descriptor(cells.id, cdesc)

    print("已注册库:")
    for lib in reg.libs.values():
        print(f"  {lib.id:32s} kind={lib.kind:7s} nature={lib.nature:17s} "
              f"models={len(lib.models)} subckts={len(lib.subckts)}")
        print(f"      路径: {lib.path}")


if __name__ == "__main__":
    main()
