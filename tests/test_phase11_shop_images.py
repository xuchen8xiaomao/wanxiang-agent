# -*- coding: utf-8 -*-
"""店铺卡片图片：本地读磁盘、云端回退 Postgres、路径安全与 404 边界。"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from fastapi.testclient import TestClient


class ShopImageRouteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import main as main_mod
        from app.data import shop_image_repo

        cls.main = main_mod
        cls.repo = shop_image_repo
        cls.client = TestClient(main_mod.app)

    def tearDown(self):
        self.repo.clear_cache()

    def test_local_image_is_served_from_disk_without_database(self):
        fname = "1666-安格斯厚切牛排 ROSMARINO.jpg"
        local = self.main.SHOP_IMG_DIR / fname
        if not local.is_file():
            self.skipTest("本机无示例店铺图")
        with mock.patch.object(self.repo, "get_image", side_effect=AssertionError("本地命中不应查库")):
            r = self.client.get("/shopimg/" + quote(fname))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-type", "").split(";")[0], "image/jpeg")
        self.assertEqual(r.content, local.read_bytes())

    def test_cloud_container_falls_back_to_database_bytes(self):
        fake = b"\xff\xd8\xff\xe0FAKE-JPEG-FROM-POSTGRES\xff\xd9"
        with mock.patch.object(self.main, "SHOP_IMG_DIR", Path("Z:/no-such-shop-image-dir")), \
             mock.patch.object(self.repo, "get_image", return_value=(fake, "image/jpeg")) as getter:
            r = self.client.get("/shopimg/" + quote("云端主推店 图片.jpg"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("content-type", "").split(";")[0], "image/jpeg")
        self.assertEqual(r.content, fake)
        getter.assert_called_once_with("云端主推店 图片.jpg")

    def test_missing_image_returns_404_not_500(self):
        with mock.patch.object(self.main, "SHOP_IMG_DIR", Path("Z:/no-such-shop-image-dir")), \
             mock.patch.object(self.repo, "get_image", return_value=None):
            r = self.client.get("/shopimg/not-exist.jpg")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json().get("detail"), "Not Found")

    def test_local_path_traversal_is_rejected(self):
        for bad in ("../app/main.py", r"..\app\main.py", "../deploy_notes.local.md", "", "a\x00b.jpg"):
            self.assertIsNone(self.main._local_shop_image(bad), bad)
        # 云端只按精确文件名查库，不拼接磁盘路径
        self.assertIsNone(self.repo.get_image(""))
        self.assertIsNone(self.repo.get_image("x" * 1000))


if __name__ == "__main__":
    unittest.main()
