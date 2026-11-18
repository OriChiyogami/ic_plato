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
    {"id": "pam3_pam4", "area": "Modulation", "status": "not_implemented",
     "engines": [], "api": None,
     "paper": ["毕业论文 §2.4–2.5、§4.4", "比赛论文 §5.1、§5.3–5.4、§7.1–7.2"],
     "note": "需要参考符号映射、门限、RLM 和逐眼统计；不能用 NRZ 眼高冒充。"},
    {"id": "dac_impedance", "area": "DAC / impedance", "status": "not_implemented",
     "engines": [], "api": None,
     "paper": ["比赛论文 §5.5"],
     "note": "逐码 DNL/INL、二分闭环、阻抗需专门测试台和收敛日志。"},
    {"id": "mixed_mode_ports", "area": "S-parameter", "status": "needs_external_engine",
     "engines": ["spice_ac", "touchstone"], "api": None,
     "paper": ["毕业论文 §4.5、§5.4", "比赛论文 §5.5–5.6"],
     "note": "现有只接入匹配 Sdd21；单端/混合模 S11/S22、双向反射需端口验证的外部模型。"},
    {"id": "pll_transient", "area": "PLL", "status": "needs_external_engine",
     "engines": ["ngspice"], "api": None,
     "paper": ["比赛论文 §5.7、§7.3"],
     "note": "锁定、Kvco、杂散需要长瞬态/专用配方；未锁定不得报锁定后指标。"},
    {"id": "pnoise", "area": "Phase noise", "status": "needs_external_engine",
     "engines": ["spectre_pss_pnoise"], "api": None,
     "paper": ["比赛论文 §5.7、§7.3"],
     "note": "普通 .noise、无噪声 FFT、注入抖动不能替代 PSS/Pnoise；先做外部结果注册。"},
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
