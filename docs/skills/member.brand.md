# member.brand — 品牌会员权益对比：某品牌会员和商场会员哪个更划算

- **所属域**：member
- **触发意图**：member_brand_compare
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `brand` | 品牌名 |

## 依赖接口

- `store.brand_benefits`

## 依赖数据

- `brand_member`
