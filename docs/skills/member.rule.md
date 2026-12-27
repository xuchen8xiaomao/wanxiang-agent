# member.rule — 会员规则问答：等级怎么升、积分怎么算、会过期吗、亲情卡怎么绑

- **所属域**：member
- **触发意图**：member_info
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `member_id` | 会员编号 |

## 依赖接口

- `retrieval.search`

## 依赖数据

- `content_block(kind=faq)`
- `member`

## 约束

- 规则类只依据 FAQ，不要自行推断权益
- 能查到会员等级时优先结合等级回答
