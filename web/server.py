#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dmx-bench web server — 联调网页后端（Python 标准库，无第三方依赖）。

职责：
  * 托管 web/static 单页前端；
  * GET  /api/health  仿真器/Verilator 可用性；
  * GET  /api/meta    协议常量、预设场景、锁存检查摘要、自测报告；
  * POST /api/simulate  接收场景 JSON -> 生成周期激励 -> 运行 build/dmx_sim
                        （实际 Verilator RTL 仿真）-> 标注并返回结果；
  * GET  /api/lint    现场运行 Verilator --lint-only --Wall + 结构扫描，
                      给出“无锁存器”检查结论；
  * GET  /api/vcd     下载最近一次仿真的 VCD 波形；
  * GET  /api/report  读取 reports/selfcheck-report.md。

环境变量：
  DMX_SIM_BIN     仿真器路径（默认 <repo>/build/dmx_sim）
  VERILATOR       verilator 可执行文件（默认 PATH 中的 verilator）
  DMX_WORK_DIR    运行期文件目录（默认 <repo>/.work）
  REPORT_DIR      证据报告目录（默认 <repo>/reports）
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(ROOT, "web", "static")
RTL_PATH = os.path.join(ROOT, "rtl", "dmx512_rx.v")
SIM_BIN = os.environ.get("DMX_SIM_BIN", os.path.join(ROOT, "build", "dmx_sim"))
VERILATOR_BIN = os.environ.get("VERILATOR", "verilator")
WORK_DIR = os.environ.get("DMX_WORK_DIR", os.path.join(ROOT, ".work"))
REPORT_DIR = os.environ.get("REPORT_DIR", os.path.join(ROOT, "reports"))

sys.path.insert(0, os.path.join(ROOT, "sim"))
import scenario  # noqa: E402
import latch_check  # noqa: E402

os.makedirs(WORK_DIR, exist_ok=True)
SIM_LOCK = threading.Lock()

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".vcd": "text/vcd; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def verilator_version() -> str:
    try:
        p = subprocess.run([VERILATOR_BIN, "--version"], capture_output=True,
                           text=True, timeout=20)
        return (p.stdout or p.stderr).strip().splitlines()[0] if p.returncode == 0 \
            else f"unavailable (rc={p.returncode})"
    except Exception as exc:  # noqa: BLE001
        return f"unavailable ({type(exc).__name__})"


def run_lint() -> dict:
    """运行 Verilator 严格 lint + 纯结构扫描，返回锁存检查结论。"""
    vl = latch_check.run_verilator_lint(RTL_PATH, VERILATOR_BIN)
    structural = latch_check.structural_check(RTL_PATH)
    conclusion = latch_check.build_conclusion(vl, structural)
    return {
        "verilator": vl,
        "structural": structural,
        "conclusion": conclusion,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def load_cached_lint() -> dict | None:
    log_path = os.path.join(ROOT, "build", "lint.log")
    if not os.path.exists(log_path):
        return None
    with open(log_path, "r", encoding="utf-8", errors="replace") as fh:
        log = fh.read()
    vl = {"command": f"{VERILATOR_BIN} --lint-only --Wall dmx512_rx.v",
          "returncode": 0 if not log.strip() else 1,
          "log": log,
          "warning_count": len(re.findall(r"%Warning", log)),
          "latch_hits": [ln for ln in log.splitlines() if re.search(r"LATCH|latch", ln, re.I)]}
    structural = latch_check.structural_check(RTL_PATH)
    return {"verilator": vl, "structural": structural,
            "conclusion": latch_check.build_conclusion(vl, structural),
            "checked_at": "build-time (build/lint.log)"}


def load_selfcheck_summary() -> dict | None:
    path = os.path.join(REPORT_DIR, "selfcheck-report.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            rep = json.load(fh)
        return {k: rep.get(k) for k in ("generated_at", "total", "passed", "failed")}
    except Exception:  # noqa: BLE001
        return None


def run_simulation(scn: dict) -> dict:
    scn_norm = scenario.normalize(scn)  # raises ScenarioError on bad input
    built = scenario.build_stimulus(scn_norm)

    stim_path = os.path.join(WORK_DIR, "last.stim.txt")
    result_path = os.path.join(WORK_DIR, "last.result.json")
    vcd_path = os.path.join(WORK_DIR, "last.trace.vcd")
    with open(stim_path, "w", encoding="utf-8") as fh:
        fh.write(built.stim_text())

    if not os.path.exists(SIM_BIN):
        raise RuntimeError(f"仿真器不存在：{SIM_BIN}（请先运行 scripts/build_sim.sh 或在 Docker 中构建）")

    t0 = time.time()
    with SIM_LOCK:
        proc = subprocess.run(
            [SIM_BIN, stim_path, result_path, vcd_path],
            capture_output=True, text=True, timeout=180,
            cwd=WORK_DIR,
        )
    elapsed = time.time() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"dmx_sim 退出码 {proc.returncode}\nSTDERR:\n{proc.stderr[-2000:]}")
    with open(result_path, "r", encoding="utf-8") as fh:
        result = json.load(fh)
    scenario.annotate_result(result, built)

    return {
        "ok": True,
        "elapsed_s": round(elapsed, 3),
        "sim_stdout": proc.stdout.strip(),
        "timeline": built.timeline_json(),
        "result": result,
        "scenario_normalized": scn_norm,
        "vcd_available": os.path.exists(vcd_path),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "dmx-bench/1.0"

    def log_message(self, fmt, *args):  # 精简日志
        sys.stderr.write("[web] %s - %s\n" % (self.address_string(), fmt % args))

    # ---- helpers -----------------------------------------------------------
    def _json(self, obj: Any, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: str, download_name: str | None = None) -> None:
        if not os.path.isfile(path):
            self._json({"error": f"not found: {path}"}, 404)
            return
        ext = os.path.splitext(path)[1].lower()
        ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
        with open(path, "rb") as fh:
            body = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if download_name:
            self.send_header("Content-Disposition",
                             f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError(f"请求体不是合法 JSON：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("请求体必须是场景对象")
        return data

    # ---- routing -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path in ("/", "/index.html"):
                self._file(os.path.join(STATIC_DIR, "index.html"))
            elif path == "/api/health":
                self._json({
                    "ok": os.path.exists(SIM_BIN),
                    "sim_bin": SIM_BIN,
                    "sim_exists": os.path.exists(SIM_BIN),
                    "verilator": verilator_version(),
                    "rtl": RTL_PATH,
                })
            elif path == "/api/meta":
                self._json({
                    "constants": {
                        "bit_clks": scenario.BIT_CLKS,
                        "break_bits_threshold": scenario.BREAK_BITS,
                        "mab_min_bits": scenario.MAB_MIN_BITS,
                        "addr_min": scenario.ADDR_MIN,
                        "addr_max": scenario.ADDR_MAX,
                        "max_slots": scenario.MAX_SLOTS,
                    },
                    "presets": [{"name": k, "title": v["title"]}
                                for k, v in scenario.preset_scenarios().items()],
                    "default_scenario": scenario.default_scenario(),
                    "lint": load_cached_lint(),
                    "selfcheck": load_selfcheck_summary(),
                })
            elif path == "/api/lint":
                self._json(run_lint())
            elif path.startswith("/api/preset/"):
                name = path[len("/api/preset/"):].strip("/")
                presets = scenario.preset_scenarios()
                if name not in presets:
                    self._json({"error": f"未知预设：{name}",
                                "names": list(presets)}, 404)
                else:
                    self._json({"name": name, "scenario": presets[name]})
            elif path == "/api/vcd":
                self._file(os.path.join(WORK_DIR, "last.trace.vcd"),
                           download_name="dmx512_last_trace.vcd")
            elif path == "/api/report":
                self._file(os.path.join(REPORT_DIR, "selfcheck-report.md"),
                           download_name="selfcheck-report.md")
            elif path.startswith("/static/"):
                rel = path[len("/static/"):]
                self._serve_static(rel)
            elif path.startswith("/") and "." in os.path.basename(path):
                self._serve_static(os.path.basename(path))
            else:
                self._json({"error": "not found", "path": path}, 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/simulate":
                scn = self._read_json_body()
                try:
                    out = run_simulation(scn)
                except scenario.ScenarioError as exc:
                    self._json({"ok": False, "error": f"场景校验失败：{exc}"}, 400)
                    return
                except Exception as exc:  # noqa: BLE001
                    self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)
                    return
                self._json(out)
            elif parsed.path == "/api/lint":
                self._json(run_lint())
            else:
                self._json({"error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)

    def _serve_static(self, rel: str) -> None:
        # 防路径穿越
        rel = rel.replace("\\", "/").lstrip("/")
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(STATIC_DIR + os.sep) and full != STATIC_DIR:
            self._json({"error": "forbidden"}, 403)
            return
        self._file(full)


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="DMX512 RTL 联调网页后端")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[dmx-bench] serving {STATIC_DIR} on http://{args.host}:{args.port}")
    print(f"[dmx-bench] sim_bin={SIM_BIN} exists={os.path.exists(SIM_BIN)}")
    print(f"[dmx-bench] verilator={verilator_version()}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
