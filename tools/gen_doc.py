# -*- coding: utf-8 -*-
"""生成 ER 图与数据字典，并把字段说明写进数据库注释。

产出：
    docs/ER.md        —— Mermaid ER 图 + 表级说明
    docs/数据字典.md   —— 每个字段的类型/可空/含义
    数据库 COMMENT ON —— 让 psql / DBeaver 里也能看到说明

用法：
    python -m tools.gen_doc
"""

from __future__ import annotations

import sys
from pathlib import Path

import psycopg

from app.config import settings

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"

TABLE_DOC: dict[str, str] = {
    "store": "店铺基础事实。来自 ERP / 招商系统，运营不可改。",
    "content_block": "运营内容。用 kind 区分基础信息/介绍/菜品/活动/设施/FAQ，带三态。",
    "kb_chunk": "检索副本（派生表）。由 content_block + reindex 生成，含 1024 维向量。**禁止手改**。",
    "mall": "商场配置（一行一个项目）。服务电话、营业时间等从这里取，不写死在代码里。",
    "mall_activity": "商场级活动，区别于门店活动（content_block.kind=activity）。",
    "brand_member": "品牌方自己的会员权益（星巴克、优衣库…），与商场会员等级是两套体系。",
    "member": "会员账号。等级/积分/车牌/偏好画像，通过 conversation.member_id 关联会话。",
    "intent": "意图定义。route 决定走 A/B/C 哪条链路。",
    "intent_sample": "意图例句 + 向量，用于规则未命中时的兜底分类。",
    "conversation": "会话。state 存多轮上下文（摘要/轮次/上轮实体），member_id 存登录身份。",
    "message": "问答明细。一轮用户+助手算两条记录，保留 30 天。",
    "audit_log": "修改日志。后台所有改动都记这里：谁、改了什么、旧值→新值。",
    "script": "话术库。兜底/安抚/引导文案，支持 {mall_name} {phone} 占位符。",
    "action_link": "链接配置。对话按钮的文案与跳转地址。",
    "bubble": "气泡配置。C 端首页/对话页的推荐气泡。",
    "member_profile": "会员当前生效的长期画像（摘要、偏好、兴趣、需求、服务建议、版本）。",
    "member_profile_update": "画像沉淀历史：每次会话结束的摘要、模型、轮数与画像快照。",
    "badcase": "Badcase 复盘库：用户点踩或自动质检不通过，含对话/质检/归因/处理状态。",
    "reply_review_log": "自动质检全量审计：每条回复的 Judge 结论与模型、token 用量。",
    "tool_config": "Tool 配置看板覆盖配置：展示名称、描述、场景、启用状态。",
    "prompt_config": "Prompt 配置看板当前覆盖内容。",
    "prompt_override_log": "Prompt 覆盖版本历史。",
    "react_run": "ReAct 试点运行审计：步数、工具调用、token、耗时与过程 trace。",
    "test_case": "测试用例集：functional 功能端到端 5 条 + intent_eval 意图识别测评 300 条。",
    "test_run": "测试运行批次：通过率、平均分、耗时、token、LLM/ReAct 次数。",
    "test_case_result": "逐用例测试结果：回复/预测、检查项、是否通过、指标明细。",
}

COLUMN_DOC: dict[str, dict[str, str]] = {
    "store": {
        "id": "自增主键",
        "project_code": "项目编码（多项目隔离）",
        "store_code": "商家编码：楼层前缀 + 两位序号（B2=82/B1=81/L1=11…L6=16）",
        "name": "店铺名称",
        "alias": "别名数组，用于实体识别（如品牌简称）",
        "pinyin": "拼音，用于模糊搜索",
        "biz_category": "业态（二级，如「四川火锅」「黄金首饰」）",
        "floor": "楼层，B1=-1，B2=-2，L1=1…",
        "shop_no": "ERP 商铺号（当前缺失，需招商系统回填）",
        "status": "1=营业，0=闭店",
        "avg_price": "人均消费（元），珠宝/奢侈品等留空",
        "rating": "点评评分（无评分为空）",
        "is_hot": "是否网红店",
        "open_time": "开业日期",
        "erp_synced_at": "最近一次从 ERP 同步的时间",
        "updated_at": "更新时间",
        "main_products": "主推商品（与 content_block.kind=profile 的 body 同步）",
        "store_category": "一级分类（时尚零售/餐饮美食/儿童亲子…）",
        "logo_image": "店铺图片文件名，配合 /shopimg/ 路由访问",
    },
    "content_block": {
        "id": "自增主键",
        "project_code": "项目编码",
        "store_code": "所属店铺；NULL 表示商场级内容（设施/FAQ）",
        "kind": "basic/profile/dish/activity/facility/faq",
        "slot_no": "同类型内的序号（菜品 1-5，FAQ 全局递增）",
        "title": "标题/问题（如「店铺介绍」「推荐菜品1」）",
        "body": "结构化正文 JSONB。必含 text（检索文本），其余按 kind 不同",
        "status": "pending=待上线 / online=已上线 / offline=已下线",
        "source": "manual=人工 / crawl=爬虫",
        "updated_by": "最后修改人",
        "updated_at": "更新时间",
    },
    "kb_chunk": {
        "id": "自增主键",
        "block_id": "来源内容块（FK → content_block，级联删除）",
        "project_code": "项目编码",
        "store_code": "所属店铺（冗余，避免检索时 join）",
        "kind": "冗余的内容类型，用于按类型过滤",
        "status": "与 content_block.status 由触发器同步",
        "biz_category": "业态（冗余，用于品类过滤）",
        "floor": "楼层（冗余；设施从 body.floor 读）",
        "chunk_text": "检索文本 = 标题 + 正文",
        "tsv": "全文索引列（可选 zhparser/pg_trgm）",
        "embedding": "bge-m3 向量（1024 维），HNSW 索引",
        "embed_model": "生成该向量的模型名，用于判断是否需重建",
        "updated_at": "更新时间",
    },
    "mall": {
        "project_code": "主键（一个项目一行）",
        "name": "商场名称",
        "address": "地址",
        "service_phone": "客服总机（对话兜底话术会引用）",
        "parking_phone": "停车场专线（挪车/异常缴费引用）",
        "hours": "营业时间",
        "dining_hours": "餐饮营业时间",
        "floors": "楼层说明",
        "entrance": "出入口",
        "service_desk": "服务台位置",
        "parking_info": "停车说明",
        "updated_by": "最后修改人",
        "updated_at": "更新时间",
    },
    "mall_activity": {
        "id": "自增主键",
        "project_code": "项目编码",
        "title": "活动标题",
        "content": "活动内容",
        "period_start": "开始日期",
        "period_end": "结束日期",
        "status": "三态：pending/online/offline",
        "images": "图片数组",
        "source": "manual/crawl",
        "updated_by": "最后修改人",
        "updated_at": "更新时间",
    },
    "brand_member": {
        "id": "自增主键",
        "project_code": "项目编码",
        "store_code": "关联店铺（必须与 store 表一致，否则对比时识别不到）",
        "brand_name": "品牌名",
        "tier": "该品牌自己的卡级（如「星享俱乐部」「金星级」）",
        "benefit_type": "权益类型：积分/折扣/生日礼/专属服务/停车/储值",
        "value_text": "权益内容",
        "note": "备注",
        "source": "manual/crawl",
        "status": "online/offline",
        "updated_at": "更新时间",
    },
    "member": {
        "id": "会员 ID（业务主键）",
        "project_code": "项目编码",
        "nickname": "昵称",
        "level": "卡级：积分卡/银卡/金卡/白金卡/黑金卡",
        "points": "积分余额",
        "plate_no": "绑定车牌（用于查询停车费，展示时不做脱敏）",
        "phone": "手机号（脱敏存储）",
        "tags": "偏好画像（累积达阈值后晋升），如 [\"亲子\",\"轻食\"]",
        "tag_evidence": "画像证据：{\"亲子\":{\"次数\":5,\"来源\":\"对话\"}}",
        "last_seen_at": "最近活跃时间",
        "updated_at": "更新时间",
    },
    "intent": {
        "id": "自增主键",
        "project_code": "项目编码",
        "code": "意图编码（英文），如 find_dining",
        "route": "链路：A 业务 / B 检索 / C 知识",
        "name_cn": "中文名",
        "slots": "该意图需要抽取的槽位定义",
        "status": "1=启用",
    },
    "intent_sample": {
        "id": "自增主键",
        "intent_id": "所属意图（FK → intent，级联删除）",
        "text": "例句",
        "embedding": "例句向量，用于兜底分类",
        "embed_model": "生成该向量的模型名",
    },
    "conversation": {
        "id": "会话 ID（UUID，由外部传入的字符串经 uuid5 转换）",
        "project_code": "项目编码",
        "user_id": "登录用户 ID（游客为空）",
        "guest_id": "游客标识",
        "created_at": "创建时间",
        "last_active_at": "最近活跃时间",
        "state": "多轮上下文：{summary, turn_count, compressed_turns, last_stores, last_floor, last_intent, last_topic}",
        "member_id": "登录会员 ID（关联 member.id）",
    },
    "message": {
        "id": "自增主键",
        "conversation_id": "所属会话（FK → conversation，级联删除）",
        "role": "user / assistant",
        "content": "消息内容",
        "route": "该轮走的分流（A/B/C/X）",
        "intent_code": "该轮识别的意图",
        "feedback": "用户反馈（-1/0/1）",
        "regen_count": "重新生成次数",
        "created_at": "创建时间（保留 30 天）",
    },
    "audit_log": {
        "id": "自增主键",
        "project_code": "项目编码",
        "entity": "被修改的对象类型：content_block/script/member/mall…",
        "entity_id": "对象 ID",
        "action": "动作：create/update/delete",
        "field": "被改的字段",
        "old_value": "旧值（JSONB）",
        "new_value": "新值（JSONB）",
        "operator": "操作人",
        "created_at": "发生时间",
    },
    "script": {
        "id": "自增主键",
        "project_code": "项目编码",
        "key": "话术标识：complaint/greeting/fallback/store_closed/…",
        "title": "后台展示用名称",
        "content": "话术内容，支持 {mall_name} {phone} {stores} {parking_phone}",
        "status": "online/offline",
        "updated_at": "更新时间",
    },
    "action_link": {
        "id": "自增主键",
        "project_code": "项目编码",
        "intent": "关联意图；NULL 表示通用",
        "key": "按钮标识：bind_plate/pay/member/navigate/service_desk",
        "label": "按钮文案",
        "link": "跳转地址（App 路由或 tel:）",
        "sort_no": "排序",
        "status": "online/offline",
        "updated_at": "更新时间",
    },
    "bubble": {
        "id": "自增主键",
        "project_code": "项目编码",
        "position": "展示位置：home/chat/store",
        "title": "主标题",
        "subtitle": "副标题",
        "icon": "图标文件名",
        "link": "点击跳转",
        "weight": "权重，越大越靠前",
        "status": "online/offline",
        "updated_at": "更新时间",
    },
    "member_profile": {
        "id": "自增主键；一名会员当前只保留一份生效画像。",
        "member_id": "会员 ID，关联 member.id。",
        "summary": "画像摘要（会话结束由 LLM/规则提炼）。",
        "preferences": "稳定偏好标签（JSONB 数组）。",
        "interests": "兴趣点。", "preferred_brands": "偏好品牌。",
        "needs": "常见需求/场景。", "service_hints": "下次服务建议。",
        "source_conversations": "已沉淀的来源会话数。",
        "last_conversation_id": "最近一次更新的会话。",
        "model": "提炼模型/seed/规则降级来源。", "version": "画像版本号。",
        "created_at": "首次创建时间。", "updated_at": "最近更新时间。",
    },
    "member_profile_update": {
        "id": "自增主键。", "member_id": "关联会员。", "conversation_id": "来源会话。",
        "session_summary": "本次会话摘要。", "turns": "本次对话轮数。",
        "model": "提炼模型。", "created_at": "沉淀时间。",
        "profile_snapshot": "本次更新后的画像快照，用于版本回看。",
    },
    "badcase": {
        "id": "Badcase 编号（主键）。", "assistant_message_id": "被复盘的助手消息（唯一）。",
        "conversation_id": "所属会话。", "question": "用户原话快照。", "answer": "助手回复快照。",
        "route": "主链路。", "intent_code": "主意图。",
        "from_user": "是否来自用户点踩。", "from_judge": "是否来自后台自动质检不通过。",
        "user_feedback": "用户反馈：1赞/-1踩/0无。",
        "judge_passed": "质检是否通过。", "judge_score": "质检评分 0-100。",
        "judge_reason": "质检结论。", "judge_issues": "具体问题列表（JSONB）。",
        "judge_suggestion": "修改建议。", "judge_model": "质检模型。",
        "judge_input_tokens": "质检输入 token。", "judge_output_tokens": "质检输出 token。",
        "judge_cached_input_tokens": "质检缓存命中输入 token。", "judge_usage_source": "用量来源 api/estimated。",
        "attribution": "归因：自动初判或运营手工修改。", "status": "open 待处理 / closed 已处理。",
        "created_at": "进入 Badcase 时间。", "updated_at": "最近更新时间。",
    },
    "reply_review_log": {
        "id": "自增主键。", "assistant_message_id": "被评审的助手消息。",
        "question": "用户问题快照。", "answer": "最终回复快照。", "route": "主链路。", "intent_code": "主意图。",
        "passed": "质检是否通过。", "score": "评分 0-100。", "reason": "结论。", "issues": "问题列表。", "suggestion": "修改建议。",
        "model": "Judge 模型。", "input_tokens": "Judge 输入 token。", "output_tokens": "Judge 输出 token。",
        "cached_input_tokens": "Judge 缓存输入 token。", "usage_source": "用量来源。", "created_at": "评审时间。",
    },
    "tool_config": {
        "project_code": "项目编码。", "tool_key": "Tool 注册 key（唯一）。",
        "display_name": "运营覆盖的展示名称。", "description": "运营覆盖的描述。", "scenario": "运营覆盖的应用场景。",
        "enabled": "启用状态：ReAct 工具关闭后 Planner 不可调用。", "updated_at": "更新时间。", "updated_by": "修改人。",
    },
    "prompt_config": {
        "project_code": "项目编码。", "prompt_key": "Prompt 注册 key。", "content": "运营覆盖后的 System Prompt。",
        "display_name": "展示名称。", "description": "说明。", "enabled": "保留状态。", "updated_at": "更新时间。",
    },
    "prompt_override_log": {
        "prompt_key": "Prompt key。", "version": "该 Prompt 的覆盖版本号。", "content": "该版本 Prompt 内容。", "updated_at": "保存时间。",
    },
    "react_run": {
        "id": "ReAct 运行编号。", "project_code": "项目编码。", "conversation_id": "会话 UUID（文本）。", "question": "用户原话。",
        "intent_code": "入口主意图。", "route": "主链路。", "status": "finished/clarify/fallback/error。",
        "steps": "规划步数（含 finish）。", "tool_calls": "实际只读工具调用次数。", "llm_calls": "规划 LLM 调用次数。",
        "input_tokens": "规划输入 token 合计。", "output_tokens": "规划输出 token 合计。", "cached_input_tokens": "规划缓存输入 token。",
        "latency_ms": "运行耗时毫秒。", "trace": "逐步规划/Observation 摘要（JSONB）。", "answer": "finish 草稿或澄清问题。", "error": "失败/回退原因。", "created_at": "运行时间。",
    },
    "test_case": {
        "id": "测试用例主键。", "project_code": "项目编码。", "category": "分类。", "question": "测试输入问题。",
        "expected": "期望行为/标注说明。", "must_include": "回复必须包含的规则（功能测试）。", "must_not_include": "回复不得包含的规则。",
        "enabled": "是否启用。", "suite": "functional 功能端到端 / intent_eval 意图识别300条。", "case_code": "原始测评编号 Q001–Q300。",
        "expected_primary": "期望主意图 code。", "expected_intents": "期望涉及意图 code 列表。", "is_compound": "是否复合意图。", "note": "备注/错别字说明。", "created_at": "导入时间。",
    },
    "test_run": {
        "id": "测试运行编号。", "project_code": "项目编码。", "name": "运行名称。", "mode": "functional/intent_eval/mixed。", "status": "running/done/error。",
        "total": "用例总数。", "passed": "通过数。", "failed": "失败数。", "pass_rate": "通过率百分比。", "avg_score": "平均得分。", "avg_ms": "平均每条耗时。",
        "total_tokens": "LLM 总 token。", "llm_calls": "LLM 总调用次数。", "react_runs": "命中 ReAct 的用例数。", "created_at": "开始时间。", "finished_at": "完成时间。",
    },
    "test_case_result": {
        "id": "结果主键。", "run_id": "所属测试运行（级联删除）。", "case_no": "本次运行中的顺序号。", "case_code": "原始测评编号（如有）。",
        "question": "输入问题快照。", "category": "分类。", "expected": "期望说明。", "answer": "最终文案或意图预测摘要。", "cards": "展示的卡片名称列表。",
        "route": "实际链路。", "intent_code": "实际主意图/预测主意图。", "passed": "是否通过。", "score": "得分。", "checks": "逐检查项结果（JSONB）。",
        "latency_ms": "耗时毫秒。", "llm_calls": "LLM 调用次数。", "input_tokens": "输入 token。", "output_tokens": "输出 token。", "react_used": "是否使用 ReAct。",
        "error": "异常信息。", "predicted_primary": "意图测评：预测主意图 code。", "predicted_intents": "意图测评：全部预测标签。", "case_code": "测评编号。", "created_at": "记录时间。",
    },
}

# (父表, 子表, 子表上的外键列, 关系说明)
RELATIONS = [
    ("store", "content_block", "store_code", "逻辑外键（店铺可能后于内容录入）"),
    ("content_block", "kb_chunk", "block_id", "物理外键 CASCADE"),
    ("store", "brand_member", "store_code", "逻辑外键"),
    ("conversation", "message", "conversation_id", "物理外键 CASCADE"),
    ("member", "conversation", "member_id", "逻辑外键（登录后挂接）"),
    ("intent", "intent_sample", "intent_id", "物理外键 CASCADE"),
    ("member", "member_profile", "member_id", "物理外键 CASCADE，1 会员 0..1 当前画像"),
    ("member", "member_profile_update", "member_id", "物理外键 CASCADE，1 会员 N 次沉淀"),
    ("conversation", "badcase", "conversation_id", "物理外键 CASCADE"),
    ("message", "badcase", "assistant_message_id", "物理外键 CASCADE，被复盘助手消息 1:0..1"),
    ("message", "reply_review_log", "assistant_message_id", "物理外键 CASCADE，一条消息多条质检审计"),
    ("test_run", "test_case_result", "run_id", "物理外键 CASCADE，一次运行 N 条结果"),
]


def main() -> None:
    cfg = settings
    DOCS.mkdir(exist_ok=True)

    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT table_name, column_name, data_type, is_nullable, column_default
                     FROM information_schema.columns
                    WHERE table_schema='public'
                    ORDER BY table_name, ordinal_position""")
            cols = cur.fetchall()
            cur.execute("SELECT relname, n_live_tup FROM pg_stat_user_tables")
            approx = dict(cur.fetchall())
            # pg_stat 是估算值（重启后常为 0），这里用真实 count(*) 覆盖
            real: dict[str, int] = {}
            for t in {r[0] for r in cols}:
                cur.execute(f"SELECT count(*) FROM {t}")
                real[t] = cur.fetchone()[0]
            approx.update(real)

    tables: dict[str, list[tuple]] = {}
    for t, c, typ, nul, dflt in cols:
        tables.setdefault(t, []).append((c, typ, nul, dflt))

    # ---------- ER.md ----------
    lines = ["# 数据模型（ER 图）", "",
             "> 由 `python -m tools.gen_doc` 从数据库自动生成，改表后重新跑一次。", "",
             "```mermaid", "erDiagram"]
    for parent, child, fk_col, note in RELATIONS:
        lines.append(f'    {parent} ||--o{{ {child} : "{fk_col} → {note}"')
    lines.append("```")
    lines += ["", "## 表说明", "", "| 表 | 行数(约) | 说明 |", "|---|---|---|"]
    for t in sorted(tables):
        lines.append(f"| `{t}` | {approx.get(t, 0)} | {TABLE_DOC.get(t, '')} |")
    lines += ["", "## 关系要点", "",
              "1. **物理外键（数据库强约束、级联删除）**：核心有 `content_block→kb_chunk`、`conversation→message`、"
              "`intent→intent_sample`、`member→member_profile/member_profile_update`、`message→badcase/reply_review_log`、"
              "`conversation→badcase`、`test_run→test_case_result`。",
              "2. **逻辑外键（无约束）**：`store_code`、`react_run.conversation_id`、`react_run.trace` 中的消息引用等——"
              "外部导入或审计日志为避免阻塞而只保存逻辑引用。",
              "3. **派生表**：`kb_chunk` 由 `content_block` 生成，改内容后必须 `reindex`。",
              "4. **分析与配置表**：`badcase / reply_review_log / react_run / test_* / tool_config / prompt_config` 记录运行、质检、测试与运营配置，不参与回答事实生成。",
              "5. **多项目隔离**：业务与配置表基本都有 `project_code`，按它过滤。"]
    (DOCS / "ER.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------- 数据字典 ----------
    doc = ["# 数据字典", "",
           "> 由 `python -m tools.gen_doc` 生成；说明同时写入数据库注释（`COMMENT ON COLUMN`）。", ""]
    for t in sorted(tables):
        doc += [f"## `{t}`", "", f"{TABLE_DOC.get(t, '')}", "",
                "| 字段 | 类型 | 可空 | 默认 | 含义 |", "|---|---|---|---|---|"]
        cdoc = COLUMN_DOC.get(t, {})
        for c, typ, nul, dflt in tables[t]:
            dv = "—" if dflt is None else f"`{dflt}`"
            doc.append(f"| `{c}` | {typ} | {'是' if nul == 'YES' else '否'} | {dv} | "
                       f"{cdoc.get(c, '')} |")
        doc.append("")
    (DOCS / "数据字典.md").write_text("\n".join(doc) + "\n", encoding="utf-8")

    # ---------- 写入数据库注释 ----------
    # COMMENT ON 不支持参数占位符，只能拼字面量，所以手动转义单引号
    def q(s: str) -> str:
        return "'" + str(s).replace("'", "''") + "'"

    n = 0
    with psycopg.connect(cfg.pg_dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            for t, desc in TABLE_DOC.items():
                if t not in tables:
                    continue
                cur.execute(f"COMMENT ON TABLE {t} IS {q(desc)}")
                n += 1
            for t, cmap in COLUMN_DOC.items():
                if t not in tables:
                    continue
                existing = {c for c, *_ in tables[t]}
                for c, desc in cmap.items():
                    if c in existing:
                        cur.execute(f"COMMENT ON COLUMN {t}.{c} IS {q(desc)}")
                        n += 1

    print(f"已生成：docs/ER.md、docs/数据字典.md")
    print(f"已写入数据库注释 {n} 条（{len(tables)} 张表）")


if __name__ == "__main__":
    main()
