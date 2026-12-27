# facility.find — 找商场内的公共设施：母婴室、卫生间、寄存、充电宝、服务台

- **所属域**：facility
- **触发意图**：find_facility
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：cards+text
- **失败兜底话术**：`fallback`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `floor` | 楼层 |

## 依赖接口

- `retrieval.search`

## 依赖数据

- `content_block(kind=facility)`

## 约束

- 只查设施类内容，不混入店铺
- 有楼层时优先给该楼层设施
