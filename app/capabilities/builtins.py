# -*- coding: utf-8 -*-
"""Capability 默认注册表：包装现有领域技能为统一执行签名。"""
from __future__ import annotations

from .contracts import CapabilityEnv, CapabilityRegistry, CapabilitySpec
from app.domains import facility, mall, member, parking, payment, store, service_form
from app.core import retrieval


def _retrieve(ctx, req):
    # 主流程/多意图若已取回证据，直接复用；dispatch 等只有请求的调用再由能力内部检索
    if req.precomputed_fused is not None:
        return req.precomputed_fused, [], [], 0.0
    fused, notes, kw, best = retrieval.search(ctx, req.query, req.intent, req.route, req.slots, req.vec, ctx.cfg.recall_k)
    return fused, notes, kw, best


def _parking_fee(ctx, req, env):
    return parking.handle_fee(req, env.say, env.action)


def _parking_reserve(ctx, req, env):
    return parking.handle_reserve(req, env.say, env.action)


def _parking_rule(ctx, req, env):
    fused, *_ = _retrieve(ctx, req)
    return parking.handle_rule(req, fused, env.fill)


def _store_find(ctx, req, env):
    fused, *_ = _retrieve(ctx, req)
    return store.handle(ctx, req, fused, env.fill, env.build_cards)


def _facility_find(ctx, req, env):
    fused, *_ = _retrieve(ctx, req)
    return facility.handle(ctx, req, fused, env.fill, env.build_cards)


def _mall_info(ctx, req, env):
    fused, *_ = _retrieve(ctx, req)
    return mall.handle(ctx, req, fused, env.fill)


def _member_info(ctx, req, env):
    fused, *_ = _retrieve(ctx, req)
    return member.handle(ctx, req, fused, env.fill)


def _member_balance(ctx, req, env):
    return member.handle_balance(req, env.say, env.action)


def _payment_pay(ctx, req, env):
    return payment.handle_pay(req, env.say, env.action)


def _service_form_flow(ctx, req, env):
    """预约/开票/领券/退换/导航统一走服务表单能力；门店识别与所需回调在能力内完成。"""
    hints = []
    try:
        codes = ctx.store.match_store_names(req.original or req.query)
        infos = ctx.store.stores_by_code(codes) if codes else {}
        hints = [(c, getattr(infos.get(c), "name", c)) for c in codes[:1]]
    except Exception:
        hints = []
    return service_form.handle(ctx, req, [], env.fill, env.action, hints)


def build_registry() -> CapabilityRegistry:
    reg = CapabilityRegistry()
    def add(intent, name, domain, mode, description, executor=None, **kw):
        reg.register(CapabilitySpec(intent=intent, name=name, domain=domain, mode=mode, description=description, executor=executor, **kw))
    add("find_dining", "餐厅检索与推荐", "store", "retrieval", "按菜系、楼层、人均与口味场景证据推荐餐厅", _store_find,
        secondary_dispatchable=True, slots=("category", "floor", "max_price", "taste", "scene", "temperature"),
        react_tools=("search_dining", "get_store_detail"))
    add("find_store", "购物门店检索", "store", "retrieval", "按商品/品类、楼层、预算查找或推荐购物门店", _store_find,
        secondary_dispatchable=True, slots=("shop_category", "floor", "max_price"),
        react_tools=("search_stores", "get_store_detail"))
    add("find_facility", "公共设施检索", "facility", "retrieval", "查找母婴室、洗手间、寄存、充电宝、休息区、无障碍设施", _facility_find,
        secondary_dispatchable=True, slots=("floor",))
    add("parking_rule", "停车规则问答", "parking", "faq_rule", "停车收费、封顶、免费时长、优惠与证件规则", _parking_rule, secondary_dispatchable=True)
    add("parking_fee", "停车费查询", "parking", "deterministic", "基于车牌/会员与停车记录确定性查询本人费用；不编造金额", _parking_fee,
        secondary_dispatchable=True, slots=("plate",))
    add("parking_reserve", "停车位预约", "parking", "form", "预约普通/VIP车位，提交车牌与到店时间；提交后分配车位并落工单", _parking_reserve,
        secondary_dispatchable=False, slots=("plate", "time", "slot_type"))
    add("payment_pay", "停车费支付", "payment", "transaction", "对本人待缴停车费发起支付并返回收据；确定性事务", _payment_pay,
        readonly=False, secondary_dispatchable=False, slots=("plate",))
    add("mall_info", "商场基础信息", "mall", "faq_rule", "营业时间、地址、服务台、WIFI、宠物等商场信息", _mall_info, secondary_dispatchable=True)
    add("member_info", "会员规则与权益", "member", "faq_rule", "会员等级、积分规则、权益、优惠券与资料规则", _member_info, secondary_dispatchable=True)
    add("member_balance", "会员余额查询", "member", "deterministic", "登录后查询本人积分、券与等级进度；不可查他人", _member_balance,
        secondary_dispatchable=False)
    add("after_sale_return", "退换货流程与表单", "service_form", "form", "生成退换货工单表单并说明流程；不承诺退款结果或假装已提交", _service_form_flow,
        secondary_dispatchable=True, slots=("order_no", "reason"))
    # 表单/强门店依赖能力：统一由 service_form 适配器生成表单、指引或导航动作；不参与多意图自动次要执行
    add("service_reserve", "预约/订位", "service_form", "form", "按门店生成预约/订位表单或到店指引", _service_form_flow,
        secondary_dispatchable=False, slots=("time", "pax", "phone"))
    add("service_invoice", "开具发票", "service_form", "form", "生成开票表单；提交后为服务申请，不假装已开票", _service_form_flow,
        secondary_dispatchable=False, slots=("title", "tax_no", "email"))
    add("activity_coupon", "领券/活动报名", "service_form", "form", "按活动规则生成领券信息表单", _service_form_flow,
        secondary_dispatchable=False, slots=("phone",))
    add("service_navigate", "室内导航", "service_form", "guidance", "识别目标门店后生成确定性室内动线/导航动作", _service_form_flow,
        secondary_dispatchable=False)
    return reg


REGISTRY = build_registry()
