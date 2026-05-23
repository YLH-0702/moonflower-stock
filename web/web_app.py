#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
月亮花选择 Web 版 — Flask 后端
===============================
为所有功能提供 REST API，支持后台任务和实时日志推送。

启动: python web_app.py
访问: http://127.0.0.1:5000

依赖: pip install flask akshare pandas numpy
"""

import sys
import os
import json
import threading
import time
from datetime import datetime
from typing import Dict, Any, Optional

import pandas as pd

# 确保能导入同目录模块
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from flask import Flask, render_template, request, jsonify, Response, stream_with_context

app = Flask(__name__, static_folder="static", template_folder="templates")

# ============================================================================
# 任务管理
# ============================================================================
TASK_ID = 0
tasks: Dict[int, Dict] = {}

def create_task(name: str) -> int:
    global TASK_ID
    TASK_ID += 1
    tasks[TASK_ID] = {
        "id": TASK_ID,
        "name": name,
        "status": "pending",
        "progress": 0,
        "message": "等待中...",
        "result": None,
        "logs": [],
        "started_at": datetime.now().strftime("%H:%M:%S"),
    }
    return TASK_ID

def update_task(task_id: int, **kwargs):
    if task_id in tasks:
        tasks[task_id].update(kwargs)

def add_log(task_id: int, msg: str):
    if task_id in tasks:
        tasks[task_id]["logs"].append(msg)
        # 保留最近200条
        if len(tasks[task_id]["logs"]) > 200:
            tasks[task_id]["logs"] = tasks[task_id]["logs"][-200:]

# ============================================================================
# 日志捕获
# ============================================================================
class CapturingWriter:
    def __init__(self, task_id: int, original):
        self.task_id = task_id
        self.original = original
        self._buffer = ""
    def write(self, s):
        self.original.write(s)
        self._buffer += s
        if "\n" in self._buffer:
            add_log(self.task_id, self._buffer.strip())
            self._buffer = ""
    def flush(self):
        if self._buffer:
            add_log(self.task_id, self._buffer.strip())
            self._buffer = ""
        self.original.flush()

# ============================================================================
# SSE 推送
# ============================================================================
@app.route("/api/tasks/<int:task_id>/stream")
def task_stream(task_id):
    def generate():
        last_log_idx = 0
        while True:
            task = tasks.get(task_id)
            if task is None:
                yield f"data: {json.dumps({'error': 'task not found'})}\n\n"
                break
            # 发送新日志
            logs = task.get("logs", [])
            while last_log_idx < len(logs):
                yield f"data: {json.dumps({'log': logs[last_log_idx]})}\n\n"
                last_log_idx += 1
            # 发送状态
            yield f"data: {json.dumps({'status': task['status'], 'message': task['message'], 'progress': task['progress']})}\n\n"
            if task["status"] in ("completed", "failed"):
                if task["result"]:
                    yield f"data: {json.dumps({'result': task['result']})}\n\n"
                break
            time.sleep(0.3)
    return Response(stream_with_context(generate()), mimetype="text/event-stream")

@app.route("/api/tasks/<int:task_id>/status")
def task_status(task_id):
    task = tasks.get(task_id)
    if not task:
        return jsonify({"error": "task not found"}), 404
    return jsonify({k: v for k, v in task.items() if k != "logs"})

# ============================================================================
# 选股 API
# ============================================================================
@app.route("/api/screen", methods=["POST"])
def api_screen():
    data = request.get_json(force=True, silent=True) or {}
    params = data.get("params", None)
    task_id = create_task("选股扫描")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap
        try:
            update_task(task_id, status="running", message="正在获取全市场数据...", progress=10)
            from golden_screener import run_screen
            results = run_screen(params=params)
            update_task(task_id, status="completed", message=f"扫描完成，{len(results)} 只符合条件",
                       progress=100, result={"candidates": results, "count": len(results)})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 诊断 API
# ============================================================================
@app.route("/api/diagnose", methods=["POST"])
def api_diagnose():
    task_id = create_task("选股诊断")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap

        try:
            update_task(task_id, status="running", message="开始诊断...", progress=5)
            import importlib
            import diagnose
            importlib.reload(diagnose)
            update_task(task_id, status="completed", message="诊断完成", progress=100)
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 复盘 API
# ============================================================================
@app.route("/api/review", methods=["POST"])
def api_review():
    data = request.get_json(force=True) or {}
    symbol = data.get("symbol", "").strip()
    if not symbol or len(symbol) < 6:
        return jsonify({"error": "请输入6位股票代码"}), 400

    task_id = create_task(f"复盘 {symbol}")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap
        try:
            update_task(task_id, status="running", message=f"正在复盘 {symbol} ...", progress=10)
            from stock_review import review_stock
            result = review_stock(symbol)
            clean_data = {}
            for k, v in result.get("data", {}).items():
                if not isinstance(v, (pd.DataFrame, pd.Series)):
                    clean_data[k] = v
            update_task(task_id, status="completed", message=result.get("summary", "复盘完成"),
                       progress=100, result={"text": result.get("text", ""), "summary": result.get("summary", ""),
                                             "data": clean_data})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 回测 API
# ============================================================================
@app.route("/api/backtest", methods=["POST"])
def api_backtest():
    data = request.get_json(force=True) or {}
    start_year = int(data.get("start_year", 2020))
    end_year = int(data.get("end_year", 2024))
    top_n = int(data.get("top_n", 10))
    params = data.get("params", None)

    task_id = create_task(f"回测 {start_year}-{end_year}")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap
        try:
            update_task(task_id, status="running", message=f"正在回测 {start_year}-{end_year} ...", progress=5)
            from backtest import run_backtest
            result = run_backtest(start_year, end_year, params=params, top_n=top_n)
            # 清理不可序列化的类型
            s = result.get("summary", {})
            clean_summary = {k: (float(v) if hasattr(v, 'item') else v) for k, v in s.items()}
            update_task(task_id, status="completed", message=f"回测完成 — {s.get('total_periods', 0)}期",
                       progress=100, result={"summary": clean_summary, "periods": result.get("periods", [])})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 持仓管理 API
# ============================================================================
HOLDINGS_FILE = os.path.join(SCRIPT_DIR, "holdings.json")

def _load_holdings():
    if not os.path.exists(HOLDINGS_FILE):
        return {}
    with open(HOLDINGS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def _save_holdings(data):
    with open(HOLDINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

@app.route("/api/holdings", methods=["GET"])
def api_get_holdings():
    return jsonify(_load_holdings())

@app.route("/api/holdings", methods=["POST"])
def api_save_holdings():
    data = request.get_json(force=True) or {}
    _save_holdings(data)
    return jsonify({"ok": True, "count": len(data)})

@app.route("/api/profit_check", methods=["POST"])
def api_profit_check():
    holdings = _load_holdings()
    if not holdings:
        return jsonify({"error": "暂无持仓记录"}), 400

    task_id = create_task("止盈检查")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap
        try:
            update_task(task_id, status="running", message="正在检查止盈条件...", progress=20)
            from profit_taking import check_profit_taking
            results = check_profit_taking(holdings)
            # 更新分批止盈级别到持仓
            for r in results:
                sym = r["symbol"]
                if sym in holdings and r.get("batch_taken_levels"):
                    holdings[sym]["batch_taken_levels"] = r["batch_taken_levels"]
            _save_holdings(holdings)
            update_task(task_id, status="completed", message=f"检查完成 — {len(results)} 只触发止盈",
                       progress=100, result={"alerts": results, "count": len(results)})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

@app.route("/api/fetch_prices", methods=["POST"])
def api_fetch_prices():
    holdings = _load_holdings()
    if not holdings:
        return jsonify({"error": "暂无持仓记录"}), 400

    task_id = create_task("更新行情")

    def run():
        try:
            update_task(task_id, status="running", message="获取实时行情...", progress=30)
            import akshare as ak
            df = ak.stock_zh_a_spot()
            price_map = {}
            for _, row in df.iterrows():
                for c in df.columns:
                    cs = str(c).lower()
                    if "code" in cs or "代码" in cs:
                        code = str(row[c])
                        if code.startswith(("sz", "sh", "bj")):
                            code = code[2:]
                        for pc in df.columns:
                            pcs = str(pc).lower()
                            if "price" in pcs or "最新价" in pcs or "trade" in pcs:
                                price_map[code] = float(row[pc])
                                break
                        break
            updated = 0
            for sym in holdings:
                if sym in price_map:
                    holdings[sym]["current_price"] = price_map[sym]
                    updated += 1
            _save_holdings(holdings)
            update_task(task_id, status="completed", message=f"行情更新完成 {updated}/{len(holdings)} 只",
                       progress=100, result={"holdings": holdings, "updated": updated})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 追踪关注 API
# ============================================================================
@app.route("/api/watchlist", methods=["GET"])
def api_get_watchlist():
    from stock_tracker import load_watchlist
    return jsonify(load_watchlist())

@app.route("/api/watchlist/add", methods=["POST"])
def api_add_watchlist():
    data = request.get_json(force=True) or {}
    symbol = data.get("symbol", "").strip()
    name = data.get("name", "").strip()
    notes = data.get("notes", "").strip()
    if not symbol:
        return jsonify({"error": "请输入股票代码"}), 400
    from stock_tracker import add_to_watchlist
    result = add_to_watchlist(symbol, name, notes)
    return jsonify({"ok": True, "data": result})

@app.route("/api/watchlist/remove", methods=["POST"])
def api_remove_watchlist():
    data = request.get_json(force=True) or {}
    symbol = data.get("symbol", "").strip()
    from stock_tracker import remove_from_watchlist
    ok = remove_from_watchlist(symbol)
    return jsonify({"ok": ok})

@app.route("/api/tracker_check", methods=["POST"])
def api_tracker_check():
    task_id = create_task("追踪检查")

    def run():
        old_stdout = sys.stdout
        cap = CapturingWriter(task_id, old_stdout)
        sys.stdout = cap
        try:
            update_task(task_id, status="running", message="正在检查关注列表...", progress=20)
            from stock_tracker import check_watchlist, load_watchlist
            alerts = check_watchlist()
            wl = load_watchlist()
            total = sum(len(v) for v in alerts.values())
            update_task(task_id, status="completed", message=f"检查完成 — {len(alerts)} 只有告警",
                       progress=100, result={"alerts": alerts, "watchlist": wl, "alert_count": total})
        except Exception as e:
            update_task(task_id, status="failed", message=str(e), progress=0)
        finally:
            sys.stdout = old_stdout

    threading.Thread(target=run, daemon=True).start()
    return jsonify({"task_id": task_id})

# ============================================================================
# 页面路由
# ============================================================================
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/health")
def health():
    return jsonify({"status": "ok", "time": datetime.now().isoformat()})

if __name__ == "__main__":
    print("=" * 60)
    print("  月亮花选择 Web 版 v0.5.1")
    print("  访问: http://127.0.0.1:5000")
    print("=" * 60)

    # 检查依赖
    try:
        import akshare
        print(f"  akshare: {akshare.__version__}")
    except ImportError:
        print("  ⚠ akshare 未安装，请运行: pip install akshare pandas numpy")
        print("  部分功能将不可用")

    app.run(host="127.0.0.1", port=5000, debug=False, threaded=True)
