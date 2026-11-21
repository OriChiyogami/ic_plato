# 重构执行计划（给旗舰模型）

## 原则

1. **先保行为，再拆结构**：不要在一个 commit 里同时改 schema、UI 和算法。
2. **数据迁移可回滚**：每次改 `project.json` / `circuit.json` 前生成备份或只读快照。
3. **测试优先**：每个重构点先写/补回归，再改实现。
4. **单一真相**：桌面和 API 共用 `ops/store/results/postproc`；禁止复制逻辑。
5. **别名/兼容层**：新旧 API 路径可短期并存，但只能有一个实现。

## 阶段 1：保命修复（不拆大文件）

- 修复拖动幻线/断线的鼠标级回归；
- 修复 BLOCK/net 标签布局；
- 修复思维导图旧模块 source 缺失提示；
- 确认 `project_id + base_version` 所有写路径；
- 把当前测试全部跑通并冻结快照。

验收：
- 手工拖动无幻线；
- `proj_7c0a45d2` 线束候选可人工清理；
- A/B 工程写测试不串项目；
- 34/54/9 测试通过。

## 阶段 2：持久化拆分

拆 `store.py`：

```text
store/project.py      Project 数据类、路径、save/load
store/worktree.py     Worktree 创建/切换/迁移
store/history.py      Revision/history/undo/redo
store/check.py        checked 元数据、check 事务
store/registry.py     工程列表/索引
```

要求：

- `project_for` 只读，不写盘；
- `save_doc` 显式接受 `project`，禁止隐式 active；
- Worktree 迁移作为单独命令，不混在读取路径；
- Revision 增加 `worktree_id` 和 `checked` 字段。

## 阶段 3：API 拆分

把 `main.py` 按路由拆：

```text
routers/projects.py
routers/circuit.py
routers/sim.py
routers/results.py
routers/modules.py
routers/ui.py
routers/paper.py
routers/ai.py
```

要求：

- 每个 body 模型跟路由文件走；
- 共享 `deps.py`（store/sim/registry/trust/UI handler）；
- 错误码统一；
- action catalog 自动生成，permission/requires 作为路由装饰器元数据。

## 阶段 4：桌面拆 canvas/app

canvas：

```text
canvas/view_transform.py   zoom/pan/world-screen
canvas/renderer.py         devices/wires/bundles/labels
canvas/hit_test.py
canvas/interaction.py      mouse/keyboard/drag
canvas/clipboard.py
```

app：

```text
app/main_window.py         只装配
app/project_controller.py
app/sim_controller.py
app/result_controller.py
app/ai_controller.py
app/command_bus.py
```

要求：

- 拖动预览和落盘 ops 共用一个几何函数；
- UI 命令（`/api/ui/command`）走 command bus，不再在 app.py 里长 if；
- 菜单/快捷键/按钮都从 action registry 生成或注册。

## 阶段 5：封装/Worktree 完整模型

- Project 明确 `package_definition`（module_id + worktree_id + pins）；
- 旧模块迁移工具：列出候选 → 人工确认 → 写入 source；
- repackage 事务：
  1. dry-run 生成所有父工程 diff；
  2. 备份；
  3. 逐工程应用；
  4. 失败回滚/保留报告；
- Worktree 切换：
  - 先比较 package_definition pins；
  - 引脚变化 → 确认 → repackage；
  - 记录 worktree_id 到 revision/history。

## 阶段 6：UI/论文解耦

- 所有测量 API 从 main.py 移到 `paper/`；
- 能力矩阵由测试结果生成，不手写状态；
- 论文验收脚本调用 API，不直接 import 桌面。
- 文档路径：
  - `docs/HANDOFF_REQUIREMENTS.md` 需求；
  - `docs/API_CONTRACT.md` 接口；
  - `docs/KNOWN_ISSUES.md` 风险；
  - `docs/PAPER_SIM_MATRIX.md` 论文能力；
  - `docs/ARCHITECTURE_V2.md` 设计；
  - `docs/DEV_GUIDE.md` 开发者操作。

## 回归清单

### 几何
- 新增/移动/旋转/镜像器件；
- 器件间距/阵列 pitch；
- 导线吸附/正交/穿本体/断线；
- BLOCK 端口灰字 + net 蓝字；
- 线束清理候选。

### 工程
- 自动保存草稿 vs check；
- A/B project_id 写隔离；
- Worktree 创建/切换/pin 差异；
- 旧工程 main worktree 迁移；
- 封装 source 绑定/双击进入/Shift+E。

### 仿真/结果
- P0 参考眼高 647.589/386.346；
- 几何眼图/PNG/窗口；
- Sdd21 单向后处理；
- 批量/取消/状态一致；
- recipe 运行。

### AI/UI
- `/api/actions` 新动作;
- `/api/ai/help` 新主题;
- `/api/ui/show` shown/failed;
- 全局 trust 绕过 review；
- 独立 uvicorn 409 desktop_not_attached。
