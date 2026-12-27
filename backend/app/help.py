"""AI 自服务帮助：从代码里现场生成接口说明，避免文档和实现脱节。

AI 接入后先 `GET /api/ai/help` 拿到目录，再按 topic 取需要的部分即可，
不需要人肉同步文档。
"""
from __future__ import annotations

from typing import Any

from . import symbols
from .library import LibraryRegistry
from .model import SimSettings

VERSION = "2.0"
SECTIONS: list[tuple[str, str]] = [
    ("overview", "这个平台能做什么、数据模型是什么"),
    ("endpoints", "全部 HTTP 端点（从运行中的路由表生成）"),
    ("ops", "可提交的操作列表与字段（人机共用）"),
    ("schema", "器件类型、参数、模型与符号引脚"),
    ("sim", "仿真设置、分析类型、自定义 .meas / 控制命令"),
    ("results", "结果注册表：原生 run / 派生结果 / CSV / 稳定 result_id"),
    ("postproc", "后处理：眼图指标 / FFT / 统计"),
    ("channel", "Touchstone .s4p 匹配 Sdd21 信道后处理"),
    ("ui", "让桌面 Qt 主线程打开结果视图并查询 shown/failed"),
    ("actions", "AI 动作目录：鼠标/键盘可做动作到 HTTP / ops / UI 命令的映射"),
    ("paper", "论文仿真：P0 参考眼高/配方、P1/P2 能力矩阵与未实现边界"),
    ("measure", "PAM3/PAM4、DAC、PLL、Pnoise 测量入口与口径"),
    ("projects", "项目目录、电路图、Worktree、Check/Save 与封装树"),
    ("policy", "权限策略与审阅流程"),
    ("errors", "错误码与常见失败原因"),
    ("flow", "推荐调用顺序（含代码片段）"),
    ("changelog", "能力变更记录"),
    ("raw_import", "完整 SPICE 网表原样导入、dry-run 诊断与 base_version"),
    ("architecture", "大规模电路按功能模块分层、阵列化和规范布局的设计约束"),
    ("files", "工程目录结构：circuit.json / netlist.cir / sim.json / results/*.csv / project.log"),
    ("presence", "AI 在线名字与人类语言进展上报（/api/ai/hello、/api/ai/progress）"),
    ("hierarchy", "AI 读取顺序：先看模块实例/端口/阵列/线束，再看扁平器件"),
    ("modules", "封装为模块、模块库、实例化：/api/modules/package + op=add_block"),
    ("custom_sim", "AI 自定义仿真脚本：分析 + 采集向量 + .meas/control + 绘图指令，可保存复用"),
]


def _op_specs() -> dict[str, dict[str, Any]]:
    return {
        "add_device": {"class": "topology", "fields": {
            "type": "R C L V I NMOS PMOS GND（BUSTAP 仅旧图兼容）", "name": "可选，省略自动编号",
            "params": "见 schema", "model": "{library_id, model}",
            "layout": "{x, y, rot, mirror}"}, "example": '{"op":"add_device","type":"R","name":"R1","params":{"r":"1k"},"layout":{"x":200,"y":300}}'},
        "delete_device": {"class": "topology", "fields": {"device_id": "器件 id"}},
        "update_device": {"class": "param", "fields": {
            "device_id": "器件 id", "name": "改名", "params": "参数补丁",
            "array_offsets": "阵列成员的自身偏移 {参数: 带单位数值}",
            "model": "换模型", "locked": "锁定/解锁"},
            "example": '{"op":"update_device","device_id":"dev_ab","params":{"w":"2u"}}'},
        "move_device": {"class": "param", "fields": {
            "device_id": "器件 id", "x": "网格坐标", "y": "网格坐标",
            "rot": "0/90/180/270", "mirror": "bool"},
            "note": "平移、旋转和镜像会按原引脚接线。目标位置改变网络连接时会返回原因。"},
        "move_selection": {"class": "param", "fields": {
            "device_ids": "器件 id 列表", "wire_ids": "导线 id 列表", "bundle_ids": "线束 id 列表",
            "label_ids": "网名 id 列表", "dx": "水平位移", "dy": "垂直位移",
            "rotate": "可选，相对旋转角度（90 的倍数）", "assist": "可选，尝试附近合法位置"},
            "note": "相对锁定组选中任一成员即可整体移动、绕共同锚点旋转。外部导线随原接点伸缩。"},
        "lock_layout": {"class": "meta", "fields": {"device_ids": "至少两个未分组的器件 id"},
                        "note": "锁定组内相对布局，不锁定整组的位置，不改变电气连接。"},
        "unlock_layout": {"class": "meta", "fields": {"device_ids": "各目标组的任意成员 id"}},
        "add_wire": {"class": "topology", "fields": {"points": "[[x,y],...] 正交折点",
                                                      "open_ends": "可选 [起点, 终点] 是否有意断开"},
                      "note": "导线端点落在引脚或另一条导线上才算连接；端点落在导线内部形成 T 结点。不要穿器件本体。"},
        "update_wire": {"class": "topology", "fields": {"wire_id": "导线 id", "points": "新折点"}},
        "delete_wire": {"class": "topology", "fields": {"wire_id": "导线 id"}},
        "split_wire": {"class": "topology", "fields": {"wire_id": "导线 id", "x": "结点 x", "y": "结点 y"},
                        "note": "在导线内部插入显式结点并拆成两段"},
        "clean_wires": {"class": "topology", "fields": {}, "note": "裁剪悬空线头、删除游离导线、合并冗余分段；保留有意断开的线头。"},
        "arrange_sheet": {"class": "topology", "fields": {
            "device_ids": "可选，局部重排的器件 id 列表",
            "layout_hint": "可选语义提示：{net_roles, flow_order, symmetry_pairs, prefer_label_nets, hide_bulk_ties}（器件可用名或 id）"},
            "example": '{"op":"arrange_sheet","layout_hint":{"net_roles":{"AVDD":"power","VBIAS":"control"},"flow_order":["M1","M2"],"symmetry_pairs":[["ML","MR"]]}}',
            "note": "不传则全局重排，布局锁定组作为整体移动；局部不移动区外器件或已锁定的组。未命中精确模板的 MOS 会走 D-S 纵向分层 + G->D 横向流兜底，并保留引脚网络和 SPICE 节点名。"},
        "connect_pins": {"class": "topology", "fields": {
            "from": "{device,pin}", "to": "{device,pin}", "waypoints": "可选折点"},
            "example": '{"op":"connect_pins","from":{"device":"V1","pin":"p"},"to":{"device":"R1","pin":"1"}}'},
        "connect_bus": {"class": "topology", "fields": {
            "bus": "DATA[7:0]（保留方向）",
            "from": "{array_id,pin,indices} 或 {device_id,pins}（pins 为 A[7:0] 或有序引脚名数组）",
            "to": "与 from 同形，可省略以接入命名总线"},
            "example": '{"op":"connect_bus","bus":"DATA[7:0]","from":{"array_id":"arr_x","pin":"1",'
                       '"indices":"7:0"},"to":{"device_id":"blk_x","pins":"D[0:7]"}}',
            "note": "按各自下标顺序逐位连接，不创建粗线/分线器。先用 dry_run 查看 summary；宽度不匹配、短接或命名冲突会原子拒绝。"},
        "add_label": {"class": "topology", "fields": {"text": "网名", "x": "坐标", "y": "坐标"}},
        "update_label": {"class": "topology", "fields": {"label_id": "标签 id", "text": "新名"}},
        "delete_label": {"class": "topology", "fields": {"label_id": "标签 id"}},
        "paste_selection": {"class": "topology", "fields": {
            "devices": "要复制的器件 model_dump 列表", "wires": "导线列表",
            "labels": "标签列表", "probes": "探针列表", "dx": "X 偏移", "dy": "Y 偏移"},
            "note": "复制为新的 id/名字，导线和锚定标签一起偏移；阵列成员复制后退出阵列"},
        "relink_block": {"class": "topology", "fields": {
            "device_id": "模块实例 id", "module": "模块定义或 module_id"},
            "note": "模块文件丢失/移动后重新绑定；保留实例名和位置，按引脚名迁移连线"},
        "delete_selection": {"class": "topology", "fields": {
            "device_ids": "[]", "wire_ids": "[]", "label_ids": "[]",
            "bundle_ids": "[]", "probe_ids": "[]", "array_ids": "[]"}},
        "set_param_batch": {"class": "param", "fields": {"items": "[{device,params}]"},
                            "example": '{"op":"set_param_batch","items":[{"device":"MN","params":{"w":"4u"}}]}'},
        "set_sim": {"class": "meta", "fields": {
            "analysis": "op|tran|ac|dc|noise|xf", "tran_step": "如 10p", "tran_stop": "如 4n",
            "ac_fstart": "如 1k", "ac_fstop": "如 100Meg", "ac_dec": "每十倍频点数",
            "dc_source": "如 V1", "dc_start": "如 0", "dc_stop": "如 1.2", "dc_step": "如 0.01",
            "noise_output": "如 v(out)", "noise_input": "如 V1", "noise_points": "1",
            "xf_output": "如 v(out)", "xf_input": "如 V1",
            "pz_output_p": "PZ 正输出节点", "pz_output_n": "PZ 负输出节点",
            "corner": "tt|ff|ss", "temperature": "摄氏度",
            "measures": "可选，自定义 .meas 语句数组",
            "extra_control": "可选，附加 ngspice 控制命令数组",
            "extra_analyses": "可选，追加分析行数组，如 [\"tran 1p 2n\"]"},
            "example": '{"op":"set_sim","analysis":"tran","tran_step":"2p","tran_stop":"4n",'
                       '"measures":["meas tran tdr TRIG v(in) VAL=0.5 RISE=1 TARG v(out) VAL=0.5 RISE=1"]}'},
        "set_name": {"class": "meta", "fields": {"name": "工程名"}},
        "create_array": {"class": "topology", "fields": {
            "device_id": "基准器件 id", "name": "阵列名", "count": "数量 2…256",
            "pitch_x": "初始 X 间距", "pitch_y": "初始 Y 间距",
            "name_pattern": "如 {base}_{i}", "param_exprs": "参数→含 i 的表达式，如 {\"w\":\"(1+i)*1u\"}",
            "collapsed": "是否折叠显示"},
            "note": "以基准器件复制 n 个；i 从 0 开始。列进 param_exprs 的参数是阵列值，由规则统一控制；单个成员只能用 array_offsets 加自身偏移。未列出的参数改一个全组同步。位置可自由移动。",
            "example": '{"op":"create_array","device_id":"dev_a","count":8,"pitch_x":120,"param_exprs":{"w":"(1+i)*1u"}}'},
        "toggle_array": {"class": "meta", "fields": {"array_id": "阵列 id", "collapsed": "可选 bool；省略则切换"}},
        "update_array": {"class": "topology", "fields": {
            "array_id": "阵列 id", "name": "新名称",
            "rule": "{count,pitch_x,pitch_y,name_pattern,param_exprs}"},
            "note": "改 count 会增删成员；改 param_exprs 会按 i 重算全组阵列值，并保留每个成员的 array_offsets"},
        "delete_array": {"class": "meta", "fields": {"array_id": "解除分组，不删除成员"}},
        "detach_array_member": {"class": "topology", "fields": {
            "device_id": "要脱离的成员 id", "renumber": "true=其余成员自动补位；false=保持原序号"},
            "note": "脱离后器件保留当前参数（阵列值+自身偏移），array_index/array_offsets 清空"},
        "add_bundle": {"class": "meta", "fields": {
            "name": "线束名", "members": "成员网名数组，如 [\"Q[0]\",\"Q[1]\"]",
            "points": "线束折点"},
            "note": "线束只是把 n 根彼此独立的线画成一条粗线，不产生公共节点；成员仍各有自己的网络。"},
        "update_bundle": {"class": "meta", "fields": {
            "bundle_id": "线束 id", "name": "新名", "members": "新成员数组", "points": "新折点"}},
        "delete_bundle": {"class": "meta", "fields": {"bundle_id": "线束 id"}},
        "add_probe": {"class": "meta", "fields": {
            "kind": "voltage|current", "label": "显示名",
            "target": "voltage: {wire_id/net_id,x,y}；current: {device_id,pin,x,y}"},
            "note": "有探针时仿真只保存探针曲线；没有探针时默认保存全部节点电压"},
        "update_probe": {"class": "meta", "fields": {"probe_id": "探针 id", "label": "显示名", "color": "颜色"}},
        "delete_probe": {"class": "meta", "fields": {"probe_id": "探针 id"}},
        "add_block": {"class": "topology", "fields": {
            "module": "完整模块定义（package 返回值）", "module_id": "模块 id（从模块库读取，二选一）",
            "name": "实例名，自动加 X 前缀", "layout": "{x,y,rot,mirror}"},
            "note": "block_pins 的 name 就是端口名；内部器件不进入顶层网表",
            "example": '{"op":"add_block","module_id":"mod_tx_driver","name":"X1","layout":{"x":500,"y":300}}'},
        "update_block": {"class": "param", "fields": {
            "device_id": "模块实例 id", "shapes": "外观图元数组", "pins": "引脚数组"},
            "note": "改引脚位置时，接在旧位置上的导线端点会自动跟过去"},
    }


def _endpoints(app) -> list[dict[str, Any]]:
    out = []
    for r in app.routes:
        methods = sorted(getattr(r, "methods", []) or [])
        path = getattr(r, "path", "")
        if not path.startswith("/api"):
            continue
        name = getattr(r, "name", "") or ""
        doc = (getattr(r, "endpoint", None).__doc__ or "").strip().splitlines()
        out.append({"method": "/".join(m for m in methods if m not in ("HEAD", "OPTIONS")),
                    "path": path, "name": name, "summary": doc[0] if doc else ""})
    out.sort(key=lambda x: (x["path"], x["method"]))
    return out


def _symbol_table() -> list[dict[str, Any]]:
    rows = []
    for t, sym in symbols.SYMBOLS.items():
        rows.append({
            "type": t,
            "label": sym.get("label", t),
            "pins": [p[0] for p in sym["pins"]],
            "needs_model": bool(sym.get("needs_model")),
            "params": {k: {"label": v.get("label", k), "default": v.get("default"),
                           "unit": v.get("unit"), "choices": v.get("choices")}
                       for k, v in sym.get("params", {}).items()},
        })
    return rows


def _text(topic: str, registry: LibraryRegistry, app) -> str:
    if topic == "raw_import":
        return (
            "POST /api/import/netlist {path, base_version:0, dry_run:true, project_name?, include_dirs?}。"
            "该入口只在完整解析成功后建立独立工程；不修改源文件，不覆盖同名工程，不改当前活动工程。\n"
            "dry_run 返回源文件 SHA-256、行数、include 哈希、顶层器件、递归 X 展开数和 K 互感数。"
            "语法不支持时返回 422 diagnostics，每项包含 file/line/statement/message；不会静默跳过。\n"
            "提交时通过数据层 import_raw_spice 操作和 Store.commit 创建 v1 快照；base_version 必须为 0。\n"
            "原始 deck 全文与 SHA-256 保存在 CircuitDoc，GET /api/netlist 原样返回。已导入原始工程锁定编辑，避免网表与可视化拓扑分叉。"
        )
    if topic == "files":
        return (
            "每个工程是一个独立目录（projects/<id>/）：\n"
            "- project.json   工程元信息、版本、权限策略\n"
            "- circuit.json   权威电路文档（器件/导线/标签/阵列/线束/探针）\n"
            "- netlist.cir    由 circuit.json 生成的 SPICE 网表（不要手改，会被覆盖）\n"
            "- sim.json       仿真操作文件，格式 ic_plato.sim/1，可用 PUT /api/sim/setup 或直接写文件\n"
            "- results/<run_id>.csv  某次仿真的数据点（首列 scale，之后每个观测一列；复数另加 _phase 列）\n"
            "- runs/<run_id>/ 不可变快照（input.cir、run.log、result.json）\n"
            "- history.jsonl / revisions/ 版本历史；project.log 人类可读操作日志\n"
            "GET /api/project/files 列出当前工程文件；GET /api/results 列 CSV；POST /api/results/import 加载 CSV。"
        )
    if topic == "presence":
        return (
            "进入接口后先给自己起名字并保持在线：\n"
            "  POST /api/ai/hello {\"name\":\"你的名字\",\"note\":\"正在做什么\"}\n"
            "每个阶段用人类语言汇报，不要贴命令行：\n"
            "  POST /api/ai/progress {\"name\":\"你的名字\",\"text\":\"正在把 TX 输出级封装成模块\",\"kind\":\"running\"}\n"
            "界面会显示在线 AI 名字和这些句子；成功提交后系统也会自动追加“已修改：…”。\n"
            "GET /api/ai/presence 可读取在线名单和最近进展。"
        )
    if topic == "hierarchy":
        return (
            "读取大型电路时，**先读层次，再读器件**：\n"
            "  GET /api/ai/hierarchy\n"
            "返回：\n"
            "  counts / flat_by_type     各类数量（先判断规模）\n"
            "  instances[]               顶层模块实例：device_id、module、pins[{name,net,dir,bundle}]、bbox\n"
            "  interface_nets[]          模块实例之间实际相连的网络（按模块端口过滤）\n"
            "  arrays[]                  规则阵列：base_device_id、count、pitch、param_exprs\n"
            "  bundles[]                 线束：成员仍是独立网络\n"
            "  module_library[]          已封装模块及引脚名\n"
            "  hint                      推荐阅读顺序\n"
            "也可以 GET /api/ai/circuit?include_hierarchy=true 一次拿全。\n"
            "规则：\n"
            "  1) 先根据 instances + interface_nets 画出顶层功能框图；\n"
            "  2) 把每个 module 当作黑盒，只在需要核对外观/内部实现时才读它的 .subckt 或内部器件；\n"
            "  3) 阵列只用来理解重复单元和参数梯度，不要把 n 个成员展开成 n 个独立设计决策；\n"
            "  4) 线束只用来理解并行接口，Q[0]…Q[n] 是独立网络，禁止当成一根总线；\n"
            "  5) 扁平器件数量很大且没有 instances 时，先按信号流识别功能簇，封装成模块，再继续设计。"
        )
    if topic == "modules":
        return (
            "封装 = 把选中的器件/内部连线生成可复用 .subckt，并保存到模块库。\n"
            "  1) GET /api/ai/hierarchy 或 GET /api/ai/circuit 取 device_ids 和端口网络 id；\n"
            "  2) POST /api/modules/package\n"
            "     {\"name\":\"TX_DRIVER\", \"device_ids\":[...], \"port_net_ids\":[...]}\n"
            "     也可用 port_names 按网名指定端口；端口名 Q[0] 会自动保留为线束分组。\n"
            "     返回 {module, summary, ports, path}；module 里含 pins/shapes/subckt/dependencies。\n"
            "  3) GET /api/modules 列模块；GET /api/modules/{id} 取完整定义；\n"
            "     DELETE /api/modules/{id} 只删库，不影响已经放置的实例。\n"
            "  4) 放置实例：POST /api/ai/apply\n"
            "     {\"op\":\"add_block\",\"module\":<package 返回的 module>,\n"
            "      \"name\":\"X1\",\"layout\":{\"x\":0,\"y\":0}}\n"
            "     实例的引脚按 block_pins 的 name 连接，内部器件不会出现在顶层网表里。\n"
            "重要：package 不会删除原器件；要真正替换成层次，需要再删除原器件、放置 block、\n"
            "把顶层网络接到 block 引脚（建议先 dry_run 检查网表）。不要用标签伪造层次。"
        )
    if topic == "custom_sim":
        return (
            "自定义仿真脚本 = 分析类型 + 设置 + 采集向量 + .meas/control + 绘图指令。\n"
            "保存格式 ic_plato.simscript/1，工程内路径 simulations/<name>.json。\n"
            "接口：\n"
            "  GET  /api/sim/scripts                 列出\n"
            "  GET  /api/sim/scripts/{name}          读取\n"
            "  PUT  /api/sim/scripts/{name}          保存（body 就是脚本 JSON）\n"
            "  DELETE /api/sim/scripts/{name}        删除\n"
            "  POST /api/ai/simulate/custom          运行（body: {script, base_version, save, ai_name}）\n"
            "  POST /api/sim/scripts/{name}/run      运行已保存脚本\n"
            "脚本字段：\n"
            "  analysis: op|tran|ac|dc|noise|xf\n"
            "  settings: 与 sim.json 相同（tran_step/tran_stop/ac_*/temperature…）\n"
            "  vectors: [{\"expr\":\"v(out)\",\"label\":\"VOUT\",\"kind\":\"voltage\"},"
            " {\"expr\":\"@m1[id]\",\"label\":\"IM1\",\"kind\":\"current\"}]\n"
            "  measures: [\"meas tran vmax MAX v(out)\"]\n"
            "  control: [\"let ...\", \"...\"] 追加到 .control\n"
            "  plots: [{\"kind\":\"wave\",\"title\":\"输出\",\"x\":\"time\",\"y\":[\"VOUT\"]},"
            " {\"kind\":\"eye\",\"y\":[\"VOUT\"]}]\n"
            "返回 run_id / result_id 和 plots；用 GET /api/sim/{run_id} 轮询，"
            "GET /api/results/{result_id} 取 series/measures；plots 元数据写入 results/registry.json。\n"
            "桌面版：仿真菜单「运行自定义仿真脚本…」或仿真页「自定义脚本…」可直接编辑、保存、运行；\n"
            "vectors 会直接出现在波形窗口，plots 里的 y 标签用于自动选中要画的曲线。"
        )
    if topic == "architecture":
        return (
            "大型电路必须先做架构，再展开器件。先按系统职责拆顶层：时钟/数据输入、编码或序列化、驱动/FFE、偏置与电源、输出/负载、监测与测试；再逐层拆成有明确端口的功能模块。\n"
            "每个模块都要定义职责、输入/输出/电源端口、关键参数、子模块层级和验证方法；命名体现层级与功能，避免把全部晶体管平铺成无边界的一层。\n"
            "相同器件要用规则阵列批量生成（count + 含 i 的参数表达式），但阵列只是参数管理元数据，不是功能模块或 .subckt。功能层级必须用带明确端口的可复用子电路模块表达；已有模块可以继续封装为父模块。只有接口和层级稳定后再展开或细化晶体管级实现。\n"
            "密集并行信号（如 Q[0:40]）用线束把多根独立线画成一条粗线，两端用分线器按成员名拆合；线束不产生公共节点，禁止把成员短接成一根。\n"
            "布局按信号流方向排列：输入/时钟在左，功能级联居中，输出在右，电源/偏置和测试路径分区；以模块边界和端口连线表达架构，不靠大量文字标签堆信息。\n"
            "实施时分阶段提交：先顶层模块与端口，再逐个模块实现，逐级检查网络、诊断、网表和仿真。每步先重新读取当前 CircuitDoc/version；遇到 409 必须重新 GET 后再设计补丁。不得把简化拓扑冒充原始 deck；完整原始 SPICE 导入工程仍保持只读。"
        )
    if topic == "overview":
        return (
            "ic_plato 是晶体管级原理图 + ngspice 仿真平台。所有数据只有一份 CircuitDoc：\n"
            "- devices（器件，含 params/model/layout）、wires（导线折点）、labels（网名）\n"
            "- arrays（规则阵列：基准器件 + count/pitch + 含 i 的参数表达式）、bundles（线束：视觉归并，成员独立）、probes（仿真探针）\n"
            "- 连接性由几何推导：导线端点落在引脚/导线上才算连接；T 型连接画结点；内部交叉不连接\n"
            "- 线束不是总线：粗线不导电，Q[0]…Q[n] 仍是各自独立的网络\n"
            "- 模块：POST /api/modules/package 封装，GET /api/ai/hierarchy 先看层次，add_block 实例化\n"
            "- 网表永远由 CircuitDoc 生成，不能直接改网表\n"
            "- 每次修改都要带 base_version（乐观锁），冲突返回 409\n"
            "- 仿真绑定不可变快照（电路/模型 sha256/工艺角/温度）\n"
            "典型流程：读 circuit → 提交 ops → 读 netlist 校验 → simulate → 读 results。"
        )
    if topic == "endpoints":
        rows = _endpoints(app)
        return "\n".join(f"{r['method']:9s} {r['path']:42s} {r['summary']}".rstrip() for r in rows)
    if topic == "ops":
        lines = ["提交格式：POST /api/ai/apply {base_version, ops:[...], author:\"ai\"}",
                 "整批原子；任一条失败整批不生效，返回 422 并给出 index。", ""]
        for name, spec in _op_specs().items():
            lines.append(f"## {name}  [{spec['class']}]")
            for k, v in spec.get("fields", {}).items():
                lines.append(f"   - {k}: {v}")
            if spec.get("note"):
                lines.append(f"   注意：{spec['note']}")
            if spec.get("example"):
                lines.append(f"   例：{spec['example']}")
            lines.append("")
        return "\n".join(lines)
    if topic == "schema":
        lines = ["器件类型（type → 引脚 → 参数）："]
        for row in _symbol_table():
            lines.append(f"## {row['type']}  {row['label']}  引脚={row['pins']}"
                         + ("  需要模型" if row["needs_model"] else ""))
            for k, v in row["params"].items():
                ch = f" 可选值={v['choices']}" if v.get("choices") else ""
                lines.append(f"   - {k} ({v['label']}) 默认 {v['default']} {v.get('unit') or ''}{ch}".rstrip())
        lines.append("\n可用模型（库/模型名/类型）：")
        for lib in registry.libs.values():
            for m in lib.models:
                name = m.get("name") if isinstance(m, dict) else getattr(m, "name", "?")
                kind = m.get("type") if isinstance(m, dict) else getattr(m, "type", "?")
                lines.append(f"   {lib.id} / {name} ({kind})")
        lines.append("\nMOS 引脚固定为 D G S B，网表顺序也是 D G S B。")
        return "\n".join(lines)
    if topic == "sim":
        st = SimSettings()
        lines = ["分析类型：op | tran | ac | dc | noise | xf | pz",
                 "设置字段（可用 set_sim 修改）："]
        for f, v in st.model_dump().items():
            lines.append(f"   - {f}: 默认 {v!r}")
        lines += ["", "自定义仿真内容：",
                  "   measures       : ngspice .meas 语句数组，结果会解析进 results.measures",
                  "   extra_control  : 追加到 .control 的命令数组，例如 ['meas tran vmax MAX v(out)']",
                  "   两者都会写进该次运行的快照，可追溯。",
                  "   extra_analyses : 追加分析行数组，例如 ['tran 1p 2n']",
                  "", "探针：doc.probes 非空时只保存探针曲线；点导线=节点电压，点器件引脚=支路电流。",
                  "仿真设置可存入工程根目录 sim.json（格式 ic_plato.sim/1），GET/PUT /api/sim/setup 读写。",
                  "", "POST /api/ai/simulate {analysis, settings, base_version, timeout_s}，settings 里可覆盖上述字段。",
                  "   timeout_s: 请求顶层可选字段，墙钟执行超时秒数；默认 300，范围 0 < timeout_s <= 3600。",
                  "   超时值记录为 snapshot.execution_timeout_s，不修改电路或瞬态停止时间。"]
        return "\n".join(lines)
    if topic == "projects":
        return (
            "项目目录：GET /api/workspace/tree?include_archived=true（默认隐藏归档）。\n"
            "  POST /api/workspace/projects {name}；PATCH /api/workspace/projects/{group_id} {name?,archived?}。\n"
            "  DELETE /api/workspace/projects/{group_id}：移除容器，电路图保留在未归类。\n"
            "  PATCH /api/workspace/circuits/{pid} {group_id?,archived?}：移入项目或归档、恢复单图。\n"
            "兼容接口 /api/projects 操作的是电路图，电路和仿真的 project_id 仍使用原 proj_… ID；"
            "新建电路图 POST /api/projects {name,group_id?}。归档不改变电路版本与仿真结果。\n"
            "Worktree（完整独立 CircuitDoc）：\n"
            "  GET  /api/projects/{pid}/worktrees\n"
            "  POST /api/projects/{pid}/worktrees {name}\n"
            "  POST /api/projects/{pid}/worktrees/{wid}/switch\n"
            "  active Worktree 才是封装源；切换版本会走引脚检查。\n"
            "Check：POST /api/project/check {project_id}；"
            "POST /api/project/check-and-save；GET /api/project/status。\n"
            "  Check = ERC/网表零 error；自动保存仍是草稿，不等于 checked。\n"
            "封装树：GET /api/ai/projects/tree?project_id=...；"
            "节点包含实例数、version、checked、子节点。\n"
            "重新封装：POST /api/modules/repackage\n"
            "  {project_id,module_id,name,device_ids,port_net_ids,symbol_mode,confirm_pin_change}\n"
            "  引脚变化未确认返回 409 pin_change_confirmation；确认后同名引脚继承，"
            "删除/改名引脚保留悬空端点，父工程 checked_version 清零。\n"
            "双击 BLOCK 进 source_project；符号编辑走 Shift+E/右键。\n"
            "数组逐位接线用 connect_bus，先 dry_run 检查 summary；add_bundle 只是旧图形标注。\n"
            "线束清理：GET /api/circuit/bundles/orphans?project_id=...；"
            "POST /api/circuit/bundles/cleanup {bundle_ids,base_version}。\n"
            "Worktree 切换带 force=false：引脚变化会返回确认；确认后 force=true。\n"
            "工程定域：/api/ai/circuit、/api/ai/query、/api/ai/hierarchy、"
            "/api/circuit/apply、/api/modules/package 都支持 project_id。"
        )
    if topic == "measure":
        return (
            "PAM3/PAM4：POST /api/measure/pam\n"
            "  {mode, baud, levels?, reference_symbols?, sample_phase_ui, t, values}\n"
            "  逐眼 eye_height=min(高一级)-max(低一级)，另给 swing、eye_width_ui、RLM；\n"
            "  没有 reference_symbols 时按最近电平判决，有参考时按参考分组。\n"
            "DAC：POST /api/measure/dac {codes, values, bits, ideal_step?, method:endpoint|fit}\n"
            "  返回 DNL/INL/单调性/失码；POST /api/measure/impedance {voltages,currents}。\n"
            "PLL：POST /api/measure/pll {t, freq, reference_freq, lock_ppm, hold_s, vco?}\n"
            "  未锁定返回 locked=false 且不返回锁定后杂散；Kvco 用 /api/measure/pll/tuning。\n"
            "Pnoise：POST /api/measure/pnoise {offset_hz, dbc_hz, carrier_hz, fmin, fmax}\n"
            "  只积分外部 PSS/Pnoise 曲线，FOM 可给 power_mw；不是相噪求解器。\n"
            "所有入口都只做测量，不决定 PAM/PLL/DAC 拓扑。能力状态见 GET /api/capabilities。"
        )
    if topic == "paper":
        return (
            "论文仿真 P0 状态：已验证 reference_eye / geometry_eye / matched_sdd21 / recipe_eye / desktop_show。\n"
            "P0 验收：proj_90ab7486 + run_2ce5e22068，pad_diff，28Gb/s，参考 PRBS7 96..222，\n"
            "TX sample_phase_ui=143.62（47.62+96），RX sample_phase_ui=0.5；\n"
            "TX/RX 参考眼高约 647.589/386.346 mV，127/127；RX swing 约 745 mV。\n"
            "配方：GET/PUT /api/recipes/{name}?project_id=...，POST /api/recipes/{name}/run。\n"
            "能力矩阵：GET /api/capabilities；verified / available_unverified / not_implemented / needs_external_engine。\n"
            "P1/P2 的 PAM、DAC/阻抗、混合模端口、PLL、Pnoise、PEX/EM 不在没有 DUT/引擎时伪造；\n"
            "Pnoise 必须用 PSS/Pnoise 或注册外部结果，普通 .noise/无噪声 FFT 不能替代。"
        )
    if topic == "actions":
        return (
            "GET /api/actions 返回所有可调用动作的稳定 id、分类、传输方式（ops/http/ui）。\n"
            "  · circuit.apply  → POST /api/circuit/apply，所有增删改/移动/连线/阵列/模块都走这里；\n"
            "  · result.*       → 结果注册、眼图、窗口、PNG、桌面显示；\n"
            "  · sim.*          → 单次/自定义/批量仿真、轮询、取消；\n"
            "  · selection/view/tool → POST /api/ui/command（需要桌面版）；\n"
            "  · ui.state       → GET /api/ui/state 查询当前选择、缩放、工具。\n"
            "AI 应先读 actions，再缺什么补什么；不要假设 Qt 控件名。\n"
            "鼠标框选=selection.select/all；滚轮缩放=view.zoom；拖拽平移=view.pan；\n"
            "键盘 S/R/N/B/P=tool.mode；F=view.fit；Del=ops delete_selection。\n"
            "批量仿真：POST /api/sim/batch {project_id, analyses, corners, settings, parallel}。\n"
            "全局信任：GET/PUT /api/ai/trust {trust_all}；开启后 AI 跳过 review 直接应用，"
            "跨工程、跨重启保存。恢复前请再次确认。"
        )
    if topic == "channel":
        return (
            "Touchstone 匹配后处理只做单向 Sdd21：\n"
            "  POST /api/channel/sdd21\n"
            "  {\"project_id\":\"proj_x\", \"source_run_id\":\"run_x\",\n"
            "   \"csv_path\":\"D:/.../channel.s4p\", \"expr\":\"pad_diff\",\n"
            "   \"input_ports\":[1,3], \"output_ports\":[2,4],\n"
            "   \"result_id\":\"res_channel\", \"remove_delay\":false}\n"
            "  · 端口号从 1 开始；差分输入/输出对必须显式给出；\n"
            "  · 记录 Touchstone SHA-256、输入输出端口、群延迟；\n"
            "  · 生成新 result_id，源 run 和信道后结果都保留，便于前后对照；\n"
            "  · method=matched_sdd21_postproc，note=单向匹配后处理，无反射回灌；\n"
            "  · 真正的双向 SPICE 信道不在此接口。\n"
            "如只是要注册外部算法 CSV：POST /api/results/register {csv_path, source_run_id,...}。"
        )
    if topic == "ui":
        return (
            "POST /api/ui/show\n"
            "  body: project_id, result_id, signal, view, params, base_version, electrical_hash, wait"
            "  view: eye | waveform | analysis"
            "返回 {view_id, status, poll:/api/ui/views/{view_id}}。\n"
            "GET /api/ui/views/{view_id} 返回 status=queued|shown|failed；\n"
            "shown 里包含实际 result_id、signal、view、params、visible。\n"
            "只有桌面版启动并注册了 Qt 主线程处理函数时才可用；独立 uvicorn 返回 409 desktop_not_attached。\n"
            "桌面端会先切换到 project_id 对应工程，再用同一个 AnalysisDialog 打开结果；后台仿真本身不抢焦点。"
        )
    if topic == "results":
        return (
            "所有结果统一用 result_id 查询，原生 run 用 run_xxx，派生结果用 res_xxx。\n"
            "工程必须显式给 project_id，不能依赖当前活动工程。\n\n"
            "GET  /api/results?project_id=...                 列原生 run + 派生 + 未登记 CSV\n"
            "GET  /api/results/{result_id}?project_id=...     读完整波形\n"
            "GET  /api/sim/{run_id}/result?project_id=...     原生结果\n"
            "POST /api/results/register                       注册派生结果\n"
            "  {project_id, source_run_id, expr|source_expr|values|csv_path,\n"
            "   label, unit, params, process, plots, result_id?, base_version?}\n"
            "  派生结果保存到 results/<result_id>.json + .csv，并在 results/registry.json\n"
            "  记录 source_run_id / electrical_hash / params / unit / 文件哈希；重启后仍能查询。\n"
            "POST /api/channel/sdd21                          Touchstone 匹配 Sdd21 后处理\n"
            "  {project_id, source_run_id, csv_path: \".s4p\", expr: \"pad_diff\",\n"
            "   input_ports:[1,3], output_ports:[2,4], result_id?, remove_delay?}\n"
            "  返回 result_id 和 channel {file_hash, delay_s, method, note}。\n"
            "  method=matched_sdd21_postproc，明确是单向匹配后处理，不是双向 SPICE 信道。\n\n"
            "结果 JSON 结构：\n"
            "{\n"
            '  "result_id":"res_x", "kind":"native|derived|csv", "analysis":"tran",\n'
            '  "scale":[...], "series":[{"expr","label","kind","values","unit"}],\n'
            '  "source_run_id":"run_x", "project_id":"proj_x", "electrical_hash":"...",\n'
            '  "doc_version":2, "params":{...}, "process":{...}, "plots":[...]\n'
            "}\n"
            "is_current=false 表示结果对应的电路已经不是当前电路；不能悄悄拿旧结果冒充新结果。"
        )
    if topic == "postproc":
        return (
            "眼图指标：GET /api/results/{result_id}/eye?project_id=...\n"
            "  signal=pad_diff&ui=35.714285714p&reference_pattern=PRBS7\n"
            "  fixed_phase_ui=0&phases=64&start=&stop=&exclude_start=\n"
            "  include_traces=false（默认不返回整条波形）\n"
            "返回：\n"
            "  metrics.eye_height = min(高电平采样) - max(低电平采样)  [V]\n"
            "  metrics.swing     = 窗口内 max-min 峰峰摆幅 [V]\n"
            "  metrics.matched_bits / valid_bits / best_phase_ui / fixed / best\n"
            "  fixed 和 best 分别给固定相位、最佳相位结果；reference_pattern 可写 PRBS7 或 0/1 串。\n"
            "  UI 指单位间隔（秒）；bit_rate=28e9 是 1/ui 的简写。\n"
            "  明确区分 xx mV 的峰峰摆幅与按参考位分类后的采样眼高，不要混用。\n"
            "参考标签眼高（P0，推荐）：加 reference=true\n"
            "  reference_index=96&valid_bits=127&sample_phase_ui=143.62&polarity=1\n"
            "  眼高 = min(ref=1 采样)-max(ref=0 采样)，threshold 只用于算 matched_bits；\n"
            "  诊断对齐报告 shift/inverted，不会在每个相位重新对齐掩盖误码。\n"
            "PNG：GET /api/results/{result_id}/eye.png?... 返回 image/png。\n"
            "POST /api/ai/process {run_id, expr, kind, params} 仍保留 FFT/stats/hist/旧眼图折叠。"
        )
    if topic == "policy":
        return (
            "GET/PUT /api/policy {param, topology, meta} = auto|review\n"
            "author=\"ai\" 的对应类别操作在 review 模式下不落盘，返回 pending_review。\n"
            "GET /api/reviews / POST /api/reviews/{id} {approve:true|false}\n"
            "人工通过时会按当前版本重新校验，避免覆盖别人的改动。"
        )
    if topic == "errors":
        return (
            "409 version_conflict : base_version 过期，重新读 circuit 再提交\n"
            "422 op_failed        : 某个操作非法（含 index/op 字段）\n"
            "422 netlist_invalid  : 悬空引脚/短路/缺模型等，拒绝仿真\n"
            "422 import_unsupported: 导入了不支持的 SPICE 语法\n"
            "404                  : 工程/运行/结果不存在\n"
            "排查：GET /api/ai/query?kind=diagnostics 看结构化诊断。"
        )
    if topic == "flow":
        return (
            "完整 AI 端到端流程（每一步都显式带 project_id，避免切工程串任务）：\n"
            "1) GET  /api/ai/help?topic=results 和 topic=ui 先看契约\n"
            "2) GET  /api/projects 选定 project_id；GET /api/sim/list?project_id=... 复用已有 run\n"
            "3) POST /api/sim/run {project_id, analysis:'tran', settings, base_version}\n"
            "4) GET  /api/sim/{run_id}?project_id=... 轮询到 done\n"
            "5) POST /api/results/register 或 /api/channel/sdd21 生成派生 result_id\n"
            "6) GET  /api/results/{result_id}/eye?project_id=...&signal=...&ui=... 取指标\n"
            "7) POST /api/ui/show {project_id,result_id,signal,view:'eye',params:{ui},wait:true}\n"
            "8) GET  /api/ui/views/{view_id} 确认 status=shown 和 shown.result_id/signal/params\n\n"
            "验收示例（TXH 01c）：proj_90ab7486 / run_2ce5e22068 / pad_diff / 28Gb/s PRBS7，\n"
            "3in Touchstone 输入(1,3)输出(2,4)；信道后指标应约 eye_height=386mV、swing=745mV、127/127 bits。\n"
            "只调用 API 完成，不要手写临时 Python 搬 CSV 或点坐标。"
        )
    if topic == "changelog":
        return (
            f"当前接口版本 {VERSION}\n"
            "1.4 移动器件时导线自动跟随（旋转/镜像引脚互换时不跟随）；"
            "新增 postproc（眼图/FFT/统计）；set_sim 支持 measures/extra_control；新增 help\n"
            "1.3 模块封装（add_block/update_block）+ AI 双图审阅\n"
            "1.2 锁存器导入、AC 分析、桌面版\n"
            "1.1 OP/瞬态、变更历史与撤销"
        )
    return f"未知 topic：{topic}。可用：{', '.join(n for n, _ in SECTIONS)}"


def index(registry: LibraryRegistry, app) -> dict[str, Any]:
    return {
        "version": VERSION,
        "hint": "先 GET /api/ai/help 看目录；大型电路开始前必须读取 topic=architecture，按功能模块分层设计；再按需读取 topic=xxx。",
        "topics": [{"name": n, "summary": s} for n, s in SECTIONS],
        "quick": {
            "circuit": "GET /api/ai/circuit?include_view=true",
            "apply": "POST /api/ai/apply",
            "simulate": "POST /api/ai/simulate",
            "results": "GET /api/results?project_id=...",
            "eye": "GET /api/results/{result_id}/eye?project_id=...&ui=...",
            "show_desktop": "POST /api/ui/show",
            "channel": "POST /api/channel/sdd21",
            "process": "POST /api/ai/process",
        },
    }


def topic(name: str, registry: LibraryRegistry, app) -> dict[str, Any]:
    if name == "endpoints":
        return {"topic": name, "items": _endpoints(app)}
    return {"topic": name, "text": _text(name, registry, app)}


def search(q: str, registry: LibraryRegistry, app) -> dict[str, Any]:
    q = q.lower().strip()
    hits = []
    for name, _summary in SECTIONS:
        txt = _text(name, registry, app)
        if q and q in txt.lower():
            idx = txt.lower().find(q)
            hits.append({"topic": name, "snippet": txt[max(0, idx - 60): idx + 120].replace("\n", " ")})
    return {"query": q, "hits": hits}


def entry(base: str = "http://127.0.0.1:8017") -> dict[str, Any]:
    """给"另一个 AI"的接入说明：复制这段文字过去即可，它自己会按 help 分级取细节。"""
    base = base.rstrip("/")
    tpl = """你现在接入了 ic_plato —— 一个本机运行的晶体管级原理图与 SPICE 仿真平台。
接口地址：__BASE__

【先自检，再干活】
  GET __BASE__/api/health
返回 {"ok": true} 就说明通了。如果这里是"连接被拒绝"：
  1) 让操作者在桌面版「AI 控制台 → 接口与权限」确认按钮显示「关闭 AI 接口」（即接口在运行）；
     点「自检」可以看到 health / help / circuit 三项的真实状态码。
  2) 127.0.0.1 只对"同一台电脑上的进程"有效。如果你跑在云端或另一台机器，
     这个地址是你自己的本机，不是他的；需要他开启局域网监听（ICPLATO_HOST=0.0.0.0），
     再用他界面里显示的"局域网"地址。
  3) 端口默认 8017，可用 ICPLATO_PORT 改；被占用时界面会直接报"端口已被占用"。

【第一步】取接口目录（不要让我贴文档）：
  GET __BASE__/api/ai/help
它返回主题列表（overview / endpoints / ops / schema / sim / results / postproc /
policy / errors / flow / files / presence / architecture），内容是从运行中的代码现场生成。

【先报到】
  POST __BASE__/api/ai/hello {"name":"你的名字","note":"正在做什么"}
  之后每完成/开始一步，用人类语言写一句：
  POST __BASE__/api/ai/progress {"name":"你的名字","text":"正在把 TX 输出级封装成模块"}
  界面只显示名字和这些句子，不会显示命令行；不要贴状态码。

【架构先行 / 封装优先】
  开始大型电路前，先 GET __BASE__/api/ai/help?topic=architecture。
  读取时先 GET __BASE__/api/ai/hierarchy（或 circuit?include_hierarchy=true）：
  先看顶层模块实例、端口网络、阵列和线束，再看扁平器件；不要把模块内部展开到顶层。
  需要封装时：POST __BASE__/api/modules/package，再用 op=add_block 放置实例。
  具体语法见 help?topic=modules；重复单元用规则阵列，密集并行线用线束。

【按需取细节】
  GET __BASE__/api/ai/help?topic=architecture  大型电路分层设计约束
  GET __BASE__/api/ai/help?topic=ops        提交操作的全部字段
  GET __BASE__/api/ai/help?topic=schema     器件类型/参数/引脚/模型
  GET __BASE__/api/ai/help?topic=sim        分析类型、探针、.meas、extra_control
  GET __BASE__/api/ai/help?topic=files      工程目录、netlist.cir、sim.json、CSV 结果
  GET __BASE__/api/ai/help?topic=hierarchy  先读层次：实例/端口/阵列/线束
  GET __BASE__/api/ai/help?topic=modules    封装为模块、模块库、实例化
  GET __BASE__/api/ai/help?topic=custom_sim 自定义仿真脚本（采集向量 + .meas + 绘图）
  GET __BASE__/api/ai/help?q=eye            关键词搜索（命中会返回所在主题片段）

【常用调用】
  GET  __BASE__/api/ai/circuit?include_view=true   当前电路 + 连接性 + 版本号
  POST __BASE__/api/ai/apply                       ops 列表 + base_version + note
  POST __BASE__/api/ai/simulate                    analysis + settings（瞬态步长/终止、工艺角等）
  GET  __BASE__/api/ai/results/RUN_ID              波形 / 工作点 / .meas
  POST __BASE__/api/ai/process                     run_id + expr + kind=eye|fft|stats|hist
  GET  __BASE__/api/ai/diff?from_version=N         两个版本之间的差异
具体请求体字段以 help?topic=ops / topic=sim 为准。

【大型电路架构规则】
- 先定义系统级功能树、模块职责、接口与层级，再逐层实现；禁止直接把所有晶体管无分组地平铺到顶层。
- 同类重复器件用规则阵列批量生成（count + 含 i 的参数表达式），但阵列仅同步参数，不是功能模块；功能层级必须封装为带端口的 .subckt，可将子模块继续封装为父模块。
- 密集并行信号用 `connect_bus`（先 `dry_run`），逐位生成真实网络。`add_bundle` 只画粗线，不用于接线；`BUSTAP` 仅兼容旧图。
- 每个阶段先检查架构边界和端口，再查诊断、网表和仿真；一次只完成一层/一个模块，避免一批操作不可审查。
- 拓扑稳定后再做细节布局；标签保持必要且有语义，使用模块名和网络名表达信息，不靠器件标签密度表达层次。

【规则】
- 所有修改都必须走 /api/ai/apply，带 base_version 做乐观锁；返回 409 表示版本已过期，
  重新 GET /api/ai/circuit 取新版本再提交，不要重试同一个 base_version。
- 拓扑改动可能进入人工审阅（返回 status=pending_review），这不是连接失败；
  等操作者在 AI 控制台的待审阅修改里通过后即可。
- 仿真结果绑定电路哈希；改过电路后旧结果标记 is_current=false，不能当新结果用。
- 每次请求和状态码都会记录在 logs/ai_requests.log，出问题可以让操作者贴这几行。"""
    prompt = tpl.replace("__BASE__", base)
    return {
        "base": base,
        "help": f"{base}/api/ai/help",
        "topics": [n for n, _ in SECTIONS],
        "prompt": prompt,
        "note": "把 prompt 整段复制给任意 AI 即可；它自己会用 help 逐级取细节。",
    }
