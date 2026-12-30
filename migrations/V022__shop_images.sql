-- 线上店铺图片底座：本地「店铺图片/」不随公开仓库/镜像发布（体积/版权），
-- 改为按文件名存入 Railway Postgres，由 /shopimg/{filename} 在本地无文件时回退读取。
-- 上传工具：python -m tools.upload_shop_images（读取本机 店铺图片/，幂等 upsert）。
CREATE TABLE IF NOT EXISTS shop_image (
    filename     text PRIMARY KEY,
    content_type text NOT NULL DEFAULT 'image/jpeg',
    size_bytes   integer NOT NULL DEFAULT 0,
    sha256       text NOT NULL DEFAULT '',
    data         bytea NOT NULL,
    updated_at   timestamptz NOT NULL DEFAULT now()
);

COMMENT ON TABLE shop_image IS '店铺卡片缩略图二进制（filename 与 store.logo_image / 本地 店铺图片/ 文件名一致）；仅生产云端存库，不进 GitHub';
COMMENT ON COLUMN shop_image.sha256 IS '原始字节 SHA-256，上传工具用于幂等比对与校验';
