"""论文仿真能力矩阵：明确已验证 / 可用未验证 / 需外部引擎。"""
from __future__ import annotations

from typing import Any

CAPABILITIES: list[dict[str, Any]] = [
    {"id": "reference_eye", "area": "NRZ eye", "status": "verified",
     "engines": ["python_postproc"], "api": "/api/results/{id}/eye?reference=true",
     "paper": ["毕业论文 §4.2–4.4", "比赛论文 §5.2–5.4"],
     "note": "参考位眼高与几何眼图分开；TX/RX 旧口径回归 647.589/386.346 mV，127/127。"},
    {"id": "geometry_eye", "area": "NRZ eye", "status": "verified",
     "engines": ["python_postproc"], "api": "/api/results/{id}/eye",
     "paper": ["毕业论文 §4.2–4.4"], "note": "min(高电平)-max(低电平)，不用于替代参考眼高。"},
    {"id": "matched_sdd21", "area": "Channel", "status": "verified",
     "engines": ["python_fft", "touchstone"], "api": "/api/channel/sdd21",
     "paper": ["毕业论文 §4.5", "比赛论文 §5.3–5.6"],
     "note": "单向匹配后处理，无反射回灌；保留文件哈希、端口对和延迟。"},
    {"id": "recipe_eye", "area": "Recipe", "status": "verified",
     "engines": ["python_postproc"], "api": "/api/recipes/{name}/run",
     "paper": ["毕业论文 §4.2–4.4", "比赛论文 §5.2–5.4"],
     "note": "绑定项目/结果/版本/电气哈希/参数；P0 眼图配方已验证。"},
    {"id": "desktop_show", "area": "UI", "status": "verified",
     "engines": ["qt"], "api": "/api/ui/show",
     "paper": ["交付流程"], "note": "异步 queued/shown/failed，读回实际信号和参数。"},
    {"id": "batch_pvt", "area": "Sweep", "status": "available_unverified",
     "engines": ["ngspice", "python_threads"], "api": "/api/sim/batch",
     "paper": ["比赛论文 §7.2", "§7.4"],
     "note": "分析×工艺角批跑已有；尺寸/偏置/DAC 码/温度矩阵需按 DUT 配配方。"},
    {"id": "pam3_pam4", "area": "Modulation", "status": "available_unverified",
     "engines": ["python_postproc"], "api": "/api/measure/pam",
     "paper": ["毕业论文 §2.4–2.5、§4.4", "比赛论文 §5.1、§5.3–5.4、§7.1–7.2"],
     "note": "测量引擎已就绪；缺 PAM3/PAM4 DUT 波形/符号映射，不能用 NRZ 眼高冒充。"},
    {"id": "dac_impedance", "area": "DAC / impedance", "status": "available_unverified",
     "engines": ["python_postproc"], "api": "/api/measure/dac",
     "paper": ["比赛论文 §5.5"],
     "note": "DNL/INL/阻抗/闭环汇总引擎已就绪；缺逐码 V/I 与真实闭环记录。"},
    {"id": "mixed_mode_ports", "area": "S-parameter", "status": "needs_external_engine",
     "engines": ["spice_ac", "touchstone"], "api": None,
     "paper": ["毕业论文 §4.5、§5.4", "比赛论文 §5.5–5.6"],
     "note": "现有只接入匹配 Sdd21；单端/混合模 S11/S22、双向反射需端口验证的外部模型。"},
    {"id": "pll_transient", "area": "PLL", "status": "available_unverified",
     "engines": ["python_postproc", "ngspice"], "api": "/api/measure/pll",
     "paper": ["比赛论文 §5.7、§7.3"],
     "note": "锁定/杂散/谐波分析已就绪；缺实际 PLL 拓扑和长瞬态；未锁定不报锁定后指标。"},
    {"id": "pnoise", "area": "Phase noise", "status": "available_unverified",
     "engines": ["external_pss_pnoise", "python_integration"], "api": "/api/measure/pnoise",
     "paper": ["比赛论文 §5.7、§7.3"],
     "note": "外部 PSS/Pnoise 曲线积分/FoM 已就绪；仍需 Spectre 等求解器产生曲线；普通 .noise/FFT 不能替代。"},
    {"id": "postlayout", "area": "Post-layout", "status": "needs_external_engine",
     "engines": ["pex", "em", "drc_lvs"], "api": None,
     "paper": ["毕业论文 §4.6、§5.5", "比赛论文 §6–§7"],
     "note": "PEX/EM/DRC/LVS/天线交外部工具；缺 PDK/版图时明确标注。"},
]


def matrix() -> dict[str, Any]:
    counts: dict[str, int] = {}
    for c in CAPABILITIES:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    return {"format": "ic_plato.capabilities/1", "counts": counts,
            "hint": "verified 有自动回归；available_unverified 有入口但缺 DUT 验证；"
                    "not_implemented / needs_external_engine 不得用估算值代替。",
            "items": CAPABILITIES}
