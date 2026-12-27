# -*- coding: utf-8 -*-
"""知识库注册表：每个知识库对应哪张表、哪几列、列来自哪个字段。

设计目标（用户需求）：
  1. 每个知识库在界面上是一个"可视化列表"
  2. 列表表头标注「这一列来自 表.字段」
  3. 每个知识库支持增删改查

所以这里把「知识库」定义成结构化配置，页面和 API 都由它驱动，
不再为每个知识库手写一套页面。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Col:
    field: str                 # 输出字段名
    label: str                 # 中文列名
    src: str                   # 来源：表.字段（显示在表头）
    kind: str = "text"         # text / int / float / select / bool
    expr: str | None = None    # 查询表达式（如 body->>'text'）
    write: str | None = None   # 写入目标：列名；json:xxx 表示写 jsonb 的某个键
    options: list[str] = field(default_factory=list)
    width: int = 140


@dataclass
class KB:
    key: str
    name: str
    table: str
    desc: str
    pk: str
    columns: list[Col]
    fixed: dict[str, str] = field(default_factory=dict)   # 固定过滤条件
    search: list[str] = field(default_factory=list)       # 模糊搜索表达式
    order: str = "id desc"
    creatable: bool = True
    deletable: bool = True
    reindex: bool = False       # 改动后是否需要重建向量


STATUS = ["online", "pending", "offline"]
STATUS_CN = {"online": "已上线", "pending": "待上线", "offline": "已下线"}

KBS: dict[str, KB] = {}


def _reg(kb: KB) -> KB:
    KBS[kb.key] = kb
    return kb


# ---------------------------------------------------------------- 11 个知识库
_reg(KB(
    key="store", name="店铺基础信息", table="store", pk="id",
    desc="店铺的客观事实，来自 ERP / 招商系统。运营不可改编码与名称。",
    creatable=True, deletable=False,
    columns=[
        Col("store_code", "商家编码", "store.store_code", width=90),
        Col("name", "店铺名称", "store.name", width=150),
        # 业态在前、店铺分类在后
        Col("biz_category", "业态", "store.biz_category", "select",
            options=["时尚零售", "餐饮美食", "生活服务", "娱乐休闲", "超市餐饮",
                     "儿童亲子", "酒店住宿", "其他"], width=100),
        Col("store_category", "店铺分类", "store.store_category", width=110),
        Col("floor", "楼层", "store.floor", "int", width=70),
        Col("rating", "评分", "store.rating", "float", width=70),
        Col("avg_price", "人均", "store.avg_price", "int", width=70),
        Col("is_hot", "网红店", "store.is_hot", "bool", width=70),
        Col("status", "状态", "store.status", "select", options=["1", "0"], width=70),
        Col("main_products", "主推商品", "store.main_products", width=140),
        Col("logo_image", "图片", "store.logo_image", width=150),
    ],
    search=["name", "store_code", "biz_category"],
    order="floor, store_code",
))

_reg(KB(
    key="store_content", name="店铺运营内容", table="content_block", pk="id",
    desc="店铺的介绍 / 菜品 / 活动，全部存在 content_block，用 kind 区分。",
    creatable=True, deletable=True, reindex=True,
    fixed={"kind": "IN ('basic','profile','dish','activity')"},
    columns=[
        Col("store_code", "店铺编码", "content_block.store_code", width=90),
        Col("kind", "类型", "content_block.kind", "select",
            options=["basic", "profile", "dish", "activity"], write="kind", width=90),
        Col("title", "标题", "content_block.title", width=130),
        Col("content", "正文", "content_block.body->>'text'", width=320,
            expr="coalesce(body->>'text','')", write="json:text"),
        Col("status", "状态", "content_block.status", "select", options=STATUS, width=90),
        Col("updated_at", "更新时间", "content_block.updated_at", width=140),
    ],
    search=["title", "body->>'text'", "store_code"],
    order="store_code, kind, slot_no",
))

_reg(KB(
    key="facility", name="公共设施点位", table="content_block", pk="id",
    desc="商场设施（母婴室/卫生间/充电宝…），楼层存在 body.floor。",
    creatable=True, deletable=True, reindex=True,
    fixed={"kind": "= 'facility'"},
    columns=[
        Col("title", "设施名称", "content_block.title", width=150),
        Col("floor", "楼层", "content_block.body->>'floor'", "int",
            expr="body->>'floor'", write="json:floor", width=70),
        Col("content", "说明", "content_block.body->>'text'", width=380,
            expr="coalesce(body->>'text','')", write="json:text"),
        Col("status", "状态", "content_block.status", "select", options=STATUS, width=90),
    ],
    search=["title", "body->>'text'"],
    order="id",
))

_reg(KB(
    key="faq", name="通用问答", table="content_block", pk="id",
    desc="FAQ 集 = 规则直答模板：标题是标准问题、同义问法用于精确直答、回答是模板（支持占位符）；标记首页默认的会展示在 C 端首页。",
    creatable=True, deletable=True, reindex=True,
    fixed={"kind": "= 'faq'"},
    columns=[
        Col("title", "标准问题", "content_block.title", width=220),
        Col("aliases", "同义问法（|分隔）", "content_block.body->>'aliases'", width=300,
            expr="coalesce(body->>'aliases','')", write="json:aliases"),
        Col("category", "分类", "content_block.body->>'category'", width=100,
            expr="coalesce(body->>'category','')", write="json:category"),
        Col("content", "回答模板", "content_block.body->>'text'", width=420,
            expr="coalesce(body->>'text','')", write="json:text"),
        Col("quick", "首页默认问题", "content_block.body->>'quick'", "select",
            options=["是", "否"], width=100,
            expr="coalesce(body->>'quick','否')", write="json:quick"),
        Col("status", "状态", "content_block.status", "select", options=STATUS, width=90),
    ],
    search=["title", "body->>'text'", "body->>'aliases'", "body->>'category'"],
    order="id",
))

_reg(KB(
    key="mall", name="商场配置", table="mall", pk="project_code",
    desc="商场名称、地址、服务电话、营业时间。对话里的电话都从这里取。",
    creatable=False, deletable=False,
    columns=[
        Col("name", "商场名称", "mall.name", width=140),
        Col("address", "地址", "mall.address", width=220),
        Col("service_phone", "客服电话", "mall.service_phone", width=130),
        Col("parking_phone", "停车场电话", "mall.parking_phone", width=130),
        Col("hours", "营业时间", "mall.hours", width=150),
        Col("dining_hours", "餐饮时间", "mall.dining_hours", width=150),
        Col("service_desk", "服务台", "mall.service_desk", width=160),
        Col("parking_info", "停车说明", "mall.parking_info", width=240),
    ],
    search=["name", "address"],
    order="name",
))

_reg(KB(
    key="mall_activity", name="商场活动", table="mall_activity", pk="id",
    desc="商场级活动（区别于门店活动），带三态。",
    creatable=True, deletable=True,
    columns=[
        Col("title", "活动标题", "mall_activity.title", width=160),
        Col("content", "活动内容", "mall_activity.content", width=320),
        Col("period_start", "开始", "mall_activity.period_start", width=100),
        Col("period_end", "结束", "mall_activity.period_end", width=100),
        Col("status", "状态", "mall_activity.status", "select", options=STATUS, width=90),
    ],
    search=["title", "content"],
    order="id desc",
))

_reg(KB(
    key="member", name="会员", table="member", pk="id",
    desc="会员等级、积分、绑定车牌、偏好画像。车牌只用于后端查停车费。",
    creatable=False, deletable=False,
    columns=[
        Col("id", "会员 ID", "member.id", width=90),
        Col("nickname", "昵称", "member.nickname", width=110),
        Col("level", "等级", "member.level", "select",
            options=["积分卡", "银卡", "金卡", "白金卡", "黑金卡"], width=90),
        Col("points", "积分", "member.points", "int", width=80),
        Col("plate_no", "车牌", "member.plate_no", width=110),
        Col("tags", "偏好标签", "member.tags", width=160),
        Col("tag_evidence", "画像证据", "member.tag_evidence", width=220),
    ],
    search=["nickname", "id", "plate_no"],
    order="id",
))

_reg(KB(
    key="brand_benefit", name="品牌会员权益", table="brand_member", pk="id",
    desc="品牌方自己的会员政策（星巴克、优衣库…），与商场会员等级是两套体系。",
    creatable=True, deletable=True,
    columns=[
        Col("brand_name", "品牌", "brand_member.brand_name", width=130),
        Col("store_code", "店铺编码", "brand_member.store_code", width=90),
        Col("tier", "卡级", "brand_member.tier", width=120),
        Col("benefit_type", "权益类型", "brand_member.benefit_type", "select",
            options=["积分", "折扣", "生日礼", "专属服务", "停车", "储值"], width=100),
        Col("value_text", "权益内容", "brand_member.value_text", width=300),
        Col("note", "备注", "brand_member.note", width=140),
        Col("status", "状态", "brand_member.status", "select",
            options=["online", "offline"], width=90),
    ],
    search=["brand_name", "benefit_type", "value_text"],
    order="brand_name, benefit_type",
))

_reg(KB(
    key="script", name="话术", table="script", pk="id",
    desc="兜底、安抚、引导文案。支持 {mall_name} {phone} {stores} 占位符。",
    creatable=True, deletable=True,
    columns=[
        Col("key", "标识", "script.key", width=140),
        Col("title", "用途", "script.title", width=140),
        Col("content", "内容", "script.content", width=420),
        Col("status", "状态", "script.status", "select",
            options=["online", "offline"], width=90),
    ],
    search=["key", "title", "content"],
    order="id",
))

_reg(KB(
    key="action_link", name="链接配置", table="action_link", pk="id",
    desc="对话按钮的文案与跳转地址。",
    creatable=True, deletable=True,
    columns=[
        Col("intent", "关联意图", "action_link.intent", width=130),
        Col("key", "标识", "action_link.key", width=120),
        Col("label", "按钮文案", "action_link.label", width=140),
        Col("link", "跳转", "action_link.link", width=220),
        Col("sort_no", "排序", "action_link.sort_no", "int", width=70),
        Col("status", "状态", "action_link.status", "select",
            options=["online", "offline"], width=90),
    ],
    search=["key", "label", "link"],
    order="sort_no",
))

_reg(KB(
    key="bubble", name="气泡配置", table="bubble", pk="id",
    desc="C 端首页与对话页的推荐气泡，按权重排序。",
    creatable=True, deletable=True,
    columns=[
        Col("position", "位置", "bubble.position", "select",
            options=["home", "chat", "store"], width=90),
        Col("title", "主标题", "bubble.title", width=160),
        Col("subtitle", "副标题", "bubble.subtitle", width=220),
        Col("weight", "权重", "bubble.weight", "int", width=70),
        Col("status", "状态", "bubble.status", "select",
            options=["online", "offline"], width=90),
    ],
    search=["title", "subtitle"],
    order="position, weight desc",
))


# ---------------------------------------------------------------- 工具
def select_list(kb: KB) -> str:
    parts = []
    for c in kb.columns:
        expr = c.expr or c.field
        parts.append(f"{expr} AS {c.field}")
    return ", ".join(parts)


def where_clause(kb: KB, q: str, extra_status: str = "") -> tuple[str, list]:
    conds, params = ["project_code = %s"], [None]   # 占位，稍后填 project
    for col, val in kb.fixed.items():
        conds.append(f"{col} {val}" if col != "kind" or val.startswith("'") or val.startswith("IN")
                     else f"{col} = {val}")
    if q and kb.search:
        likes = " OR ".join(f"{s} ILIKE %s" for s in kb.search)
        conds.append(f"({likes})")
        params += [f"%{q}%"] * len(kb.search)
    if extra_status:
        conds.append("status = %s")
        params.append(extra_status)
    return " AND ".join(conds), params


def serialize(kb: KB) -> dict:
    return {
        "key": kb.key,
        "name": kb.name,
        "table": kb.table,
        "desc": kb.desc,
        "pk": kb.pk,
        "creatable": kb.creatable,
        "deletable": kb.deletable,
        "reindex": kb.reindex,
        "columns": [
            {"field": c.field, "label": c.label, "src": c.src, "kind": c.kind,
             "options": c.options, "width": c.width}
            for c in kb.columns
        ],
    }
