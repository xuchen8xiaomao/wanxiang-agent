-- V003 对调业态与店铺分类的存储
--
-- 之前为了快速见效，只在界面上把两列标签对调了，数据库里的数据没动，导致：
--     store.biz_category   存的是细分（90 个值）
--     store.store_category 存的是概括（7 个值）
-- 与字段名的业务含义相反。
--
-- 这次直接对调数据，让语义归位：
--     store.biz_category   = 业态（概括：时尚零售 / 餐饮美食 …）
--     store.store_category = 店铺分类（细分：服装 / 自助餐 / 化妆品 …）
--
-- kb_chunk.biz_category 保留「细分」值（检索时按品种过滤要用它），
-- 因此同步为 store.store_category。

ALTER TABLE store ADD COLUMN IF NOT EXISTS _cat_swap text;

UPDATE store SET _cat_swap = biz_category;
UPDATE store SET biz_category = store_category, store_category = _cat_swap;

ALTER TABLE store DROP COLUMN _cat_swap;

-- 检索副本继续存细分分类，供「按品种过滤」使用
UPDATE kb_chunk c
   SET biz_category = s.store_category
  FROM store s
 WHERE s.store_code = c.store_code;

COMMENT ON COLUMN store.biz_category IS '业态（概括）：时尚零售/餐饮美食/生活服务/娱乐休闲/超市餐饮/儿童亲子/酒店住宿';
COMMENT ON COLUMN store.store_category IS '店铺分类（细分）：服装/自助餐/化妆品/四川火锅…';
COMMENT ON COLUMN kb_chunk.biz_category IS '细分店铺分类（冗余自 store.store_category），供按品种过滤';
