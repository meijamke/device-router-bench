"""agent 轨迹生产者 → device_bank step 行的 adapter 包。

统一接口契约见 ``adapters/contract.py``；AgentRouter 实现见
``adapters/agentrouter_adapter.py`` + ``adapters/agentrouter_map.json``。``adapters/convert_to_bank.py`` 是 legacy PAIR-only 转换器（不走 contract 的 convert_step）。
"""