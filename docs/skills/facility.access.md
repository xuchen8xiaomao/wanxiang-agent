# facility.access — 无障碍相关：轮椅、无障碍电梯、无障碍通道

- **所属域**：facility
- **触发意图**：facility_access
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 依赖接口

- `retrieval.search`

## 依赖数据

- `content_block(kind=facility)`

## 约束

- 无障碍信息优先给具体位置，不要泛泛而谈
