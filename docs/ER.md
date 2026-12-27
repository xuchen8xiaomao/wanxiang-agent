# 数据模型（ER 图）

> 由 `python -m tools.gen_doc` 从数据库自动生成，改表后重新跑一次。

```mermaid
erDiagram
    store ||--o{ content_block : "store_code → 逻辑外键（店铺可能后于内容录入）"
    content_block ||--o{ kb_chunk : "block_id → 物理外键 CASCADE"
    store ||--o{ brand_member : "store_code → 逻辑外键"
    conversation ||--o{ message : "conversation_id → 物理外键 CASCADE"
    member ||--o{ conversation : "member_id → 逻辑外键（登录后挂接）"
    intent ||--o{ intent_sample : "intent_id → 物理外键 CASCADE"
    member ||--o{ member_profile : "member_id → 物理外键 CASCADE，1 会员 0..1 当前画像"
    member ||--o{ member_profile_update : "member_id → 物理外键 CASCADE，1 会员 N 次沉淀"
    conversation ||--o{ badcase : "conversation_id → 物理外键 CASCADE"
    message ||--o{ badcase : "assistant_message_id → 物理外键 CASCADE，被复盘助手消息 1:0..1"
    message ||--o{ reply_review_log : "assistant_message_id → 物理外键 CASCADE，一条消息多条质检审计"
    test_run ||--o{ test_case_result : "run_id → 物理外键 CASCADE，一次运行 N 条结果"
```

## 表说明

| 表 | 行数(约) | 说明 |
|---|---|---|
| `action_link` | 5 | 链接配置。对话按钮的文案与跳转地址。 |
| `admin_user` | 1 |  |
| `audit_log` | 13 | 修改日志。后台所有改动都记这里：谁、改了什么、旧值→新值。 |
| `badcase` | 15 | Badcase 复盘库：用户点踩或自动质检不通过，含对话/质检/归因/处理状态。 |
| `brand_member` | 31 | 品牌方自己的会员权益（星巴克、优衣库…），与商场会员等级是两套体系。 |
| `bubble` | 4 | 气泡配置。C 端首页/对话页的推荐气泡。 |
| `content_block` | 1336 | 运营内容。用 kind 区分基础信息/介绍/菜品/活动/设施/FAQ，带三态。 |
| `conversation` | 417 | 会话。state 存多轮上下文（摘要/轮次/上轮实体），member_id 存登录身份。 |
| `intent` | 7 | 意图定义。route 决定走 A/B/C 哪条链路。 |
| `intent_miss_log` | 87 |  |
| `intent_sample` | 280 | 意图例句 + 向量，用于规则未命中时的兜底分类。 |
| `kb_chunk` | 1336 | 检索副本（派生表）。由 content_block + reindex 生成，含 1024 维向量。**禁止手改**。 |
| `mall` | 1 | 商场配置（一行一个项目）。服务电话、营业时间等从这里取，不写死在代码里。 |
| `mall_activity` | 5 | 商场级活动，区别于门店活动（content_block.kind=activity）。 |
| `member` | 4 | 会员账号。等级/积分/车牌/偏好画像，通过 conversation.member_id 关联会话。 |
| `member_profile` | 4 | 会员当前生效的长期画像（摘要、偏好、兴趣、需求、服务建议、版本）。 |
| `member_profile_update` | 3 | 画像沉淀历史：每次会话结束的摘要、模型、轮数与画像快照。 |
| `message` | 13400 | 问答明细。一轮用户+助手算两条记录，保留 30 天。 |
| `prompt_config` | 0 | Prompt 配置看板当前覆盖内容。 |
| `prompt_override_log` | 1 | Prompt 覆盖版本历史。 |
| `react_run` | 8 | ReAct 试点运行审计：步数、工具调用、token、耗时与过程 trace。 |
| `reply_review_log` | 38 | 自动质检全量审计：每条回复的 Judge 结论与模型、token 用量。 |
| `schema_migrations` | 11 |  |
| `script` | 8 | 话术库。兜底/安抚/引导文案，支持 {mall_name} {phone} 占位符。 |
| `service_request` | 2 |  |
| `store` | 358 | 店铺基础事实。来自 ERP / 招商系统，运营不可改。 |
| `store_service` | 3 |  |
| `test_case` | 305 | 测试用例集：functional 功能端到端 5 条 + intent_eval 意图识别测评 300 条。 |
| `test_case_result` | 306 | 逐用例测试结果：回复/预测、检查项、是否通过、指标明细。 |
| `test_run` | 3 | 测试运行批次：通过率、平均分、耗时、token、LLM/ReAct 次数。 |
| `tool_config` | 0 | Tool 配置看板覆盖配置：展示名称、描述、场景、启用状态。 |
| `v_kb_action_link` | 5 |  |
| `v_kb_brand_benefit` | 31 |  |
| `v_kb_bubble` | 4 |  |
| `v_kb_facility` | 53 |  |
| `v_kb_faq` | 57 |  |
| `v_kb_mall_activity` | 5 |  |
| `v_kb_mall_config` | 1 |  |
| `v_kb_member` | 4 |  |
| `v_kb_script` | 8 |  |
| `v_kb_store` | 358 |  |
| `v_kb_store_content` | 1226 |  |

## 关系要点

1. **物理外键（数据库强约束、级联删除）**：核心有 `content_block→kb_chunk`、`conversation→message`、`intent→intent_sample`、`member→member_profile/member_profile_update`、`message→badcase/reply_review_log`、`conversation→badcase`、`test_run→test_case_result`。
2. **逻辑外键（无约束）**：`store_code`、`react_run.conversation_id`、`react_run.trace` 中的消息引用等——外部导入或审计日志为避免阻塞而只保存逻辑引用。
3. **派生表**：`kb_chunk` 由 `content_block` 生成，改内容后必须 `reindex`。
4. **分析与配置表**：`badcase / reply_review_log / react_run / test_* / tool_config / prompt_config` 记录运行、质检、测试与运营配置，不参与回答事实生成。
5. **多项目隔离**：业务与配置表基本都有 `project_code`，按它过滤。
