# ic_plato API 契约（交接版）

所有 `/api` 默认本机；桌面版内嵌服务与桌面共享同一个 Store。
错误格式统一为：

```json
{"detail": {"message": "...", "code": "..."}}
```

## 1. 项目 / Worktree / Check

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/workspace/tree?include_archived=false` | 项目及其所属电路图；默认不显示归档 |
| POST | `/api/workspace/projects` | 新建项目 `{name}`，返回目录 `group_id`（字段 `id`） |
| PATCH | `/api/workspace/projects/{group_id}` | 修改项目名称或归档状态 `{name?, archived?}` |
| DELETE | `/api/workspace/projects/{group_id}` | 删除项目容器；其中的电路图进入「未归类」 |
| PATCH | `/api/workspace/circuits/{pid}` | 移动、归档或恢复一张图 `{group_id?, archived?}`；`group_id=unfiled` 移出项目 |
| GET | `/api/projects` | 兼容接口：平铺列出所有电路图 |
| POST | `/api/projects` | 新建电路图 `{name, group_id?}`；未指定时进入「未归类」 |
| POST | `/api/projects/{pid}/open` | 按 ID 打开电路图 |
| DELETE | `/api/projects/{pid}` | 永久删除指定电路图及其数据 |
| GET | `/api/project?project_id=...` | 指定工程；省略 ID 为当前活动工程 |
| POST | `/api/project/save` | 保存草稿 |
| POST | `/api/project/check` | 检查，不标记 checked |
| POST | `/api/project/check-and-save` | 检查通过后标记 checked |
| GET | `/api/project/status` | version/checked/dirty/errors |
| GET | `/api/projects/{pid}/worktrees` | Worktree 列表 |
| POST | `/api/projects/{pid}/worktrees` | `{name}` 新建完整副本 |
| POST | `/api/projects/{pid}/worktrees/{wid}/switch` | `?force=false` 切换 |

目录接口只改 `projects/workspace.json`，不修改电路版本或电气哈希。旧 API 的 `pid` / `project_id` 仍是电路图的 `proj_…` ID，不能传项目目录的 `group_id`。归档项目会同时隐藏子图；恢复项目不会取消单张图的独立归档。

Check 请求：

```json
{"project_id": "proj_x", "save": true}
```

Check 响应关键字段：

```json
{"ok": true, "version": 12, "checked_version": 12, "dirty": false,
 "errors": [], "warnings": []}
```

Worktree 切换遇到引脚差异返回 409：

```json
{"detail": {"message": "引脚发生变化，需要确认后再切换...", "code": "pin_change_confirmation"}}
```

## 2. 画布 / 电路

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/ai/circuit?project_id=...` | 电路 + view + hierarchy |
| GET | `/api/ai/query?project_id=...&kind=...` | device/nets/diagnostics/pins/hierarchy |
| POST | `/api/circuit/apply` | 原子提交 `{project_id, base_version, ops, author, dry_run}` |
| POST | `/api/circuit/preview-move` | 只读预览 `{project_id,base_version,device_id,x,y}`，返回 `CircuitView` |
| GET | `/api/netlist?project_id=...` | 指定工程网表 |
| GET | `/api/circuit/history?project_id=...` | 指定工程历史；`diff` 也接受 `project_id` |
| POST | `/api/circuit/undo`、`/api/circuit/redo` | 撤销/重做，body 可带 `{project_id,base_version}` |
| GET | `/api/circuit/bundles/orphans?project_id=...` | 未连接/自动线束候选 |
| POST | `/api/circuit/bundles/cleanup` | `{project_id,bundle_ids,base_version}` |

**批量连线：**通过 `/api/circuit/apply` 提交 `connect_bus`，推荐先用 `dry_run: true` 查看响应的 `summary`。

```json
{
  "op": "connect_bus",
  "bus": "DATA[7:0]",
  "from": {"array_id": "arr_source", "pin": "1", "indices": "7:0"},
  "to": {"device_id": "dev_receiver", "pins": "D[0:7]"}
}
```

各组按书写顺序逐位对应（上例 `DATA[7]` 对应阵列成员 7 和 `D[0]`）。`pins` 也接受有序的标量引脚名列表；省略 `to` 时接入命名总线。位宽不匹配、两位共用一个网络或已有网名冲突时整批失败。该操作生成锚定在引脚上的标量网名，参与仿真及拓扑审阅，不生成 `Bundle` 或 `BUSTAP`。旧图形标注和分线器定义保持兼容。

多客户端请显式传 `project_id`，避免依赖全局活动工程。`base_version` 不匹配返回 409，非法落点返回 422。`preview-move` 不更新电路、版本或历史；确认后，用同坐标的 `move_device` 提交。桌面框选使用单个 `move_selection`，例如 `{"op":"move_selection","device_ids":["R1","R2"],"wire_ids":["w1"],"dx":40,"dy":20}`（使用实际对象 ID）。切换工作树也产生新的工程版本，在原树上开始的编辑应重新读取后再提交。

`arrange_sheet` 可传 `device_ids` 仅重排选中器件；省略时重排整图。`lock_layout` 接受至少两个尚未分组的 `device_ids`，在当前工作树保存相对布局；`unlock_layout` 接受目标组任意成员的 ID。移动一个组成员会带动整组；`move_selection` 可用 `rotate: 90` 对每个选中组绕共同锚点旋转一次。全局重排将锁定组作为一个单元布局，局部重排不拆组。

## 3. 封装 / 工程树

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/modules` | 模块列表 |
| POST | `/api/modules/package` | 封装 `{project_id,name,device_ids,port_net_ids}` |
| POST | `/api/modules/repackage` | 重新封装/引脚同步 |
| GET | `/api/ai/projects/tree?project_id=...` | 封装层次树 |

Repackage 请求：

```json
{
  "project_id": "proj_x",
  "module_id": "mod_x",
  "name": "tx_slice",
  "device_ids": ["dev_a"],
  "port_net_ids": ["net_x"],
  "symbol_mode": "auto|preserve",
  "confirm_pin_change": false
}
```

引脚变化未确认：409 `pin_change_confirmation`。
确认后：同名引脚继承；删除/改名引脚保留悬空端点；父工程 `checked_version` 清零。

## 4. 仿真

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/sim/run` | `{project_id, analysis, settings, base_version, timeout_s}` |
| GET | `/api/sim/list?project_id=...` | 运行列表 |
| GET | `/api/sim/{run_id}?project_id=...` | 单任务状态 |
| POST | `/api/sim/{run_id}/cancel` | 取消 |
| GET | `/api/sim/{run_id}/result?project_id=...` | 结果 |
| GET | `/api/sim/{run_id}/log?project_id=...` | 日志 |
| POST | `/api/sim/batch` | 分析×工艺角矩阵 |
| GET | `/api/sim/batch/{batch_id}` | 批跑状态 |

`SimSettings` 新增前置字段：

```json
{"pre_control": ["save all"], "num_threads": 2, "tran_max_step": "10p"}
```

网表顺序：`pre_control/num_threads → 分析语句 → measures → wrdata`。

## 5. 结果 / 眼图 / 配方

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/results?project_id=...` | run + derived + CSV |
| GET | `/api/results/{id}?project_id=...` | 完整结果 |
| POST | `/api/results/register` | 注册派生结果 |
| GET | `/api/results/{id}/window?project_id=...` | 降采样窗口 |
| GET | `/api/results/{id}/eye?project_id=...` | 几何/参考眼图 |
| GET | `/api/results/{id}/eye.png?...` | PNG |
| POST | `/api/channel/sdd21` | Touchstone 匹配 Sdd21 |
| GET | `/api/recipes` | 配方列表 |
| PUT | `/api/recipes/{name}` | 保存配方 |
| POST | `/api/recipes/{name}/run` | 运行配方 |

参考眼图参数：

```text
reference=true
reference_index=96
valid_bits=127
sample_phase_ui=143.62
polarity=1
threshold=...
start=1n
ui=35.714285714285715p
```

固定/最佳相位、`matched_bits`、`valid_bits`、`eye_height`、`swing` 分别在响应中。

## 6. PAM / DAC / PLL / Pnoise

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/measure/pam` | PAM3/4 逐眼、swing、RLM |
| POST | `/api/measure/dac` | DNL/INL/单调性/失码 |
| POST | `/api/measure/impedance` | 静态/增量阻抗 |
| POST | `/api/measure/dac/closed_loop` | 真实闭环记录汇总 |
| POST | `/api/measure/pll` | 锁定/杂散/谐波 |
| POST | `/api/measure/pll/tuning` | Kvco/范围 |
| POST | `/api/measure/pnoise` | 外部相噪曲线积分/FoM |

## 7. AI / UI

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/actions` | AI 动作目录 |
| GET | `/api/ai/help` | 分层帮助 |
| GET/PUT | `/api/ai/trust` | 全局完全信任开关 |
| POST | `/api/ui/show` | 桌面打开结果 |
| GET | `/api/ui/views/{id}` | shown/failed |
| POST | `/api/ui/command` | 选择/视图/工具/保存等 |
| GET | `/api/ui/state` | 当前 zoom/tool/selection |

## 8. 错误码约定

- `409 version_conflict`：base_version 过期；
- `409 pin_change_confirmation`：封装引脚变化需确认；
- `409 desktop_not_attached`：独立 uvicorn 没有 Qt handler；
- `422 op_failed`：ops 具体失败；
- `422 netlist_invalid`：网表错误；
- `404`：工程/结果/模块不存在；
- `409 module_exists`：封装覆盖未确认。
