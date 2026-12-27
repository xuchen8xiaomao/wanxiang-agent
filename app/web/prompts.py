# -*- coding: utf-8 -*-
"""Prompt 配置 API + 页面。"""
from __future__ import annotations
from pathlib import Path
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from app.services import prompt_store

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"

@router.get("/prompts")
def prompts_page():
    return FileResponse(WEB_DIR / "prompts.html")

@router.get("/api/prompts")
def prompts_list():
    return {"ok": True, "items": prompt_store.list_prompts()}

class PromptIn(BaseModel):
    content: str

@router.patch("/api/prompts/{key:path}")
def prompts_save(key: str, body: PromptIn):
    if not prompt_store.save_prompt(key, body.content):
        raise HTTPException(400, "Prompt 未注册或内容为空")
    return {"ok": True, "key": key}

@router.delete("/api/prompts/{key:path}")
def prompts_reset(key: str):
    prompt_store.reset_prompt(key)
    return {"ok": True, "key": key}
