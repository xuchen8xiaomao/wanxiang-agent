# activity.mall — 商场近期活动、展览、促销，以及活动的时间和地点

- **所属域**：activity
- **触发意图**：activity_info
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：cards+text
- **失败兜底话术**：`fallback`

## 依赖接口

- `retrieval.search`

## 依赖数据

- `mall_activity`
- `content_block(kind=activity)`

## 约束

- 活动要带起止时间，过期活动不能推荐
- 不要承诺名额与价格
