# after_sale.complaint — 处理服务投诉、商品质量问题，安抚并转人工

- **所属域**：after_sale
- **触发意图**：complaint
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`complaint`

## 依赖接口

- `script.complaint`

## 依赖数据

- `script`

## 约束

- 绝不承诺赔偿金额
- 先安抚再给电话与工单路径
