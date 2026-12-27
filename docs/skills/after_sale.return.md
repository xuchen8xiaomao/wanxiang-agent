# after_sale.return — 退换货流程

- **所属域**：after_sale
- **触发意图**：after_sale_return
- **使用大模型**：否（确定性输出）
- **能力状态**：未接入（走能力缺失分支）
- **输出形态**：text
- **失败兜底话术**：`contact`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `order_id` | 订单号 |

## 依赖接口

- `order_api.refund`

## 依赖数据

- `order`

## 约束

- 只能说明流程，不能承诺退款结果
