# service.reserve — 预约：餐厅订位、VIP 车位、试衣

- **所属域**：service
- **触发意图**：service_reserve
- **使用大模型**：否（确定性输出）
- **能力状态**：未接入（有表单降级：提交后落工单）
- **输出形态**：form
- **失败兜底话术**：`contact`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `store` | 店铺 |
| `time` | 时间 |
| `pax` | 人数 |

## 依赖接口

- `service_repo.entry_for`
- `service_repo.create_request`

## 依赖数据

- `store_service`
- `service_request`

## 约束

- 先追问门店，再判断该店是否支持在线预约
- 支持则出表单；不支持则说明原因并给电话
