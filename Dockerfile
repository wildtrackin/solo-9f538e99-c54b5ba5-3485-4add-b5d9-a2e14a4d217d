# =============================================================================
# DMX512 调光柜 RTL 联调台 —— 单镜像交付
#   基础镜像：Debian 12 (bookworm)，apt 安装与本地验证完全相同的
#             Verilator 5.006（Debian 官方包）+ g++ + python3
#   构建期：
#     1) scripts/build_sim.sh 用 Verilator 把 rtl/dmx512_rx.v 编译为
#        C++ 仿真器 /app/build/dmx_sim（含 VCD 波形支持），并做 --Wall lint；
#     2) scripts/selfcheck.py 运行 9 个场景的真实 RTL 仿真与逐槽核对，
#        生成 /app/reports/selfcheck-report.{json,md}；
#     3) sim/latch_check.py 生成 /app/reports/latch-check.{json,md}。
#   运行期：python3 web/server.py 提供网页与 /api/* 仿真服务（端口 8080）。
# =============================================================================
FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    DMX_SIM_BIN=/app/build/dmx_sim \
    DMX_WORK_DIR=/app/work \
    REPORT_DIR=/app/reports \
    JOBS=2 \
    PORT=8080

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        ca-certificates \
        g++ \
        make \
        python3 \
        perl \
        verilator && \
    rm -rf /var/lib/apt/lists/* && \
    verilator --version

WORKDIR /app

# 先拷贝构建所需源码与脚本
COPY rtl/        /app/rtl/
COPY sim/        /app/sim/
COPY scripts/    /app/scripts/
COPY web/        /app/web/
COPY tests/      /app/tests/

RUN chmod +x /app/scripts/*.sh && \
    bash /app/scripts/build_sim.sh

# 生成测试样本并运行全部自测（构建期即验证 RTL 行为），随后清理中间 VCD 工作目录
RUN python3 -I /app/tests/generate_samples.py && \
    python3 -I /app/scripts/selfcheck.py && \
    python3 -I /app/sim/latch_check.py && \
    rm -rf /app/reports/selfcheck-work && \
    mkdir -p /app/work /app/reports

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=6 \
    CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=5).status==200 else 1)"

CMD ["python3", "-I", "/app/web/server.py", "--host", "0.0.0.0", "--port", "8080"]
