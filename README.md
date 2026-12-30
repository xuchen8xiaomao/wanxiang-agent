# 北京时尚购物中心 · 商场智能体

基于《北京时尚购物中心项目工作说明书》实现的最小可用版本：店铺/商场/停车/会员四类知识库 + 多轮对话 + 管理后台。

技术栈：PostgreSQL 18 + pgvector、bge-m3（TEI）、DeepSeek（AIGW 网关）、FastAPI。**不使用 LangChain 等框架**，编排逻辑手写。

---

## 零依赖体验（demo 模式，推荐先跑这个）

不需要 Docker、PostgreSQL、TEI、DeepSeek Key，clone 下来 3 步就能在浏览器里体验完整对话与后台。

```powershell
# 1. 装依赖（只需这几个，无需数据库/向量服务）
python -m pip install -r requirements.txt

# 2. 启动（默认就是 demo 模式：内存数据 + 假向量 + 模板回答）
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# 3. 浏览器打开
#    http://127.0.0.1:8000           管理后台（默认打开 C 端对话面板）
```

demo 模式数据来自 `data/*.json`（418 家店铺、968 条内容块、FAQ/设施/意图例句），
开箱即用；本机回环访问自动具备「本机管理员」身份，后台全部功能可用。

> 想自己造/换 demo 数据：编辑 `data/*.json`，或 `python -m tools.gen_data` 重新生成。

---

## 快速开始（prod 模式，接真实模型与数据库）

> 部署到公网让别人在线体验完整 AI 对话，见 **[docs/部署.md](docs/部署.md)**。

### 1. 前置

```powershell
# Docker Desktop 必须运行（容器 pg、tei 由它托管）
# Python 3.14 + 依赖
python -m pip install -r requirements.txt
```

### 2. 配置密钥

复制 `.env.example.local` 为 `.env.local`，填入：

```
DEEPSEEK_API_KEY=gw-xxxx
DEEPSEEK_BASE=https://aingw.aibee.cn/v1
DEEPSEEK_MODEL=deepseek-flash
```

> 没有 Key 也能跑：设 `WX_LLM=template` 走模板生成（无大模型）。

### 3. 启动

```powershell
.\run.ps1
```

脚本会：启动 `pg`/`tei` 容器 → 检查依赖 → 设置环境变量 → 启动服务。

### 4. 访问

| 地址 | 用途 |
|---|---|
| http://127.0.0.1:8000/ | **C 端对话**（含轨迹面板、会员身份切换）；首屏「规划逛场路线 / 找家好吃的店 / 停车与到达」由独立 Starter 编排：真实天气/节日、画像/卡级、带图主推与可点击追问，设计见 `docs/首屏引导回复设计.md`，实测见 `docs/首屏Starter测试报告.md` |
| http://127.0.0.1:8000/console | **管理后台**（侧栏 + 各知识库面板） |
| http://127.0.0.1:8000/ops | **运营看板**：每日调用趋势 / 活跃时段（等高对齐）下方是增长驾驶舱——新客首访激活漏斗（NVAF）、存量用户复访价值漏斗（RUVF）、首次会话来源、续聊动因、退出会话表、折叠的诊断与商户价值周报；旧 `/growth` 自动跳转 `/ops#growth` |
| http://127.0.0.1:8000/kb | 知识库总览与内容管理 |
| http://127.0.0.1:8000/pb | 店铺知识库 |
| http://127.0.0.1:8000/mall | 商场知识库 |
| http://127.0.0.1:8000/config | 话术 / 链接 / 气泡 |
| http://127.0.0.1:8000/data | 会员 / 品牌权益 / 意图 / 日志 |
| http://127.0.0.1:8000/admin | 原始表浏览（调试） |

---

## 容器与端口

| 容器 | 镜像 | 端口 | 说明 |
|---|---|---|---|
| `pg` | `pgvector/pgvector:pg18` | 15432 → 5432 | Windows 占用 5432，故映射 15432 |
| `tei` | `text-embeddings-inference:cpu-latest` | 8080 | bge-m3，常驻约 3.4 GB |

重启策略均为 `unless-stopped`；开机需 Docker Desktop 自启。

```powershell
docker start pg tei          # 手动拉起
docker logs -f tei           # 看模型加载进度（首次约 85 秒）
```

---

## 目录结构

```
app/            应用代码（pipeline 是核心）
web/            前端页面（原生 HTML + JS，无构建）
tools/          运维与数据脚本
data/           源数据、评测集、导入模板
docs/           架构、ER 图、数据字典
店铺图片/        店铺图片（353 张）
schema.sql      建表语句
run.ps1         一键启动
```

---

## 工具清单（`tools/`）

### 数据导入

| 命令 | 作用 |
|---|---|
| `python -m tools.build_floor L4` | 从 `data/beijing/raw_L4.json` 生成该楼层店铺与图片 |
| `python -m tools.import_excel 文件.xlsx` | 从 Excel 导入知识库（自动识别表头行） |
| `python -m tools.load_beijing` | 载入 B1/B2 楼层数据 |
| `python -m tools.extract_images` / `link_images` | 截图切图、图片与店铺关联 |

### 内容生成

| 命令 | 作用 |
|---|---|
| `python -m tools.gen_content` | 生成店铺介绍、菜品、活动（按业态模板，可复现） |
| `python -m tools.seed_facility` | 53 个公共设施点位 |
| `python -m tools.seed_parking` | 28 条停车 FAQ |
| `python -m tools.seed_member` | 25 条会员积分 FAQ |
| `python -m tools.seed_mall` | 商场配置 + 5 条商场活动 |
| `python -m tools.seed_brand_member` | 24 个品牌 31 条权益 |
| `python -m tools.seed_member_accounts` | 4 个模拟会员 |
| `python -m tools.seed_config` | 话术 8 条 / 链接 5 条 / 气泡 4 条 |
| `python -m tools.state_demo` | 造三态与闭店样本 |

### 索引与文档

| 命令 | 作用 |
|---|---|
| **`python -m tools.reindex`** | **重建向量索引**（改内容后必跑） |
| `python -m tools.reindex --all` | 全量重建（换 embedding 模型时用） |
| `python -m tools.upload_shop_images` | 把本机 `店铺图片/` 上传到目标库 `shop_image` 表（线上卡片图片用；图片不进公开仓库，`--dry` 仅校验） |
| `python -m tools.gen_doc` | 生成 `docs/ER.md` 与数据字典，并写入数据库注释 |

### 测试与诊断

| 命令 | 作用 |
|---|---|
| `python -m tools.eval` | 跑评测集（102 条），输出四项指标 |
| `python -m tools.make_eval` | 重新生成评测集 |
| `python -m tools.test_multi_turn` | 旧版手工多轮上下文冒烟（12 轮，只打印不判分） |
| `python -m tools.sync_multi_turn_v2` | 校验并同步 **mt-eval/2 多轮核心金标 60 段**到测试面板（测试面板「多轮对话」为同一套；表下附可复用的 LLM Skill/程序规则，`/api/testing/multi-turn/skill` 可取纯文本） |
| `python -m tools.check_llm` | 检查 DeepSeek 连通性与首字延时 |
| `python -m tools.check_data` / `show_data` | 数据完整性检查、抽样查看 |
| `python -m tools.dbq "SQL"` | 快速执行 SQL |
| `python -m app.smoke "问题1" "问题2"` | 命令行对话冒烟 |

---

## 关键约定

1. **改内容走 `content_block`，改完必须 `reindex`**
   `kb_chunk` 是派生表，禁止手改。状态变更由触发器自动同步。

2. **三态**
   `pending` 待上线 / `online` 已上线 / `offline` 已下线。只有 `online` 参与检索。

3. **车牌不进 prompt，但界面不做脱敏**
   车牌只用于后端查停车费，不写入大模型提示词；按要求输入框、回复、停车卡片和执行轨迹均展示完整车牌。

4. **电话不在代码里写死**
   全部走 `mall` 表，改一次全网生效。

5. **占位符**
   话术支持 `{mall_name}` `{phone}` `{stores}` `{parking_phone}`。

6. **意图规则只有一份**
   唯一来源是 `app/core/intent.py` 的 `RULES/ROUTE_OF`；`app/core/nlu.py` 只做兼容导出，不再维护第二份规则表。

7. **Prompt 只写 5 条核心原则**
   `generation.system` 保持结构化但不堆砌：先按用户原话/场景/情绪自然接住（共情克制、不重复问好），再给结论与替代；只依据资料、口语化纯文本、多轮沿用主题不臆测、并列需求都回应且前后一致、隐私边界。主回答同时拿到用户原话与检索改写串，别让压缩后的检索串把温度洗掉；不要每来一个 Badcase 就往 prompt 加规则，优先修数据/检索/路由或加回归用例。

8. **质检结果只有一份**
   `reply_review_log` 是全量质检审计；`badcase` 不复制 Judge 字段，面板按 `assistant_message_id` 直接读取最新质检结果（如质检通过后用户点踩会标出结论不一致）。Judge 质检带最近 1–2 轮对话，用于识别多轮主题漂移。

9. **Badcase 质量闭环**
   - Badcase **默认不自动分析**；点击「日志归因诊断」后由 `services/badcase_diagnosis.py` 读日志给出四点结论（为什么是 badcase / 日志链路分析 / 对应技术 bug / 解决方案）。
   - 顶部「一键 Debug」：导出可下载 Markdown 到 `docs/badcase_debug/`，并将待处理 Badcase 对话纳入测试集 `badcase`（Badcase 回归，`case_code=BCxxx`）。
   - 修复后点「Rerun」/ 测试面板「Badcase 回归」重跑：`test_runner._run_badcase_case` 在新会话按原对话 turns 重放并 Judge 评估。
   - 每轮 trace/flow/state 前后快照存 `turn_trace_log`（按助手消息 id）；旧 Case 无 trace 时归因会明确说明。

10. **增长口径（NVAF / RUVF）**
    - 真实聊天走 `/chat` 自动记录：`entry_exposure / session_start / revisit / session_end / user_message / assistant_reply / card_impression / action_impression / form_impression / feedback_*` 等元数据；前端白名单事件走 `POST /api/growth/event`。不复制正文、不存车牌/表单敏感值；离线评测和测试回放不计入增长报表。
    - **有效回答**＝实质文本≥8字、非纯问候/闲聊/投诉安抚/兜底/转人工；**首访激活**＝访客第一个会话内先获得有效回答，之后点击卡片/按钮、开始填表、表单提交成功、绑牌成功，或发出第二个有意义的追问；每位访客只记一次。
    - **两个嵌套漏斗**：新客首访激活漏斗（入口触达 → 首访进站 → 首问 → 首答有效 → 首访激活）与存量用户复访价值漏斗（期初存量 → 复访回流 → 复访提问 → 复访有效应答 → 复访价值）；首次来源按 `trigger_source` 唯一归类，续聊动因按 `continuation_type` 区分上轮供给/钩子，退出按 30 分钟静默或显式结束回算最后轮话题与口碑。入口在运营看板 `/ops#growth`，口径详见 `docs/增长驾驶舱.md`。

11. **看板信息要克制**
   后台面板以“结论先行、细节折叠”为原则：Badcase 默认折叠摘要行、Prompt 配置默认折叠、测试集用紧凑标签、指标只保留核心项；同一行卡片数量/宽度/圆角/字号保持一致。

---

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `WX_MODE` | demo | `prod` 用 PostgreSQL，`demo` 用内存数据 |
| `WX_LOCAL_ADMIN` | 1 | 本机回环自动管理员；`0` 关闭（生产必须为 0） |
| `WX_ACCESS_TOKEN` | 空 | 管理后台/运营看板/知识库/测试面板的访问口令（登录后 12 小时会话 Cookie） |
| `WX_PUBLIC_EXPERIENCE` | full | 公网访问模式（整站为 demo 时）：`full`（默认，也认 `1/demo`）=整站免密演示，未登录访客获得「公开演示管理员」身份；根路径 `/` 直接是统一管理后台（左侧完整功能导航，默认内嵌 C 端对话，与本地一致），`/console`、看板 `/ops`、知识库、测试面板及全部演示 API 均可直接访问；`c_end`=仅 C 端免密（根路径 `/` 为公开 C 端页，低权限白名单，后台仍要口令）；`0`/`closed`=恢复全站口令门禁。**正式环境务必设 `0`** |
| `WX_PG_DSN` | — | `postgresql://postgres:dev@127.0.0.1:15432/wanxiang` |
| `WX_EMBED` | hash | `hash` 假向量（离线）/ `tei` / `local` |
| `WX_TEI_URL` | http://127.0.0.1:8080 | TEI 地址 |
| `WX_LLM` | template | `template` / `deepseek` |
| `WX_REL_TH` | 自动 | 相关性阈值：hash 用 0.18，真向量用 0.50 |
| `WX_REACT_ENABLED` | 1 | ReAct 试点开关；0 关闭（回退确定性流水线） |
| `WX_MCP_SERVERS` | 空 | 外部 MCP 服务列表（JSON 数组，每项含 `name/command`），如 `[{"name":"本地导航缴费","command":["python","-m","app.mcp.server"]}]` |
| `OPENBLAS_NUM_THREADS` | — | 内存紧张时设 `1`，避免 numpy 分配失败 |

---

## 常见问题

**对话答非所问 / 检索不到新内容**
→ 忘了 `reindex`：`python -m tools.reindex`

**TEI 502**
→ 容器刚启动还在加载模型（约 85 秒），等 `curl http://127.0.0.1:8080/health` 返回 200

**大模型回答被截断或为空**
→ 该网关 SSE 会被提前关闭，代码已改非流式；若仍出现，检查 `max_tokens`（模型带思维链，会占用配额）

**`OpenBLAS error: Memory allocation still failed`**
→ 系统提交内存不足，设 `$env:OPENBLAS_NUM_THREADS="1"`

**管理后台数字显示 0**
→ `pg_stat_user_tables` 估算值未刷新，主面板已改用真实 `count(*)`

---

## 已知边界

| 项 | 状态 |
|---|---|
| 停车缴费 | 模拟实现（车牌哈希 → 确定性结果） |
| 缴费/支付闭环 | 模拟（内存订单状态机：下单→支付→退款） |
| 室内导航 | 模拟（确定性动线，无真实坐标） |
| 外部服务接入方式 | REST（`/api/external/*`）+ MCP（`python -m app.mcp.server`）；看板 `/integrations` 展示虚拟接入与自检 |
| Badcase 日志归因 / 一键 Debug / Rerun | 已实现：默认不分析、点击才诊断；文档导出到 `docs/badcase_debug/`；结果写入 `badcase.diagnosis` 与回归测试 `test_run(mode=badcase)` |
| 执行轨迹 | `turn_trace_log` 每轮落库（旧数据可能没有）；`conversation.state` 为单份 JSON，无版本状态机（有意保持精简） |
| 回归测试 | `test_case.suite='badcase'`（Badcase 回归）已纳入测试面板；另有 `functional/single_e2e/multi_turn/component/intent_eval` |
| 会员登录 | 模拟，无鉴权；会员累计消费金额未入库，等级进度答复会如实说明并代算 |
| 系统访问控制 | 本机回环自动「本机管理员」（`WX_LOCAL_ADMIN=1`），非本机请求 401 拒绝；接统一登录只改 `app/auth.py:resolve_identity` |
| 品牌会员权益 / 店铺内容 | 模拟生成 |
| 客服电话 | 占位号，需替换 |
| 高可用 / 连接池 | 未做（单实例，每请求新建连接） |
| 爬虫数据管控 | 未实现 |
| 数据报表 | 未实现 |

详见 `docs/架构.md` 第 7 节；外部服务（导航/缴费）的接入与调用见 [docs/外部服务接入.md](docs/外部服务接入.md)。
