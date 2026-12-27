-- 后台账号与 RBAC：三级角色（admin / editor / viewer）。
-- 口令用 pbkdf2 哈希存储，格式 pbkdf2_sha256$<salt_hex>$<hash_hex>。
CREATE TABLE IF NOT EXISTS admin_user (
    id           bigserial PRIMARY KEY,
    username     text        NOT NULL UNIQUE,
    password_hash text       NOT NULL,
    role         text        NOT NULL DEFAULT 'viewer',  -- admin | editor | viewer
    display_name text        NOT NULL DEFAULT '',
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_login   timestamptz
);

COMMENT ON TABLE  admin_user IS '后台账号（RBAC）：admin 全权 / editor 可编辑知识 / viewer 只读';
COMMENT ON COLUMN admin_user.role IS '角色：admin（含账号管理）/ editor（知识编辑）/ viewer（只读）';
