# ic_plato API 契约（交接版）

所有 `/api` 默认本机；桌面版内嵌服务与桌面共享同一个 Store。
错误格式统一为：

```json
{"detail": {"message": "...", "code": "..."}}
```

## 1. 项目 / Worktree / Check

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects` | 工程列表 |
| POST | `/api/projects` | 新建工程 `{name}` |
| POST | `/api/projects/{pid}/open` | 打开工程 |
| DELETE | `/api/projects/{pid}` | 删除工程 |
| GET | `/api/project` | 当前活动工程 |
| POST | `/api/project/save` | 保存草稿 |
| POST | `/api/project/check` | 检查，不标记 checked |
| POST | `/api/project/check-and-save` | 检查通过后标记 checked |
| GET | `/api/project/status` | version/checked/dirty/errors |
| GET | `/api/projects/{pid}/worktrees` | Worktree 列表 |
| POST | `/api/projects/{pid}/worktrees` | `{name}` 新建完整副本 |
| POST | `/api/projects/{pid}/worktrees/{wid}/switch` | `?force=false` 切换 |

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
| GET | `/api/netlist` | 当前工程网表 |
| GET | `/api/circuit/history` | 历史 |
| POST | `/api/circuit/undo|redo` | 撤销/重做 |
| GET | `/api/circuit/bundles/orphans?project_id=...` | 未连接/自动线束候选 |
| POST | `/api/circuit/bundles/cleanup` | `{project_id,bundle_ids,base_version}` |

`/api/circuit/apply` 必须使用请求里的 `project_id`；`base_version` 不匹配返回 409。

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
