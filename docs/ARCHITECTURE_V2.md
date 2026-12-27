# ic_plato v2：工程、Worktree、封装与检查状态设计

> 状态：方案已确认。Worktree/工程树/检查状态/封装源已开始落库；重新封装引脚同步仍是后续。

## 1. 项目目录、电路图、Worktree 和封装层次

| 概念 | 作用 | 不是 |
|---|---|---|
| 项目目录 | 管理一组电路图，可折叠、归档、恢复、删除 | 不定义封装连接 |
| 电路图（代码旧称 `Project`） | 可编辑、可仿真的图纸，有独立 ID、版本与结果 | 不是项目容器 |
| Worktree | 同一张电路图的完整独立副本，用于并行尝试 | 不是项目目录或封装关系 |
| 封装层次树 | 谁调用了哪个封装工程、调用几次 | 不是版本树 |

打开「文件 → 项目管理器」查看目录；旧数据仍在 `projects/<proj_id>/`，归属和归档状态单独放在 `projects/workspace.json`。无记录的旧图统一显示在「未归类」。此后的「工程」指代码沿用的电路图对象。

## 2. Worktree

- 每个 Project 有 `active_worktree_id`。
- 每个 Worktree 保存完整 `CircuitDoc`，不是 diff。
- 只有 active Worktree 参与实际封装。
- 其他 Worktree 作为草稿保存，不覆盖 active。
- `switch_worktree`：
  - 引脚名/数量完全一致：直接替换，无警告；
  - 不一致：确认后进入“重新封装引脚变迁”流程。
- Worktree 的 check 状态独立；封装引用记录 `source_project_id + worktree_id + version + hash`。

## 3. 保存与检查

- 每次操作继续自动保存草稿；这是防丢和 version/history 的来源。
- `保存草稿` 不改变 `checked_*`。
- `Check and Save`：
  - ERC + 网表诊断零 error；
  - 写入 `checked_version` / `checked_hash` / `checked_at`；
  - 失败不标记 checked，保留错误。
- 派生状态：
  - `version != checked_version` → 红色感叹号（本工程未检查）
  - 自身已检查但子封装未检查 → 蓝色感叹号
  - 全部检查 → 无标记

## 4. 封装重新发布

`module` 元数据：

```json
{
  "source_project_id": "proj_x",
  "source_worktree_id": "wt_main",
  "source_version": 12,
  "source_hash": "...",
  "checked_version": 12,
  "pins": [],
  "shapes": []
}
```

- 双击 BLOCK → 打开 source project / worktree。
- 符号编辑 → 右键或 `Shift+E`。
- 重新封装：
  - 同名引脚保留原连接；
  - 新引脚悬空；
  - 删除/改名引脚的旧 net 标红并给 warning；
  - 父工程标为未 check；
  - 父工程再 check 时，悬空引脚不算 error；只有旧 net 仅剩一个非 pin 端点才报错。
- 引脚数量/名字变化时，选择保留现有符号或自动生成符号。

## 5. 工程结构树

- 默认显示当前工程子树；
- 最近打开是独立按钮，最多 8 项；
- 节点显示：
  - 工程/封装名
  - 实例数
  - active worktree / version
  - 红/蓝感叹号
- 默认展开一层；手动展开子层；全部展开/收起；
- 双击节点打开工程；
- 复制节点 → 画布粘贴 BLOCK。

## 6. API（规划）

```text
GET  /api/ai/projects/tree?project_id=...
GET  /api/ai/projects/tree?project_id=...
GET  /api/projects/{pid}/worktrees
POST /api/projects/{pid}/worktrees
POST /api/projects/{pid}/worktrees/{wid}/switch?force=false
POST /api/project/check
POST /api/project/check-and-save
GET  /api/project/status
POST /api/modules/repackage
GET  /api/circuit/bundles/orphans?project_id=...
POST /api/circuit/bundles/cleanup
# BLOCK 节点复制粘贴由桌面工程树 + Canvas clipboard 完成
```

## 7. 分阶段验收

### A. 画布修复
- 拖动器件：不出现矩形幻线、断线；线端点/连接性保持。
- BLOCK 端口灰字与 net 蓝字不重叠。
- 自动/幻影线束有来源标记，可清理；展开单端口不新增线束。

### B. 保存/检查
- 自动保存草稿不改变 checked。
- 有 error 时 check 失败，状态仍红。
- 无 error 时 check 成功，version/hash 记录正确。

### C. Worktree
- 两棵 worktree 独立编辑，互不覆盖。
- 切换时引脚不变直接替换；变化必须确认。
- 封装引用指向选中 worktree 的 hash。

### D. 封装同步与树
- 子工程 check 后，同名引脚父实例同步；删除/改名引脚悬空并标记父未 check。
- 双击 BLOCK 进源工程；Shift+E 进符号编辑。
- 树展开/收起动画、最近打开、复制节点粘贴 BLOCK。

### E. AI 同步
- 上述操作全部通过 `/api/...` 有对应 action；每次实际测试后更新 `docs/PAPER_SIM_MATRIX.md`/help。


## 8. 当前已实现（2026-11-21）

- Worktree 数据层：`projects/<id>/worktrees/*.json`，完整独立 CircuitDoc；
- `GET/POST /api/projects/{pid}/worktrees`、`POST .../{wid}/switch`；
- 桌面「Worktree 管理器…」；
- Check and Save：`/api/project/check`、`/api/project/check-and-save`、`/api/project/status`；
- 工程结构树：`/api/ai/projects/tree`、桌面「工程结构树…」；
- 新封装记录 source_project/worktree/version/hash；双击 BLOCK 进源工程；Shift+E 符号编辑；
- 工程管理器与近期打开列表；
- 器件完整外沿 10px 间距、阵列 pitch 校验、端口/net 标签分开布局；
- 运行状态 running/incomplete 修复；仿真前置 `pre_control/num_threads/tran_max_step`。

### 8.1 2026-11-21 进一步实现

- `POST /api/modules/repackage`：引脚预览；未确认返回 409 `pin_change_confirmation`；
  确认后同名引脚继承、缺失引脚保留悬空端点，所有引用该模块的父工程 `checked_version` 清零。
- 桌面封装流程在引脚变化时询问“保留现有外形 / 使用自动外形”。
- `/api/ai/projects/tree` 与桌面「工程结构树…」已完成基础版本。
- 工程定域提交已修正：`POST /api/circuit/apply` 使用请求的 `project_id`，
  不再落到当前活动工程。

已完成：Worktree 切换引脚差异确认、未连接线束候选/确认清理、repack API 与父工程 checked 清零。
仍待实测/完善：拖动幻线用具体工程回归、工程树逐节点动画、线束 cleanup UI 不自动删除。

### 8.2 思维导图与线束清理（2026-11-21）

- 工程层次 UI 从列表树改为 `desktop/project_mindmap_ui.py`：
  - 工程卡片 + 父子曲线；
  - 默认只展开根工程一层；
  - 卡片右上角 +/− 单节点展开；
  - 双击卡片进入源工程（绑定 source_project_id 的节点）；
  - 旧模块无 source_project_id 时明确提示，不静默失败；
  - 全部展开/收起、适应窗口、复制节点。
- 未连接线束：
  - `GET /api/circuit/bundles/orphans` 候选；
  - `POST /api/circuit/bundles/cleanup` 确认删除；
  - 不在加载时静默删除历史 Bundle。
