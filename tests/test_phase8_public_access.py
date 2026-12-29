# -*- coding: utf-8 -*-
"""公网访问模式闸门：默认整站免密演示（公开演示管理员），可切回仅 C 端或全站口令。"""
from __future__ import annotations

import unittest

from fastapi.testclient import TestClient

from app import auth
from app.config import settings

ADMIN_PAGES = ("/console", "/cchat", "/admin", "/ops", "/kb", "/kb2", "/pb", "/mall",
               "/badcases", "/testpanel", "/testing", "/prompts", "/tools", "/config",
               "/data", "/datamodel", "/profiles", "/docs", "/integrations", "/experience-tags",
               "/openapi.json")
ADMIN_APIS = ("/api/growth/overview", "/api/growth/weekly-report", "/api/admin/tables",
              "/api/testing/overview", "/api/badcases/overview", "/api/ops/dashboard",
              "/api/prompts", "/api/kb/overview", "/api/kb2/list", "/api/pb/stores",
              "/api/external/systems", "/api/auth/me", "/api/config", "/api/tools/overview",
              "/api/datamodel/overview", "/api/profiles/overview", "/api/capabilities")


class PublicAccessGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.main import app

        cls.app = app

    def setUp(self):
        self._orig = (settings.mode, settings.local_admin, settings.access_token,
                      settings.public_experience, settings.public_experience_scope)
        settings.mode = "prod"
        settings.local_admin = False
        settings.access_token = "unit-test-admin-token"
        settings.public_experience = True
        settings.public_experience_scope = "full"

    def tearDown(self):
        (settings.mode, settings.local_admin, settings.access_token,
         settings.public_experience, settings.public_experience_scope) = self._orig

    def test_c_end_whitelist_is_exact_method_and_path(self):
        """c_end 收紧模式的底层白名单仍保持严格方法+路径匹配（不用于 full 整站演示）。"""
        for path in auth.PUBLIC_GET_PATHS:
            self.assertTrue(auth.is_public_request("GET", path), path)
            self.assertTrue(auth.is_public_request("HEAD", path), path)
        for path in auth.PUBLIC_POST_PATHS:
            self.assertTrue(auth.is_public_request("POST", path), path)
            self.assertFalse(auth.is_public_request("GET", path), path)
        for method, path in (("GET", "/api/growth/overview"), ("POST", "/chat/../../api/admin/tables"),
                             ("PUT", "/api/growth/event"), ("DELETE", "/api/login"), ("GET", "/chat"),
                             ("POST", "/api/kb/reindex"), ("GET", "/api/testing/overview")):
            self.assertFalse(auth.is_public_request(method, path), (method, path))

    def test_full_demo_root_is_admin_console_with_full_left_nav(self):
        with TestClient(self.app) as c:
            r = c.get("/", follow_redirects=False)
            self.assertEqual(r.status_code, 200)
            # 与本地一致：根路径直接是统一后台外壳（左栏完整功能导航 + 默认内嵌 C 端对话）
            self.assertIn("管理后台", r.text)
            self.assertIn('<nav id="nav">', r.text)
            for marker in ('data-src="/cchat?embed=1"', 'data-title="运营看板 · 用量与增长驾驶舱"',
                           'data-src="/profiles"', 'data-group="kb"', 'data-group="testing"',
                           'data-group="docs"', 'data-src="/testpanel"', 'data-src="/badcases"'):
                self.assertIn(marker, r.text)
            r = c.get("/cchat?embed=1")
            self.assertEqual(r.status_code, 200)
            self.assertIn("智能逛场助手", r.text)
            # 不再需要右上角「管理后台 / 看板」按钮，也不再有公开独立页的可见链接样式
            self.assertNotIn("管理后台 / 看板 →", r.text)
            self.assertNotIn("public-standalone", r.text)

    def test_full_demo_anonymous_visitor_is_public_demo_admin(self):
        with TestClient(self.app) as c:
            r = c.get("/health")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["identity"], "公开演示访客")
            r = c.get("/api/auth/me")
            self.assertEqual(r.status_code, 200)
            ident = r.json()["identity"]
            self.assertEqual(ident["id"], "public-demo-admin")
            self.assertEqual(ident["role"], "admin")
            self.assertTrue(ident["all_permissions"])
            self.assertTrue(ident["public"])
            # C 端接口在整站免密下照常可用
            r = c.get("/api/growth/bootstrap", params={"entry": "dining"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["prompts"][0]["label"], "找家好吃的店")
            self.assertEqual(c.get("/api/faq/quicks").status_code, 200)
            # 走到业务校验层（400）而不是被闸门拦成 401
            r = c.post("/api/growth/event", json={"event_name": "not_allowed_event"})
            self.assertEqual(r.status_code, 400)

    def test_full_demo_admin_pages_open_without_password(self):
        with TestClient(self.app) as c:
            for path in ADMIN_PAGES:
                # 部分路由会做尾斜杠 307/308，跟随后仍应是 200 且绝不能落到登录页
                r = c.get(path, follow_redirects=True)
                self.assertEqual(r.status_code, 200, path)
                self.assertNotIn("/login", str(r.url), path)
            r = c.get("/growth", follow_redirects=False)
            self.assertIn(r.status_code, (302, 307))
            self.assertEqual(r.headers.get("location"), "/ops#growth")
            r = c.get("/console")
            self.assertIn("管理后台", r.text)
            r = c.get("/ops")
            self.assertIn("增长驾驶舱", r.text)

    def test_full_demo_admin_apis_pass_gate_without_password(self):
        with TestClient(self.app) as c:
            r = c.get("/api/auth/me")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["identity"]["role"], "admin")
            # 鉴权闸门不再拦截：不存在/不支持的方法由业务路由自己决定 404/405，而不是 401
            self.assertEqual(c.get("/api/not-existing-demo-endpoint").status_code, 404)
            for method in ("PUT", "DELETE", "PATCH"):
                r = c.request(method, "/api/growth/event", json={"event_name": "card_click"})
                self.assertEqual(r.status_code, 405, (method, r.status_code))

    def test_c_end_only_mode_keeps_backoffice_password_protected(self):
        settings.public_experience_scope = "c_end"
        with TestClient(self.app) as c:
            self.assertEqual(c.get("/", follow_redirects=False).status_code, 200)
            r = c.get("/health")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["identity"], "公开体验访客")
            self.assertTrue(c.get("/api/growth/bootstrap").status_code == 200)
            for path in ADMIN_PAGES:
                r = c.get(path, follow_redirects=False)
                self.assertEqual(r.status_code, 302, path)
                self.assertTrue(r.headers.get("location", "").startswith("/login?next="), path)
            for path in ADMIN_APIS:
                self.assertEqual(c.get(path, follow_redirects=False).status_code, 401, path)
            for method in ("PUT", "DELETE", "PATCH"):
                r = c.request(method, "/api/growth/event", json={"event_name": "card_click"})
                self.assertEqual(r.status_code, 401, (method, r.status_code))

    def test_public_experience_can_be_turned_off(self):
        settings.public_experience = False
        settings.public_experience_scope = "closed"
        with TestClient(self.app) as c:
            r = c.get("/", follow_redirects=False)
            self.assertEqual(r.status_code, 302)
            self.assertTrue(r.headers["location"].startswith("/login?next="))
            self.assertEqual(c.get("/health", follow_redirects=False).status_code, 302)
            self.assertEqual(c.get("/console", follow_redirects=False).status_code, 302)
            self.assertEqual(c.get("/api/growth/bootstrap").status_code, 401)
            self.assertEqual(c.get("/api/auth/me").status_code, 401)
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
                r = c.get("/api/auth/me")
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["identity"]["role"], "admin")
                self.assertTrue(r.json()["identity"]["all_permissions"])
                self.assertFalse(r.json()["identity"].get("public", False))
            finally:
                c.post("/api/admin/logout")
                auth._SESSIONS.clear()


if __name__ == "__main__":
    unittest.main()
