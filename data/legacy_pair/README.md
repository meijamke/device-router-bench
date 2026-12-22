# data/legacy_pair — 历史 PAIR 多设备路由日志（已内置）

来源：历史 Async-ABCD 的 H 组结果（**快照拷贝**，本仓自包含，不再读外部路径）。

| 文件 | 原组 | 场景 | eligible 端点 | 说明 |
|---|---|---|---|---|
| `h-A-results.json` | A | `s0` | e0（d0 jiuwen）| 单设备 baseline |
| `h-B-results.json` | B | `s1` | e2（d2 admin）| 单设备 baseline |
| `h-C-results.json` | C | `s2` | e0,e1（jiuwen+synco）| 多设备路由（2）|
| `h-D-results.json` | D | `s3` | e0,e1,e2（三台）| 多设备路由（3）|
| `cases20.txt` | — | — | — | H 组使用的 20 个 case id |

- 结构：每文件 = 20 个 case 的列表，每个 case `{case, wall, device_log}`；`device_log` 每条
  `{role, turn, seconds, t0, seq, node}`（**无 messages**：PAIR 是网关路由，只记日志）。
- 映射到场景见 `scenario_map.json`；转换：`python -m adapters.convert_to_bank --input-dir data/legacy_pair --output device_bank.jsonl`。
- 这是 legacy PAIR-only 数据（每设备单模型，同模型 m0）；`messages` 在 `device_bank.jsonl` 里为 `[]`。
- `cases20.txt` 的 case id 均可在 `cases/` 下找到（200 case 的数据集已在本仓）。
