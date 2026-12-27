# -*- coding: utf-8 -*-
"""用户画像知识库 · 管理后台看板 API / 页面（受最外层身份闸门保护）。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

from app.data import profile_repo

router = APIRouter()
WEB_DIR = Path(__file__).resolve().parent.parent.parent / "web"


@router.get("/profiles")
def profiles_page():
    return FileResponse(WEB_DIR / "profiles.html")


@router.get("/api/profiles/overview")
def profiles_overview():
    """画像看板：当前生效画像 + 会话更新日志 + 汇总指标。"""
    profiles = profile_repo.list_profiles()
    updates = profile_repo.list_updates(limit=300)
    try:
        st = profile_repo.stats()
    except Exception:
        st = {"profiles": 0, "updates": 0}
    with_summary = [p for p in profiles if (p.get("summary") or "").strip()]
    pref_counts: dict[str, int] = {}
    for p in with_summary:
        for tag in p.get("preferences") or []:
            pref_counts[tag] = pref_counts.get(tag, 0) + 1
    top_prefs = sorted(pref_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "ok": True,
        "generated_at": datetime.now().astimezone().isoformat(),
        "stats": {
            "profiles": int(st.get("profiles") or len(with_summary)),
            "members": len(profiles),
            "updates": int(st.get("updates") or 0),
            "top_preferences": [{"tag": k, "count": v} for k, v in top_prefs],
            "covered_preferences": len(pref_counts),
        },
        "members": profiles,
        "updates": updates,
    }
