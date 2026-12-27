# store.recommend — 用户没有明确目标，要我们推荐好吃的/好逛的

- **所属域**：store
- **触发意图**：store_recommend
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：cards+text
- **失败兜底话术**：`fallback`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `category` | 品类 |
| `floor` | 楼层 |

## 依赖接口

- `retrieval.search`

## 依赖数据

- `content_block`
- `kb_chunk`
- `store`

## 约束

- 按评分与热门排序，优先出前 5 家
- 不要编造资料里没有的门店
