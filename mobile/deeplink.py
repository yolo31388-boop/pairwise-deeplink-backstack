"""深链跳转与回退栈。

六条修复原则：
- 返回按来源栈：back 沿来源栈逐级回退，栈空时回来源兜底页而不是直接退出。
- 入口按场景还原：push / share / deeplink / miniapp 等入口各自还原出合理的首栈。
- 重复按栈去重：同一页面在栈中只保留一份，避免连点推送叠多层相同页面。
- 登录按目标回跳：拦截到登录页时携带 redirect，登录成功后回到原目标。
- 小程序按路径映射：App 路由显式映射到小程序页面路径，未映射走兜底。
- 失败按兜底首页：解析、校验、渲染任何一步失败都回首页，不白屏不崩溃。
"""

from __future__ import annotations

import copy
import json
from urllib.parse import parse_qsl, urlencode, urlsplit

# ---------------------------------------------------------------------------
# 基础模型
# ---------------------------------------------------------------------------

ROUTE_HOME = "home"
ROUTE_LOGIN = "login"

# 已知路由表：小程序映射与路由校验都以此为准。
KNOWN_ROUTES = {
    "home",
    "login",
    "activity/summer",
    "activity/double12",
    "product/detail",
    "order/list",
    "user/center",
}

# 外部来源：来自这些来源的页面，back 到栈底时必须补兜底页而不是退出应用。
EXTERNAL_SOURCES = {"push", "share", "deeplink", "miniapp", "scan"}

# App 路由 -> 小程序页面路径映射。
MINIAPP_PATH_MAP = {
    "home": "pages/home/index",
    "activity/summer": "pages/activity/summer",
    "activity/double12": "pages/activity/double12",
    "product/detail": "pages/product/detail",
    "order/list": "pages/order/list",
    "user/center": "pages/user/center",
}

# 场景 -> 入口路由：冷启动按场景还原首栈。
SCENE_ENTRY_ROUTE = {
    "default": "home",
    "push": "activity/summer",
    "share": "product/detail",
    "deeplink": "activity/double12",
    "miniapp": "home",
    "scan": "product/detail",
}


def make_entry(route, source="internal", scene="default", params=None):
    """构造一条栈帧。route 非法时由调用方走兜底。"""
    return {
        "route": route,
        "source": source,
        "scene": scene,
        "params": dict(params or {}),
    }


def home_entry(source="internal", scene="default"):
    return make_entry(ROUTE_HOME, source=source, scene=scene)


def _is_stack(value):
    return isinstance(value, list) and all(isinstance(e, dict) and "route" in e for e in value)


def _demo_stack():
    """默认演示栈：模拟"从推送进入活动页"的典型现场。"""
    return [
        home_entry(),
        make_entry("activity/summer", source="push", scene="push"),
    ]


def _as_stack(value):
    """把任意入参归一化成栈；不是合法栈就给演示栈（拷贝，避免共享可变状态）。"""
    if _is_stack(value):
        return copy.deepcopy(value)
    return _demo_stack()


def _as_route(value, default="activity/summer"):
    if isinstance(value, str) and value in KNOWN_ROUTES:
        return value
    return default


# ---------------------------------------------------------------------------
# 六条核心修复
# ---------------------------------------------------------------------------

def dlk_source_stack(stack=None):
    """返回按来源栈：弹掉栈顶；若弹空（用户是从外部来源冷启动进来的），
    补一个来源兜底页（首页），保证 back 不会直接退出应用。"""
    stack = _as_stack(stack)
    if stack:
        stack.pop()
    if not stack:
        stack.append(home_entry(source="fallback"))
    return stack


def dlk_scene_restore(scene=None):
    """入口按场景还原：根据进入场景构造首栈。

    外部场景（push/share/deeplink/scan）首栈为 [首页, 目标页]，
    这样用户在目标页按 back 回的是首页而不是退出/回到错误页面。
    """
    if not isinstance(scene, str) or scene not in SCENE_ENTRY_ROUTE:
        scene = "default"
    route = SCENE_ENTRY_ROUTE[scene]
    if scene in EXTERNAL_SOURCES and route != ROUTE_HOME:
        return [home_entry(), make_entry(route, source=scene, scene=scene)]
    return [make_entry(route, source=scene, scene=scene)]


def dlk_dedup_stack(stack=None):
    """重复按栈去重：同一路由在栈中只保留最后一次出现，
    解决连点多条推送叠 N 层相同页面的问题。"""
    stack = _as_stack(stack)
    seen = set()
    result = []
    for entry in reversed(stack):
        if entry["route"] in seen:
            continue
        seen.add(entry["route"])
        result.append(entry)
    result.reverse()
    if not result:
        result.append(home_entry(source="fallback"))
    return result


def dlk_login_return(target=None, logged_in=False):
    """登录按目标回跳。

    未登录：返回登录页路由，并携带 redirect 指向原目标；
    已登录：直接返回原目标路由，绝不回首页。
    """
    route = _as_route(target, default="user/center")
    if route == ROUTE_LOGIN:
        route = ROUTE_HOME
    if logged_in:
        return {"route": route, "redirect": None}
    return {"route": ROUTE_LOGIN, "redirect": route}


def dlk_miniapp_map(route=None):
    """小程序按路径映射：App 路由 -> 小程序页面路径。

    未映射的路由兜底到小程序首页，避免白屏。
    """
    route = _as_route(route, default=ROUTE_HOME)
    path = MINIAPP_PATH_MAP.get(route, MINIAPP_PATH_MAP[ROUTE_HOME])
    return {"route": route, "miniapp_path": path, "fallback": route not in MINIAPP_PATH_MAP}


def dlk_fallback_home(route=None):
    """失败按兜底首页：路由不在已知表里一律回首页。"""
    if isinstance(route, str) and route in KNOWN_ROUTES:
        return route
    return ROUTE_HOME


# ---------------------------------------------------------------------------
# 管线函数：解析 -> 构建 -> 渲染 -> 校验 -> 指标 -> 审计 -> 兜底 -> 确定性 -> 回放
# ---------------------------------------------------------------------------

def load_deeplink(url=None):
    """解析深链 URL 为栈帧。支持 myapp://route?k=v 与裸路由名；失败回首页。"""
    if not isinstance(url, str) or not url:
        return home_entry(source="deeplink", scene="deeplink")
    try:
        if "://" in url:
            parts = urlsplit(url)
            route = (parts.netloc + parts.path).strip("/")
            params = dict(parse_qsl(parts.query))
        else:
            route, _, query = url.partition("?")
            route = route.strip("/")
            params = dict(parse_qsl(query))
        route = dlk_fallback_home(route)
        return make_entry(route, source="deeplink", scene="deeplink", params=params)
    except Exception:
        return home_entry(source="fallback", scene="deeplink")


def build_deeplink(entry=None):
    """把栈帧序列化回深链 URL（load_deeplink 的逆操作）。"""
    if not isinstance(entry, dict) or "route" not in entry:
        entry = home_entry()
    route = dlk_fallback_home(entry.get("route"))
    params = entry.get("params") if isinstance(entry.get("params"), dict) else {}
    query = urlencode(sorted(params.items()))
    return f"myapp://{route}" + (f"?{query}" if query else "")


def render_deeplink(entry=None):
    """渲染一次深链跳转的最终栈：场景还原首栈 -> 压入目标 -> 去重。"""
    if not isinstance(entry, dict) or "route" not in entry:
        entry = home_entry(source="deeplink", scene="deeplink")
    scene = entry.get("scene") if entry.get("scene") in SCENE_ENTRY_ROUTE else "deeplink"
    route = dlk_fallback_home(entry.get("route"))
    if route == ROUTE_HOME:
        # 目标是首页时不再叠加场景入口页，避免首页压在活动页之上。
        return [home_entry(source=entry.get("source", "deeplink"), scene=scene)]
    source = entry.get("source", "deeplink")
    # 深链已带明确目标：外部来源只需 [首页] 打底保证 back 有处可去，
    # 场景入口页（dlk_scene_restore）只在没有明确目标的冷启动时使用。
    stack = [home_entry()] if source in EXTERNAL_SOURCES else []
    target = make_entry(route, source=source, scene=scene, params=entry.get("params"))
    if not stack or stack[-1]["route"] != target["route"]:
        stack.append(target)
    return dlk_dedup_stack(stack)


def validate_deeplink(entry=None):
    """校验栈帧：路由已知、来源合法、params 是 dict。"""
    problems = []
    if not isinstance(entry, dict):
        return {"ok": False, "problems": ["entry_not_dict"]}
    if entry.get("route") not in KNOWN_ROUTES:
        problems.append("unknown_route")
    source = entry.get("source")
    if source != "internal" and source not in EXTERNAL_SOURCES and source != "fallback":
        problems.append("unknown_source")
    if not isinstance(entry.get("params", {}), dict):
        problems.append("params_not_dict")
    return {"ok": not problems, "problems": problems}


def metrics_deeplink(stack=None):
    """统计当前栈：按来源、按场景计数，以及栈深。"""
    stack = _as_stack(stack)
    by_source = {}
    by_scene = {}
    for entry in stack:
        by_source[entry.get("source", "unknown")] = by_source.get(entry.get("source", "unknown"), 0) + 1
        by_scene[entry.get("scene", "unknown")] = by_scene.get(entry.get("scene", "unknown"), 0) + 1
    return {"depth": len(stack), "by_source": by_source, "by_scene": by_scene}


def audit_deeplink(stack=None):
    """审计栈的健康度：重复路由、外部来源冷启动缺兜底页、未知路由。"""
    stack = _as_stack(stack)
    issues = []
    routes = [e["route"] for e in stack]
    if len(routes) != len(set(routes)):
        issues.append("duplicate_routes")
    if stack and stack[0].get("source") in EXTERNAL_SOURCES and stack[0]["route"] != ROUTE_HOME:
        issues.append("external_root_without_home")
    for e in stack:
        if e["route"] not in KNOWN_ROUTES:
            issues.append(f"unknown_route:{e['route']}")
    return {"ok": not issues, "issues": issues}


def fallback_deeplink(entry=None):
    """渲染的安全包装：任何异常都回 [首页]，保证不白屏不崩溃。"""
    try:
        stack = render_deeplink(entry)
        if not stack:
            raise ValueError("empty stack")
        return stack
    except Exception:
        return [home_entry(source="fallback")]


def determinism_deeplink(entry=None):
    """确定性：同一输入渲染两次，结果必须一致；返回规范化 JSON。"""
    first = fallback_deeplink(entry)
    second = fallback_deeplink(entry)
    canonical = json.dumps(first, sort_keys=True, ensure_ascii=False)
    if json.dumps(second, sort_keys=True, ensure_ascii=False) != canonical:
        raise AssertionError("render_deeplink is not deterministic")
    return canonical


def replay_deeplink(events=None):
    """回放事件序列：open(entry) 压栈（去重），back() 按来源栈回退。

    events 不是合法列表时回放一段默认脚本：推送进活动页 -> 再开一次 -> back。
    """
    if not isinstance(events, list):
        events = [
            {"op": "open", "entry": make_entry("activity/summer", source="push", scene="push")},
            {"op": "open", "entry": make_entry("activity/summer", source="push", scene="push")},
            {"op": "back"},
        ]
    stack = [home_entry()]
    for event in events:
        if not isinstance(event, dict):
            continue
        op = event.get("op")
        if op == "open":
            entry = event.get("entry")
            if isinstance(entry, dict) and "route" in entry:
                entry = dict(entry, route=dlk_fallback_home(entry["route"]))
                stack.append(entry)
                stack = dlk_dedup_stack(stack)
        elif op == "back":
            stack = dlk_source_stack(stack)
    return stack
