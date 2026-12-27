# mall.config — 楼层导览、商场地址等静态配置类信息

- **所属域**：mall
- **触发意图**：mall_floor_guide
- **使用大模型**：是
- **能力状态**：已接入
- **输出形态**：text
- **失败兜底话术**：`fallback`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `floor` | 楼层 |

## 依赖接口

- `store.mall_info`

## 依赖数据

- `mall`
- `store`
