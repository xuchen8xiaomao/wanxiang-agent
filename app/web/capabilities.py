# -*- coding: utf-8 -*-
"""只读能力目录：展示统一 Capability Registry 的迁移覆盖、读写属性与次要执行权限。"""
from __future__ import annotations

from fastapi import APIRouter
from app.capabilities import REGISTRY

router = APIRouter()


@router.get("/api/capabilities")
def capabilities_catalog():
    return {"ok": True, **REGISTRY.summary()}
