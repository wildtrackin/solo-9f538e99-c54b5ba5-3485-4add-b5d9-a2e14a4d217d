# DMX512 调光柜 RTL 联调台 —— 常用任务
# 依赖：verilator (>=5.006)、g++、make、python3（标准库）
SHELL := /bin/bash
ROOT := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))

.PHONY: build samples check lint run clean

build: ## 用 Verilator 编译 RTL + C++ harness，并做 --Wall lint
	bash $(ROOT)scripts/build_sim.sh

samples: ## 生成 tests/scenarios 边界样本
	python3 -I $(ROOT)tests/generate_samples.py

check: samples build ## 运行全部 RTL 场景自测（生成 reports/selfcheck-report.md）
	python3 -I $(ROOT)scripts/selfcheck.py

lint: ## Verilator lint + 锁存器结构检查（生成 reports/latch-check.md）
	python3 -I $(ROOT)sim/latch_check.py

run: build ## 本地启动联调网页 http://localhost:8080
	bash $(ROOT)scripts/run_local.sh

clean:
	rm -rf $(ROOT)/build $(ROOT)/.work $(ROOT)/reports/selfcheck-work
