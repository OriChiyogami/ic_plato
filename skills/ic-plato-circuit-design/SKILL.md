---
name: ic-plato-circuit-design
description: 使用 ic_plato 的 HTTP API 读取、修改、封装和仿真晶体管级电路。用于用户要求"让 AI 设计/检查/修改 ic_plato 电路"、"按模块层次理解这个电路"、"把一组器件封装成模块"、"批量生成阵列"、"画线束/加探针"等场景。核心约束是先读层次、后读器件，模块必须当黑盒，禁止用标签伪造层次。
version: 1.0
---

# ic_plato AI 设计 Skill

这份文件是给**操作 ic_plato 的 AI** 用的，不是给人类看的按钮说明。  
目标：让 AI 在读一个几千器件的电路时，先看到功能模块和接口，而不是一坨平铺网表。

## 0. 三条铁律

1. **先层次，后器件。** 任何读取都先 `GET /api/ai/hierarchy`。只有需要核对外观、参数或内部实现时，才读平铺器件。
2. **封装不是标签。** 模块必须是带端口的 `.subckt` 和 `BLOCK` 实例；用网名标签把一堆器件“圈起来”不算封装。
3. **改必带 `base_version`。** 所有写操作走 `POST /api/ai/apply`，带乐观锁；409 就重新读取，不要重试旧版本。

## 1. 接入与自检

默认地址：`http://127.0.0.1:8017`。桌面版端口被占用时可能是 `18017` / `28017`，以界面顶部显示为准。

```http
GET /api/health
GET /api/ai/help
POST /api/ai/hello   {"name":"你的名字","note":"正在做什么"}
```

`/api/ai/help` 是现场生成的接口目录；不要凭记忆猜字段。需要细节时取：

- `?topic=architecture`：分层设计约束
- `?topic=hierarchy`：层次读取
- `?topic=modules`：封装语法
- `?topic=ops`：全部操作字段
- `?topic=sim`：仿真/探针
- `?topic=files`：工程文件

每完成一个阶段，用人类语言汇报：

```http
POST /api/ai/progress {"name":"你的名字","text":"已读完顶层 3 个模块，正在检查 TX 输出级端口"}
```

不要向界面粘贴命令行、状态码或原始 JSON。

## 2. 读取顺序（封装意识的核心）

### 第一步：读层次，不读器件

```http
GET /api/ai/hierarchy
```

返回结构：

```json
{
  "counts": {
    "devices": 2775, "block_instances": 3, "flat_devices": 2740,
    "arrays": 8, "bundles": 2, "probes": 4, "nets": 1900
  },
  "flat_by_type": {"NMOS": 1800, "PMOS": 900, "R": 40},
  "instances": [
    {
      "device_id": "dev_x1", "name": "X1", "module": "TX_DRIVER",
      "module_id": "mod_tx_driver",
      "pins": [
        {"name": "DIN", "net": "din", "dir": "left", "bundle": null},
        {"name": "DOUT", "net": "dout", "dir": "right", "bundle": null}
      ],
      "bbox": [-60, -120, 60, 120]
    }
  ],
  "interface_nets": [
    {"id": "net_...", "name": "dout", "spice": "dout", "pins": 4, "blocks": ["X1", "X2"]}
  ],
  "arrays": [
    {"id": "arr_...", "name": "FFE 支路", "count": 8,
     "param_exprs": {"w": "(1+i)*1u"}}
  ],
  "bundles": [
    {"id": "bnd_...", "name": "Q", "count": 41,
     "members": ["Q[0]", "Q[1]"], "note": "线束成员仍是独立网络，不是总线"}
  ],
  "module_library": [
    {"id": "mod_tx_driver", "name": "TX_DRIVER", "pins": ["DIN", "DOUT", "VDD", "VSS"]}
  ],
  "hint": "先读 instances/interface_nets/module_library..."
}
```

### 第二步：先给用户一张“顶层框图”

在动任何器件之前，先用文字复述：

```text
顶层实例：X1=TX_DRIVER，X2=CLK_TREE，X3=BIAS
接口：din → X1.DIN；X1.DOUT → X2.DIN；X2.Q[0:7] → X3...
阵列：FFE 支路 8 路，w=(1+i)*1u
线束：Q[0:40] 是 41 根独立线
扁平器件：2740 个（其中 NMOS 1800 / PMOS 900 / R 40）
```

如果 `instances` 为空且 `flat_devices` 很大，**明确告诉用户“当前是扁平电路，没有模块层次”**，并先提出封装方案；不要直接把 2775 个器件逐条列出来当架构。

### 第三步：模块当黑盒

- 需要端口/内部实现时：`GET /api/modules/{module_id}`，读 `pins`、`subckt`、`dependencies`。
- 不要把模块内部器件重新画到顶层；顶层只保留 `BLOCK` 实例和接口连线。
- 模块库里的 `module_library` 可能包含未被实例化的模块；不要假设它们都在当前电路里。
- 需要改模块内部：在源工程改平铺器件，重新封装成**新版本名字**，不要手改 `.subckt` 文本。

### 第四步：只有这时才读器件

```http
GET /api/ai/query?kind=devices
GET /api/ai/query?kind=device&name=M12
GET /api/ai/query?kind=pins
```

读器件时也只读与当前问题相关的簇；不要无条件拉全部 2775 个。

## 3. 封装语法：界面动作与 API 一一对应

| 设计动作 | 界面位置 | AI 语法 |
|---|---|---|
| 看层次 | 画布上的模块框 | `GET /api/ai/hierarchy` |
| 封装为模块 | 编辑 → 封装为模块 | `POST /api/modules/package` |
| 模块列表 | 左侧「模块」 | `GET /api/modules` |
| 看模块定义 | 双击模块/符号 | `GET /api/modules/{id}` |
| 放置模块 | 左侧模块双击 | `POST /api/ai/apply`，`op=add_block`，可只传 `module_id` |
| 删除模块库条目 | 模块列表删除 | `DELETE /api/modules/{id}` |
| 规则阵列 | 编辑 → 批量生成阵列 | `op=create_array` / `op=update_array` |
| 数组批量连线 | `B` 批量连线，预览逐位对应 | `op=connect_bus`，先 `dry_run` 检查 `summary`；`add_bundle` 仅是旧图形标注 |
| 探针 | `P` 探针工具 | `op=add_probe` |
| 仿真 | 仿真页 | `POST /api/ai/simulate` |

### 3.1 封装

先读 `device_ids` 和端口网络：

```http
GET /api/ai/circuit
```

提交：

```http
POST /api/modules/package
{
  "name": "TX_DRIVER",
  "device_ids": ["dev_a", "dev_b", "dev_c"],
  "port_names": ["DIN", "DOUT", "VDD", "VSS"],
  "author": "ai",
  "ai_name": "你的名字",
  "base_version": 12
}
```

也可以用 `port_net_ids`（从 `view.nets[].id` 取）。端口名包含 `Q[0]` 这类成员名时，模块符号会自动把同组端口排在一侧并画成线束。

返回：

```json
{
  "module": {
    "id": "mod_tx_driver",
    "name": "TX_DRIVER",
    "pins": [{"name": "DIN", "x": -60, "y": -20, "side": "left"}],
    "shapes": [...],
    "subckt": ".subckt TX_DRIVER DIN DOUT VDD VSS\n...\n.ends TX_DRIVER",
    "dependencies": [],
    "port_net_ids": ["net_..."]
  },
  "summary": {"id": "mod_tx_driver", "name": "TX_DRIVER", "pin_count": 4},
  "ports": [{"name": "DIN", "net": "din"}],
  "path": "D:/ic_plato/modules/mod_tx_driver.json"
}
```

同名模块默认会被拒绝（409 `module_exists`）。模块视为不可变版本：改内部实现时用
`TX_DRIVER_v2` 重新封装；只有明确知道自己在覆盖时才传 `"overwrite": true`。

**注意：封装不会删除原器件。** 要真正把顶层变成层次，需要：

1. 先封装并确认 `subckt` 端口正确；
2. 记录原端口网络和位置；
3. 删除原器件/内部导线；
4. `add_block` 放置实例；
5. 把顶层网络重新接到实例引脚；
6. 读网表确认顶层只剩 `X...` 实例，内部器件在 `.subckt` 里。

不要在没确认端口前就删除原器件。

### 3.2 放置模块

最简写法（推荐）：

```http
POST /api/ai/apply
{
  "base_version": 12,
  "ops": [
    {"op": "add_block", "module_id": "mod_tx_driver",
     "name": "X1", "layout": {"x": 400, "y": 0}}
  ]
}
```

也可以内联完整 `module` 对象（从 `GET /api/modules/{id}` 取）。  
实例名会自动加 `X` 前缀；`block_pins[].name` 就是端口名。内部器件不会出现在顶层网表里。

## 4. 规则阵列：一个设计决策，不是 n 个器件

```http
POST /api/ai/apply
{
  "base_version": 12,
  "ops": [{
    "op": "create_array",
    "device_id": "dev_base",
    "count": 8,
    "pitch_x": 120,
    "name_pattern": "{base}_{i}",
    "param_exprs": {"w": "(1+i)*1u"}
  }]
}
```

规则：

- `i` 从 0 开始；`(1+i)*1u` 生成 1u、2u、3u…
- 受 `param_exprs` 控制的参数不能单独改成员；要整体改就 `update_array`。
- 未列入表达式的参数改一个，全组同步。
- 阵列只同步属性；成员位置可以自由移动。
- 阅读时把阵列当作“n 路重复单元 + 参数梯度”，不要逐個当成独立设计决策。

## 4.2 走线禁布区与移动器件

每个器件本体有禁布区，引脚在框外。走线必须正交绕开禁布区：

- 交互画线时预览会自动绕障，不要强行把线画进器件；
- 移动器件后，接在引脚上的导线会自动重布，并绕开其它器件；
- `add_wire` / `move_device` 不应产生穿过器件本体的线段；
- 如果自动绕不开，系统会拒绝落线，换方向或先移动器件。

模块/实例的 `LOST` 表示封装定义丢失：右键「重新链接模块…」重新绑定，
或 `op=relink_block` 传模块文件定义。

## 5. 线束：n 根独立线，不是总线

- `Q[0:40]` 是 **41 根彼此独立的线**；粗线只是视觉归并，不产生公共节点。
- 分线器 `BUSTAP` 左侧每个引脚按成员名成为独立网络；右侧只是图形端口。
- 网表节点是 `Q_0`、`Q_1`…，不会出现公共 `Q` 节点。
- 封装模块时，`Q[0]…Q[n]` 端口会保持为一组线束外观，但仍是独立端口。

不要写出 `v(Q)` 这种把线束当总线的表达式。

可分组束线器（BUSTAP）用 `left_groups` / `right_groups` 配置两端分组，例如
`"left_groups": "Q[1:3]; Q[4:6]; Q[7]; Q[8]"`,
`"right_groups": "Q[1:5]; Q[6:7]; Q[8]"`。两侧可以不同组合；每组一个端口。
放置时 UI 会弹出配置窗口。组端口也按线束规则检查宽度和单线短接。

线束端口（BUSTAP 的 `bus`）的连接规则：

- 两个**同宽**线束端口对接：按成员逐根连接（Q[0]↔P[0]、Q[1]↔P[1]…）；
- 线束接**单线**：允许，但所有成员会短接到同一个节点，诊断给 `warning`；
- 两个**不同宽**线束端口对接：诊断给 `error`，不建立连接；
- 读诊断时先看 `bundle_to_single` / `bundle_width_mismatch`，不要忽略。

## 5.1 阵列成员的自身偏移与脱离

阵列值是全组共享的参数；单个器件只能加“自身偏移”：

```http
POST /api/ai/apply
{"base_version":12,"ops":[
  {"op":"update_device","device_id":"dev_m3",
   "array_offsets":{"w":"0.2u"}}
]}
```

最终 `w = 阵列值 + 0.2u`。不要直接改 `params.w`，那会被规则覆盖。

让成员脱离：

```http
POST /api/ai/apply
{"base_version":12,"ops":[
  {"op":"detach_array_member","device_id":"dev_m3","renumber":true}
]}
```

`renumber=true` 其余成员自动补位；`false` 保持原序号。脱离后器件保留当前最终参数，
`array_index` 和 `array_offsets` 清空。UI 会在脱离时询问这两种策略。

## 6. 探针与仿真

有探针时，仿真只保存探针曲线；没有探针时保存全部节点。

```http
POST /api/ai/apply
{"base_version":12,"ops":[
  {"op":"add_probe","kind":"voltage","target":{"wire_id":"wire_...","net_id":"net_..."},"label":"V(OUT)"},
  {"op":"add_probe","kind":"current","target":{"device_id":"dev_m1","pin":"D"},"label":"I(M1)"}
]}
```

仿真：

```http
POST /api/ai/simulate
{"base_version":12,"analysis":"tran",
 "settings":{"tran_step":"10p","tran_stop":"2n","corner":"tt","temperature":27}}
```

结果：

```http
GET /api/ai/results/{run_id}
GET /api/results/{run_id}/csv
```

### 6.1 自定义仿真脚本（采集 + 测量 + 绘图）

当内置 OP/TRAN/AC/DC/NOISE/XF 不够时，AI 可以写 `ic_plato.simscript/1` 脚本：

```json
{
  "name": "eye_scan",
  "title": "眼图扫描",
  "analysis": "tran",
  "settings": {"tran_step": "5p", "tran_stop": "2n"},
  "vectors": [
    {"expr": "v(OUT)", "label": "VOUT", "kind": "voltage"},
    {"expr": "@m1[id]", "label": "IM1", "kind": "current"}
  ],
  "measures": ["meas tran vmax MAX v(OUT)"],
  "control": [],
  "plots": [{"kind": "wave", "title": "输出", "x": "time", "y": ["VOUT"]}]
}
```

接口：

```http
PUT  /api/sim/scripts/eye_scan       保存脚本（body 就是上面的 JSON）
GET  /api/sim/scripts                列出
POST /api/sim/scripts/eye_scan/run   运行已保存脚本
POST /api/ai/simulate/custom         直接运行（body: {script, base_version, save})
```

`vectors` 里可以写任意 ngspice 表达式（`v(out)`、`@m1[id]`、`i(v1)`）；
`measures` 是 `.meas` 语句；`control` 追加到 `.control`。运行后用
`GET /api/sim/{run_id}` 轮询，`GET /api/ai/results/{run_id}` 取 `series/measures`。
脚本保存在工程 `simulations/<name>.json`，下次可直接运行；桌面版仿真菜单
「运行自定义仿真脚本…」提供编辑/保存/运行。

## 7. 写操作流程（不要跳步）

```text
GET  /api/ai/hierarchy            先看层次
GET  /api/ai/circuit              取 version + 需要修改的对象
POST /api/ai/apply dry_run=true   先看 diff / diagnostics / netlist_errors
POST /api/ai/apply                base_version 必须等于当前版本
GET  /api/netlist                 检查端口和顶层实例
POST /api/ai/simulate             需要时再仿真
```

- 409：版本冲突。重新 `GET /api/ai/circuit`，不要重放旧 `base_version`。
- `status=pending_review`：修改进入人工审阅，不是失败。
- 拓扑改动默认需要审阅；不要绕过，等用户在 AI 控制台的待审阅修改里通过。
- 任何“删器件/删线”的操作，先 `dry_run`，确认端口和网络没有丢。

## 8. 命名与布局

- 模块名用功能名：`TX_DRIVER`、`CLK_TREE`、`BIAS`、`FFE_TAP`；版本冲突用 `_v2`，不要覆盖旧模块。
- 实例名 `X1`、`X2`；器件名保持 `M*`、`R*`、`C*`。
- 端口名表达方向：`DIN`、`DOUT`、`CLK_IN`、`VDD`、`VSS`；并行接口用 `Q[0]…`。
- 布局按信号流：输入/时钟在左，功能级联居中，输出在右；电源/偏置/测试分区。
- 不要用大量文字标签代替模块边界。

### 8.1 导入 `.subckt`（保留层次 + 自动降噪）

调用 `POST /api/import/subckt` 时建议显式传以下参数，避免把大电路直接打平成满屏器件和走线：

```json
{
  "library_id": "lib_cells_28nm",
  "subckt": "top_block",
  "base_version": 0,
  "flatten_subckts": false,
  "merge_parallel": true,
  "hide_bulk_wires": true,
  "label_global_nets": true
}
```

- `flatten_subckts: false`：保留 `X` 子电路为 `BLOCK`（含依赖 `.subckt` 定义），不要默认展开；默认值为 `true`（兼容旧示例）。
- `merge_parallel: true`：自动合并 `type / model / w / l / D / G / S / B / nf` 完全一致的并联 MOS，累加 `m`。
- `hide_bulk_wires: true`：衬底脚 `B` 不进中间信号通道（`B==S/D` 时贴身短接，否则贴网标）。
- `label_global_nets: true`：`clock` / `control` / `bus` 及扇出 `>= 5` 的网络改为局部短引线 + 网名标签。

### 8.2 智能重排与 `layout_hint`

当需要重排未封装或未命中精确模板的 MOS 管时，使用 `arrange_sheet` 并附带语义提示 `layout_hint`（器件可直接传名字，大小写不敏感）：

```json
{
  "op": "arrange_sheet",
  "layout_hint": {
    "net_roles": { "AVDD": "power", "AVSS": "ground", "VBIAS": "control" },
    "flow_order": ["M_IN", "M_CAS", "M_OUT"],
    "symmetry_pairs": [["M_L", "M_R"]],
    "prefer_label_nets": ["CLK_I", "CLK_Q"],
    "hide_bulk_ties": false
  }
}
```

- `net_roles`：覆盖默认网名角色识别（`power / ground / clock / control / bus / input / output / signal`）。
- `flow_order`：指定从左到右的列顺序。
- `symmetry_pairs`：把右管水平镜像并自适应反转衬底短接方向，方便摆成对称差分对/电流镜。
- `prefer_label_nets` / `hide_bulk_ties`：按需标记局部网标或省略衬底短接线。


## 9. 常见错误

| 错误 | 后果 | 正确做法 |
|---|---|---|
| 先 `kind=devices` 拉全部器件 | 上下文爆炸，看不出架构 | 先 `hierarchy` |
| 把 `BLOCK` 内部器件再画到顶层 | 网表重复、端口短路 | 顶层只放实例 |
| 用标签把器件圈起来叫模块 | 没有 `.subckt`、无法复用 | `POST /api/modules/package` |
| 把线束 `Q` 当一根总线 | 网表短路/节点不存在 | 用 `Q[0]`…独立成员 |
| 封装后直接删原器件 | 端口网络丢失 | 先记录端口、放实例、再删 |
| 改模块库文件手写 `subckt` | 与符号/端口脱节 | 重新封装新版本 |
| 不带 `base_version` 重试 | 覆盖别人修改 | 409 后重新读取 |

## 10. 完成前检查清单

- [ ] 顶层是否只有 `BLOCK` 实例和接口连线，没有把模块内部器件平铺回来？
- [ ] 每个实例的 `pins[].net` 是否都接上，是否有悬空端口？
- [ ] `GET /api/netlist` 是否包含预期的 `.subckt` 和 `X...` 实例，且 `errors=[]`？
- [ ] 阵列是否按“一个参数化决策”描述，而不是逐个成员描述？
- [ ] 线束是否明确说明“成员独立”，没有写成总线？
- [ ] 探针是否只加在真正需要观察的节点/支路上？
- [ ] 修改是否带 `base_version`，是否处理了 `pending_review`？
- [ ] 是否用人类语言向用户汇报了“顶层框图 + 本次改动 + 验证结果”？

## 11. 给 AI 的启动提示词

把下面这段和本文件一起给任何 AI：

```text
你接入的是 ic_plato。先读 /api/ai/help?topic=architecture 和 topic=hierarchy。
读取电路时先 GET /api/ai/hierarchy，先看模块实例、端口网络、阵列和线束；
只有需要核对外观/参数时才读平铺器件。模块是黑盒，禁止把内部器件重新画到顶层。
需要封装时用 POST /api/modules/package，放置用 op=add_block（可只传 module_id）。
所有修改走 /api/ai/apply 并带 base_version；409 重新读取，不重放旧版本。
线束 Q[0:40] 是 41 根独立线，不是总线。阵列是一个参数化决策，不是 n 个独立器件。
```

## 12. 最小示例：把扁平簇封装成模块

```text
1. GET /api/ai/hierarchy
   → instances=[], flat_devices=240, flat_by_type={NMOS:160, PMOS:80}
2. 告诉用户：当前是扁平电路，建议把 TX 输出级封装成 TX_DRIVER
3. GET /api/ai/circuit
   → 取输出级 device_ids、端口网络 id、base_version
4. POST /api/modules/package
   {"name":"TX_DRIVER","device_ids":[...],"port_names":["DIN","DOUT","VDD","VSS"]}
5. POST /api/ai/apply dry_run=true
   {"op":"add_block","module_id":"mod_tx_driver","name":"X1","layout":{"x":400,"y":0}}
6. 确认 diff 只增加 1 个实例；再正式 apply
7. 记录原端口网络 → 删除原输出级器件和内部导线 → 重新把顶层网络接到 X1 引脚
8. GET /api/netlist，确认顶层是 X1，内部在 .subckt TX_DRIVER 里
```
