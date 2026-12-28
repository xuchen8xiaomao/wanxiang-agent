# -*- coding: utf-8 -*-
"""查询预处理：去掉无业务信息的会话铺垫/客套，拆出独立业务子句。

只做文本规范化，不调用模型、不写库。原始问题仍用于落库、安全判定与审计。
"""
from __future__ import annotations

import re

# 前缀是承接上文/回忆式铺垫，不携带本次的业务对象。
_PREFIX = [
    r"接着(?:上面|刚才|之前)那个话题[，,。！!\s]*",
    r"刚才我们在聊商场里的事[，,。！!\s]*",
    r"我之前?问过一次但记不清了[，,。！!\s]*",
    r"之前问过一次但记不清了[，,。！!\s]*",
    r"这次是带家里人一起过来的[，,。！!\s]*",
    r"这次带家里人(?:一起)?过来的[，,。！!\s]*",
]
# 语用要求/时间压力不是业务对象，但“时间紧”先由槽位记为 speed 快，再从检索文本去掉。
_SUFFIX = [
    r"[，,。；;\s]*(?:另外|而且)?我(?:这边)?时间(?:比较|很)紧[^。；;\n]*$",
    r"[，,。；;\s]*(?:麻烦|请)?(?:说得?细一点|说详细|讲具体一点)[^。；;\n]*$",
    r"[，,。；;\s]*谢谢(?:啦|你|您)?[。！!~～]*$",
]

_CONNECTORS = re.compile(r"(?:另外|顺便(?:问一下)?|还有个事|还有一件事|再问一下|对了(?:我还想问)?|以及|并且)")


def strip_context(text: str) -> str:
    """移除寒暄铺垫、语用要求，保留所有业务名词、否定与数量约束。"""
    s = str(text or "").strip()
    for _ in range(3):
        before = s
        for pat in _PREFIX:
            s = re.sub(r"^" + pat, "", s).strip()
        for pat in _SUFFIX:
            s = re.sub(pat, "", s).strip(" ，,。；;")
        if s == before:
            break
    return s or str(text or "").strip()


def split_clauses(text: str) -> list[str]:
    """按句读/并列连接词拆出业务子句，保持原顺序，去空去重。"""
    s = strip_context(text)
    # 连接词前后切开；保留“预算不多”等修饰子句供槽位/意图判定，不在此过滤。
    s = _CONNECTORS.sub("\n", s)
    raw = re.split(r"[\n，,；;。！!？?]+", s)
    out: list[str] = []
    for part in raw:
        p = part.strip(" \t\r\n的了呀啊吧呢嘛~～")
        # 单个语气词/纯客套不成为子句
        if len(p) < 2:
            continue
        if p not in out:
            out.append(p)
    return out[:6]


# “吃完饭/吃过饭了/用餐后/饭后”是说明时间背景的完成态，不是“请推荐吃饭地点”的业务需求。
# 仅从意图判断文本中去掉，不改写原文/落库/回复；句子里另有真实餐饮请求时仍正常识别 find_dining。
_TEMPORAL_MEAL = re.compile(
    r"(?:等到?|等会儿?|一会儿)?"
    r"(?:"
    r"吃(?:完|过|饱|好)(?:了)?(?:这?顿饭|饭)?(?:了)?(?:以后|之后|后)?"
    r"|吃(?:了)?饭(?:以后|之后|后|完|过后)"
    r"|用餐(?:结束|完毕|完|以后|之后|后)"
    r"|饭(?:后|罢)"
    r")"
)


def strip_temporal_background(text: str) -> str:
    """移除已完成的用餐时间背景，供意图判断/语义编码使用；不删除真正的点餐/找餐厅请求。"""
    s = str(text or "")
    cleaned = _TEMPORAL_MEAL.sub(" ", s)
    cleaned = re.sub(r"[，,；;]{2,}", "，", cleaned)
    cleaned = re.sub(r"^[，,；;\s]+|[，,；;\s]+$", "", cleaned)
    return cleaned or s


def compact_query(text: str) -> str:
    """给语义/关键词/ReAct 的紧凑检索串：去铺垫后以空格连接子句。"""
    return " ".join(split_clauses(text)) or strip_context(text)


def is_noise_clause(text: str) -> bool:
    """是否只是语用/情绪/时间压力等无业务对象子句。"""
    s = strip_context(text).strip(" ，,。；;！!？?~～")
    if len(s) < 2:
        return True
    return bool(re.fullmatch(
        r"(?:我)?(?:时间(?:比较|很)?紧|有点急|赶时间|说得?细一点|说详细|别太笼统|谢谢(?:啦|你)?|请问|你好|有人吗|在吗|"
        r"预算不多|便宜一点|实惠一点|不要太贵|心里没底|随便推荐一下|帮我推荐一下|[嗯哦啊好的行可以])+",
        s,
    ))
