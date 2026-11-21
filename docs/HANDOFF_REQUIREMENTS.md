# ic_plato 需求交接规格（供旗舰模型重构）

> 本文是从多轮开发对话中回收的完整需求。它描述“应该是什么”，不是“当前已经完成”。
> 当前实现状态见 `ARCHITECTURE_V2.md`、`KNOWN_ISSUES.md`、`PAPER_SIM_MATRIX.md`。

## 0. 产品定位

ic_plato 是“AI 可操作的晶体管级电路设计 IDE”：

- 人类在桌面 Qt 画布编辑原理图；
- AI 通过本机 HTTP API 完成与鼠标/键盘等价的操作；
- 人类与 AI 共用同一份 `CircuitDoc`、同一套 ops、同一套仿真和结果；
- 不是“给 AI 看的只读报告”，而是 AI 能直接设计、检查、仿真、测量、显示结果的 harness。

## 1. 不可破坏的约束

1. **同一份数据源**：桌面和 API 不能各自维护一套电路。
2. **所有落盘写操作必须带 `project_id` 和 `base_version`**，不能在切换活动工程时打错项目。
3. **AI 修改默认受审阅策略控制**；全局“完全信任 AI”是显式高风险开关。
4. **不替用户决定拓扑**：PLL、PAM3/PAM4、三模式复用、自适应校准由设计者决定，软件只提供测量/仿真能力。
5. **不把论文历史数值写成固定输出**；旧数值只作回归基准。
6. **保留历史工程、runs、revisions、results**；迁移必须可回滚。
7. **失败要可诊断**：参数非法要指字段；未锁定/未收敛/缺引擎不得返回伪指标。
8. **后台仿真不抢焦点**；只有显式 UI show 才打开窗口。

## 2. 画布与编辑器

### 2.1 移动/连线

- 拖动器件、导线、线束、自由标签时预览坐标与落盘坐标一致。
- 接在选中器件引脚上的导线由 `move_device` remap，不能再先独立平移一次。
- 不允许斜线；新增/移动导线必须正交化。
- 导线不能穿过或终止在器件本体；端点误差内吸附到最近引脚。
- 空导线/重复导线/断线/矩形幻线都必须有回归测试。
- 器件完整外沿（含引脚/腿）之间至少保留一个网格间距；默认 `DEVICE_GAP=10px`。
- 旧工程已有重叠器件允许“只往外挪”逐步拆开，不能因仍重叠而完全锁死。
- 阵列 X/Y pitch 必须 ≥ 器件对应外沿 + `DEVICE_GAP`；创建和更新都校验。

### 2.2 标签与线束

- BLOCK 引脚灰字与 net 蓝字不能重叠；端口展开/折叠分别布局。
- 网络高亮圈必须在引脚中心，随缩放/平移同步；不能在已 transform 的 painter 里再 `to_screen`。
- 线束是视觉归并，不是电气节点；成员独立。
- 自动/历史遗留的未连接线束必须有来源 `origin` 和清理入口；不能静默删除。
- 展开的单端口不应自动生成线束。

### 2.3 交互

- 双击 BLOCK 进入 source project（不是默认符号编辑）。
- 符号编辑：右键/菜单或 `Shift+E`。
- 工程结构使用思维导图卡片，不用列表树。
- 默认只展开一层；单节点 +/−；全部展开/收起；双击卡片进入工程；可复制节点并粘贴 BLOCK。
- 工程按钮应体现层级，并有独立“最近打开”，只显示最近 5–8 项。

## 3. 保存 / Check and Save

- 每次修改自动保存为草稿，保证不丢。
- “保存草稿”不改变 checked 状态。
- `Check and Save`：
  - 做 ERC/网表诊断；
  - 零 error 才标记 checked；
  - 记录 `checked_version/checked_hash/checked_at`；
  - 失败保留错误。
- 状态：
  - 本工程 `version != checked_version`：红色感叹号；
  - 自身 checked 但子封装有未 checked：蓝色感叹号；
  - 全部 checked：无标记。
- 旧工程迁移后默认未 checked，不能伪造 checked。
- API 必须有 check/status，并和桌面一致。

## 4. Worktree

- 每个工程可有多个 Worktree，每个保存**完整独立 CircuitDoc**，不是 diff。
- 有 `active_worktree_id`；只有 active Worktree 作为该工程的封装源。
- 其他 Worktree 作为草稿/尝试版本保留。
- 切换：
  - 引脚名/数量/位置完全一致：直接切换；
  - 有变化：确认后切换，并走“重新封装引脚变迁”。
- 封装模块记录 `source_project_id/source_worktree_id/source_version/source_hash`。
- Worktree 的 check 状态属于 Worktree，不是整个工程一份。
- 旧工程首次打开自动获得 `main` Worktree，不改原电路内容。

## 5. 封装与层次

### 5.1 封装源

- 封装模块必须记录源工程、源 Worktree、版本、电气哈希、checked 版本。
- 旧模块无 source 信息：按模块名/工程名只读匹配迁移；不能猜测覆盖。
- 双击 BLOCK 打开源工程/源 Worktree；无 source 时明确提示，不静默失败。

### 5.2 重新封装

- 引脚集合对比：同名、增加、删除、位置/侧别变化。
- 引脚变化未确认：返回 `pin_change_confirmation`，不能直接覆盖。
- 确认后：
  - 同名引脚继承原坐标和原 net 连接；
  - 新增引脚默认悬空；
  - 删除/改名引脚保留旧端点悬空；
  - 所有引用该模块的父工程标记未 check；
  - 父工程检查时：悬空 pin 本身不算 error；只有旧 net 仅剩一个非 pin 端点才报 error。
- 可选择保留现有符号或自动生成符号。

### 5.3 工程层次树

- 节点代表封装工程；显示：
  - 实例数；
  - active Worktree/version；
  - 红/蓝 check 状态；
  - 父子调用。
- 默认展开一层；支持全部展开/收起；动画应逐节点平滑。
- 双击节点进入工程；复制节点后可粘贴 BLOCK。
- 没有 source_project 的旧模块显示为孤立节点，并说明原因。

## 6. 仿真 / 结果 / 论文测量

### 6.1 基础

- 自定义向量、`.meas`、`.control`、快照保留。
- 批量分析 × 工艺角；支持矩阵：尺寸/偏置/电压/温度/DAC 码。
- 每任务线程配额、并发上限、`tran_max_step`、前置 `pre_control`；快照记录实际设置。
- 运行状态统一：queued/running/done/failed/cancelled/incomplete；running 不能显示 failed。
- 取消保留 cancelled；超时保留原因和已有输出。

### 6.2 结果

- 稳定 result_id：原生 run / 派生 res / CSV。
- 结果注册表持久化；project 作用域。
- 波形窗口按需读取，不默认搬全量 JSON。
- PNG 眼图导出。

### 6.3 NRZ 眼图

- 参考标签眼高：`min(ref=1)-max(ref=0)`；
- 几何眼高单独保留；
- 支持参考原点、起始位、有效数、极性、门限、固定相位；
- 固定/最佳相位分列；
- 对齐诊断报告 shift/invert，不能每个相位重新对齐掩盖误码；
- 扫相位共用有效样本、排除窗口外点；
- API/桌面/PNG 使用同一窗口和口径。

**P0 回归（只作软件回归，不作新设计结论）**：

```text
proj_90ab7486 / run_2ce5e22068 / pad_diff / 28Gb/s PRBS7
TX fixed eye ≈ 647.589 mV, 127/127
RX fixed eye ≈ 386.346 mV, 127/127
RX swing ≈ 745 mV
```

### 6.4 PAM / DAC / PLL / Pnoise

- PAM3/PAM4：
  - 参考符号、映射、门限、码率/符号率；
  - 逐眼高度/宽度、差分摆幅、电平统计；
  - RLM 必须明确口径，区分名义间距/稳态电平/参考分组。
- DAC：
  - 逐码 DNL/INL（endpoint/fit）、单调性、失码；
  - 静态 V/I 与增量阻抗；
  - 真实闭环记录，不能直接写最终码。
- PLL：
  - 锁定判据：频率/相位误差持续满足门槛；
  - Kvco、VCTRL、基波/三次、摆幅/共模、功耗；
  - 锁定后整参考周期测 ±100 MHz 杂散；
  - 未锁定不得返回锁定后指标。
- Pnoise：
  - 必须 PSS/Pnoise 或外部注册曲线；
  - 普通 .noise、无噪声 FFT、注入抖动不能冒充；
  - 积分上下限、单双边、载波、FoM 明确。

### 6.5 S 参数

- 现有仅匹配 Sdd21 单向后处理；明确无反射回灌。
- 单端/混合模 S11/S22、双向反射需要端口验证的外部模型。
- T-coil 前后、端口顺序、参考阻抗都要记录。

### 6.6 论文状态

- `verified`：有自动回归；
- `available_unverified`：有入口缺 DUT/实测；
- `not_implemented` / `needs_external_engine`：不能估算冒充；
- 详见 `PAPER_SIM_MATRIX.md`。

## 7. AI API / Harness

- `GET /api/actions`：所有动作的 id/category/transport/requires/permission/example。
- `GET /api/ai/help`：分层主题，含真实请求/响应示例。
- `POST /api/ui/command`：选择/缩放/工具/保存/撤销/打开分析等 Qt 主线程命令。
- `GET /api/ui/state`：当前 project/zoom/tool/selection/highlight。
- `POST /api/ui/show`：结果在桌面实际打开；`GET /api/ui/views/{id}` 返回 shown/failed。
- 独立 uvicorn 没有 Qt handler 时明确 `desktop_not_attached`。
- 全局 AI 控制台独立于工程；完全信任 AI 全局持久化，默认关闭。
- 桌面和 API 必须共用同一 ops/结果/测量实现。

## 8. 非目标

- 不重写 SPICE 求解器；
- 不自研 PSS/Pnoise/PEX/EM/DRC/LVS；
- 不替用户决定 PLL/PAM/自适应校准拓扑；
- 不承诺“所有像素级鼠标动作”；提供语义等价命令。
