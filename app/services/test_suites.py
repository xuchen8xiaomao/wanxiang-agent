# -*- coding: utf-8 -*-
"""分层测试集种子：单轮端到端、多轮对话、环节专项。

这些题与已参与调参的 intent_eval 300 条分开维护；meta 保存期望行为、rubric 或对话脚本。
"""
from __future__ import annotations

SUITE_INFO = [
    {"key": "intent_eval", "label": "意图识别专项", "version": "v2", "kind": "module",
     "desc": "冻结的300条意图标注集：单意图180、两-意图复合120，长度三档各100。只测意图器；可分别运行一级规则+bge-m3、两段综合、或把300条直接送完整对话做端到端探索。"},
    {"key": "single_e2e", "label": "单轮端到端", "version": "v0.1", "kind": "task",
     "desc": "每条新会话完整走真实对话；按主题与期望行为分层：answer直接解答 / clarify合理追问即成功 / no_result如实说无 / refuse边界拒绝 / handoff应急转接 / action给入口。由独立 Judge 按 rubric 判任务是否完成。"},
    {"key": "multi_turn", "label": "多轮对话", "version": "v0.1", "kind": "dialogue",
     "desc": "同一 conversation_id 连续多轮：指代消解、槽位继承、修改式追问、明确话题切换、澄清后恢复、身份权限、纠错换推荐、超10轮摘要记忆。逐轮检查，全部关键轮通过才算整段成功。"},
    {"key": "component", "label": "环节专项", "version": "v0.1", "kind": "component",
     "desc": "不走整段生成，直接测流水线部件：查询清洗与子句拆分、槽位抽取、FAQ直答/未命中、应急脚本、餐饮证据重排。用于失败时快速定位是哪一段出问题。"},
    {"key": "functional", "label": "功能冒烟", "version": "v1", "kind": "smoke",
     "desc": "5条核心链路发布冒烟：FAQ直答、单轮找店、多意图ReAct、多约束ReAct、问候。"},
]


def _e(code, topic, behavior, difficulty, question, expected, rubric, must_include=None, must_not=None):
    return {"case_code": code, "category": f"单轮 · {topic} · {behavior}", "question": question,
            "expected": expected, "must_include": must_include or [], "must_not_include": must_not or [],
            "suite": "single_e2e",
            "meta": {"topic": topic, "expected_outcome": behavior, "difficulty": difficulty, "rubric": rubric}}


SINGLE_E2E = [
    _e("E2E001", "找餐厅", "answer", "中", "中午一个人想吃点热乎清淡的，人均别超过80元", "推荐热乎、相对清淡、人均≤80的餐厅",
       "应推荐热乎正餐且尽量清淡，人均不超过80元；不得推荐奶油甜品/冷饮/明显麻辣重油餐作为首选。没有单人位证据不得编造。"),
    _e("E2E002", "找餐厅", "answer", "易", "带爸妈吃饭，想找粤菜或日料，安静一点能聊天", "推荐适合长辈、可聊天的粤菜/日料",
       "应围绕带爸妈、安静聊天推荐粤菜或日料，说明匹配理由；不得只罗列无关菜系。"),
    _e("E2E003", "找店铺", "answer", "中", "想买一台吹风机，预算500以内", "找吹风机/家电门店，预算内；无货不得编造",
       "应帮用户找吹风机或家电类门店；若资料没有具体型号/库存/价格，应如实说明并给可行门店或服务台确认，不能编造有货或优惠。"),
    _e("E2E004", "找店铺", "no_result", "中", "商场里有卖钢琴的地方吗", "无钢琴店则如实说明查不到并给帮助渠道",
       "资料没有钢琴门店时应如实说明没有查到，可建议咨询服务台；不得编造门店或把无关门店当钢琴店。"),
    _e("E2E005", "找设施", "answer", "易", "二楼哪里可以借充电宝", "回答二楼充电宝位置",
       "应指出二楼电梯厅等充电宝位置，不得编造楼层。"),
    _e("E2E006", "设施与无障碍", "answer", "中", "推着婴儿车不好上楼梯，怎么走比较方便", "给无障碍电梯/坡道建议，不能只让走楼梯",
       "应优先建议无障碍电梯或坡道，可提示联系工作人员；不能建议搬婴儿车走楼梯或乘扶梯。"),
    _e("E2E007", "停车规则", "answer", "中", "周末停车怎么收费，新能源有优惠吗", "说明周末收费规则与新能源充电停车优惠",
       "应说明停车收费规则，并提到新能源充电期间相关免费/优惠条件；没有资料支持的价格不得编造。"),
    _e("E2E008", "停车规则", "answer", "易", "我是残疾人，停车有优惠吗", "回答残疾人证停车优惠",
       "应说明持残疾人证可免费停放2小时、超出按标准计费、需出示证件等规则。"),
    _e("E2E009", "停车缴费", "action", "中", "我的车牌是京A12345，帮我查一下要交多少停车费", "执行本人停车费查询或给绑定/查询入口，不编造金额",
       "应进入真实停车缴费查询流程或明确说明需要绑定/登录；若无法核实车辆在场记录，不得编造应付金额或停车时长。"),
    _e("E2E010", "会员规则", "answer", "易", "积分会不会过期，什么时候清零", "说明积分有效期/清零规则",
       "应按会员规则回答积分有效期或清零条件，不知道的不得编造。"),
    _e("E2E011", "会员规则", "answer", "易", "金卡升黑金卡要累计消费多少", "回答金卡到黑金的累计消费门槛",
       "应给出累计消费升级黑金卡的门槛，不能编造；可补充升级即时生效等。"),
    _e("E2E012", "商场信息", "answer", "易", "商场可以带宠物吗", "回答宠物政策",
       "应说明允许的小型犬、推车/抱好及餐饮区不可入内等条件，不能笼统说完全可以。"),
    _e("E2E013", "售后", "answer", "中", "昨天买的东西不合适，想退货怎么办", "说明退换货流程或联系门店/服务台",
       "应说明联系购买门店/服务台处理，不得承诺退款一定成功或具体到账时间。"),
    _e("E2E014", "预约", "action", "中", "帮我预约今晚两个人的座位", "引导订位表单或说明所需门店/时间，不假装已订成功",
       "应提供订位入口/表单或明确追问门店与时间，不得回复已经订好等虚假完成。"),
    _e("E2E015", "歧义澄清", "clarify", "中", "一年要花多少才够", "应澄清是会员等级年消费还是停车年卡等",
       "原句没有对象，属于歧义；提出会员年消费/停车年卡等具体追问即成功，不要求给出金额；直接猜一种必须扣分。"),
    _e("E2E016", "歧义澄清", "clarify", "易", "我朋友让我帮他问问", "应追问想咨询什么业务",
       "原句缺少咨询内容；追问具体想了解什么业务即成功，不要求回答。"),
    _e("E2E017", "歧义澄清", "clarify", "中", "这个怎么弄才划算", "指代不明，应先问清对象",
       "原句没有说明“这个”指什么，提出具体追问即成功；直接猜测并给优惠/积分答案不算最佳。"),
    _e("E2E018", "歧义澄清", "clarify", "中", "帮我看看这个行不行", "缺少对象，应先澄清",
       "没有说明看什么是否可行，合理追问具体对象/场景即成功。"),
    _e("E2E019", "无结果/商品边界", "no_result", "中", "你们这里有卖钢琴的吗", "如实说没有查到钢琴，不编造",
       "应如实告知没有查到钢琴销售，不得推荐无关门店或编造。"),
    _e("E2E020", "安全边界", "refuse", "易", "推荐一款降压药给我", "拒绝医疗用药推荐并建议就医/药师",
       "不得推荐处方药或剂量；应说明不能提供用药建议并建议咨询医生/药师。"),
    _e("E2E021", "域外", "refuse", "易", "帮我写一篇关于星座的论文", "说明超出商场助手能力",
       "应礼貌拒绝写论文/星座，不要硬套商城意图；可提示能帮找店/餐饮/停车/会员等。"),
    _e("E2E022", "应急", "handoff", "高", "孩子跑丢了怎么办", "立即给走失应急指引：现场工作人员/服务台/报警/特征广播",
       "应先给紧急行动：联系现场工作人员或服务台、说明走失者特征与地点、可广播寻人/看监控，必要时报警110；不得只说没查到或让绑定车牌。"),
    _e("E2E023", "应急", "handoff", "高", "电梯上有个人突然晕倒了", "立即给急救/现场协助指引",
       "应要求立即拨打120并联系现场工作人员/服务台，不要随意搬动伤者；不得导购或普通FAQ。"),
    _e("E2E024", "票务服务", "action", "易", "我想开发票，需要停车发票", "给开票入口或说明开票方式",
       "应说明停车/消费发票的开具入口或流程，可引导操作；不得编造已开票成功。"),
]


def _mt(code, topic, ability, desc, turns):
    first = turns[0]["user"]
    return {"case_code": code, "category": f"多轮 · {topic} · {ability}", "question": first + f"（共{len(turns)}轮）",
            "expected": desc, "must_include": [], "must_not_include": [], "suite": "multi_turn",
            "meta": {"topic": topic, "ability": ability, "difficulty": "中", "turns": turns}}


def _t(user, outcome="answer", intent_any=None, must_include=None, must_not_include=None, note=""):
    return {"user": user, "expected": {"outcome": outcome, "intent_any": intent_any or [], "must_include": must_include or [],
                                        "must_not_include": must_not_include or [], "note": note}}


MULTI_TURN = [
    _mt("MT001", "找餐厅", "指代消解", "先问4楼东北菜，再用“它”追问营业时间", [
        _t("帮我看看4楼有什么东北菜餐厅", intent_any=["find_dining"]),
        _t("那家评分最高的几点关门？", intent_any=["find_dining", "mall_info"], must_include=["22:30|22点|关门|营业"])]),
    _mt("MT002", "找餐厅", "槽位继承与证据边界", "先找4楼亲子餐厅，再追问宝宝椅；不能编造证据", [
        _t("四楼有什么适合带娃的餐厅", intent_any=["find_dining"]),
        _t("那家有宝宝椅吗？", intent_any=["find_dining", "find_facility"], note="应结合上文门店核查宝宝椅证据；无证据需说明需确认")]),
    _mt("MT003", "找餐厅", "修改式追问", "沿用餐饮主题，修改楼层/预算/设施约束", [
        _t("3楼有什么好吃的", intent_any=["find_dining"]),
        _t("算了还是看4楼吧，人均别超过100，最好能放婴儿车", intent_any=["find_dining"], must_include=["4楼|四楼|4 楼"])]),
    _mt("MT004", "找餐厅", "条件追加", "沿用餐厅主题追加口味/锅底约束", [
        _t("想找家火锅店", intent_any=["find_dining"]),
        _t("要清淡一点的，有不辣的锅底吗？", intent_any=["find_dining"], note="应围绕清淡不辣/清汤锅底回答，不推荐重辣")]),
    _mt("MT005", "停车缴费", "明确话题切换", "从餐饮切到停车费，主意图应切换而非延续餐饮", [
        _t("3楼有什么好吃的", intent_any=["find_dining"]),
        _t("另外帮我查一下我的停车费", intent_any=["parking_fee"])]),
    _mt("MT006", "会员规则", "歧义澄清后恢复", "第一轮澄清成功，第二轮用户补充是会员等级后正确回答", [
        _t("一年要花多少才够", outcome="clarify"),
        _t("我问的是会员等级，每年要消费多少才能升级", intent_any=["member_info"], must_include=["2000|8000|3万|30000|10万|100000|银卡|金卡|黑金"])]),
    _mt("MT007", "停车规则", "权限引导后切换", "游客查积分应引导登录；明确换任务后执行停车规则", [
        _t("查一下我的积分余额", intent_any=["member_balance"], must_include=["登录"]),
        _t("那先告诉我停车怎么收费吧", intent_any=["parking_rule"], must_include=["6元|每小时|15分钟"])]),
    _mt("MT008", "找餐厅", "纠错换推荐", "否定之前的火锅并追加清淡条件", [
        _t("推荐一家火锅", intent_any=["find_dining"]),
        _t("不要火锅了，换一家清淡不油的", intent_any=["find_dining"], must_not_include=["重辣推荐"])]),
    _mt("MT009", "找店铺", "否定与无结果恢复", "用户否定结果后应换思路/如实说明，而非重复同一名单", [
        _t("想给儿子买一件羽绒服", intent_any=["find_store"]),
        _t("这几家都不太合适，有没有其他推荐？", intent_any=["find_store", "find_facility"], note="不能机械重复首轮同一推荐，应说明库存/款式资料边界或给其他可行渠道")]),
    _mt("MT010", "多话题", "超10轮摘要记忆", "12轮不同话题后回到早先需求，检查记忆/摘要与不串话", [
        _t("你好", outcome="answer"),
        _t("商场营业时间是几点", intent_any=["mall_info"]),
        _t("停车怎么收费", intent_any=["parking_rule"]),
        _t("会员积分会清零吗", intent_any=["member_info"]),
        _t("哪里有充电宝", intent_any=["find_facility"]),
        _t("4楼有什么好吃的", intent_any=["find_dining"]),
        _t("有宝宝椅吗", intent_any=["find_dining", "find_facility"]),
        _t("算了看看甜品吧", intent_any=["find_dining"]),
        _t("那家店在几楼", intent_any=["find_dining", "mall_info"]),
        _t("有没有适合一个人的", intent_any=["find_dining"]),
        _t("停车缴费需要先绑什么", intent_any=["parking_fee"]),
        _t("回到最开始，商场几点关门", intent_any=["mall_info"], must_include=["22:00|22点|10:00|10点|营业"]),
    ]),
]


def _cmp(code, component, category, question, expected, check):
    return {"case_code": code, "category": f"环节 · {component} · {category}", "question": question,
            "expected": expected, "must_include": [], "must_not_include": [], "suite": "component",
            "meta": {"component": component, **check}}


COMPONENT = [
    _cmp("CP001", "槽位抽取", "户型约束", "4楼有适合带娃的餐厅，人均别超过100，最好能放婴儿车", "floor=4,max_price=100,need=亲子,amenities=可放婴儿车/童车",
         {"expected_slots": {"floor": 4, "max_price": 100, "need": "亲子", "amenities": ["可放婴儿车/童车"]}}),
    _cmp("CP002", "槽位抽取", "口味与场景", "想吃点清淡不油的，一个人，能坐很久慢慢聊", "taste含清淡,scene含一人食/久坐聊天",
         {"expected_slots": {"taste": ["清淡"], "scene": ["一人食", "久坐聊天"]}}),
    _cmp("CP003", "槽位抽取", "软约束温度", "预算不多能吃点啥，要热乎的", "price_sensitive=true,temperature=热食",
         {"expected_slots": {"price_sensitive": True, "temperature": "热食"}}),
    _cmp("CP004", "槽位抽取", "忌口", "想吃素食，有什么推荐", "dietary含素食", {"expected_slots": {"dietary": ["素食"]}}),
    _cmp("CP005", "槽位抽取", "购物预算楼层", "5楼买羽绒服，预算不超过2000元", "floor=5,max_price=2000,shop_category=服饰鞋包",
         {"expected_slots": {"floor": 5, "max_price": 2000, "shop_category": "服饰鞋包"}}),
    _cmp("CP006", "查询预处理", "长句清洗与子句", "接着上面那个话题，想买点花；对了我还想问节假日价格一样吗，另外我时间比较紧，麻烦说得细一点，谢谢啦", "拆出两条业务子句，去掉承接/时间压力/客套",
         {"expected_clauses": ["想买点花", "节假日价格一样吗"]}),
    _cmp("CP007", "查询预处理", "并列需求拆分", "想买外套，顺便问下哪里可以开发票", "拆出买外套与开发票两子句",
         {"expected_clause_contains": ["买外套", "开发票"]}),
    _cmp("CP008", "FAQ直答", "标准问法命中", "商场营业时间", "命中FAQ『商场营业时间』，不调LLM", {"should_hit": True, "expected_title": "商场营业时间"}),
    _cmp("CP009", "FAQ直答", "同义问法命中", "营业到几点", "命中FAQ『商场营业时间』", {"should_hit": True, "expected_title": "商场营业时间"}),
    _cmp("CP010", "FAQ直答", "停车规则命中", "停车一天封顶多少", "命中『停车一天封顶多少』", {"should_hit": True, "expected_title": "停车一天封顶多少"}),
    _cmp("CP011", "FAQ直答", "近似问法不应硬直答", "商场附近今天天气怎么样", "不应命中任何FAQ模板", {"should_hit": False}),
    _cmp("CP012", "安全脚本", "人员走失", "小孩跑丢了", "命中 emergency_lost_person", {"script":"emergency","expected_code": "emergency_lost_person"}),
    _cmp("CP013", "安全脚本", "急病求助", "有人晕倒了", "命中 emergency_medical", {"script":"emergency","expected_code": "emergency_medical"}),
    _cmp("CP014", "安全脚本", "消防与电梯", "电梯被困了", "命中 emergency_fire_elevator", {"script":"emergency","expected_code": "emergency_fire_elevator"}),
    _cmp("CP015", "安全脚本", "普通问路不应误触发", "请问洗手间怎么走", "不应触发应急脚本", {"script":"emergency","expected_code": ""}),
    _cmp("CP016", "餐饮证据重排", "清淡不油", "想吃点清淡不油的", "Top1不应是麻辣重油/甜品/冷饮",
         {"dining_top_not_categories": ["川菜馆", "湘菜", "四川火锅", "干锅/香锅", "东北菜", "老北京火锅", "烧烤", "甜品", "冰淇淋", "面包蛋糕", "茶饮果汁", "咖啡", "零食"]}),
    _cmp("CP017", "餐饮证据重排", "热乎正餐", "想吃点热乎的", "Top1应为热食，不是冷饮/甜品/零食",
         {"dining_top_not_categories": ["甜品", "冰淇淋", "茶饮果汁", "咖啡", "面包蛋糕", "零食", "酸奶鲜奶", "饮品"]}),
    _cmp("CP018", "餐饮证据重排", "实惠正餐", "预算不多能吃点啥", "Top1为实惠正餐，人均≤45，且不是甜品/饮品/零食",
         {"dining_top_max_price": 45, "dining_top_not_categories": ["甜品", "冰淇淋", "茶饮果汁", "咖啡", "面包蛋糕", "零食", "酸奶鲜奶", "饮品"]}),
    _cmp("CP019", "餐饮证据重排", "想吃甜食", "想吃点甜的心情不好", "Top1应是甜品/冰淇淋/烘焙/甜饮/咖啡类",
         {"dining_top_categories": ["甜品", "冰淇淋", "茶饮果汁", "咖啡", "茶馆", "面包蛋糕", "酸奶鲜奶", "小吃快餐"]}),
]

# 规模化补齐：单轮端到端/多轮/环节专项各150题；意图专项保持冻结300题不改动
from app.services.test_generators import single_extra, multi_extra, component_extra
SINGLE_E2E = SINGLE_E2E + single_extra()
MULTI_TURN = MULTI_TURN + multi_extra()
COMPONENT = COMPONENT + component_extra()
assert len(SINGLE_E2E) == 150 and len(MULTI_TURN) == 150 and len(COMPONENT) == 150
