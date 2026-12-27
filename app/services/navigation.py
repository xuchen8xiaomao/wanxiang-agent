# -*- coding: utf-8 -*-
"""室内导航（模拟接口）。

真实项目里这里要调室内地图中台（高德/百度/Aibee 等），返回精确坐标与
跨楼层路径；现在用**确定性算法模拟**：同一个目标每次返回一致的动线与方向，
方便演示、测试和对外暴露（REST / MCP）。

返回结构（对齐领域层与前端所需字段）：
    from_label / from_floor / to_label / to_floor
    floors   —— 依次经过的楼层（含起点与终点）
    steps    —— 面向用户的方向指引（纯文本，逐条）
    distance_m / minutes —— 确定性估算
"""

from __future__ import annotations

import hashlib

# 楼层标签：B1/B2/B3 与 1F/2F/...（本项目楼层范围约 -3 ~ 8）
def floor_label(f: int) -> str:
    f = int(f or 0)
    return f"B{abs(f)}" if f < 0 else f"{f}F"


# 每层步行速度（米/分钟），用于估算耗时
_WALK_MPM = 40
# 跨一层（乘扶梯/电梯）折算的步行距离（米）
_FLOOR_TRANSIT_M = 12

# 楼层内方位（东/西/南/北 侧），由门店编码哈希决定，保证确定性
_WINGS = ["东侧", "西侧", "南侧", "北侧"]


def _wing(key: str) -> str:
    h = int(hashlib.md5((key or "").encode()).hexdigest()[:4], 16)
    return _WINGS[h % len(_WINGS)]


def _floor_dist(key: str, lo: int = 20, hi: int = 160) -> int:
    """同一楼层内的步行距离（米），由 key 哈希决定，20~160 米。"""
    h = int(hashlib.md5((key or "").encode()).hexdigest()[:4], 16)
    return lo + (h % (hi - lo + 1))


def plan_route(target_code: str, target_name: str, target_floor: int,
               start_floor: int | None = None,
               start_label: str | None = None) -> dict:
    """规划从起点到目标店铺/设施的室内动线。

    target_code / target_name / target_floor  目标门店（或设施）的编码、名称、楼层
    start_floor / start_label                  起点楼层与文字；缺省按商场主入口（1F 1 号厅）
    """
    code = str(target_code or "")
    name = str(target_name or "该店铺")
    tf = int(target_floor or 0)
    sf = int(start_floor) if start_floor is not None else 1
    from_label = start_label or ("商场主入口" if sf == 1 else f"{floor_label(sf)} 电梯厅")

    steps: list[str] = []
    if sf == tf:
        wing = _wing(code)
        dist = _floor_dist(code, 30, 180)
        steps = [
            f"从{from_label}（{floor_label(sf)}）出发",
            f"沿中庭主通道朝{wing}方向走",
            f"到达 {floor_label(tf)} 的「{name}」后，按墙面上方店招/指示牌即可找到",
        ]
        floors = [sf]
    else:
        # 跨楼层：先列经过的楼层，再给扶梯/电梯指引
        step_floor = 1 if tf > sf else -1
        floors = list(range(sf, tf + step_floor, step_floor))
        wing = _wing(code)
        dist = abs(tf - sf) * _FLOOR_TRANSIT_M + _floor_dist(code, 20, 120)
        steps = [
            f"从{from_label}（{floor_label(sf)}）出发",
            ("乘中庭扶梯/电梯上行，经 "
             + "、".join(floor_label(f) for f in floors[1:-1]) + "，" if len(floors) > 2
             else "乘中庭扶梯/电梯，" ) + f"前往 {floor_label(tf)}",
            f"到达 {floor_label(tf)} 后朝{wing}走，按指示牌找「{name}」",
        ]

    minutes = max(1, round(dist / _WALK_MPM + (0.5 if len(floors) > 1 else 0)))
    return {
        "ok": True,
        "from": {"label": from_label, "floor": sf},
        "to": {"code": code, "name": name, "floor": tf},
        "floors": floors,
        "steps": steps,
        "distance_m": dist,
        "minutes": minutes,
        "map_ref": "室内地图未接入，以上为楼内动线指引（模拟）",
    }


def route_to_store(store: dict, start_floor: int | None = None,
                   start_label: str | None = None) -> dict:
    """从门店字典直接规划（store 需含 store_code/name/floor）。"""
    return plan_route(
        target_code=str(store.get("store_code") or store.get("code") or ""),
        target_name=str(store.get("name") or ""),
        target_floor=int(store.get("floor") or 0),
        start_floor=start_floor, start_label=start_label,
    )


def route_to_facility(facility: dict, start_floor: int | None = None,
                      start_label: str | None = None) -> dict:
    """从设施字典直接规划（facility 需含 code/name/floor）。"""
    return plan_route(
        target_code=str(facility.get("code") or facility.get("name") or ""),
        target_name=str(facility.get("name") or ""),
        target_floor=int(facility.get("floor") or 0),
        start_floor=start_floor, start_label=start_label,
    )


def render_route(route: dict) -> str:
    """把动线渲染成一段可读文本（给领域层回复与 MCP/REST 输出用）。"""
    if not route or not route.get("ok"):
        return "抱歉，暂时规划不出这条路线。"
    fl = route["to"].get("floor")
    flabel = floor_label(fl) if fl is not None else ""
    lines = [f"去「{route['to']['name']}」的路线（{flabel}）："]
    for i, s in enumerate(route["steps"], 1):
        lines.append(f"{i}. {s}")
    lines.append(f"约 {route['distance_m']} 米，步行约 {route['minutes']} 分钟。")
    return "\n".join(lines)
