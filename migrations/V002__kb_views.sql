-- V002 知识库视图
--
-- 目的：让「知识库」在数据库里有实体。
-- 之前它只是页面上的概念，导致每次都要解释"知识库和表什么关系"。
-- 建了视图之后可以直接查：
--     SELECT * FROM v_kb_store;
--     SELECT * FROM v_kb_mall WHERE status='pending';

CREATE OR REPLACE VIEW v_kb_store AS
SELECT store_code, name, biz_category, store_category, floor,
       rating, avg_price, status, is_hot, main_products, logo_image
  FROM store;

CREATE OR REPLACE VIEW v_kb_store_content AS
SELECT id, store_code, kind, title, status,
       coalesce(body->>'text', '') AS content,
       updated_at
  FROM content_block
 WHERE kind IN ('basic', 'profile', 'dish', 'activity');

CREATE OR REPLACE VIEW v_kb_mall_config AS
SELECT name, address, service_phone, parking_phone, hours, dining_hours,
       floors, entrance, service_desk, parking_info
  FROM mall;

CREATE OR REPLACE VIEW v_kb_mall_activity AS
SELECT id, title, content, period_start, period_end, status
  FROM mall_activity;

CREATE OR REPLACE VIEW v_kb_facility AS
SELECT id, title, body->>'floor' AS floor, body->>'text' AS content, status
  FROM content_block
 WHERE kind = 'facility';

CREATE OR REPLACE VIEW v_kb_faq AS
SELECT id, title, body->>'text' AS answer, status
  FROM content_block
 WHERE kind = 'faq';

CREATE OR REPLACE VIEW v_kb_member AS
SELECT id, nickname, level, points, plate_no, tags
  FROM member;

CREATE OR REPLACE VIEW v_kb_brand_benefit AS
SELECT id, brand_name, store_code, tier, benefit_type, value_text, note, status
  FROM brand_member;

CREATE OR REPLACE VIEW v_kb_script AS
SELECT id, key, title, content, status FROM script;

CREATE OR REPLACE VIEW v_kb_action_link AS
SELECT id, intent, key, label, link, sort_no, status FROM action_link;

CREATE OR REPLACE VIEW v_kb_bubble AS
SELECT id, position, title, subtitle, weight, status FROM bubble;

COMMENT ON VIEW v_kb_store IS '店铺知识库：店铺基础事实';
COMMENT ON VIEW v_kb_store_content IS '店铺知识库：介绍/菜品/活动等运营内容';
COMMENT ON VIEW v_kb_mall_config IS '商场知识库：商场配置';
COMMENT ON VIEW v_kb_facility IS '商场知识库：公共设施点位';
COMMENT ON VIEW v_kb_faq IS '通用问答知识库';
COMMENT ON VIEW v_kb_member IS '会员知识库';
COMMENT ON VIEW v_kb_brand_benefit IS '品牌会员权益知识库';
