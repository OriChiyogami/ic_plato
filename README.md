<img src="assets/ic_plato_logo.png" width="88" align="right" alt="ic_plato" />

# ic_plato — 晶体管级原理图与仿真平台

面向「人类工程师 + AI 共同设计晶体管级电路」的平台：原理图编辑、参数编辑、工作点标注、
真实 ngspice 仿真与波形查看。人类界面与 AI 接口共用同一份电路数据和同一套校验逻辑。

提供两种运行方式，**核心完全相同**（同一份 Store、同一套 ops、同一份网表）：

| 方式 | 入口 | 说明 |
|---|---|---|
| **桌面版（推荐）** | 双击 `启动 ic_plato.bat` | 原生 Qt 窗口，不依赖浏览器；内置 AI 接口 |
| 浏览器版 | `python -m uvicorn app.main:app --port 8017` | 便于远程/多窗口查看，接口一致 |

> 第一版目标是一个**小而完整、端到端可运行**的闭环，不是完整 PDK 工具链。

---

## 1. 运行环境

| 组件 | 版本（本机已验证） | 说明 |
|---|---|---|
| Python | 3.13.14 | 后端 FastAPI |
| Node.js | 22.22.2 / npm 11.17 | 前端 Vite + React + TypeScript |
| ngspice | ngspice-47（`ngspice_con.exe`） | 本地独立进程运行 |

ngspice 路径按以下顺序自动探测，也可用环境变量指定：

```
NGSPICE_EXE=D:/IC_Rebuild/tools/Spice64/bin/ngspice_con.exe
```

探测顺序：`NGSPICE_EXE` → `D:/IC_Rebuild/tools/Spice64/bin/ngspice_con.exe`
→ `C:/Program Files/ngspice/bin/ngspice_con.exe` → `which ngspice`。

## 2. 安装

```bash
# 后端 + 桌面版
python -m pip install -r backend/requirements.txt
python -m pip install -r requirements-desktop.txt

# 前端（只有要用浏览器版时才需要构建）
cd frontend
npm install
npm run build
```

## 3. 启动

### 桌面版（推荐）

两种打开方式，任选其一：

| 方式 | 说明 |
|---|---|
| `dist_win\ic_plato\ic_plato.exe` | **软件启动本体**，直接双击即可；可右键“发送到 → 桌面快捷方式” |
| `启动 ic_plato.bat` | 从源码运行（需本机 Python） |

也可以命令行启动：

```bash
python run_desktop.pyw
```

打开的是原生窗口（Qt），没有浏览器、没有地址栏。

**AI 接口随软件自动开启**（只监听 `127.0.0.1`），无需点任何按钮；关闭软件即停。
默认端口 8017，被占用会自动退到 18017 / 28017，实际地址在「AI 控制台 → 接口与权限」。
「协作动态」显示在线 AI 名字和它们用人类语言写的进展，不再展示命令行日志；不想开就设 `ICPLATO_NO_HTTP=1`。
需要让另一台机器/云端 AI 访问时设 `ICPLATO_HOST=0.0.0.0`（会暴露到局域网，慎用），
界面会显示对应的局域网地址。

### 桌面工作台

左侧搜索器件、模型或封装模块，中央编辑原理图，右侧看属性、网络、仿真和历史。按 `Ctrl+O` 打开「项目管理器」：项目是顶层目录，展开可查看电路图，右键可移动、归档、恢复或删除。归档保留网表、版本和仿真；删除项目容器时，其电路图会移到「未归类」，删除单张电路图才会永久删除其数据。按 **F5** 运行当前仿真设置。工具名称旁的图标用于辨认模式，悬停可看快捷键。滚轮缩放和 **F** 适应窗口使用短动画；「显示 → 界面动效」可关闭。**Ctrl+Alt+A** 显示或收起底部 AI 控制台。

![桌面工作台：CMOS 反相器](evidence/editor-workspace.png)

### 画布操作（Virtuoso 风格）

| 操作 | 快捷键/方式 |
|---|---|
| 选择 / 框选 | `S`；拖动空白处框选，完全框住的器件和导线才会选中；`Ctrl` 加选 |
| 走线 | `R`；单击起点，移动鼠标，**单击转向**，点引脚/导线或 `Enter` 结束 |
| 网名 | `N`；点引脚或导线后输入名称；支持 `IN{i}`、`A{char(i)}` 连续命名，Esc 退出；钉在引脚上的标签会跟随器件 |
| 批量连线 | `B`；选择阵列或模块引脚，预览如 `DATA[7:0]` 的逐位映射后连接 |
| 探针 | `P`；点导线测电压，点器件引脚测电流 |
| 旋转 | `Ctrl+R`；`F` 适应窗口；`Del` 删除选中；`Esc` 取消当前操作 |

规则阵列：选中一个基准器件 → 编辑菜单「以选中器件批量生成阵列…」→ 数量、间距、`i` 表达式（如 `(1+i)*1u`）。
选中任一成员时其他成员会浅色高亮；属性栏同时显示器件参数和阵列属性。受规则控制的参数以
「阵列值 + 自身偏移」显示，阵列值只读，单个成员只改自身偏移；「让此器件脱离阵列…」
可以选择其余成员保持原序号或自动补位。

线束分线器：左侧器件栏「线束分线器」，属性里填 bundle 名和成员列表。

检查结果里的错误/警告可以直接点击：画布会缩放到问题器件/导线/网名，并用红色虚线框闪烁标注。
画布右键提供选择/走线/网名/线束/探针、旋转、镜像、删除、阵列规则、脱离阵列、适应窗口和属性。
器件本体周围是禁布区，引脚留在框外；走线预览和移动器件后的重布线都会自动正交绕开。
线束输出端按 `Q[0:n]` 显示；同宽线束可逐根对接，接单线会给出 warning，宽度不同会报 error。

复制粘贴：`Ctrl+C` / `Ctrl+V` / `Ctrl+X`，支持器件、导线、线束、标签和探针。
引脚旁默认显示所属网络名（可在“显示”菜单关闭）；右侧“网络”页可浏览全部网络，
点一条网络会高亮它的所有引脚和导线。
开发/维护/DEBUG 入口见 `docs/DEV_GUIDE.md`。
**移动不是重新接线。** 框选器件和线后从选中对象起拖，整组只移动一次；单独移动器件时只拉伸原来接通的线，尽量保留手画折点。端点与引脚重合才算接通；隔一格不会被吸上。线端搭在另一条线上是 T 接点，两条线中段十字交叉不自动连接。可能并网或断网的落点会给出原因，不会保存。

拖动中看到的是将要提交的电路；**Esc** 取消不留历史，松手提交一次，**Ctrl+Z** 整组撤销。若 AI 已更新这张图，先看新版本再拖。浏览器使用同一后端预览单个器件；多选、线束等完整编辑工具在桌面版。
符号编辑器：滚轮缩放，中键/右键/Alt+左键平移；自动画框会把引脚留在框外；
数组引脚收束后只显示一个数组端口，不会用一根竖线把四个脚连起来。
模块实例可改实例名、看模块名/id/位置；模块文件丢失时显示 `LOST`，右键可重新链接。
束线器放置前可配置左右两侧分组，例如左侧 `Q[1:3]; Q[4:6]; Q[7]; Q[8]`，
右侧 `Q[1:5]; Q[6:7]; Q[8]`；线束从已有端口起画会自动继承名称和成员。

自定义仿真：仿真菜单「运行自定义仿真脚本…」或仿真页「自定义脚本…」。脚本格式
`ic_plato.simscript/1`，可写分析类型、设置、`vectors` 采集表达式、`.meas`/`control` 和
`plots` 绘图指令；保存到工程 `simulations/<name>.json`，下次可直接运行。

### AI 使用（封装优先）

AI 读取电路时先看层次，不要直接拉平铺器件：

```http
GET  /api/ai/hierarchy
GET  /api/ai/circuit?include_hierarchy=true
```

`GET /api/ai/circuit` 默认已经带回 `hierarchy`（模块实例、端口网络、阵列、线束、扁平器件统计）；`include_hierarchy=false` 才会省略。

封装与实例化：

```http
POST /api/modules/package
{"name":"TX_DRIVER","device_ids":["dev_a","dev_b"],"port_names":["DIN","DOUT","VDD","VSS"]}

POST /api/ai/apply
{"base_version":12,"ops":[{"op":"add_block","module_id":"mod_tx_driver",
 "name":"X1","layout":{"x":400,"y":0}}]}
```

`GET /api/modules` 列模块，`GET /api/modules/{id}` 看 `.subckt`，`DELETE /api/modules/{id}` 只删库、不影响已放置实例。

完整的 AI 操作规范在 [`skills/ic-plato-circuit-design/SKILL.md`](skills/ic-plato-circuit-design/SKILL.md)，
包含“界面动作 ↔ API 语法”一一对应表、封装/阵列/线束/探针示例和完成检查清单。
也可以直接 `GET /api/ai/help?topic=hierarchy` / `?topic=modules`。

### 浏览器版

```bash
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

浏览器打开 <http://127.0.0.1:8017/>（后端直接托管 `frontend/dist`）。

> 两者不要同时开：都会占用 8017 端口并各自持有一份 Store。桌面版已经内置服务，
> 平时只需要开桌面版。

开发模式（前端热更新，接口自动代理到 8017）：

```bash
cd frontend && npm run dev     # http://127.0.0.1:5173
```

首次使用或模型库丢失时，重建库注册与示例工程：

```bash
cd backend && python -m app.bootstrap     # 注册 libraries/ 下的模型库与单元库
python tools/make_examples.py             # 生成 4 个示例工程
```

## 4. 目录结构

```
ic_plato/
├─ backend/app/
│  ├─ model.py         电路文档数据结构（器件/导线/标签/稳定 ID）
│  ├─ symbols.py       符号与引脚坐标（唯一来源，前端通过 /api/symbols 读取）
│  ├─ connectivity.py  由几何推导电气网络（区分交叉与连接）
│  ├─ units.py         SPICE 单位解析与合法性检查
│  ├─ library.py       工艺库注册、解析、库描述文件、工艺角
│  ├─ spice_import.py  受限 .subckt 导入（展开为晶体管级 + 自动布局）
│  ├─ netlist.py       由电路文档生成网表（唯一来源）
│  ├─ ops.py           操作层：人类与 AI 共用的唯一修改入口
│  ├─ store.py         工程持久化、版本、撤销/重做、差异
│  ├─ sim.py           快照 + ngspice 进程 + wrdata 解析
│  ├─ main.py          FastAPI 路由（界面与 AI 接口）
│  └─ smoke.py         后端核心自测（不经过 HTTP）
├─ desktop/            桌面版（PySide6）
│  ├─ core.py          直接复用后端 Store/ops/sim（与 HTTP 同一实例）
│  ├─ canvas.py        原理图画布（QWidget 自绘 + 交互）
│  ├─ waveform.py      波形查看器（多曲线/缩放/双游标）
│  ├─ panels.py        属性 / 仿真 / 历史 / AI 面板
│  └─ app.py           主窗口 + 内嵌 HTTP 服务
├─ frontend/src/       React + SVG 原理图编辑器、波形查看器（浏览器版）
├─ assets/             图标（ic_plato.ico 多尺寸 / logo png）
├─ libraries/          模型库副本 + registry.json + *.devlib.json 库描述
├─ projects/           工程（每个工程一个目录，含 runs/ 仿真快照）
├─ examples/ai_client.py   AI/脚本调用示例客户端（可直接运行）
├─ tools/              示例生成、验收、界面检查、图标与快捷方式、打包
├─ docs/               使用说明、AI 接口示例、验收报告
└─ evidence/           验收截图与日志
```

## 5. 六十秒上手

1. 顶栏左侧下拉选 `02_cmos_inverter`。
2. 右侧「仿真」页 → 分析类型选 **OP 工作点** → 点「运行仿真」。
3. 画布上出现节点电压与器件电流/Vgs/Vth 标注；右侧同时给出工作点表格。
4. 点画布上的 `MN` 文字选中管子 → 右侧「属性」页可直接改 `Width W`，回车后网表立刻更新。
5. 分析类型切 **瞬态** → 运行 → 底部出现波形，可滚轮缩放、拖动平移、点击放置游标 A/B。

## 6. 示例工程

| 工程 | 内容 | 用途 |
|---|---|---|
| `01_rc_lowpass` | 脉冲源 + 1k + 1n | 阶段 1：τ=1µs 校验 |
| `02_cmos_inverter` | nch28/pch28 反相器 + 10fF 负载 | 阶段 2：D/G/S/B、OP 标注、改 W |
| `03_cmos_latch` | 从 `cells_28nm.lib` 导入的 CMOS 锁存器（10 管） | 阶段 3：内部节点、改尺寸对比 |
| `04_rc_ac` | 带 AC 幅度的 RC | AC 小信号与 -3dB 校验 |
| `05_tx_eye` | PRBS(PWL) 驱动 + CMOS 反相器 | 发射机**眼图**、FFT、边沿统计 |

## 7. 库与模型的来源/性质（重要）

平台**不内置任何工艺模型**，也不修改模型文件；`libraries/` 里是现有工程的只读副本：

| 文件 | 类型 | 性质标注 |
|---|---|---|
| `predictive28.lib` | `.model` 工艺模型（BSIM4 level=54） | **预测性模型，非代工厂 PDK，不可签核** |
| `predictive28_ff.lib` / `_ss.lib` | 同上，不同工艺角 | 预测性模型 |
| `cells_28nm.lib` | `.subckt` 单元封装（inv/nand2/mux2/latch…） | 用户自建单元库，**不是工艺模型** |

工艺角在「仿真」页选择（`tt` / `ff` / `ss`），会写入该次仿真快照。
库描述文件 `libraries/lib_*.devlib.json` 负责「器件显示名 ↔ 符号 ↔ 引脚映射 ↔ 模型名 ↔
默认实例参数 ↔ 工艺角」，可手工编辑；**实例参数（W/L）存在电路里，模型参数留在模型卡里，
两者分开管理**。

## 7.4 后台仿真与并发

- 仿真在后台线程执行（快照、ngspice、结果解析都不在 UI 线程），运行期间可以继续编辑电路；
  期间改过电路的话，结果会明确标记为"对应修改前的电路"。
- 「仿真」页有 **并发数** 与 **批量 / 工艺角…**：分析 × 工艺角并发跑，
  每个任务一个独立 ngspice 进程，直接吃多核；结果汇总成带指标的表，双击可载入波形。

## 7.5 AI 自服务接口说明

`GET /api/ai/help` 从代码现场生成接口文档（目录 / 按 topic / 关键词搜索），
AI 接进来先查一次即可，不需要人再贴文档。详见 `docs/usage.md` 第 13 节。

给别的 AI 的入口：桌面版「AI 控制台 → 接入说明」→ **复制接入说明**（或 `GET /api/ai/entry`），
整段粘过去即可，见 `docs/ai_entry.md`。

## 8. 打包成 exe（可选）

```bash
python -m pip install pyinstaller
python tools/build_exe.py
```

产物在 `dist_win/ic_plato/`，双击其中的 `ic_plato.exe` 即可运行；
构建仅更新程序和运行库，不复制或覆盖工程、模块、模型库与结果。浏览器资源取自已构建的 `frontend/dist/`。在本仓库内启动 EXE 默认使用仓库的数据；可设 `ICPLATO_HOME` 指向独立目录测试。

## 9. 当前边界

见 `docs/FEATURE_MATRIX.md` 与 `docs/KNOWN_ISSUES.md`。原理图、行为/晶体管模型与 ngspice 分析不是版图/DRC/LVS 工具链。MCP 尚未接入（先提供本地 REST API
与示例客户端）。


AI 端到端结果链路：`/api/results/register` 注册派生结果，`/api/channel/sdd21` 做 Touchstone 匹配信道，
`/api/results/{id}/eye` 取眼图指标，`/api/ui/show` 让桌面打开同一结果视图；完整契约见 `GET /api/ai/help` 的
`results`、`postproc`、`channel`、`ui` 主题。


AI 可先 `GET /api/actions` 发现全部可调用动作；电路改动走 `/api/circuit/apply`，
桌面选择/缩放/工具/保存等走 `/api/ui/command`。


AI 控制台已从右侧检查器独立为底部全局 dock；其中的“完全信任 AI”会写入数据根目录
`ai_global.json`，开启后跳过 AI review，跨工程/重启保持。


论文测量准备：`/api/recipes` 保存可重跑配方，`/api/measure/pam|dac|pll|pnoise`
提供 PAM/DAC/PLL/Pnoise 测量引擎；`/api/capabilities` 区分已验证、可用未验证和需外部引擎。
`reference=true` 的 `/api/results/{id}/eye` 使用参考位眼高，未加时是几何眼图。

点击工具栏当前工程名称或按 `Ctrl+O`，可搜索全部工程或查看最近打开的工程。
双击封装实例或按 `Shift+E` 打开原理图；编辑符号是独立操作。
器件放置使用完整引脚外沿最小间距，阵列间距也会校验。


工程管理新增 Worktree、Check and Save、封装结构树、重新封装引脚确认和未连接线束清理；
API 入口见 `/api/ai/help?topic=projects` 和 `/api/actions`。


重构/交接入口：`HANDOFF.md` → `docs/PRODUCT_REQUIREMENTS.md` / `docs/HANDOFF_REQUIREMENTS.md` / `docs/FEATURE_MATRIX.md` / `docs/CODE_STRUCTURE.md`。
