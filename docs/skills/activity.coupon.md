# activity.coupon — 领取优惠券、报名活动

- **所属域**：activity
- **触发意图**：activity_coupon
- **使用大模型**：否（确定性输出）
- **能力状态**：未接入（走能力缺失分支）
- **输出形态**：action
- **失败兜底话术**：`contact`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `member_id` | 会员编号 |

## 依赖接口

- `marketing_api.claim`

## 依赖数据

- `mall_activity`
