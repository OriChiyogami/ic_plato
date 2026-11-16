# ic_plato 更新日志

## 2026-11-17 · 封装 API、层次读取与 AI Skill

- 新增模块封装 API：
  - `GET /api/modules` 列出模块库；
  - `GET /api/modules/{id}` 取完整 `.subckt` 定义；
  - `POST /api/modules/package` 把选中器件封装成模块（支持 `port_net_ids` 或 `port_names`；
    同名模块默认拒绝，需用版本名或显式 `overwrite=true`）；
  - `DELETE /api/modules/{id}` 只删库，不影响已放置实例。
- `add_block` 现在支持 `module_id`，AI 不需要内联整个模块 JSON。
- 新增 `GET /api/ai/hierarchy`，并支持 `GET /api/ai/circuit?include_hierarchy=true`：
  先返回模块实例、端口网络、阵列、线束、扁平器件统计，避免 AI 一上来读 2775 个平铺器件。
- 封装模块保存 `port_net_ids` / `port_names`，`Q[0]` 端口会自动排成线束外观。
- 帮助文档新增 `hierarchy`、`modules` 主题，接入提示词改为“封装优先”。
- 新增 AI Skill：`skills/ic-plato-circuit-design/SKILL.md`，并安装到
  `~/.workbuddy/skills/ic-plato-circuit-design/SKILL.md`。包含读取顺序、
  界面动作与 API 语法一一对应表、封装/阵列/线束/探针规范、常见错误和完成检查清单。
- 修复器件移动时 T 型结点不动的问题：接在引脚上的分支如果另一端搭在另一条导线上，
  结点会沿宿主线段滑动，分支保持水平/垂直；端对端共享的拐角也会一起搬，避免两条线脱开。


## 2026-11-16 · 大规模电路编辑与 Virtuoso 式交互

### 规则阵列（不是旧的分组折叠）

- `create_array` 现在以**一个基准器件**复制 n 个：`count`、`pitch_x/pitch_y`、`name_pattern`、`param_exprs`。
- `param_exprs` 里的参数按 `i`（从 0 开始）求值，例如 `"w": "(1+i)*1u"`；支持 `(1+i)um`、`30n` 等写法。
- 列进 `param_exprs` 的参数由阵列统一控制，不能单独改成员；未列出的参数改一个，全组同步。
- 阵列只同步属性，成员在画布上的位置仍可自由拖动；`update_array` 可增删成员并重算参数。
- 旧的多器件分组仍兼容，但推荐使用新规则阵列。

### 线束（wire bundle，不是总线）

- 明确语义：`Q[0:40]` 是 **41 根彼此独立的线**，粗线只是视觉归并，不产生公共节点。
- `BUSTAP` 分线器：左侧 n 个单线引脚，每个引脚按成员名（如 `Q[3]`）成为独立网络；右侧是线束端口，仅作图形汇聚。
- 两端分线器成员名相同即表示同一根线；也可以直接用 `Q[3]` 网名标签跨图纸连接。
- 线束本身不参与网表，不会出现 `v(Q)` 之类的公共节点。
- 封装模块时，`Q[0]…Q[n]` 端口会排在同一侧并在符号上画成一条粗线束，内部仍是独立端口。

### 走线与画布

- 走线工具（`R`）：单击起点，移动鼠标显示正交折线，单击转向，点引脚/导线或 Enter 结束；Esc 取消，Backspace 回退一个折点。
- 导线端点可以落在另一条导线的中间，形成 T 结点；双击导线可在该处插入显式结点并拆成两段。
- 禁止重复绘制两点之间的相同导线。
- 器件本体周围有禁布区，手动走线穿过本体时会被拒绝；引脚位于禁布区外一个格点。
- 器件移动/旋转时不再因为“可能短路”拒绝操作：旧线从引脚处断开并按新位置重接。
- 框选：拖动空白区域，只有**完全框住**的器件、导线、线束、标签才会被选中；Ctrl 可加选。
- 选择模式 `S`、走线 `R`、网名 `N`、线束 `B`、探针 `P`，旋转改为 `Ctrl+R`。

### 网名标签

- 标签可直接钉在器件引脚上，器件移动时标签跟随。
- 同名标签把分离导线并成同一 SPICE 节点；`Q[3]` 会映射为合法节点名 `Q_3`。

### 仿真

- 新增 DC 扫描、噪声、传输函数分析；保留 OP / 瞬态 / AC。
- 探针：点导线测节点电压，点器件引脚测支路电流；有探针时只保存探针曲线，没有探针时保存全部节点。
- 仿真设置保存为工程目录 `sim.json`（格式 `ic_plato.sim/1`），AI 可通过 `PUT /api/sim/setup` 或直接写文件。
- 仿真结果同时保存为 `results/<run_id>.csv`（首列 scale，复数曲线附 `_phase` 列），支持从 CSV 重新加载。
- 工程目录固定包含：`project.json`、`circuit.json`、`netlist.cir`、`sim.json`、`results/`、`runs/`、`history.jsonl`、`project.log`。

### AI 协作

- AI 进入接口时调用 `POST /api/ai/hello {"name": ...}` 登记在线名字。
- 每个阶段调用 `POST /api/ai/progress {"text": "正在…"}` 用人类语言汇报；界面只显示名字和这些句子，不再显示命令行/状态码。
- 提交成功后系统自动追加“已修改：…”。
- 帮助文档新增 `files`、`presence` 主题，并更新阵列、线束、探针、扩展分析的字段说明。
