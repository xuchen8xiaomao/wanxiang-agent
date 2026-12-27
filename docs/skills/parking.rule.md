# parking.rule — 回答停车计费规则、发票、月卡、临牌、限高等政策性问询

- **所属域**：parking
- **触发意图**：parking_rule
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 依赖数据

- `content_block(kind=faq)`
- `mall.parking_phone`

## 约束

- 只依据 FAQ 回答，不要编造未公示的收费标准
