# store.find_category — 按品类找店（火锅/自助餐/化妆品等），支持楼层与品类过滤

- **所属域**：store
- **触发意图**：find_dining
- **使用大模型**：否（确定性输出）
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

- 识别到具体品种时只留该品种
- 泛化词（餐厅/好吃的）按餐饮大类收敛
