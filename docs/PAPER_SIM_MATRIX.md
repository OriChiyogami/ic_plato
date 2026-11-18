# 论文项目 → 配方 → 求解器 → 验证状态

本表是论文/比赛 PPT 的仿真边界。`verified` 有自动回归；`available_unverified` 有入口但缺 DUT/实测；
`not_implemented` / `needs_external_engine` 不允许用估算值或 NRZ 指标冒充。

| 论文目标 | 配方/API | 求解器/后处理 | 状态 | 证据/边界 |
|---|---|---|---|---|
| 毕业论文 §4.2–4.4 / 比赛 §5.2–5.4 NRZ 眼 | `/api/recipes/{name}` 的 `reference_eye` | Python postproc | **verified** | TX/RX 647.589/386.346 mV，127/127（旧口径） |
| 几何眼图（不依赖参考位） | `/api/results/{id}/eye` | Python postproc | **verified** | 与参考眼高分开报告 |
| 自定义向量/.meas/保存脚本 | `/api/ai/simulate/custom` | ngspice-47 | **verified**（已有入口） | 波形/measures 保留 |
| 3in 匹配 Sdd21 | `/api/channel/sdd21` | Python FFT + Touchstone | **verified** | 单向匹配，无反射回灌；哈希/延迟保留 |
| 批量分析×工艺角 | `/api/sim/batch` | ngspice + threads | **available_unverified** | 入口/并发/状态已有；需 DUT 矩阵实测 |
| PAM-3/PAM-4 三模式 | `/api/measure/pam` / recipe `pam_eye` | Python postproc | **available_unverified** | 测量引擎已就绪；需 DUT 波形/符号映射 |
| DAC 逐码/INL/DNL/阻抗 | `/api/measure/dac` / `impedance` | Python postproc | **available_unverified** | DNL/INL/阻抗引擎已就绪；需逐码 V/I/闭环记录 |
| 单端/混合模 S11/S22 | 待接多端口 AC | 外部 SPICE/EM | **needs_external_engine** | 现有仅 Sdd21 单向 |
| PLL 锁定/Kvco/杂散 | `/api/measure/pll` / recipe `pll_transient` | ngspice 长瞬态 + Python | **available_unverified** | 锁定/杂散/谐波引擎已就绪；需实际 PLL 和长瞬态 |
| PSS/Pnoise 相噪 | `/api/measure/pnoise` + 外部结果 | Spectre PSS/Pnoise | **available_unverified** | 外部曲线积分已就绪；求解器仍需外部 |
| PEX/EM/DRC/LVS/天线 | 待接网表/报告 | 外部工具 | **needs_external_engine** | 缺 PDK/版图/提取数据必须标注 |

## P0 配方示例

```json
{
  "title": "P0 NRZ reference eye",
  "kind": "reference_eye",
  "checks": [
    {
      "name": "tx", "result_id": "run_2ce5e22068", "signal": "pad_diff",
      "kind": "reference_eye",
      "params": {"ui": "35.714285714285715p", "start": "1n",
                 "reference_index": 96, "valid_bits": 127,
                 "sample_phase_ui": 143.62}
    },
    {
      "name": "rx", "result_id": "run_2ce5e22068_RX_3in_FFE_ON",
      "signal": "RX diff | 3in Sdd21 | FFE ON",
      "kind": "reference_eye",
      "params": {"ui": "35.714285714285715p", "start": "0",
                 "reference_index": 96, "valid_bits": 127,
                 "sample_phase_ui": 0.5}
    }
  ]
}
```

## 状态说明

- `reference_eye` 的眼高是 `min(ref=1 sampling)-max(ref=0 sampling)`；`threshold` 只参与
  `matched_bits`，不会先把错误样本按电压判决分到另一组。
- `geometry_eye` 是传统几何眼高，不能替代 reference eye。
- 旧论文值只是验收回归，**不写死为 API 输出**；新 DUT 必须重新测。
- 未锁定/未收敛/缺引擎时返回错误或矩阵状态，不返回“看起来合理”的假指标。
