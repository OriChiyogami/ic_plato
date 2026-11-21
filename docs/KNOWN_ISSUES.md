# 已知问题与重构风险

> 这是给接手模型的“不要踩坑”清单。按严重度排序。

## P0：会破坏数据/正确性

### 1. 旧模块缺 source 绑定

- `modules/*.json` 里大量旧模块没有：
  `source_project_id / source_worktree_id / source_version / source_hash`。
- `project_tree.build_tree` 只能按模块名/工程名做弱匹配；匹配不到时节点 `project_id=None`。
- 表现：思维导图节点双击提示无法进入；工程树出现孤立节点。
- 正确修复：一次性迁移工具，列出候选映射，人工确认后写回模块；不能静默猜。

### 2. Worktree 切换检查依赖已封装模块

- `Store.worktree_pin_diff` 只有项目已经封装成带 `source_worktree_id` 的模块时才能比较。
- 未封装/旧模块时无法判断引脚变化，切换会直接进行。
- 需要把“工程自身封装定义”明确成 Project 字段，而不是靠全局 modules 反查。

### 3. Repackage 跨工程写

- `repackage.apply_to_projects` 会遍历所有工程并写 `circuit.json`/active worktree。
- 失败时没有整批事务回滚；需要先备份 + dry-run + 逐工程事务。
- 旧父工程的 BLOCK 可能是 `block_module=None`，只按名称匹配，存在误更新风险。

### 4. Store 版本/历史与 Worktree 不是同粒度

- `version/history/revisions` 仍是工程级；Worktree 只是完整文档副本。
- 切 Worktree 后版本可能重复/跳跃；history 没有 worktree_id 字段。
- 需要新增 `worktree_id` 到 Revision，并按 Worktree 分历史或明确全局历史语义。

### 5. Project.save_doc 副作用

- 保存工程会同时写 `circuit.json`、active worktree、worktree metadata、project.json、sim.json。
- 在 `project_for` 迁移时会触发写盘；只读查询不应产生副作用。
- 应拆成 `load_*`, `save_*`, `migrate_*`，读操作不写。

## P1：功能不完整

### 6. 拖动幻线/断线

- `desktop/canvas.py::_finish_drag` 已跳过“选中且接在选中器件上的线”的独立 update，
  但预览阶段仍可能画出偏移线。
- 尚未用用户截图的具体工程做鼠标级回归。
- 需要画布交互测试：预览、drop、ops、连接性、撤销。

### 7. 幻影线束

- `Bundle.origin` 已加，但历史 Bundle 默认 `user`。
- `orphans` 只按“端点不接触 wire/pin/label”启发式判断。
- `proj_7c0a45d2` 中 `Low-rate lanes`、`Four-phase MSB and LSB` 会被识别为候选。
- 不应自动删；需要 UI 明确候选/确认，或迁移 origin。

### 8. 工程树/思维导图

- 默认只展开根层；子节点展开需要点右上角 +。
- 动画是 QTreeWidget/场景重建，不是逐节点 QPropertyAnimation。
- 卡片布局是固定列宽/纵向堆叠，节点多时会很长。
- 旧 `desktop/project_tree_ui.py` 已不在菜单使用，应删除或合并。
- 复制节点依赖模块 source→module 反查；旧模块可能找不到。

### 9. 标签碰撞

- BLOCK 灰字与 net 蓝字已改为上下错开，但没有通用碰撞避让。
- 多个端口/多个 net 靠近时仍可能重叠。
- 需要 label layout engine，而不是固定 y 偏移。

### 10. Check 内容

- 当前 check = `build_deck.errors` + view diagnostics error。
- 不包含完整 ERC（多驱动、悬空输入、电源短路策略等），也不跑仿真。
- 需要定义 ERC 规则集，并把 error/warning 分级。

### 11. Worktree UI

- 没有删除/重命名/合并 Worktree。
- 切换 pin 变化确认只比较“已经封装过的模块”。
- 没有把“选中版本作为封装源”的状态反馈到主界面标题。

## P2：架构债

### 12. `backend/app/main.py` 过大

2270 行，混合：
- Pydantic body
- 项目路由
- 电路 ops
- 仿真
- 结果
- 封装
- AI/UI/论文测量。

建议拆：
```text
routers/projects.py
routers/circuit.py
routers/sim.py
routers/results.py
routers/modules.py
routers/ui.py
routers/paper.py
```

### 13. `desktop/canvas.py` 过大

2232 行，混合：
- 绘制
- hit test
- 拖拽
- 布线
- 剪贴板
- 标签/线束/阵列绘制。

建议拆：
```text
canvas/renderer.py
canvas/interaction.py
canvas/hit_test.py
canvas/labels.py
canvas/bundles.py
```

### 14. `desktop/app.py` 过大

主窗口同时管菜单、工具栏、项目、仿真、结果、API 队列、AI 控制台。
建议拆 controller/service，主窗口只做装配。

### 15. `actions.py` / `help.py` 手工维护

路由新增容易漏 action/help。
建议从 FastAPI route table + 手写 permission/requires 元数据自动生成 action catalog，
help 示例用 contract 生成。

### 16. 旧文档

`docs/usage.md`、`docs/acceptance.md`、`docs/ai_api_examples.md` 是旧版说明；
已在头部标注 legacy，但内容仍需重写或删除，避免误导。

## P3：工程/构建

- 打包脚本把 `projects/modules/libraries` 与源码目录耦合。
- 测试数据与真实项目混在 `projects/`；需要分离 fixtures。
- 没有 CI；本地测试 54 backend + 9 desktop。
- `ai_global.json` 是运行时全局状态，不应提交。
