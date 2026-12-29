# -*- coding: utf-8 -*-
"""公网免密体验闸门：C 端公开可达，管理端/后台接口对未登录访客一律拒绝。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app import auth
from app.config import settings


class PublicAccessGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app

        cls.app = app

    def setUp(self):
        self._orig = (settings.mode, settings.local_admin, settings.access_token, settings.public_experience)
        settings.mode = "prod"
        settings.local_admin = False
        settings.access_token = "unit-test-admin-token"
        settings.public_experience = True

    def tearDown(self):
        settings.mode, settings.local_admin, settings.access_token, settings.public_experience = self._orig

    def test_public_whitelist_is_exact_method_and_path(self):
        for path in auth.PUBLIC_GET_PATHS:
            self.assertTrue(auth.is_public_request("GET", path), path)
            self.assertTrue(auth.is_public_request("HEAD", path), path)
        for path in auth.PUBLIC_POST_PATHS:
            self.assertTrue(auth.is_public_request("POST", path), path)
            self.assertFalse(auth.is_public_request("GET", path), path)
        # 前缀/变形/写方法都不能借白名单穿透
        for method, path in (("GET", "/api/growth/overview"), ("POST", "/chat/../../api/admin/tables"),
                             ("PUT", "/api/growth/event"), ("DELETE", "/api/login"), ("GET", "/chat"),
                             ("POST", "/api/kb/reindex"), ("GET", "/api/testing/overview")):
            self.assertFalse(auth.is_public_request(method, path), (method, path))

    def test_anonymous_visitor_gets_public_chat_page_not_admin_console(self):
        with TestClient(self.app) as c:
            r = c.get("/", follow_redirects=False)
            self.assertEqual(r.status_code, 200)
            self.assertIn("智能逛场助手", r.text)
            self.assertIn("/api/growth/bootstrap", r.text)       # 新版 C 端页面
            self.assertIn("const publicEntry = location.pathname === '/'", r.text)

    def test_anonymous_visitor_can_reach_c_end_apis_with_guest_identity(self):
        with TestClient(self.app) as c:
            r = c.get("/health")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["identity"], "公开体验访客")
            r = c.get("/api/growth/bootstrap", params={"entry": "dining"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["prompts"][0]["label"], "找家好吃的店")
            self.assertEqual(c.get("/api/faq/quicks").status_code, 200)
            # 走到业务校验层（400）而不是被闸门拦成 401，说明白名单为该路径放行
            r = c.post("/api/growth/event", json={"event_name": "not_allowed_event"})
            self.assertEqual(r.status_code, 400)

    def test_anonymous_visitor_cannot_open_admin_pages(self):
        with TestClient(self.app) as c:
            for path in ("/console", "/cchat", "/admin", "/ops", "/kb", "/kb2", "/pb", "/mall",
                         "/badcases", "/testpanel", "/testing", "/prompts", "/tools", "/config",
                         "/data", "/datamodel", "/profiles", "/docs", "/integrations", "/experience-tags",
                         "/growth", "/openapi.json", "/redoc"):
                r = c.get(path, follow_redirects=False)
                self.assertEqual(r.status_code, 302, path)
                self.assertTrue(r.headers.get("location", "").startswith("/login?next="), path)

    def test_anonymous_visitor_cannot_call_admin_or_data_apis(self):
        with TestClient(self.app) as c:
            for path in ("/api/growth/overview", "/api/growth/weekly-report", "/api/admin/tables",
                         "/api/testing/overview", "/api/badcases/overview", "/api/ops/dashboard",
                         "/api/prompts", "/api/kb/overview", "/api/kb2/list", "/api/pb/stores",
                         "/api/external/systems", "/api/auth/me", "/api/config", "/api/tools/overview",
                         "/api/datamodel/overview", "/api/profiles/overview", "/api/capabilities"):
                r = c.get(path, follow_redirects=False)
                self.assertEqual(r.status_code, 401, path)
            # 公开接口不允许被非白名单方法调用
            for method in ("PUT", "DELETE", "PATCH"):
                r = c.request(method, "/api/growth/event", json={"event_name": "card_click"})
                self.assertEqual(r.status_code, 401, (method, r.status_code))
                self.assertFalse(r.json().get("ok", False))

    def test_public_experience_can_be_turned_off(self):
        settings.public_experience = False
        with TestClient(self.app) as c:
            r = c.get("/", follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.headers["location"].startswith("/login?next="))
            r = c.get("/health", follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertEqual(c.get("/api/growth/bootstrap").status_code, 401)
            self.assertEqual(c.post("/chat", json={"message": "你好"}).status_code, 401)

    def test_admin_password_still_works_for_backoffice(self):
        with TestClient(self.app) as c:
            bad = c.post("/api/admin/login", json={"token": "wrong-token"})
            self.assertEqual(bad.status_code, 401)
            good = c.post("/api/admin/login", json={"token": "unit-test-admin-token"})
            self.assertEqual(good.status_code, 200)
            self.assertTrue(good.json().get("ok"))
            try:
                r = c.get("/console", follow_redirects=False)
                self.assertEqual(r.status_code, 200)
                self.assertIn("管理后台", r.text)
                r = c.get("/health")
                self.assertEqual(r.json()["identity"], "访问管理员")
                # 登录管理员仍能访问未公开的后台接口（未登录时是 401）
                r = c.get("/api/auth/me")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["identity"]["role"], "admin")
                self.assertTrue(r.json()["identity"]["all_permissions"])
            finally:
                c.post("/api/admin/logout")
                auth._SESSIONS.clear()


if __name__ == "__main__":
    unittest.main()
