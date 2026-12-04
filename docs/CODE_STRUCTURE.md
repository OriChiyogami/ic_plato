# ic_plato 代码结构与重构地图

## 1. 顶层目录

```text
D:/ic_plato
├─ backend/app/          Python API、模型、ops、仿真、测量、持久化
├─ desktop/              PySide6 桌面 UI
├─ libraries/            模型库
├─ modules/              封装模块 JSON（跨工程）
├─ projects/             工程目录（电路、worktrees、runs、results、history）
├─ tools/                构建、验收、辅助脚本
├─ docs/                 使用/验收/架构/论文矩阵/交接文档
├─ dist_win/ic_plato/    打包产物
└─ run_desktop.pyw       桌面入口
```

## 2. 后端模块

| 文件 | 责任 | 重构注意 |
|---|---|---|
| `backend/app/main.py` | FastAPI 入口；项目、电路、仿真、结果、AI、UI、论文 API 都堆在这里（约 2270 行） | **最高优先级拆分**；按 project/circuit/sim/result/ui/paper 路由拆分 |
| `backend/app/model.py` | CircuitDoc / Device / Wire / Bundle / Label / Probe / SimSettings | 持久化 schema，任何字段变化要 migration |
| `backend/app/ops.py` | 所有电路 ops；几何、线束、阵列、移动、封装实例更新 | 与画布几何共享；改动必须跑几何回归 |
| `backend/app/editor_move.py` | 移动预览与提交共用的只读场景和几何规划 | 不能用鼠标命中半径推断电气接点；失败不能写回 |
| `backend/app/keepout.py` | 器件本体/完整外沿、禁布区、A* 正交避障 | `placement_rect` 用于器件间距；`keepout_rect` 用于走线 |
| `backend/app/connectivity.py` | 网表/网络/引脚映射和诊断 | 连接性判定几何推导 |
| `backend/app/netlist.py` | SPICE deck、pre_control、measures、保存向量 | 前置命令必须在分析语句之前 |
| `backend/app/sim.py` | run 生命周期、线程/超时、结果快照 | `list_runs` 与 `info_for` 状态要统一 |
| `backend/app/store.py` | 工程持久化、版本/历史、worktree、checked 状态 | **schema 风险最高**；保存/切换/迁移要事务化 |
| `backend/app/modules.py` | 封装模块 JSON、subckt、默认符号/引脚 | 需要新增 source_project/worktree/version 完整性 |
| `backend/app/repackage.py` | 重新封装差异、父工程 BLOCK 同步 | 会跨工程写；必须有 dry-run/备份/回归 |
| `backend/app/project_tree.py` | 封装层次树数据 | 旧模块 source 缺失，节点可能孤立 |
| `backend/app/results.py` | run/derived/CSV 注册表、稳定 result_id | 结果文件与 registry 要一起迁移 |
| `backend/app/postproc.py` | 几何眼图、参考眼高、FFT、统计 | P0 口径核心；不要合并 reference/geometry |
| `backend/app/channel.py` | Touchstone、匹配 Sdd21 | 仅单向匹配；端口/阻抗/延迟要记录 |
| `backend/app/pam.py` | PAM3/4 逐眼/RLM | 口径需与桌面共享 |
| `backend/app/dac.py` | DNL/INL/阻抗/闭环汇总 | 只汇总真实记录 |
| `backend/app/pll.py` | 锁定、调谐、杂散、谐波 | 未锁定不得输出锁定后指标 |
| `backend/app/pnoise.py` | 外部相噪积分/FoM | 不是 PSS/Pnoise 求解器 |
| `backend/app/recipes.py` | 可保存测量配方 | kind 分派会膨胀，建议注册表化 |
| `backend/app/capabilities.py` | 论文能力矩阵 | 状态必须和数据/测试一致 |
| `backend/app/actions.py` | AI 动作目录 | 新 UI/API 必须同时登记 |
| `backend/app/help.py` | 分层 live help | 修改 API 时同步 topic/示例 |

## 3. 桌面模块

| 文件 | 责任 | 重构注意 |
|---|---|---|
| `desktop/app.py` | 主窗口、菜单/工具栏、事件连接、API UI 队列 | **第二优先拆分**：项目/菜单/仿真/结果/命令行分离 |
| `desktop/canvas.py` | 画布绘制、选择、拖拽、布线、标签 | 几何/绘制/交互混在一起；优先拆 renderer / interaction |
| `desktop/core.py` | 桌面 Workspace 适配层，共享 backend store | 不要在这里复制业务逻辑 |
| `desktop/panels.py` | 属性/网络/仿真/历史检查器 | 不维护第二套 AI 权限或移动逻辑 |
| `desktop/drag.py` / `editor_tools.py` | 手势状态 / 画布工具定义 | 不修改工程 |
| `desktop/ai_console.py` | 独立 AI 控制台 | 协作动态、接口与权限、接入说明 |
| `desktop/analysis_ui.py` | 眼图/频谱/统计窗口 | 必须与 API 共用 `postproc` 参数和窗口 |
| `desktop/project_mindmap_ui.py` | 封装层次思维导图 | 当前卡片布局/折叠；动画和孤儿节点需完善 |
| `desktop/project_tree_ui.py` | 旧列表树 | **已不使用**，应在重构时删除或迁移 |
| `desktop/worktree_ui.py` | Worktree 管理器 | 切换确认依赖模块 source metadata |
| `desktop/project_manager.py` | 工程文件管理器 | 搜索/分组/check 状态 |
| `desktop/ai_server.py` | 内嵌 uvicorn 生命周期 | 与 API 进程/端口/状态相关 |

## 4. 数据流

### 4.1 人类编辑

```text
Qt canvas/panel
  -> desktop/app.py apply_ops
  -> backend ops.apply_ops
  -> Store.commit(project=active)
  -> circuit.json + active worktree + history/revision
  -> reload_all
```

### 4.2 AI 编辑

```text
AI HTTP
  -> /api/circuit/apply (project_id, base_version)
  -> ops.apply_ops
  -> policy review or Store.commit(project=...)
```

### 4.3 仿真/结果

```text
SimManager.prepare(proj, settings)
  -> runs/<id>/snapshot + input.cir
  -> execute_sync
  -> result.json/csv
  -> results registry / UI show / eye / recipe
```

### 4.4 工程树

```text
modules/*.json source_project_id
  + project device BLOCK instances
  -> project_tree.build_tree
  -> mindmap cards
```

## 5. 最高风险热点

1. `main.py` 路由与业务逻辑耦合，project_id 已修但其他旧接口仍可能读 active。
2. `store.py` 的 worktree/checked 状态与历史/版本是后加的，迁移和副作用需要审计。
3. `ops.py` 器件间距/连线/阵列/模块更新相互影响。
4. `editor_move.py` 每个新网格位置都需验证连通性；复杂工程的交互性能需单独实测。
5. `repackage.py` 跨工程写父电路，必须 dry-run + 备份。
6. `project_tree.py` 旧模块缺少 source 信息，节点可能没有 project_id。
7. `actions.py`/`help.py` 与真实路由可能再次漂移，需要自动生成而不是手维护。
