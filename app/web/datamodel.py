# -*- coding: utf-8 -*-
"""数据模型与字典合并看板：从 PostgreSQL 实时读取表/视图、注释、字段、主键、行数，按业务域分组展示。"""
from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter
from fastapi.responses import FileResponse
import psycopg

from app.config import settings

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"

GROUPS = [
    {"key": "knowledge", "title": "知识与业务事实", "color": "blue", "desc": "商城对外提供的事实与内容，供 FAQ 直答、检索、领域技能读取。"},
    {"key": "conversation", "title": "会员与会话", "color": "green", "desc": "谁在聊、聊了什么、当前画像以及服务工单。"},
    {"key": "quality", "title": "质量与运行审计", "color": "gold", "desc": "ReAct 运行、后台质检、用户反馈、修改日志与运行配置。"},
    {"key": "config", "title": "系统配置与账号", "color": "slate", "desc": "Tool/Prompt 覆盖、操作账号与数据库迁移记录。"},
    {"key": "testing", "title": "测试与评测", "color": "purple", "desc": "测试用例、运行批次与逐用例结果；不代表线上业务事实。"},
    {"key": "views", "title": "知识库视图", "color": "cyan", "desc": "给后台知识库列表读取的只读视图，底层来自事实表。"},
]

_GROUP_BY_TABLE = {
    "store": "knowledge", "content_block": "knowledge", "kb_chunk": "knowledge", "mall": "knowledge",
    "mall_activity": "knowledge", "brand_member": "knowledge", "script": "knowledge", "action_link": "knowledge",
    "bubble": "knowledge", "intent": "knowledge", "intent_sample": "knowledge",
    "member": "conversation", "member_profile": "conversation", "member_profile_update": "conversation",
    "conversation": "conversation", "message": "conversation", "service_request": "conversation", "store_service": "conversation",
    "badcase": "quality", "reply_review_log": "quality", "react_run": "quality", "audit_log": "quality", "intent_miss_log": "quality",
    "tool_config": "config", "prompt_config": "config", "prompt_override_log": "config", "admin_user": "config", "schema_migrations": "config",
    "test_case": "testing", "test_run": "testing", "test_case_result": "testing",
}

_FALLBACK_DESC = {
    "v_kb_action_link": "知识库只读视图：话术链接配置。",
    "v_kb_bubble": "知识库只读视图：对话页推荐气泡。",
    "v_kb_mall_activity": "知识库只读视图：商场级活动。",
    "v_kb_script": "知识库只读视图：兜底/安抚/引导话术。",
    "schema_migrations": "已执行的数据库迁移脚本记录。",
    "admin_user": "后台账号与 RBAC 角色（本地演示环境默认注入管理员）。",
}

# 合并看板的关系主线（只列核心数据流；物理/逻辑/派生在类型上区分）
RELATIONS = [
    # 知识与检索
    {"group": "knowledge", "from": "store", "to": "content_block", "card": "1 : N", "label": "store_code", "type": "logical", "note": "一家店铺有多条介绍/菜品/活动内容"},
    {"group": "knowledge", "from": "content_block", "to": "kb_chunk", "card": "1 : N", "label": "block_id", "type": "derived", "note": "派生检索副本：切块 + 1024 维向量，内容变更后需 reindex"},
    {"group": "knowledge", "from": "store", "to": "brand_member", "card": "1 : N", "label": "store_code", "type": "logical", "note": "品牌的独立会员权益，与商场会员等级是两套体系"},
    {"group": "knowledge", "from": "intent", "to": "intent_sample", "card": "1 : N", "label": "intent_id", "type": "physical", "note": "每个意图的标准例句，供语义兜底分类"},
    # 会员与会话
    {"group": "conversation", "from": "member", "to": "conversation", "card": "1 : N", "label": "member_id", "type": "logical", "note": "登录后把会话挂接到会员；游客会话 member_id 为空"},
    {"group": "conversation", "from": "conversation", "to": "message", "card": "1 : N", "label": "conversation_id", "type": "physical", "note": "一轮包含一条用户消息和一条助手消息，删除会话级联删除消息"},
    {"group": "conversation", "from": "member", "to": "member_profile", "card": "1 : 0..1", "label": "member_id", "type": "physical", "note": "会员当前生效的长期画像，只保留一份"},
    {"group": "conversation", "from": "member", "to": "member_profile_update", "card": "1 : N", "label": "member_id", "type": "physical", "note": "每次会话结束沉淀一次画像更新的历史快照"},
    # 质量闭环
    {"group": "quality", "from": "conversation", "to": "badcase", "card": "1 : N", "label": "conversation_id", "type": "physical", "note": "一个会话可产生多条被复盘回复"},
    {"group": "quality", "from": "message", "to": "badcase", "card": "1 : 0..1", "label": "assistant_message_id", "type": "physical", "note": "用户点踩与自动质检失败合并到同一条 Badcase"},
    {"group": "quality", "from": "message", "to": "reply_review_log", "card": "1 : N", "label": "assistant_message_id", "type": "physical", "note": "每次后台质检都全量记录，含通过/不通过与 token"},
    {"group": "quality", "from": "conversation", "to": "react_run", "card": "1 : N", "label": "conversation_id（文本逻辑）", "type": "logical", "note": "ReAct 运行审计：规划步数、工具调用、Observation trace、token、耗时"},
    # 配置
    {"group": "config", "from": "prompt_config", "to": "prompt_override_log", "card": "1 : N", "label": "prompt_key", "type": "logical", "note": "当前覆盖 Prompt 与历史版本"},
    # 测试
    {"group": "testing", "from": "test_case", "to": "test_run", "card": "M : N", "label": "逻辑选取（无外键）", "type": "logical", "note": "运行测试时按测试集选取启用的用例生成一个批次"},
    {"group": "testing", "from": "test_run", "to": "test_case_result", "card": "1 : N", "label": "run_id", "type": "physical", "note": "一次运行包含多条逐用例结果，删除运行级联删除结果"},
]

RELATION_TYPE_CN = {"physical": "物理外键", "logical": "逻辑关联", "derived": "派生数据"}

# 用自然语言明确：关系动词 + “一边的数据变化时会不会联动另一边”
_ENHANCE = {
    ("store", "content_block"): (
        "拥有内容",
        "不自动同步。content_block 按 store_code 归属店铺；门店改名后，卡片和检索实时读取 store.name。修改门店不会批量改写内容记录。",
    ),
    ("content_block", "kb_chunk"): (
        "生成检索副本",
        "kb_chunk 是派生副本，不是事实来源。通过后台保存内容会触发重建；直接改库或批量导入后需执行 reindex。数据库外键只保证删除 content_block 时级联删除对应 kb_chunk，不会自动更新文本/向量。",
    ),
    ("store", "brand_member"): (
        "拥有品牌会员权益",
        "不自动联动。两者只按 store_code 逻辑关联、各自维护；删除门店不会自动删除品牌权益记录。",
    ),
    ("intent", "intent_sample"): (
        "拥有标准例句",
        "物理外键：删除 intent 会级联删除 intent_sample。新增/修改例句只影响后续意图识别，不会改写已有会话。",
    ),
    ("member", "conversation"): (
        "拥有会话",
        "不自动联动。会员登录后把会话 member_id 挂到会员；修改会员等级不会删除会话，游客转登录只是补挂身份。",
    ),
    ("conversation", "message"): (
        "包含消息",
        "物理外键：删除 conversation 会自动级联删除它的 message；修改会话状态不会改写历史消息内容。",
    ),
    ("member", "member_profile"): (
        "沉淀当前长期画像",
        "画像由会话结束时的总结任务从对话中提炼，不是修改 member 就自动重算；修改等级/积分不重算画像。删除 member 会级联删除画像。",
    ),
    ("member", "member_profile_update"): (
        "记录每次画像更新",
        "每次结束会话追加一条历史快照（会话摘要+画像快照）；后续更新不会修改旧快照。删除 member 会级联删除这些历史。",
    ),
    ("conversation", "badcase"): (
        "产生复盘记录",
        "由用户点踩或自动质检不通过时写入，一个会话可有多条。删除会话会级联删除；其他会话字段变化不会自动同步。",
    ),
    ("message", "badcase"): (
        "被复盘为 Badcase",
        "一条助手消息最多一条 Badcase（用户点踩/质检失败合并）。保存的是问题与回复快照；原消息不会回写，删除消息会级联删除复盘记录。",
    ),
    ("message", "reply_review_log"): (
        "被后台质检记录",
        "回复完成后由后台 Judge 异步追加审计记录；质检结果不修改原 message。删除消息会级联删除审计记录。",
    ),
    ("conversation", "react_run"): (
        "关联运行审计",
        "逻辑引用：react_run 用文本 conversation_id 记录 ReAct 轨迹，只追加审计，不参与业务写回，也没有数据库级联。",
    ),
    ("prompt_config", "prompt_override_log"): (
        "保存覆盖版本",
        "每次保存 Prompt 追加一个历史版本；后续覆盖不修改旧版本；没有物理外键，删除当前配置不删除历史。",
    ),
    ("test_case", "test_run"): (
        "被选取执行",
        "多对多逻辑关系：运行时把用例的问题/期望复制到结果快照；之后修改或删除 test_case 不会改写历史测试结果。",
    ),
    ("test_run", "test_case_result"): (
        "包含逐用例结果",
        "物理外键：删除一次 test_run 会级联删除它的所有结果。测试只写 test_* 表，不会改动线上消息或知识库。",
    ),
}
# 图中连线按“真实行为”着色/定线型；与数据库关系类型分开，避免把物理外键误解成自动同步内容
_BEHAVIOR_SHORT = {
    ("store", "content_block"): ("logical", "拥有内容 · 不自动同步"),
    ("content_block", "kb_chunk"): ("derived", "派生检索副本 · 需重建"),
    ("store", "brand_member"): ("logical", "品牌权益 · 不自动同步"),
    ("intent", "intent_sample"): ("cascade", "拥有例句 · 删意图级联"),
    ("member", "conversation"): ("logical", "登录后挂接 · 不自动同步"),
    ("conversation", "message"): ("cascade", "包含消息 · 删会话级联"),
    ("member", "member_profile"): ("task", "会话结束提炼 · 非自动同步"),
    ("member", "member_profile_update"): ("task", "每次沉淀追加快照"),
    ("conversation", "badcase"): ("task", "点踩/质检写入复盘"),
    ("message", "badcase"): ("task", "回复快照 · 不回写原消息"),
    ("message", "reply_review_log"): ("task", "后台质检追加审计"),
    ("conversation", "react_run"): ("logical", "运行审计引用 · 无级联"),
    ("prompt_config", "prompt_override_log"): ("task", "每次保存追加版本"),
    ("test_case", "test_run"): ("task", "运行复制快照 · 不改历史"),
    ("test_run", "test_case_result"): ("cascade", "逐用例结果 · 删批次级联"),
}
BEHAVIOR_CN = {
    "cascade": "级联删除（只影响删除行为）",
    "logical": "逻辑查询关联（不会自动同步）",
    "derived": "派生数据（需重建/重新索引）",
    "task": "程序/后台任务写入（非数据库自动联动）",
}
for _r in RELATIONS:
    _verb, _effect = _ENHANCE.get((_r["from"], _r["to"]), (_r.get("label", ""), "按关联字段逻辑读取；不会自动批量改写另一端数据。"))
    _behavior, _short = _BEHAVIOR_SHORT.get((_r["from"], _r["to"]), ("logical", _verb))
    _r["verb"] = _verb
    _r["effect"] = _effect
    _r["behavior"] = _behavior
    _r["short"] = _short

_COMMON_COL_DESC = {
    "project_code": "项目编码（多项目隔离，本项目为 mh_sy）",
    "created_at": "记录创建时间", "updated_at": "最近更新时间",
    "status": "状态字段", "enabled": "是否启用",
}


@router.get("/datamodel")
def datamodel_page():
    return FileResponse(WEB_DIR / "datamodel.html")


@router.get("/api/datamodel/overview")
def datamodel_overview():
    tables: dict[str, dict] = {}
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT c.relname, c.relkind, obj_description(c.oid,'pg_class')
                     FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='public' AND c.relkind IN ('r','v') ORDER BY c.relname"""
            )
            for name, kind, desc in cur.fetchall():
                k = "view" if kind == "v" else "table"
                g = "views" if k == "view" else _GROUP_BY_TABLE.get(name, "config")
                tables[name] = {"name": name, "kind": k, "group": g,
                                "description": desc or _FALLBACK_DESC.get(name, ""), "row_count": 0, "columns": []}
            cur.execute(
                """SELECT c.relname, a.attname, format_type(a.atttypid,a.atttypmod), a.attnotnull,
                          pg_get_expr(ad.adbin, ad.adrelid), col_description(c.oid,a.attnum)
                     FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                     JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
                     LEFT JOIN pg_attrdef ad ON ad.adrelid=c.oid AND ad.adnum=a.attnum
                    WHERE n.nspname='public' AND c.relkind IN ('r','v')
                    ORDER BY c.relname,a.attnum"""
            )
            for tname, cname, ctype, notnull, default, desc in cur.fetchall():
                if tname in tables:
                    tables[tname]["columns"].append({"name": cname, "type": ctype, "nullable": not bool(notnull),
                                                      "default": default or "", "description": desc or _COMMON_COL_DESC.get(cname, ""), "is_pk": False})
            cur.execute(
                """SELECT c.relname,a.attname FROM pg_index i
                     JOIN pg_class c ON c.oid=i.indrelid
                     JOIN pg_namespace n ON n.oid=c.relnamespace
                     JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=ANY(i.indkey)
                    WHERE n.nspname='public' AND i.indisprimary"""
            )
            pks = {}
            for tname, cname in cur.fetchall():
                pks.setdefault(tname, set()).add(cname)
            for tname, cols in pks.items():
                if tname in tables:
                    for c in tables[tname]["columns"]:
                        if c["name"] in cols:
                            c["is_pk"] = True
            # 真实行数（当前规模很小，逐个 exact count 比 pg_stat 估算可靠）
            for tname, t in tables.items():
                try:
                    cur.execute(f'SELECT count(*) FROM "{tname}"')
                    t["row_count"] = int(cur.fetchone()[0] or 0)
                except Exception:
                    t["row_count"] = 0
    rows = list(tables.values())
    stats = {"objects": len(rows), "tables": sum(1 for t in rows if t["kind"] == "table"),
             "views": sum(1 for t in rows if t["kind"] == "view"),
             "fields": sum(len(t["columns"]) for t in rows),
             "relations": len(RELATIONS),
             "physical": sum(1 for r in RELATIONS if r["type"] == "physical"),
             "logical": sum(1 for r in RELATIONS if r["type"] == "logical"),
             "derived": sum(1 for r in RELATIONS if r["type"] == "derived")}
    return {"ok": True, "stats": stats, "groups": GROUPS, "relations": RELATIONS,
            "relation_type_cn": RELATION_TYPE_CN, "behavior_cn": BEHAVIOR_CN, "tables": rows}
