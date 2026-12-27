# service.navigate — 带我去某个店铺（唤起室内导航）

- **所属域**：service
- **触发意图**：service_navigate
- **使用大模型**：否（确定性输出）
- **能力状态**：未接入（走能力缺失分支）
- **输出形态**：action
- **失败兜底话术**：`contact`

## 需要槽位

| 槽位 | 说明 |
|---|---|
| `store` | 目标店铺 |

## 依赖接口

- `map_api.route`

## 依赖数据

- `store`
