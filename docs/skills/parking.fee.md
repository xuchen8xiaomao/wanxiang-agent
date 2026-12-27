# parking.fee — 查询用户本人车辆的停车费，支持会员等级减免

- **所属域**：parking
- **触发意图**：parking_fee
- **使用大模型**：否（确定性输出）
- **能力状态**：已接入
- **输出形态**：cards+text
- **失败兜底话术**：`need_plate`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `plate` | 车牌号，可来自会员绑定 |

## 依赖接口

- `parking.query_fee`

## 依赖数据

- `member.plate_no`
- `member.level`

## 约束

- 金额必须由后端计算，不允许大模型报数
- 车牌按要求展示完整号码，不做脱敏
