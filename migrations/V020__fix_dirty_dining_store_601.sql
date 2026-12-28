-- 修复多轮/餐饮检索脏数据：旧测试种子留下的重复门店 601（与正式门店 1660 同名同层同价）。
-- 601 的 store_category='餐饮'、主营'文创礼品'、简介/活动与真实火锅门店明显错配，会在“吃点东西”推荐中抢占乾门涮肉并污染生成上下文。
-- 处理：软下线 601 的门店、内容块和检索块；保留 1660（正确记录：老北京火锅、6楼、人均96元、评分4.4）作为唯一在营门店，软下线保留审计可回滚。
UPDATE store
   SET status = 0, updated_at = now()
 WHERE project_code = 'mh_sy'
   AND store_code = '601'
   AND name = '乾门涮肉·老北京新火锅'
   AND store_category = '餐饮'
   AND main_products = '文创礼品';

-- 内容块与检索块必须同步下线，避免只过滤门店后残留 chunk 仍被召回。
UPDATE content_block
   SET status = 'offline', updated_at = now()
 WHERE project_code = 'mh_sy'
   AND store_code = '601'
   AND EXISTS (SELECT 1 FROM store s WHERE s.project_code = content_block.project_code
                AND s.store_code = '601' AND s.status = 0);

UPDATE kb_chunk
   SET status = 'offline', updated_at = now()
 WHERE project_code = 'mh_sy'
   AND store_code = '601'
   AND EXISTS (SELECT 1 FROM store s WHERE s.project_code = kb_chunk.project_code
                AND s.store_code = '601' AND s.status = 0);
