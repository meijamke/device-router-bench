"""agent 轨迹生产者 → device_bank step 行的 adapter 包。

统一接口契约见 ``adapters/contract.py``；各算法实现：

- per-step：``agentrouter_adapter.py`` + ``agentrouter_map.json``、``edgerouter_adapter.py``
  + ``edgerouter_map.json``、``hera_adapter.py`` + ``hera_map.json``、``babr_adapter.py``
  + ``babr_map.json``。
- per-query（T12）：``hybrid_llm_adapter.py`` + ``hybrid_llm_map.json``、
  ``self_ref_adapter.py`` + ``self_ref_map.json``、``consroute_adapter.py`` +
  ``consroute_map.json``、``hybridinfer_adapter.py`` + ``hybridinfer_map.json``。
- per-subtask（T12）：``rsi_router_adapter.py`` + ``rsi_router_map.json``、
  ``delegent_adapter.py`` + ``delegent_map.json``。

``adapters/convert_to_bank.py`` 是 legacy PAIR-only 转换器（不走 contract 的 convert_step）。
"""
