# DMX512 RTL 自测报告（Verilator 实际仿真）

- 生成时间：2026-12-11 18:59:05
- 仿真器：`/workspace/build/dmx_sim`
- 场景总数：10，通过：10，失败：0

| 场景 | 结果 | 周期数 | 解码槽 | break | 更新(帧@A: 四路) | 故障分类 | 逐槽核对 |
|---|---|---:|---:|---:|---|---|---|
| preset/standard | ✅ PASS | 90758 | 1026 | 2 | f0@A=1: [11, 22, 33, 42]; f1@A=10: [100, 120, 140, 160] | break_sync | 全部一致 |
| preset/bad_stop_stuck | ✅ PASS | 1806 | 14 | 2 | f0@A=1: [11, 22, 33, 42]; f1@A=1: [201, 202, 203, 204] | bad_stop | 全部一致 |
| preset/bad_stop_recover | ✅ PASS | 1350 | 9 | 2 | f1@A=1: [16, 32, 48, 64] | bad_stop | 全部一致 |
| preset/early_break | ✅ PASS | 1126 | 7 | 2 | f1@A=1: [10, 20, 30, 40] | early_break | 全部一致 |
| preset/nonzero_start | ✅ PASS | 1350 | 10 | 2 | f1@A=1: [16, 32, 48, 64] | break_sync | 全部一致 |
| preset/mixed | ✅ PASS | 46142 | 518 | 2 | f0@A=1: [11, 22, 33, 42]; f1@A=4: [16, 32, 48, 64] | bad_stop | 全部一致 |
| sample/t01_addr_max_509 | ✅ PASS | 45406 | 513 | 1 | f0@A=509: [10, 20, 30, 40] | — | 全部一致 |
| sample/t02_short_break_below_threshold | ✅ PASS | 934 | 0 | 0 | — | — | 全部一致 |
| sample/t03_addr_change_mid_long_frame | ✅ PASS | 22998 | 256 | 2 | f0@A=1: [10, 20, 30, 40]; f1@A=100: [17, 34, 51, 68] | break_sync | 全部一致 |
| sample/t04_min_break_mab | ✅ PASS | 1302 | 10 | 2 | f0@A=1: [11, 22, 33, 42]; f1@A=1: [7, 8, 9, 10] | break_sync | 全部一致 |
