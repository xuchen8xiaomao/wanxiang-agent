# store.find_name — 用户点名某个品牌或店铺，回答它在哪一层、怎么走

- **所属域**：store
- **触发意图**：find_store
- **使用大模型**：否（确定性输出）
- **能力状态**：已接入
- **输出形态**：cards+text
- **失败兜底话术**：`store_empty`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `name` | 店名（用户原话里直接给出） |

## 依赖接口

- `store.match_store_names`
- `store.chunks_by_store`

## 依赖数据

- `store`
- `content_block(kind=basic/profile)`

## 约束

- 店名是硬证据，命中后不再看向量分
- 闭店店铺要明确告知闭店，不能出卡片
