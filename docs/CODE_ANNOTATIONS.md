# 代码注释索引

这份文件补足“代码里值得注意的函数/状态”，按重构时的阅读顺序排列。
真正的行为以代码和测试为准；这里解释意图与陷阱。

## 1. 持久化

### `backend/app/store.py`

- `Project`
  - `version/checked_*` 是 **active Worktree** 的状态；
  - `worktrees` 是完整副本元数据；
  - `save_doc()` 会写 `circuit.json`、`worktrees/<active>.json`、`project.json`、`sim.json`；
  - 读路径里调用 save_doc 是迁移例外，重构时不要保留。
- `Store._init_worktrees`
  - 旧工程自动迁移 `main`；
  - 如果 worktree 文件存在，优先加载文件而不是 circuit.json。
- `Store.create/switch_worktree`
  - 完整文档副本；
  - 切换前保存当前 active；
  - `worktree_pin_diff` 只比较已封装模块。
- `Store.commit(..., project=...)`
  - **必须显式传 project 做 API/非活动工程写**；
  - 不传才会退回 `self.require()`。
- `Store.undo/redo`
  - 仍只操作 active 工程；project 作用域 undo 尚未实现。
- `Store.list`
  - 读 project.json 的 version/checked；
  - 不读 worktree 文件，避免打开大量工程慢。

### `backend/app/main.py`

- `_project_scoped(project_id)`
  - API 的工程定域入口；
  - 缺 project_id 时才退回 active。
- `circuit_apply`
  - 必须是 `proj = _project_scoped(body.project_id)`；
  - commit 必须 `project=proj`；这是之前 A/B 串项目 bug 的根。
- `_run_check`
  - 只用 build_deck + diagnostics 判定，不跑仿真；
  - 成功才写 checked_*；
  - 失败保留 check_errors。
- `modules_package/repackage`
  - package 记录 source_project/worktree/version/hash；
  - repackage 先 preview，未确认返回 409；
  - `repackage.apply_to_projects` 跨工程写，风险高。
- `bundle_orphans/cleanup`
  - 启发式候选，不自动删除。

## 2. 电路几何/操作

### `backend/app/ops.py`

- `_ensure_device_spacing`
  - 用 `placement_rect`（完整外沿 + gap）；
  - 旧重叠电路允许“重叠面积变小”的移动，否则用户无法拆开。
- `_validate_array_pitch`
  - pitch 必须 ≥ 外沿 + DEVICE_GAP；创建和更新都调用。
- `_prepare_wire_points`
  - 端点吸附、正交化、拒绝穿过器件本体；
  - UI 和 API 共用。
- `move_device` / `move_selection`
  - `MoveScene.plan` 从移动前的接点图求整组落位；预览与提交同源，不修补原来悬空的线。

- `_add_block/_update_block/_relink_block`
  - 要把 `block_source_project_id/worktree/version/hash` 从 module 复制到实例。

### `desktop/canvas.py`

- `_draw_net_highlight`
  - 在已 scale/translate 的 painter 内，必须用世界坐标；
  - 不能再次 `to_screen`。
- `_draw_pin_nets`
  - BLOCK 灰字在引脚上方，net 蓝字移到下方；
  - 仍是固定偏移，不是通用碰撞布局。
- `mouseReleaseEvent` 的拖动分支
  - 校验原文档，使用实际松手位置。无有效移动则不提交，否则只发一个 `move_selection`。

- `_draw_devices`
  - BLOCK 端口组线只存在于卡片内部；
  - 历史 Bundle 是 `doc.bundles`，与端口展开无关。

## 3. 封装/层次

### `backend/app/modules.py`

- `default_pins`
  - 名字匹配 `X[n]` 的端口自动标 `bundle/index`；
  - 这是封装端口的视觉分组，不是实际 `Bundle` 对象。
- `package`
  - 生成 `.subckt`、pins、shapes、dependencies；
  - 不负责 source 元数据；调用方要补。

### `backend/app/project_tree.py`

- 数据来自 modules 的 `source_project_id` + 当前 BLOCK 实例；
- 旧模块无 source 时会 `orphan` 或 `project_id=None`；
- `child_dirty` 只按直接子节点 checked 计算。

### `desktop/project_mindmap_ui.py`

- `MindNode`：卡片绘制、状态点、右上角 +/−、双击打开；
- `ProjectMindMap._rebuild`：测量子树高度、布局、连线；
- `_expanded` 以 project_id/name 为 key；
- 当前动画是场景重建，不是逐节点 QPropertyAnimation。

## 4. 仿真/测量

### `backend/app/sim.py`

- `list_runs` 优先读内存任务状态；
- 磁盘无 result 的旧 run 标记 `incomplete`，不是 `failed`；
- `prepare` 快照记录 settings；`pre_control/num_threads/tran_max_step` 由 netlist 前置。

### `backend/app/postproc.py`

- `eye_metrics`：几何眼图，先电压判决；
- `reference_eye_metrics`：参考标签眼高，min(ref=1)-max(ref=0)；
- 两者不能混用。
- `reference_eye_metrics` 的 `reference_index/valid_bits/sample_phase_ui/polarity` 是给配方/API 的稳定参数。

### `backend/app/results.py`

- run/derived/CSV 三来源；
- `get_result/prepare_for_show` 是 API/桌面的统一入口；
- 结果文件 + registry 必须一起迁移。

### `backend/app/pam.py / dac.py / pll.py / pnoise.py`

- 纯测量引擎，不生成拓扑；
- 未锁定/未实现/缺引擎必须显式输出状态；
- RLM/Pnoise 口径要看 help 和 PAPER_SIM_MATRIX。

## 5. API/UI 契约

- `backend/app/actions.py`：AI 动作目录，是 discoverability 的单一入口；
- `backend/app/help.py`：分层帮助；
- `desktop/ai_server.py`：内嵌服务；
- `desktop/app.py::_api_ui_request/_perform_api_ui`：HTTP 线程 -> Qt 主线程；
- `desktop/app.py::_api_ui_request` 的 payload 不能直接碰 QWidget。

## 6. 测试入口

```bash
cd backend && python -m unittest discover -s tests
cd .. && python -m unittest discover -s desktop/tests
python tools/build_exe.py
```

现有测试主要覆盖：
- 网表/连接性/超时；
- P0 眼图/信道；
- PAM/DAC/PLL/Pnoise 合成输入；
- 器件间距/线束/导线几何；
- 桌面数据路径/同步。
