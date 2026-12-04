"""Canvas tool names, shortcuts and context help shared by the desktop actions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    name: str
    key: str
    hint: str


TOOLS = {
    "select": Tool("选择", "S", "拖动移动 · 空白处框选 · Ctrl 加选"),
    "wire": Tool("走线", "R", "单击起点和折点 · 点引脚或导线结束 · Enter 保留开路线头 · Esc 取消"),
    "label": Tool("网名", "N", "点引脚或导线添加网名 · Esc 退出"),
    "probe": Tool("探针", "P", "点导线测电压 · 点引脚测电流 · Esc 退出"),
}
