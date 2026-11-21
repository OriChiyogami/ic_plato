# ic_plato 开发、维护与 Debug 指南

> 这份文档是给后续维护者（包括 AI）看的。每次改功能请同步更新对应小节，并在 `docs/CHANGELOG.md` 记一条用户可见变化。

## 1. 快速启动

源码运行：

```bash
cd D:/ic_plato
python run_desktop.pyw
```

单独起后端（调试 API 更方便）：

```bash
cd D:/ic_plato/backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

临时工程目录（不会污染 `projects/`）：

```bash
ICPLATO_HOME=D:/ic_plato/.build/tmp_proj
```

桌面版启动时会自动拉起内嵌 HTTP 服务，端口默认 `8017`；`/api/health` 可用于检查。

## 2. 目录与入口

| 位置 | 作用 |
|---|---|
| `desktop/app.py` | 主窗口、菜单、工具栏、桌面与工作区/HTTP 的桥接 |
| `desktop/canvas.py` | 原理图画布：选择、拖拽、框选、复制粘贴、画线/线束、探针、右键菜单 |
| `desktop/panels.py` | 右侧检查器：器件/导线/线束/标签属性、诊断列表、工程概览 |
| `desktop/module_ui.py` | 封装对话框、符号编辑器（引脚/图元/自动画框/数组收束） |
| `desktop/array_ui.py` | 阵列规则、线束对话框、束线器分组对话框 |
| `desktop/name_ui.py` | 连续网名 `IN{i}` / `A{char(i)}` 的模板与对话框 |
| `desktop/core.py` | 桌面侧 `Workspace`：工程、库、撤销、仿真调用 |
| `backend/app/main.py` | FastAPI 路由：工程、电路操作、网表、仿真、AI 帮助 |
| `backend/app/ops.py` | **唯一写入口**：所有变更操作、移动重布线、复制粘贴、封装 |
| `backend/app/connectivity.py` | 网表连接性、BUSTAP/Bundle 诊断、标签/线束合并 |
| `backend/app/keepout.py` | 器件排斥区、A* 正交避障、线-线平行排斥 |
| `backend/app/model.py` | CircuitDoc / Device / Wire / Bundle / Label / Probe |
| `backend/app/modules.py` | 模块封装、存取、子模块依赖 |
| `backend/app/netlist.py` | SPICE 网表生成 |
| `backend/app/store.py` | 工程存取、版本/历史、重名迁移、MOS 旧引脚迁移 |
| `backend/app/symbols.py` | 符号几何与引脚坐标（唯一来源） |
| `backend/app/arrays.py` | 阵列命名/参数表达式 |
| `backend/app/sim.py`、`runner.py` | ngspice 仿真执行与结果解析 |
| `backend/tests/` | 后端回归测试 |
| `desktop/tests/` | 桌面/模型回归测试 |

## 3. 每个功能从哪找

### 3.1 选择、框选、拖拽

- 鼠标按下：`desktop/canvas.py::mousePressEvent`
- 开始整体拖拽：`SchematicCanvas._begin_drag`
  - 收集 `_drag_group`（器件）、`_drag_wires`、`_drag_bundles`、`_drag_labels`
- 拖动中：`mouseMoveEvent` 更新 `_drag_delta`
- 松手：`_finish_drag`
  - 先对选中的导线/线束/自由标签发 `update_wire` / `update_bundle` / `update_label`
  - 再对器件发 `move_device`，让未选中的外部导线走自动重布
- 框选：`items_inside` + `mouseReleaseEvent` 的 `_box` 分支
- 复制：`copy_selection`（器件/导线/线束/标签/探针）
- 粘贴：`paste_clipboard` → `backend/app/ops.py::_paste_selection`

> 选择集是 `multi_selection`；框选后直接在任意选中器件/导线上拖动，会整体移动。

### 3.2 移动后拓扑修复 / 自动重布

- 单独拖导线：`_update_wire` 会保留原本贴在引脚/导线上的端点，并把路径避障、补直角；成组拖动时 `preserve_pins=False`，端点和器件一起走。

- 后端入口：`backend/app/ops.py::_move_device`
- 旧/新引脚对照、端点跟随：`_remap_wires`
- 局部吸附悬空端点：`_repair_moved_topology`
- 斜线补直角：`_orthogonalize_wire`
- 移动时器件排斥区检查：`_move_device` 里的 `keepout_rect` / `_rect_overlap` / `_seg_hits`

调试：移动后如果线脱开，先看 `_remap_wires` 是否匹配到旧引脚；再看 `_repair_moved_topology` 的 24 单位半径是否覆盖端点。

### 3.3 排斥区 / 走线

- 器件排斥区：`backend/app/keepout.py::keepout_local`
  - 用全部可见符号图元包围盒；只在“引脚贴边”的方向向内缩一格，所以引脚在排斥区外
  - `inside_keepout` 还额外给引脚 3 单位接线通道
- A*：`route_segment`；整条折线：`route_points`
- 线-线平行排斥：`_parallel_conflict`
  - 只拦平行的同向线段；垂直交叉不拦
- 画布路由：`SchematicCanvas._route_wire`；已有导线/线束作为 `wire_obs` 传入
- 预览：`_preview_wire_points` / `_draw_preview`
- 落线检查：`_finish_wire` 的 `path_hits_keepout` + `path_parallel_conflict`

### 3.4 线束 / BUSTAP

- 图形线束：`Bundle`（`model.py`），仅影响画法，成员是独立网
- BUSTAP：`Device.tap_groups` / `tap_group_pins`
  - `left_groups` / `right_groups` 形如 `Q[1:3]; Q[4:6]; Q[7]`
  - 放置前配置框：`desktop/array_ui.py::TapDialog`
- 线束诊断：`connectivity.py::_bundle_diags`
  - `bundle_width_mismatch`：不同宽度对接
  - `bundle_to_single`：接单线/单器件端口
- 线束从已有端口/标签起画：`canvas._bundle_default_at`；有默认成员时不再弹窗

### 3.5 网名 / 连续命名

- 模板与对话框：`desktop/name_ui.py`
- 画布入口：`canvas.py` 的 `kind == "label"` 分支
- 语法：
  - `IN{i}` → IN0/IN1
  - `IN{i+1}` → IN1/IN2
  - `A{char(i)}` → AA/AB
  - `A{char(65+i)}` → explicit ASCII
- Esc 清空连续模板；`LabelNameDialog.template()` 判断是否带 `{}`

### 3.5.1 网络浏览器 / 引脚网络名

- 网络页签：`desktop/panels.py::NetPanel`
- 高亮入口：`canvas.set_highlight_net` / `_draw_net_highlight`
- 引脚旁网络名：`canvas._draw_pin_nets`（`show_pin_nets` 可由“显示”菜单开关）
- 选网络时只画引脚圈和该 net 的导线，不整体选中器件。

### 3.6 符号编辑 / 自动画框

- `desktop/module_ui.py::SymbolCanvas`
- 自动画框：`auto_frame`（框边在引脚内侧，引脚在框外）
- 收束：`toggle_bundles` + `paint`（只画一个端口，隐藏引脚/引线）
- 平移/缩放：`mousePressEvent`/`mouseMoveEvent`/`wheelEvent`（中键/右键/Alt+左键）

### 3.7 模块封装 / LOST

- 封装：`backend/app/modules.py::package`（只拦 error，warning 允许）
- 保存/读取：`save_module` / `load_module` / `delete_module`
- LOST 诊断：`connectivity.py` 的 `block_lost` / `block_module_missing`
- 重链接：`desktop/app.py::_relink_block` → `op=relink_block`

### 3.8 工程重名与迁移

- `backend/app/store.py::_dedupe_project_names`：启动时把历史重名改成 `name_1`、`name_2`
- `Store.create` / `Store.commit` 都用磁盘工程列表判重
- `_migrate_mos_pins`：MOS 旧引脚 `(0,±40)` → 新折脚 `(20,±40)`，保持旧线不脱开

### 3.9 诊断列表

- 生成：`connectivity.py::build_view`（返回 `CircuitView.diagnostics`）
- 显示：`desktop/panels.py::_overview` 的“检查结果”
- 点击定位：`ClickLabel` → `canvas.focus_diagnostic`
- 不再截断 warning/error；右侧面板可滚动、可调宽

## 4. Debug 流程

### 4.1 复现移动/断线问题

1. 用临时工程复现，避免动用户数据：
   ```bash
   ICPLATO_HOME=D:/ic_plato/.build/repro python run_desktop.pyw
   ```
2. 打开工程后执行移动，检查：
   - `projects/<id>/circuit.json` 的 `wires[].points`
   - 网络/引脚是否仍同 net（检查器或 `/api/ai/circuit`）
3. 如果怀疑路由：单独调用
   ```python
   from app.keepout import route_points, obstacles, path_clear
   from app.connectivity import build_view
   ```
4. 更新 `backend/tests/test_spice_deck.py`，把复现缩成 1 个测试。

### 4.2 诊断不出现 / 重复

- 检查 `_bundle_diags` 是否在 `build_view` 中被调用；
- 注意 `taps` 为空时不能提前 `return`（曾导致纯 Bundle 诊断被跳过）；
- 检查器只渲染 `CircuitView.diagnostics`，不要在 UI 里自行过滤。

### 4.3 UI 卡顿

- 移动后修复只处理“端点接近旧/新引脚”的导线（`_repair_moved_topology`）；
- A* 只对小范围网格（`route_segment` 的 120 边界）展开；
- 若大工程卡，先确认没有对每条线反复 `build_view`；`view` 有缓存，`_obs_cache` 也缓存器件排斥区。

### 4.4 打包

```bash
python tools/build_exe.py
```

输出 `dist_win/ic_plato/ic_plato.exe`。打包时工程、模型库、模块保留在源码目录，不随 exe 覆盖。
如果发布时报 `PermissionError`，先关闭正在运行的 `ic_plato.exe`。

## 5. 修改约定

- 所有电路改动必须走 `backend/app/ops.py`，不要直接改 `CircuitDoc` 后落盘；
- 引脚坐标只在 `backend/app/symbols.py` 定义，前端从 `/api/symbols` 获取；
- 排斥/避障只在 `backend/app/keepout.py` 实现，桌面与后端共用；
- 新增字段/操作同步更新：
  - `backend/app/help.py` 的 op 说明
  - `backend/tests/test_spice_deck.py`
  - `docs/CHANGELOG.md`
  - 本文档对应小节
- 每次提交前跑：
  ```bash
  python -m py_compile backend/app/*.py desktop/*.py
  cd backend && python -m unittest discover -s tests
  cd .. && python -m unittest discover -s desktop/tests
  ```

## 6. 已知边界

- 移动后局部吸附半径有限；极远距离断开仍需手动接。
- 线-线排斥目前按线段平行方向判断，不区分 net 名称（更保守）。
- BUSTAP 任意分组以成员名/顺序映射，极端跨组重排仍建议用同名成员。
- 图形 Bundle 是画法对象，不直接生成 SPICE 节点；真正的电气分组靠成员同名/BUSTAP。


## 7. AI 端到端结果 / 眼图 / 桌面显示（2026-11-19 新增）

### 7.1 结果 ID

- 原生仿真：`run_xxxxxxxx`，来自 `backend/app/sim.py` 的 `result_for(proj, run_id)`
- 派生结果：`res_xxxxxxxx`，来自 `backend/app/results.py::register_derived`
- 未登记 CSV：直接以文件 stem 作为 result_id（历史结果兼容）
- 元数据：`<project>/results/registry.json`
- 完整波形：`<project>/results/<result_id>.json`，另写 CSV

接口：

- `GET /api/results?project_id=...`
- `GET /api/results/{result_id}?project_id=...`
- `POST /api/results/register`
- `POST /api/channel/sdd21`（Touchstone 匹配 Sdd21）
- `GET /api/results/{result_id}/eye?project_id=...`
- `GET /api/results/{result_id}/window?project_id=...`
- `GET /api/results/{result_id}/eye.png?...`

### 7.2 眼图测量

- 实现：`backend/app/postproc.py::eye_metrics`
- `eye_height = min(高电平采样) - max(低电平采样)`
- `swing = 窗口内 max-min`
- `fixed` / `best` 分别给固定相位/最佳相位
- `matched_bits / valid_bits` 来自参考码型（默认 PRBS7）
- 桌面 `AnalysisDialog` 复用同一 `postproc.eye_metrics` 计算指标提示。

### 7.3 桌面显示队列

- 桌面启动：`desktop/app.py::__init__` 注册 `app.main.set_ui_handler`
- HTTP 线程：`_api_ui_request` 把请求投递到 `self._ui_queue`
- Qt 主线程：`_poll_api_ui` / `_perform_api_ui`
- 打开结果：`AnalysisDialog(result, request=params)`，不另写测量逻辑
- 状态：`/api/ui/show` 返回 view_id；`GET /api/ui/views/{view_id}` 查 queued/shown/failed
- 非桌面独立 uvicorn 没有 Qt 主线程，`/api/ui/show` 明确返回 409 `desktop_not_attached`

### 7.4 信道后处理

- `backend/app/channel.py::parse_touchstone` 解析 1.0 Touchstone
- `sdd21` 使用显式输入/输出差分端口对，默认 (1,3)/(2,4)
- `apply_channel` 做单向匹配 Sdd21 频域卷积；结果标注 `matched_sdd21_postproc`
- 界面/API 文案必须写「单向匹配后处理，无反射回灌」
- 默认跳过 start_bits 个 UI 的建立段，再做 127 bit 眼图；参数存进结果 `params`

### 7.5 Debug 检查

1. `GET /api/results?project_id=...` 看 result_id 是否稳定存在
2. `GET /api/results/{id}/eye?...` 看指标，确认 `ui`/`start`/`stop`
3. `POST /api/ui/show` 后 `GET /api/ui/views/{id}`，看 `status=shown` 和 `shown.visible`
4. 若 409 desktop_not_attached：启动桌面版，或只走 `/eye` 数据接口


## 8. AI 动作目录 / UI 命令总线（2026-11-19）

- 目录：`backend/app/actions.py::ACTIONS`，`GET /api/actions`
- 电路动作统一 `POST /api/circuit/apply`；
- 选择/缩放/工具/保存/撤销等桌面动作：`POST /api/ui/command`
  - `selection.select|select_all|clear_selection`
  - `view.fit|zoom|pan|pin_nets|highlight_net|label_threshold`
  - `tool.mode`
  - `save|undo|redo|delete_selection|rotate_selection|open_analysis|state`
- `GET /api/ui/state` 查询当前 project / zoom / tool / selection / highlight。
- 关闭 AI 控制台后：菜单「显示 → AI 控制台（全局）」或 `Ctrl+Alt+A` 恢复；
  AI 可用 `ui.ai_console` 命令恢复。
- 批量仿真：`POST /api/sim/batch`，`GET /api/sim/batch/{batch_id}`。
- 新面板/快捷键必须同时加入 `ACTIONS`，否则 AI 无法发现。


### 8.1 网络高亮
- `desktop/canvas.py::_draw_net_highlight` 在已缩放 painter 内必须用世界坐标；
  不要再次调用 `to_screen`，否则圈会飞离引脚。
- `_prepare_wire_points` 对 API 画线统一做引脚吸附、正交化、器件本体穿线校验。


## 9. 论文仿真 P0/P1 测量引擎（2026-11-19）

### 9.1 参考标签眼高

- `postproc.reference_eye_metrics`：按参考位分组，`eye_height = min(ref=1)-max(ref=0)`；
  `threshold` 只参与 `matched_bits`，不先按电压判决分组。
- `postproc.eye_metrics`：保留几何眼图口径，两者分开报告。
- API：`GET /api/results/{result_id}/eye?reference=true&reference_index=96&valid_bits=127&sample_phase_ui=...`。
- P0 旧口径：TX 647.589 mV / RX 386.346 mV，各 127/127。
- 配方：`GET/PUT /api/recipes/{name}?project_id=...`、`POST /api/recipes/{name}/run`。

### 9.2 测量引擎（无需 DUT 也能先回归算法）

- PAM3/PAM4：`POST /api/measure/pam`；逐眼高度/宽度、swing、RLM、参考符号、门限。
- DAC：`POST /api/measure/dac`（DNL/INL/单调性/失码）；`/api/measure/impedance`；
  `/api/measure/dac/closed_loop`（只汇总真实闭环记录）。
- PLL：`POST /api/measure/pll`（锁定、Kvco、杂散、谐波、功耗）；未锁定不返回锁定后指标；
  `POST /api/measure/pll/tuning`。
- Pnoise：`POST /api/measure/pnoise` 只积分外部 PSS/Pnoise 曲线，不是相噪求解器。
- 能力状态：`GET /api/capabilities`。

### 9.3 状态边界

- `verified`：参考/几何眼图、Sdd21、P0 配方、桌面显示。
- `available_unverified`：PAM、DAC/阻抗、PLL 分析、Pnoise 积分、批量矩阵；都缺实际 DUT 波形。
- `needs_external_engine`：混合模 S11/S22、Pnoise 求解、PEX/EM/DRC/LVS。
- 详细矩阵见 `docs/PAPER_SIM_MATRIX.md`。

## 10. 工程文件管理器与器件最小间距（2026-11-19）

- 工程管理器：`desktop/project_manager.py`，菜单「文件 → 工程管理器…」或工具栏「工程…」；
  按名称首段分组、搜索、双击打开、删除选中；不再要求从长下拉列表里找工程。
- 器件间距：`keepout.device_envelope` / `placement_rect`，完整符号（含引脚）外沿之间至少
  `DEVICE_GAP=10px`；新增、移动、模块放置都检查。已有重叠的旧电路允许“只往外挪”逐步拆开。
- 阵列间距：`ops._validate_array_pitch`，X/Y 间距必须至少为器件对应外沿 + `DEVICE_GAP`；
  创建和更新阵列都会校验并返回最小值。
- 仿真前置设置：`SimSettings.pre_control`、`num_threads`、`tran_max_step`；
  网表顺序为 pre_control → num_threads → 分析语句，快照记录实际设置。
- 运行状态：`sim.list_runs` 优先使用内存任务状态，不再把 running 误报 failed；
  无结果文件的磁盘残留标记 `incomplete`，取消保留 `cancelled`。
- 工程定域：`/api/ai/circuit`、`/api/ai/query`、`/api/ai/hierarchy`、
  `/api/circuit/apply`、`/api/modules/package` 支持/使用 `project_id`，写操作同时校验 `base_version`。

## 11. 重构交接文档（2026-11-21）

当前代码规模已到需要拆分：
- `backend/app/main.py` 2270 行；
- `desktop/canvas.py` 2232 行；
- `backend/app/ops.py` 2090 行；
- `desktop/app.py` 1704 行。

交接入口：
- `HANDOFF.md`
- `docs/HANDOFF_REQUIREMENTS.md`
- `docs/FEATURE_MATRIX.md`
- `docs/CODE_STRUCTURE.md`
- `docs/API_CONTRACT.md`
- `docs/KNOWN_ISSUES.md`
- `docs/REFACTOR_PLAN.md`
- `docs/CODE_ANNOTATIONS.md`

原则：先保行为/数据，再拆结构；读路径不要写盘；跨工程写必须 dry-run/备份；桌面/API 共用 ops/store/postproc。

## 12. 产品需求总览

不需要再从对话重敲需求：先读 `docs/PRODUCT_REQUIREMENTS.md`。
工程级细节在 `docs/HANDOFF_REQUIREMENTS.md`，状态在 `docs/FEATURE_MATRIX.md`。
