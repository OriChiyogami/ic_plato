# 当前功能状态矩阵（2026-12-23）

状态：✅ 已实现并有测试 / 🟡 已实现未充分实测 / 🔴 未完成或已知缺陷 / ⚪ 外部依赖

## 画布

| 功能 | 状态 | 证据/风险 |
|---|---|---|
| 器件完整外沿 10px 间距 | ✅ | `test_wire_geometry`，新增/移动/模块放置 |
| 阵列 pitch 最小校验 | ✅ | `_validate_array_pitch` |
| 导线吸附/正交/禁止穿本体 | ✅ | API wire tests |
| 拖动、预览、撤销 | ✅ | Qt 鼠标框选/拖动，Chrome 拖动/Esc/撤销；同一规划器，危险落点不提交。密集旧图未穷举 |
| BLOCK 端口灰字/net 蓝字不重叠 | 🟡 | 固定上下偏移，无通用碰撞布局 |
| 网络高亮圈 | ✅ | 世界坐标，截图验证 |
| 幻影线束清理 | 🟡 | 候选/确认 API + 菜单，不自动删除 |
| 工程思维导图 | 🟡 | 卡片/折叠/双击已测；逐节点动画未做 |
| 双击 BLOCK 进源工程 | 🟡 | 新模块 source 可用；旧模块无 source 提示 |

## 工程/保存

| 功能 | 状态 | 证据/风险 |
|---|---|---|
| 项目→电路图目录 | ✅ | `projects/workspace.json` 侧边索引；默认「集创赛 SerDes 复现」143 张图，展开/收起、移动、归档/恢复；目录改变不改版号/hash。无归属旧图在「未归类」 |
| 电路图打开和删除 | ✅ | 桌面/浏览器管理器按旧 `proj_…` ID 打开；永久删除单图二次确认；删除项目容器只解除归属 |
| 最近打开 | ✅ | 桌面最近 8 项 |
| 自动保存草稿 | ✅ | Store.commit |
| Check and Save | ✅ | check/status/UI 状态点 |
| checked 元数据 | ✅ | version/hash/at/errors |
| Worktree 完整副本 | ✅ | API/UI create/switch |
| Worktree 切换引脚检查 | 🟡 | 只当已封装模块有 source_worktree_id 时有效 |
| 封装调用工程树/思维导图 | 🟡 | 仅展示 BLOCK 源项目调用，与项目→电路图文件目录分开；旧节点孤立 |
| 封装 source 绑定 | 🟡 | 新封装有；旧模块需迁移 |
| 重新封装引脚预览/确认 | 🟡 | API/桌面提示已实现，未做真实四层回归 |
| 父工程同步/悬空 | 🟡 | 同名继承；缺失端点保留；未做完整 ERC |
| 工程定域 apply | ✅ | `project=proj`，A/B 测试 |

## 仿真/测量

| 功能 | 状态 | 证据/风险 |
|---|---|---|
| 基础 ngspice/自定义向量/.meas | ✅ | 旧测试 |
| pre_control/num_threads/tran_max_step | ✅ | 网表顺序测试 |
| running/incomplete/cancelled 状态 | ✅ | sim.list 统一 |
| 批量分析×工艺角 | 🟡 | API 入口已有，缺 DUT 矩阵 |
| 结果注册表/窗口/PNG | ✅ | P0 回归 |
| 参考眼高/几何眼图分离 | ✅ | 647.589/386.346 |
| Sdd21 单向匹配 | ✅ | 3in 回归 |
| PAM3/PAM4 | 🟡 | 引擎/测试，缺 DUT 波形 |
| DAC/INL/DNL/阻抗/闭环 | 🟡 | 引擎/测试，缺 DUT 数据 |
| PLL 锁定/杂散/Kvco | 🟡 | 引擎/测试，缺实际 PLL |
| Pnoise 积分/FoM | 🟡 | 需外部 PSS/Pnoise 曲线 |
| 单端/混合模 S11/S22 | 🔴 | 需要外部端口模型 |
| PEX/EM/DRC/LVS | 🔴 | 外部工具/数据 |

## AI

| 功能 | 状态 | 证据 |
|---|---|---|
| `/api/actions` | ✅ | 冻结版验证 |
| `/api/ai/help` | ✅ | projects/paper/measure 主题 |
| `/api/ui/show` shown/failed | ✅ | 冻结版 |
| `/api/ui/command` | ✅ | 选择/缩放/工具等 |
| 全局 AI 控制台 | ✅ | 独立底部 dock |
| 完全信任 AI | ✅ | 全局持久化/审阅绕过 |
| project_id 写隔离 | ✅ | A/B 测试 |

## 外部/未完成

- 旧模块 source 迁移工具；
- 真实多级封装回归；
- 通用标签碰撞布局；
- 逐节点树动画；
- 真实拖动幻线回归；
- PAM/PLL/DAC 的 DUT 数据；
- PSS/Pnoise/PEX/EM 外部输入。
