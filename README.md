# DMX512 调光柜接收模块 + 联调网页（Verilator 实际 RTL 仿真）

调光柜通过 DMX512 接收灯控台信号；控台热插拔、线缆接触不良会产生**截断帧**与
**坏停止位**，使灯具出现“半新半旧”的亮度跳变。本交付包含：

1. `rtl/dmx512_rx.v` —— 单时钟、同步复位、可综合、**无锁存器**的 DMX512 四通道接收模块；
2. `sim/` —— Verilator C++ 仿真器 harness、周期级场景激励生成器、锁存检查器；
3. `web/` —— 可编辑各槽数值、设置坏停止位 / 提前 break / 改地址时刻的联调网页，
   后端每次都调用**编译后的真实 RTL 仿真器**，展示每槽解码结果、输出更新拍与锁存检查结论；
4. `Dockerfile` + `docker-compose.yml` —— 一条命令启动（构建期自动跑 10 个自测场景）；
5. `tests/` + `scripts/` + `reports/` —— 边界样本、复现脚本与验证证据。

---

## 1. 快速开始（Docker Compose，推荐）

```bash
cd /workspace
docker compose up --build
# 浏览器打开 http://localhost:8080
```

首次构建会：用 Debian 12 官方 `verilator 5.006` 编译 RTL 仿真器 → 运行
`scripts/selfcheck.py`（10/10 场景通过才会继续）→ 生成锁存检查报告 → 启动网页。
构建完成后网页自动载入“标准双帧 + 帧内改地址”场景并立即跑一次 RTL 仿真。

常用：

```bash
docker compose logs -f dmx-web
docker compose down
# 容器内证据：/app/reports/selfcheck-report.md、/app/reports/latch-check.md
```

> 本机未安装 Docker 时，可按第 5 节本地运行（已在 Debian 12 + 官方 Verilator
> 5.006-3 下完成 RTL 编译、`--Wall` lint 与全部仿真，并用 Icarus Verilog 11
> 交叉验证；构建命令与 Dockerfile 完全一致）。

## 2. 网页能做什么

- **编辑各槽数值**：每帧槽数可选 5/8/16/32/64/128/256/513（槽 0 为起始码，
  最多 512 个通道槽）；每个槽一个 0～255 输入，网格高亮槽 0（紫）与
  `A～A+3` 目标通道（蓝）与故障槽（红）。
- **设定三类时刻**（每个帧卡片内）：
  - **坏停止位**：选择槽号、停止位 1 / 停止位 2 / 两个都拉低、坏后粘低位数
    （`0`=线路随后恢复；`≥22` 位则持续低电平本身演变为 break）；
  - **提前 break**：选择在某槽的哪个 cell（起始位 / D0…D7 / 停止1 / 停止2）
    插入多长的低电平 break 与 MAB；
  - **改地址时刻**：可添加多条 `addr_a` 变更，选择“帧内指定槽/cell”或“帧间
    break”，新 A 范围 1～509。RTL 在每帧 MAB 后锁存 A，**帧内改动下一帧生效**。
- **6 个一键预设**：标准双帧+帧内改地址、坏停止粘低演变为 break、坏停止打断
  第 4 通道（输出保持）、提前 break 截断、起始码非 0、综合故障+break 期改地址。
- **结果展示**：
  - 周期数 / break 数 / 解码槽数 / 同拍更新次数 / 逐槽核对结果；
  - 四路输出大号读数与十六进制；
  - **输出更新拍表**：每次 `update_pulse` 的精确时钟周期、帧、锁存 A 与四路值；
  - **事件诊断表**：break 合格、MAB 武装、坏停止、提前 break、帧间 break 再同步；
  - **每槽解码表**：RTL `dbg_slot_done` 上报的拍/帧/槽号/起始位/数据(dec+hex)/
    停止位，并与场景注入值逐槽比对（关键槽 / 全部 / 仅不一致 + 分页）；
  - **Canvas 波形**：按帧绘制线路电平、break/MAB/故障停止位底色、槽号刻度、
    槽完成/break/MAB/帧错误/更新/地址变更事件标注，鼠标移动读周期；
  - **锁存器检查结论**：Verilator `--lint-only --Wall` 结果 + RTL 结构扫描，
    可在线重新检查；提供自测报告与 VCD 下载。

## 3. RTL 行为规格与实现映射

模块：`rtl/dmx512_rx.v`（Verilog-2001，无 SystemVerilog 依赖）。

| 题目要求 | 实现 |
|---|---|
| 单时钟、同步复位、可综合、无锁存器 | 仅 `always @(posedge clk)`；`rst` 高有效同步复位；无任何 `always @*`/`always_comb`；所有状态/输出均为带复位或默认赋值的寄存器。Verilator `--Wall` 零告警、无 `LATCH`（见 `reports/latch-check.md`） |
| 线路空闲为高 | 两级同步器复位值为 1；所有状态以高为空闲 |
| 每位 8 拍 | `BIT_CLKS=8`，位内计数器 `bc[2:0]` 0..7，`bc==4` 中点采样；每个 cell 恰好采样一次，相位 `phase` 0..10 |
| 低电平持续满 22 位算 break | 全局连续低周期计数器 `low_cnt`，阈值 `BREAK_CYCLES=22*8=176`，到点产生 `break_pulse`，在任意 FSM 状态优先接管 |
| 坏停止位后一直没回高也算 break | 停止位采样为低即进 `S_WAIT_BREAK` 并保持输出；全局低计数器继续累计，粘低≥22 位同样触发 break（预设 `bad_stop_stuck` 验证） |
| break 后高电平至少保持 1 位才收帧 | `S_BREAK→S_MAB`，连续高计数满 `MAB_CYCLES=1*8` 才发 `dbg_mab_ok` 并进入 `S_ARM`；中途变低则清零重计 |
| 每槽 1 起始 + 8 数据 LSB 先发 + 2 停止 | `phase 0` 采起始（须低）；`phase 1..8` 按 `phase-1` 把 `line` 写入 `rx_data[i]`（D0→bit0）；`phase 9/10` 采两个停止位（须高） |
| 槽 0 为起始码 | 槽 0 完成时锁存 `frame_start_code`，`frame_valid = (start_code==8'h00)` |
| 灯具占用 A(1~509) 起 4 通道 | `addr_a[8:0]`；帧武装时 `addr_lat <= {1'b0,addr_a}`；匹配槽 `A..A+3`（槽 0 即通道编号偏移：槽 1 = 通道 1）；A+3≤512，槽号用 10 bit |
| 起始码 0 且 4 通道收齐才同拍更新 | 槽 `A+3` 第二个停止位合法且 `frame_valid` 时，在**同一时钟沿** `ch1<=ch_buf0 … ch4<=ch_buf3` 并置 `update_pulse` 一个周期 |
| 停止位低 / 提前 break / 起始码非 0 → 保持，等下一 break | 帧错误立即 `S_WAIT_BREAK`（输出寄存器与通道缓存不动）；break 脉冲全局抢占；起始码非 0 使 `frame_valid=0`，到达 A+3 不更新；下一 break→MAB→重新武装 |
| A 帧内改动下一帧生效 | A 只在 MAB 完成、帧武装的那个沿锁存；帧内 `addr_a` 变化不影响本帧比较，下一帧武装才采样新值（`standard`、`t03`、`mixed` 验证） |

调试端口（综合时可悬空）：`dbg_break / dbg_mab_ok / dbg_slot_done /
dbg_framing_err` 脉冲，`dbg_slot_idx`（刚完成/出错槽号）、`dbg_slot_data`、
`dbg_slot_start_ok/stop_ok`、`dbg_addr_lat`、`dbg_start_code`、`dbg_state`、
`dbg_frame_valid`、`dbg_break_count`、`dbg_slot_count`。

### FSM 状态

`S_IDLE`（复位后等首个 break）→ `S_BREAK`（break 合格，等线路回高）→
`S_MAB`（量高电平）→ `S_ARM`（等起始位高→低边沿并对齐位计数）→
`S_SLOT`（11 cell 解码）→ 干净槽回 `S_ARM`；帧错误进 `S_WAIT_BREAK`，
只等下一个合格 break。任何状态下 `break_pulse` 优先级最高。

> 说明：正常两帧之间的 break，接收端在 `S_ARM` 会把 break 的下降沿当作一个
> 起始位尝试解码，随后在停止位采样到低并产生一次 `framing` 事件，约几十拍后
> 22 位 break 检测器接管并重新同步。网页把这类事件归类为 **“Break 再同步”**
>（紫色标签，非用户故障）；而用户注入的坏停止/提前 break 分别归类为
> `bad_stop` / `early_break`。自测对三类计数都有断言。

## 4. 场景与激励格式

前端场景 JSON（也是 `POST /api/simulate` 的请求体）：

```json
{
  "schema": "dmx-bench/v1",
  "title": "我的场景",
  "addr_initial": 1,
  "reset_cycles": 6,
  "idle_cycles": 24,
  "frames": [
    {
      "slots": [0, 11, 22, 33, 42],
      "pre_break_bits": 24,
      "mab_bits": 2,
      "bad_stop": { "slot": 4, "which": "first", "stick_bits": 0 },
      "early_break": null
    }
  ],
  "addr_changes": [
    { "mode": "in_frame", "frame": 0, "slot": 2, "cell": 0, "addr": 10 }
  ]
}
```

- `slots[0]` 是起始码；数组长度即本帧发送槽数（1..513），值 0..255。
- `bad_stop.which`：`first`（停止位1低）/`second`（停止位2低）/`both`；
  `stick_bits>0` 时在故障停止位后继续拉低这么多位。
- `early_break.cell`：在该槽第几个 cell 之前插入 break（0=起始位前，
  9=停止1前，10=停止2前）。
- `addr_changes[].mode`：`in_frame`（定位到 frame/slot/cell 的周期点）或
  `after_frame`（放在该帧之后的 break 起点，保证下一帧锁存前稳定）。
- 时序常量在 `sim/scenario.py` 顶部与 RTL 参数一致：8 拍/位、22 位 break、
  1 位 MAB 下限。

后端 `sim/scenario.py` 把场景编译成逐周期 `0/1` 电平串与地址事件文本
（`last.stim.txt`），C++ harness `sim/dmx_sim_main.cpp` 只负责播放激励、
采样 RTL 调试端口并输出 `last.result.json` 与 `last.trace.vcd`；
**所有解码结论均来自 Verilator 编译的 RTL 模型**，Python 侧只做时间线标注
与期望值核对，不参与解码。

## 5. 本地开发运行

依赖：Debian/Ubuntu 上 `apt-get install -y verilator g++ make python3`
（本交付在 Debian 12 + 官方 `verilator 5.006-3` 下完成编译、lint 与全部仿真；
另用 Icarus Verilog 11 做了独立交叉验证，见第 7 节）。

```bash
make build          # = bash scripts/build_sim.sh：编译 build/dmx_sim + lint
make check          # 生成样本并运行 scripts/selfcheck.py（9 场景断言）
make lint           # 生成 reports/latch-check.md
make run            # 编译并启动 http://localhost:8080
# 或：bash scripts/run_local.sh
```

若 Verilator 是解压/源码安装（不在标准前缀），可指定：

```bash
VERILATOR=/path/to/vlroot/bin/verilator VERILATOR_ROOT=/path/to/vlroot \
  bash scripts/run_local.sh
```

直接跑单个场景（命令行复现）：

```bash
python3 -I - <<'PY'
import sys; sys.path.insert(0, 'sim')
import scenario
b = scenario.build_stimulus(scenario.preset_scenarios()['mixed'])
open('/tmp/stim.txt','w').write(b.stim_text())
PY
./build/dmx_sim /tmp/stim.txt /tmp/result.json /tmp/trace.vcd
```

## 6. HTTP API

| 方法与路径 | 说明 |
|---|---|
| `GET /` | 联调网页 |
| `GET /api/health` | 仿真器路径/存在性、Verilator 版本 |
| `GET /api/meta` | 协议常量、预设列表、默认场景、构建期 lint 摘要、自测摘要 |
| `GET /api/preset/<name>` | 取预设场景（`standard|bad_stop_stuck|bad_stop_recover|early_break|nonzero_start|mixed`） |
| `POST /api/simulate` | body=场景 JSON；返回 `{timeline, result(含 annotated), elapsed_s, sim_stdout, vcd_available}`；校验失败 400 |
| `POST /api/lint`（或 GET） | 现场运行 Verilator lint + 结构扫描，返回锁存结论 |
| `GET /api/vcd` | 下载最近一次仿真 VCD |
| `GET /api/report` | 下载 `reports/selfcheck-report.md` |

## 7. 验证证据（本工作区已实际运行）

- `reports/selfcheck-report.md / .json`：10 个场景全部 PASS。每个场景都做了
  逐槽 `RTL 解码值 == 注入值`（含起始/停止位状态）核对，并断言更新记录的
  周期顺序、帧、锁存 A、四路值、最终输出、break 次数与故障分类：

  | 场景 | 关键断言 |
  |---|---|
  | standard | 帧0 帧内第 2 槽把 A 1→10；f0@A=1 更新 `[11,22,33,42]`（拍 677），f1@A=10 更新 `[100,120,140,160]`（拍 46821）；1026 槽全一致 |
  | bad_stop_stuck | 槽5 双停止位拉低 + 粘低 26 位 → 第二个 break（共 2）；帧1@A=1 更新 `[201,202,203,204]` |
  | bad_stop_recover | 坏停止打在 A=1 的第 4 通道槽 → 帧0 **无更新**；下一帧更新 `[16,32,48,64]` |
  | early_break | 槽2 cell5 提前 24 位 break → 帧0 截断无更新；帧1 更新 `[10,20,30,40]` |
  | nonzero_start | 起始码 0x01 → 帧0 无更新；帧1 起始码 0 才更新 `[16,32,48,64]` |
  | mixed | 坏停止(停止2)+粘低 break，break 期 A 1→4；帧0 更新旧 A 四路，帧1@A=4 更新 `[16,32,48,64]` |
  | t01_addr_max_509 | A=509，513 槽帧，槽 509..512 = `[10,20,30,40]`，同拍更新 |
  | t02_short_break | 帧前低仅 20 位（160 拍 < 176）→ 不判 break，0 槽解码、0 更新、输出保持 0 |
  | t03_addr_change_mid_long | 128 槽帧第 50 槽改 A=100；f0@A=1 `[10,20,30,40]`，f1@A=100 `[17,34,51,68]` |
  | t04_min_break_mab | 最苛刻合规时序：break 恰好 22 位、MAB 恰好 1 位；两帧均正确对齐，f0@A=1 `[11,22,33,42]`、f1@A=1 `[7,8,9,10]` |

- `reports/latch-check.md / .json`：`verilator --lint-only --Wall` 退出码 0、
  0 告警、0 LATCH；结构扫描：2 个 always 块均为 `@(posedge clk)`、0 个组合
  always、存在同步 rst、output reg 全部有赋值 → 结论 **PASS（未推断锁存器）**。
- **第二仿真器交叉验证**：`scripts/run_iverilog_check.py` 用 Icarus Verilog 11
  独立编译同一 RTL（`sim/tb_dmx512_iv.v`）并播放同构周期向量，`reports/iverilog-crosscheck.log`
  记录两个场景全部断言通过；关键事件周期与 Verilator 完全一致（如坏停止场景
  framing@677、break@856、更新@1325 `[16,32,48,64]`）。
- 前端在 jsdom + 真实后端 + 真实仿真响应下完成 20 项 DOM 冒烟（编辑器渲染
  1026 个槽输入、两张帧卡、更新表、分页 21 页、Canvas 几何宽度 11338px、
  锁存 PASS 等），无页面错误。
- Docker 构建会重跑上述全部检查；`docker compose up --build` 即交付验收路径。

## 8. 目录结构

```
/workspace
├── Dockerfile                 # 单镜像：装 Verilator -> 编译 -> 自测 -> 启网页
├── docker-compose.yml         # 8080 端口 + healthcheck + 持久卷
├── Makefile / .gitignore / .dockerignore
├── README.md
├── rtl/
│   └── dmx512_rx.v            # 核心接收模块（交付 RTL）
├── sim/
│   ├── dmx_sim_main.cpp       # Verilator C++ harness（激励播放/事件采集/VCD/JSON）
│   ├── scenario.py            # 场景 schema、周期激励生成、结果标注与核对
│   └── latch_check.py         # Verilator lint + 锁存器结构检查
├── scripts/
│   ├── build_sim.sh           # Verilator 编译 + lint
│   ├── selfcheck.py           # 9 场景断言与报告生成
│   └── run_local.sh           # 本地启动
├── tests/
│   ├── generate_samples.py
│   └── scenarios/t01..t04.json
├── web/
│   ├── server.py              # stdlib HTTP 后端 / API
│   └── static/{index.html,app.js,style.css}
└── reports/                   # 已生成的验证证据（Docker 构建会重新生成）
    ├── selfcheck-report.{md,json}
    └── latch-check.{md,json}
```
