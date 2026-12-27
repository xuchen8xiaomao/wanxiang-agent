# mall.info — 商场基础信息：营业时间、服务台电话、出入口、wifi、能否带宠物

- **所属域**：mall
- **触发意图**：mall_info
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 依赖接口

- `retrieval.search`
- `store.mall_info`

## 依赖数据

- `mall`
- `content_block(kind=faq)`

## 约束

- 营业时间必须来自配置，不要编造
- 电话要给可直接拨打的格式
