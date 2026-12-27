# service.invoice — 开具停车/消费发票

- **所属域**：service
- **触发意图**：service_invoice
- **使用大模型**：否（确定性输出）
- **能力状态**：未接入（有表单降级：提交后落工单）
- **输出形态**：form
- **失败兜底话术**：`invoice_guide`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `title` | 发票抬头 |
| `tax_no` | 税号 |
| `email` | 接收邮箱 |

## 依赖接口

- `service_repo.entry_for`
- `service_repo.create_request`

## 依赖数据

- `store_service`
- `service_request`

## 约束

- 开票需要抬头与税号，表单必填
- 提交后进入工单，不即时出票
