#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
月亮花选择 GUI v0.2
====================
Tkinter 桌面界面，包含选股、止盈监控、诊断三个功能模块。

用法：
    python gui_app.py
    或双击 月亮花选择.bat 选 [6]

依赖：
    pip install akshare pandas numpy
    (tkinter 通常 Python 自带)
"""

import sys
import os
import threading
import json
import time
from datetime import datetime
from typing import Dict, List, Any, Optional

# 确保能导入同目录的模块
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext

# ============================================================================
# 默认持仓文件
# ============================================================================
HOLDINGS_FILE = os.path.join(SCRIPT_DIR, "holdings.json")

# ============================================================================
# 日志重定向（将 print 输出捕获到 GUI）
# ============================================================================
class LogRedirector:
    """将 stdout 重定向到 tkinter Text 控件 + 终端"""

    def __init__(self, text_widget: scrolledtext.ScrolledText):
        self.text_widget = text_widget
        self.stdout = sys.stdout
        self.stderr = sys.stderr
        self.buffer = ""

    def write(self, message: str):
        self.stdout.write(message)
        self.buffer += message
        if "\n" in self.buffer:
            self.text_widget.after(0, self._flush)

    def _flush(self):
        if self.buffer:
            self.text_widget.insert(tk.END, self.buffer)
            self.text_widget.see(tk.END)
            self.buffer = ""

    def flush(self):
        self._flush()
        self.stdout.flush()


# ============================================================================
# 持仓管理
# ============================================================================
def load_holdings() -> Dict[str, Dict[str, Any]]:
    """从 JSON 文件加载持仓"""
    if not os.path.exists(HOLDINGS_FILE):
        return {}
    try:
        with open(HOLDINGS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_holdings(data: Dict[str, Dict[str, Any]]):
    """保存持仓到 JSON 文件"""
    with open(HOLDINGS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ============================================================================
# 选股标签页
# ============================================================================
class ScreenTab(ttk.Frame):
    """选股扫描标签页"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self.results: List[Dict] = []
        self._build_ui()

    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(toolbar, text="黄金选股 - 全市场扫描", font=("", 12, "bold")).pack(side=tk.LEFT)

        self.btn_scan = ttk.Button(toolbar, text="开始扫描", command=self._start_scan)
        self.btn_scan.pack(side=tk.RIGHT, padx=5)

        self.btn_export = ttk.Button(toolbar, text="导出 CSV", command=self._export_csv, state=tk.DISABLED)
        self.btn_export.pack(side=tk.RIGHT, padx=5)

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill=tk.X, padx=10)

        self.lbl_status = ttk.Label(self, text="就绪 - 点击开始扫描运行选股", foreground="gray")
        self.lbl_status.pack(fill=tk.X, padx=10, pady=(0, 5))

        columns = ("代码", "名称", "行业", "PE", "PB", "ROE_TTM", "扣非比", "价格")
        self.tree = ttk.Treeview(self, columns=columns, show="headings", height=18)

        col_widths = [70, 90, 100, 55, 55, 70, 60, 55]
        for col, width in zip(columns, col_widths):
            self.tree.heading(col, text=col, command=lambda c=col: self._sort_tree(c))
            self.tree.column(col, width=width, anchor="center")

        self.tree.heading("代码", text="代码")
        self.tree.column("代码", anchor="w")
        self.tree.heading("名称", text="名称")
        self.tree.column("名称", anchor="w")
        self.tree.heading("行业", text="行业")
        self.tree.column("行业", anchor="w")

        scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(10, 0), pady=(0, 10))
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y, padx=(0, 10), pady=(0, 10))

        self.tree.bind("<Double-1>", self._on_double_click)
        self.context_menu = tk.Menu(self, tearoff=0)
        self.context_menu.add_command(label="复制代码", command=self._copy_code)
        self.tree.bind("<Button-3>", self._show_context)

    def _start_scan(self):
        self.btn_scan.config(state=tk.DISABLED, text="扫描中...")
        self.progress.start(10)
        self.lbl_status.config(text="正在获取全市场数据，请稍候...", foreground="blue")
        self._clear_table()

        thread = threading.Thread(target=self._run_scan, daemon=True)
        thread.start()

    def _run_scan(self):
        try:
            from golden_screener import run_screen
            results = run_screen()
            self.results = results
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("错误", f"选股扫描失败：\n{e}"))
            self.results = []
        finally:
            self.after(0, self._scan_done)

    def _scan_done(self):
        self.progress.stop()
        self.btn_scan.config(state=tk.NORMAL, text="开始扫描")

        if not self.results:
            self.lbl_status.config(text="扫描完成 - 本次无符合条件的股票", foreground="gray")
            self.btn_export.config(state=tk.DISABLED)
            return

        self.lbl_status.config(
            text=f"扫描完成 - 共 {len(self.results)} 只股票符合条件",
            foreground="green"
        )
        self.btn_export.config(state=tk.NORMAL)

        for r in self.results:
            pe = f"{r['pe']:.1f}" if r.get("pe") else "-"
            pb = f"{r['pb']:.1f}" if r.get("pb") else "-"
            roe = f"{r.get('roe_ttm', '-'):.1f}" if isinstance(r.get("roe_ttm"), (int, float)) else "-"
            ded = f"{r['deducted_ratio']:.1%}" if r.get("deducted_ratio") else "-"
            price = f"{r['price']:.2f}" if r.get("price") else "-"

            self.tree.insert("", tk.END, values=(
                r["symbol"], r["name"], r.get("industry", ""),
                pe, pb, roe, ded, price
            ))

    def _clear_table(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

    def _export_csv(self):
        if not self.results:
            return
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV 文件", "*.csv")],
            initialfile=f"golden_stocks_{datetime.now().strftime('%Y%m%d')}.csv"
        )
        if not path:
            return
        import csv
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=self.results[0].keys())
            writer.writeheader()
            writer.writerows(self.results)
        self.lbl_status.config(text=f"已导出到 {path}", foreground="green")

    def _sort_tree(self, col):
        col_map = {
            "代码": "symbol", "名称": "name", "行业": "industry",
            "PE": "pe", "PB": "pb", "ROE_TTM": "roe_ttm",
            "扣非比": "deducted_ratio", "价格": "price"
        }
        key = col_map.get(col, col)
        reverse = getattr(self, "_sort_reverse", False)
        self._sort_reverse = not reverse

        items = [(self.tree.set(item, col), item) for item in self.tree.get_children("")]
        try:
            items.sort(key=lambda x: float(x[0]) if x[0] != "-" else float("-inf"), reverse=reverse)
        except ValueError:
            items.sort(key=lambda x: x[0], reverse=reverse)

        for idx, (_, item) in enumerate(items):
            self.tree.move(item, "", idx)

    def _on_double_click(self, event):
        item = self.tree.selection()
        if item:
            vals = self.tree.item(item[0], "values")
            messagebox.showinfo("股票详情", f"代码: {vals[0]}\n名称: {vals[1]}\n行业: {vals[2]}")

    def _show_context(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.context_menu.tk_popup(event.x_root, event.y_root)

    def _copy_code(self):
        sel = self.tree.selection()
        if sel:
            code = self.tree.item(sel[0], "values")[0]
            self.clipboard_clear()
            self.clipboard_append(code)


# ============================================================================
# 止盈监控标签页
# ============================================================================
class ProfitTab(ttk.Frame):
    """止盈监控标签页"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self.holdings = load_holdings()
        self.results: List[Dict] = []
        self._build_ui()
        self._refresh_holdings_table()

    def _build_ui(self):
        left_frame = ttk.LabelFrame(self, text="持仓管理", padding=5)
        left_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)

        cols = ("代码", "名称", "持仓量", "初始量", "成本价", "当前价", "PE", "已触发")
        self.holding_tree = ttk.Treeview(left_frame, columns=cols, show="headings", height=12)
        for c in cols:
            self.holding_tree.heading(c, text=c)
            self.holding_tree.column(c, width=58, anchor="center")
        self.holding_tree.column("代码", width=65)
        self.holding_tree.column("名称", width=70, anchor="w")
        self.holding_tree.column("已触发", width=70)

        self.holding_tree.pack(fill=tk.BOTH, expand=True)

        btn_frame = ttk.Frame(left_frame)
        btn_frame.pack(fill=tk.X, pady=(5, 0))

        ttk.Button(btn_frame, text="+ 添加", command=self._add_holding).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="编辑", command=self._edit_holding).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="删除", command=self._delete_holding).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="查行情", command=self._fetch_prices).pack(side=tk.LEFT, padx=2)

        right_frame = ttk.LabelFrame(self, text="止盈检查结果", padding=5)
        right_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=5, pady=5)

        btn_check = ttk.Button(right_frame, text="开始检查", command=self._start_check)
        btn_check.pack(fill=tk.X, pady=(0, 5))

        self.progress2 = ttk.Progressbar(right_frame, mode="indeterminate")
        self.progress2.pack(fill=tk.X)

        self.lbl_check_status = ttk.Label(right_frame, text="就绪", foreground="gray")
        self.lbl_check_status.pack(fill=tk.X, pady=(0, 5))

        self.result_text = scrolledtext.ScrolledText(right_frame, height=18, wrap=tk.WORD)
        self.result_text.pack(fill=tk.BOTH, expand=True)

    def _refresh_holdings_table(self):
        for item in self.holding_tree.get_children():
            self.holding_tree.delete(item)
        for sym, h in self.holdings.items():
            self.holding_tree.insert("", tk.END, values=(
                sym,
                h.get("name", ""),
                h.get("quantity", 0),
                h.get("initial_quantity", h.get("quantity", 0)),
                h.get("cost_price", 0),
                h.get("current_price", 0),
                h.get("current_pe", "-"),
                ",".join(str(x) for x in h.get("batch_taken_levels", [])) or "-"
            ))

    def _add_holding(self):
        dialog = HoldingDialog(self, title="添加持仓")
        self.wait_window(dialog)
        if dialog.result:
            sym = dialog.result["symbol"]
            self.holdings[sym] = dialog.result["data"]
            save_holdings(self.holdings)
            self._refresh_holdings_table()

    def _edit_holding(self):
        sel = self.holding_tree.selection()
        if not sel:
            messagebox.showwarning("提示", "请先在表格中选择一只股票")
            return
        sym = self.holding_tree.item(sel[0], "values")[0]
        data = self.holdings.get(sym, {})
        dialog = HoldingDialog(self, title="编辑持仓", initial={"symbol": sym, **data}, edit_mode=True)
        self.wait_window(dialog)
        if dialog.result:
            new_sym = dialog.result["symbol"]
            if new_sym != sym:
                del self.holdings[sym]
            self.holdings[new_sym] = dialog.result["data"]
            save_holdings(self.holdings)
            self._refresh_holdings_table()

    def _delete_holding(self):
        sel = self.holding_tree.selection()
        if not sel:
            return
        sym = self.holding_tree.item(sel[0], "values")[0]
        if messagebox.askyesno("确认", f"确定删除 {sym} 的持仓记录吗？"):
            del self.holdings[sym]
            save_holdings(self.holdings)
            self._refresh_holdings_table()

    def _fetch_prices(self):
        if not self.holdings:
            messagebox.showinfo("提示", "暂无持仓记录")
            return
        thread = threading.Thread(target=self._run_fetch_prices, daemon=True)
        thread.start()

    def _run_fetch_prices(self):
        import akshare as ak
        try:
            df = ak.stock_zh_a_spot()
            code_col = None
            price_col = None
            for c in df.columns:
                cs = str(c).lower()
                if not code_col and ("code" in cs or "代码" in cs):
                    code_col = c
                if not price_col and ("price" in cs or "最新价" in cs or "trade" in cs):
                    price_col = c

            if code_col and price_col:
                price_map = {}
                for _, row in df.iterrows():
                    code = str(row[code_col])
                    if code.startswith(("sz", "sh")):
                        code = code[2:]
                    price_map[code] = float(row[price_col])

                updated = 0
                for sym in self.holdings:
                    if sym in price_map:
                        self.holdings[sym]["current_price"] = price_map[sym]
                        updated += 1

                save_holdings(self.holdings)
                self.after(0, lambda: self.lbl_check_status.config(
                    text=f"行情更新完成 - {updated}/{len(self.holdings)} 只", foreground="green"
                ))
            else:
                self.after(0, lambda: self.lbl_check_status.config(
                    text="行情数据解析失败", foreground="red"
                ))
        except Exception as e:
            self.after(0, lambda: self.lbl_check_status.config(
                text=f"行情获取失败: {e}", foreground="red"
            ))
        finally:
            self.after(0, self._refresh_holdings_table)

    def _start_check(self):
        if not self.holdings:
            messagebox.showwarning("提示", "请先添加持仓记录")
            return

        self.progress2.start(10)
        self.lbl_check_status.config(text="正在检查止盈条件...", foreground="blue")
        self.result_text.delete("1.0", tk.END)

        thread = threading.Thread(target=self._run_check, daemon=True)
        thread.start()

    def _run_check(self):
        try:
            from profit_taking import check_profit_taking
            results = check_profit_taking(self.holdings)
            self.results = results
        except Exception as e:
            self.after(0, lambda: messagebox.showerror("错误", f"止盈检查失败：\n{e}"))
            self.results = []
        finally:
            self.after(0, self._check_done)

    def _check_done(self):
        self.progress2.stop()
        self.result_text.delete("1.0", tk.END)

        if not self.results:
            self.lbl_check_status.config(text="检查完成 - 未触发止盈", foreground="green")
            self.result_text.insert(tk.END, "所有持仓均未触发止盈条件，无需操作。\n")
            return

        self.lbl_check_status.config(
            text=f"检查完成 - {len(self.results)} 只触发止盈！", foreground="red"
        )

        for i, r in enumerate(self.results, 1):
            self.result_text.insert(tk.END, f"{'-'*50}\n")
            self.result_text.insert(tk.END, f"#{i} {r['symbol']} {r['name']}\n")
            self.result_text.insert(tk.END, f"  操作: {r['action']}\n")
            self.result_text.insert(tk.END, f"  卖出: {r['sell_quantity']} 股 ({r['sell_ratio']})\n")
            self.result_text.insert(tk.END, f"  剩余: {r['remaining']} 股\n")
            self.result_text.insert(tk.END, f"  触发规则: {', '.join(r['triggered_rules'])}\n")
            for reason in r["reasons"]:
                self.result_text.insert(tk.END, f"    -> {reason}\n")
            if r.get("batch_taken_levels"):
                self.result_text.insert(tk.END, f"  分批止盈级别已更新: {r['batch_taken_levels']}\n")
                sym = r["symbol"]
                if sym in self.holdings:
                    self.holdings[sym]["batch_taken_levels"] = r["batch_taken_levels"]
            self.result_text.insert(tk.END, "\n")

        save_holdings(self.holdings)
        self._refresh_holdings_table()


# ============================================================================
# 持仓编辑对话框
# ============================================================================
class HoldingDialog(tk.Toplevel):
    """添加/编辑持仓对话框"""

    def __init__(self, parent, title="添加持仓", initial=None, edit_mode=False):
        super().__init__(parent)
        self.title(title)
        self.result = None
        self.edit_mode = edit_mode

        self.geometry("320x340")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        fields = [
            ("股票代码", "symbol", str),
            ("股票名称", "name", str),
            ("当前持仓(股)", "quantity", int),
            ("初始买入(股)", "initial_quantity", int),
            ("成本价(元)", "cost_price", float),
            ("当前价(元)", "current_price", float),
            ("当前PE(TTM)", "current_pe", str),
            ("已触发批次", "batch_taken", str),
        ]

        self.entries = {}
        for i, (label, key, typ) in enumerate(fields):
            ttk.Label(self, text=label).place(x=15, y=15 + i * 34)

            if key == "current_pe":
                var = tk.StringVar(value="-")
            elif key == "batch_taken":
                var = tk.StringVar(value="")
            else:
                var = tk.StringVar()

            entry = ttk.Entry(self, textvariable=var, width=24)
            entry.place(x=125, y=15 + i * 34)
            self.entries[key] = (var, typ)

        if initial:
            self.entries["symbol"][0].set(initial.get("symbol", ""))
            self.entries["name"][0].set(str(initial.get("name", "")))
            self.entries["quantity"][0].set(str(initial.get("quantity", 0)))
            self.entries["initial_quantity"][0].set(str(initial.get("initial_quantity", initial.get("quantity", 0))))
            self.entries["cost_price"][0].set(str(initial.get("cost_price", 0)))
            self.entries["current_price"][0].set(str(initial.get("current_price", 0)))
            pe = initial.get("current_pe")
            self.entries["current_pe"][0].set(str(pe) if pe else "-")
            levels = initial.get("batch_taken_levels", [])
            self.entries["batch_taken"][0].set(",".join(str(x) for x in levels))

        ttk.Button(self, text="确定", command=self._on_ok).place(x=80, y=295, width=70)
        ttk.Button(self, text="取消", command=self.destroy).place(x=170, y=295, width=70)

    def _on_ok(self):
        try:
            sym = self.entries["symbol"][0].get().strip()
            if not sym:
                raise ValueError("股票代码不能为空")

            pe_str = self.entries["current_pe"][0].get().strip()
            current_pe = None if pe_str in ("", "-") else float(pe_str)

            batch_str = self.entries["batch_taken"][0].get().strip()
            batch_taken = []
            if batch_str:
                batch_taken = [int(x.strip()) for x in batch_str.split(",") if x.strip()]

            data = {
                "name": self.entries["name"][0].get().strip(),
                "quantity": int(self.entries["quantity"][0].get()),
                "initial_quantity": int(self.entries["initial_quantity"][0].get()),
                "cost_price": float(self.entries["cost_price"][0].get()),
                "current_price": float(self.entries["current_price"][0].get()),
                "current_pe": current_pe,
                "batch_taken_levels": batch_taken,
            }

            if data["quantity"] <= 0:
                raise ValueError("持仓数量必须 > 0")
            if data["cost_price"] <= 0:
                raise ValueError("成本价必须 > 0")

            self.result = {"symbol": sym, "data": data}
            self.destroy()
        except ValueError as e:
            messagebox.showwarning("输入错误", str(e), parent=self)


# ============================================================================
# 诊断日志标签页
# ============================================================================
class DiagnoseTab(ttk.Frame):
    """诊断与日志标签页"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self._build_ui()

    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(toolbar, text="诊断日志", font=("", 12, "bold")).pack(side=tk.LEFT)

        ttk.Button(toolbar, text="运行诊断", command=self._run_diagnose).pack(side=tk.RIGHT, padx=5)
        ttk.Button(toolbar, text="清空日志", command=self._clear_log).pack(side=tk.RIGHT, padx=5)

        self.log_text = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Consolas", 10))
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

    def _run_diagnose(self):
        self.log_text.insert(tk.END, f"\n{'='*60}\n")
        self.log_text.insert(tk.END, f"诊断开始 - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        self.log_text.insert(tk.END, f"{'='*60}\n")
        self.log_text.see(tk.END)

        thread = threading.Thread(target=self._run_diagnose_thread, daemon=True)
        thread.start()

    def _run_diagnose_thread(self):
        try:
            import diagnose
            import importlib
            importlib.reload(diagnose)
        except Exception as e:
            self.after(0, lambda: self.log_text.insert(tk.END, f"\n诊断失败: {e}\n"))
            self.after(0, lambda: self.log_text.see(tk.END))

    def _clear_log(self):
        self.log_text.delete("1.0", tk.END)


# ============================================================================
# 参数配置标签页
# ============================================================================
class ParamsTab(ttk.Frame):
    """选股参数配置"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self._build_ui()

    def _build_ui(self):
        ttk.Label(self, text="选股参数配置", font=("", 12, "bold")).pack(padx=10, pady=10, anchor=tk.W)

        # 参数输入区
        frame = ttk.LabelFrame(self, text="阈值设置", padding=10)
        frame.pack(fill=tk.X, padx=10, pady=5)

        defaults = {
            "roe_min": ("ROE 最低 (%)", 15.0),
            "pe_discount": ("PE 折扣系数", 0.80),
            "pb_max": ("PB 上限", 5.0),
            "deducted_ratio_min": ("扣非/净利润 最低", 0.70),
            "cashflow_ratio_min": ("现金流/净利润 最低", 0.80),
            "roe_years": ("ROE 回溯年数", 3),
            "output_limit": ("输出数量上限 (0=不限)", 0),
        }

        self.vars = {}
        row = 0
        for key, (label, default) in defaults.items():
            ttk.Label(frame, text=label, width=20, anchor=tk.E).grid(row=row, column=0, sticky=tk.E, pady=2, padx=5)
            var = tk.StringVar(value=str(default))
            ttk.Entry(frame, textvariable=var, width=12).grid(row=row, column=1, sticky=tk.W, pady=2, padx=5)
            self.vars[key] = var
            row += 1

        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=row, column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btn_frame, text="恢复默认", command=self._reset_defaults).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="应用参数", command=self._apply).pack(side=tk.LEFT, padx=5)

        self.lbl_status = ttk.Label(self, text="", foreground="gray")
        self.lbl_status.pack(padx=10, pady=5, anchor=tk.W)

        # 预置方案
        preset_frame = ttk.LabelFrame(self, text="预置方案", padding=10)
        preset_frame.pack(fill=tk.X, padx=10, pady=5)

        self.presets = {
            "默认 (严格)": {"roe_min": 15, "pe_discount": 0.80, "pb_max": 5, "deducted_ratio_min": 0.70, "cashflow_ratio_min": 0.80},
            "宽松": {"roe_min": 10, "pe_discount": 0.90, "pb_max": 8, "deducted_ratio_min": 0.50, "cashflow_ratio_min": 0.60},
            "极度宽松": {"roe_min": 5, "pe_discount": 1.0, "pb_max": 10, "deducted_ratio_min": 0.30, "cashflow_ratio_min": 0.40},
            "价值深度": {"roe_min": 20, "pe_discount": 0.60, "pb_max": 3, "deducted_ratio_min": 0.80, "cashflow_ratio_min": 1.0},
        }

        btn_row = ttk.Frame(preset_frame)
        btn_row.pack()
        for i, name in enumerate(self.presets):
            ttk.Button(btn_row, text=name, command=lambda n=name: self._load_preset(n)).pack(side=tk.LEFT, padx=3)

    def _load_preset(self, name):
        preset = self.presets[name]
        for key, val in preset.items():
            if key in self.vars:
                self.vars[key].set(str(val))
        self.lbl_status.config(text=f"已加载预设: {name}", foreground="blue")

    def _reset_defaults(self):
        defaults = {"roe_min": 15.0, "pe_discount": 0.80, "pb_max": 5.0, "deducted_ratio_min": 0.70, "cashflow_ratio_min": 0.80, "roe_years": 3, "output_limit": 0}
        for key, val in defaults.items():
            if key in self.vars:
                self.vars[key].set(str(val))
        self.lbl_status.config(text="已恢复默认参数", foreground="green")

    def _apply(self):
        try:
            params = {}
            for key, var in self.vars.items():
                val = var.get().strip()
                if key in ("roe_min", "pe_discount", "pb_max", "deducted_ratio_min", "cashflow_ratio_min"):
                    params[key] = float(val)
                elif key in ("roe_years", "output_limit"):
                    params[key] = int(val)
            self.lbl_status.config(text=f"参数已应用: ROE>{params['roe_min']}% PE<行业x{params['pe_discount']} PB<{params['pb_max']} ...", foreground="green")
            return params
        except ValueError as e:
            messagebox.showwarning("参数错误", f"请输入有效数值：{e}")

    def get_params(self) -> Dict:
        """返回当前参数字典"""
        return self._apply() or {}


# ============================================================================
# 回测标签页
# ============================================================================
class BacktestTab(ttk.Frame):
    """回测标签页"""

    def __init__(self, parent, log_redirector, params_tab):
        super().__init__(parent)
        self.log = log_redirector
        self.params_tab = params_tab
        self.result = None
        self._build_ui()

    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(toolbar, text="策略回测", font=("", 12, "bold")).pack(side=tk.LEFT)

        ttk.Button(toolbar, text="开始回测", command=self._start_backtest).pack(side=tk.RIGHT, padx=5)

        # 参数区
        param_frame = ttk.Frame(self)
        param_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Label(param_frame, text="起始年份:").pack(side=tk.LEFT)
        self.var_start_year = tk.StringVar(value="2020")
        ttk.Entry(param_frame, textvariable=self.var_start_year, width=6).pack(side=tk.LEFT, padx=5)

        ttk.Label(param_frame, text="结束年份:").pack(side=tk.LEFT, padx=(10, 0))
        self.var_end_year = tk.StringVar(value="2024")
        ttk.Entry(param_frame, textvariable=self.var_end_year, width=6).pack(side=tk.LEFT, padx=5)

        ttk.Label(param_frame, text="Top N:").pack(side=tk.LEFT, padx=(10, 0))
        self.var_top_n = tk.StringVar(value="10")
        ttk.Entry(param_frame, textvariable=self.var_top_n, width=5).pack(side=tk.LEFT, padx=5)

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill=tk.X, padx=10)

        self.lbl_status = ttk.Label(self, text="就绪 — 设置年份后点击开始回测", foreground="gray")
        self.lbl_status.pack(fill=tk.X, padx=10, pady=(0, 5))

        # 结果展示
        self.result_text = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Consolas", 10))
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

    def _start_backtest(self):
        try:
            start_year = int(self.var_start_year.get())
            end_year = int(self.var_end_year.get())
            top_n = int(self.var_top_n.get())
        except ValueError:
            messagebox.showwarning("参数错误", "请输入有效整数年份")
            return

        if start_year >= end_year:
            messagebox.showwarning("参数错误", "起始年份必须小于结束年份")
            return

        params = self.params_tab.get_params()

        self.progress.start(10)
        self.lbl_status.config(text=f"正在回测 {start_year}-{end_year} ...", foreground="blue")
        self.result_text.delete("1.0", tk.END)
        self.result_text.insert(tk.END, f"回测启动: {start_year}-{end_year} 年报\n")
        self.result_text.insert(tk.END, f"参数: {params}\n")
        self.result_text.insert(tk.END, f"{'='*60}\n")
        self.result_text.insert(tk.END, "请耐心等待，每期约需 1-3 分钟...\n\n")

        thread = threading.Thread(target=self._run_backtest, args=(start_year, end_year, params, top_n), daemon=True)
        thread.start()

    def _run_backtest(self, start_year, end_year, params, top_n):
        try:
            from backtest import run_backtest
            result = run_backtest(start_year, end_year, params=params, top_n=top_n, verbose=True)
            self.result = result
        except Exception as e:
            self.after(0, lambda: self.result_text.insert(tk.END, f"\n回测失败: {e}\n"))
            self.result = None
        finally:
            self.after(0, self._backtest_done)

    def _backtest_done(self):
        self.progress.stop()
        if self.result is None:
            self.lbl_status.config(text="回测失败", foreground="red")
            return

        s = self.result["summary"]
        if s["total_periods"] == 0:
            self.lbl_status.config(text="回测无有效数据", foreground="gray")
            return

        self.lbl_status.config(
            text=f"回测完成 — {s['total_periods']}期 | 年化{s['annual_return']:+.1%} | 胜率{s['win_rate']:.0%}",
            foreground="green"
        )

        # 打印汇总到结果区
        periods = self.result["periods"]
        self.result_text.insert(tk.END, f"\n{'='*60}\n")
        self.result_text.insert(tk.END, f"回测汇总\n")
        self.result_text.insert(tk.END, f"{'='*60}\n")
        self.result_text.insert(tk.END, f"回测期数:   {s['total_periods']}\n")
        self.result_text.insert(tk.END, f"累计收益:   {s['total_return']:+.1%}\n")
        self.result_text.insert(tk.END, f"年化收益:   {s['annual_return']:+.1%}\n")
        self.result_text.insert(tk.END, f"胜率:       {s['win_rate']:.0%}\n")
        self.result_text.insert(tk.END, f"最大回撤:   {s['max_drawdown']:.1%}\n")
        self.result_text.insert(tk.END, f"夏普比率:   {s['sharpe_ratio']:.2f}\n")
        if s.get("benchmark_total_return") is not None:
            self.result_text.insert(tk.END, f"基准累计:   {s['benchmark_total_return']:+.1%} (沪深300)\n")
            excess = s["total_return"] - s["benchmark_total_return"]
            self.result_text.insert(tk.END, f"超额收益:   {excess:+.1%}\n")
        self.result_text.insert(tk.END, f"年均候选:   {s['avg_candidates_per_year']} 只\n")

        self.result_text.insert(tk.END, f"\n{'年份':<6} {'候选':<6} {'组合收益':<10} {'基准':<10} {'超额':<10}\n")
        self.result_text.insert(tk.END, f"{'-'*50}\n")
        for p in periods:
            bench_str = f"{p['benchmark_return']:+.1%}" if p['benchmark_return'] is not None else "-"
            excess_str = f"{p['excess_return']:+.1%}" if p['excess_return'] is not None else "-"
            self.result_text.insert(tk.END,
                f"{p['year']:<6} {p['candidate_count']:<6} {p['portfolio_return']:+.1%}     {bench_str}     {excess_str}\n")

        self.result_text.see(tk.END)


# ============================================================================
# 复盘标签页
# ============================================================================
class ReviewTab(ttk.Frame):
    """单只股票复盘"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self._build_ui()

    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(toolbar, text="单只股票复盘", font=("", 12, "bold")).pack(side=tk.LEFT)
        ttk.Label(toolbar, text="代码:").pack(side=tk.LEFT, padx=(20, 5))
        self.var_symbol = tk.StringVar(value="000001")
        ttk.Entry(toolbar, textvariable=self.var_symbol, width=10).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="开始复盘", command=self._start_review).pack(side=tk.LEFT, padx=5)

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill=tk.X, padx=10)
        self.lbl_status = ttk.Label(self, text="输入股票代码，点击开始复盘", foreground="gray")
        self.lbl_status.pack(fill=tk.X, padx=10, pady=(0, 5))

        self.result_text = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Consolas", 10))
        self.result_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

    def _start_review(self):
        symbol = self.var_symbol.get().strip()
        if not symbol or len(symbol) < 6:
            messagebox.showwarning("输入错误", "请输入6位股票代码")
            return
        self.progress.start(10)
        self.lbl_status.config(text=f"正在复盘 {symbol} ...", foreground="blue")
        self.result_text.delete("1.0", tk.END)
        thread = threading.Thread(target=self._run_review, args=(symbol,), daemon=True)
        thread.start()

    def _run_review(self, symbol):
        try:
            from stock_review import review_stock
            result = review_stock(symbol)
            self.result = result
        except Exception as e:
            self.after(0, lambda: self.result_text.insert(tk.END, f"\n复盘失败: {e}\n"))
            self.result = None
        finally:
            self.after(0, self._review_done)

    def _review_done(self):
        self.progress.stop()
        if self.result is None:
            self.lbl_status.config(text="复盘失败", foreground="red")
            return
        self.lbl_status.config(
            text=f"复盘完成 — {self.result['summary']}", foreground="green")
        self.result_text.insert(tk.END, self.result["text"])


# ============================================================================
# 追踪标签页
# ============================================================================
class TrackerTab(ttk.Frame):
    """追踪关注"""

    def __init__(self, parent, log_redirector):
        super().__init__(parent)
        self.log = log_redirector
        self._build_ui()
        self._refresh_table()

    def _build_ui(self):
        toolbar = ttk.Frame(self)
        toolbar.pack(fill=tk.X, padx=10, pady=10)
        ttk.Label(toolbar, text="追踪关注", font=("", 12, "bold")).pack(side=tk.LEFT)
        ttk.Button(toolbar, text="+ 添加", command=self._add_dialog).pack(side=tk.RIGHT, padx=2)
        ttk.Button(toolbar, text="检查告警", command=self._start_check).pack(side=tk.RIGHT, padx=5)
        ttk.Button(toolbar, text="刷新", command=self._refresh_table).pack(side=tk.RIGHT, padx=2)

        self.progress = ttk.Progressbar(self, mode="indeterminate")
        self.progress.pack(fill=tk.X, padx=10)
        self.lbl_status = ttk.Label(self, text="就绪", foreground="gray")
        self.lbl_status.pack(fill=tk.X, padx=10, pady=(0, 5))

        table_frame = ttk.Frame(self)
        table_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        cols = ("代码", "名称", "最新价", "PE", "52周高", "52周低", "关注日")
        self.tree = ttk.Treeview(table_frame, columns=cols, show="headings", height=14)
        for c in cols:
            self.tree.heading(c, text=c)
            self.tree.column(c, width=70, anchor="center")
        self.tree.column("代码", width=65)
        self.tree.column("名称", width=80, anchor="w")
        self.tree.column("关注日", width=90)

        scrollbar = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # 右键菜单
        self.context_menu = tk.Menu(self, tearoff=0)
        self.context_menu.add_command(label="移除关注", command=self._remove_selected)
        self.context_menu.add_command(label="复盘此股", command=self._review_selected)
        self.tree.bind("<Button-3>", self._show_context)

        # 告警区
        self.alert_text = scrolledtext.ScrolledText(self, wrap=tk.WORD, font=("Consolas", 9), height=6)
        self.alert_text.pack(fill=tk.X, padx=5, pady=(0, 5))

    def _refresh_table(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        try:
            from stock_tracker import load_watchlist
            wl = load_watchlist()
        except Exception:
            return
        for sym, info in wl.items():
            self.tree.insert("", tk.END, values=(
                sym,
                info.get("name", sym),
                f"{info['last_price']:.2f}" if info.get("last_price") else "-",
                f"{info['last_pe']:.1f}" if info.get("last_pe") else "-",
                f"{info['price_52w_high']:.2f}" if info.get("price_52w_high") else "-",
                f"{info['price_52w_low']:.2f}" if info.get("price_52w_low") else "-",
                info.get("added_date", "-"),
            ))
        self.lbl_status.config(text=f"关注列表: {len(wl)} 只", foreground="gray")

    def _add_dialog(self):
        dialog = tk.Toplevel(self)
        dialog.title("添加关注")
        dialog.geometry("300x200")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        ttk.Label(dialog, text="股票代码:").place(x=15, y=20)
        var_sym = tk.StringVar()
        ttk.Entry(dialog, textvariable=var_sym, width=20).place(x=100, y=20)

        ttk.Label(dialog, text="股票名称:").place(x=15, y=55)
        var_name = tk.StringVar()
        ttk.Entry(dialog, textvariable=var_name, width=20).place(x=100, y=55)

        ttk.Label(dialog, text="备注:").place(x=15, y=90)
        var_notes = tk.StringVar()
        ttk.Entry(dialog, textvariable=var_notes, width=20).place(x=100, y=90)

        def do_add():
            sym = var_sym.get().strip()
            if not sym:
                messagebox.showwarning("输入错误", "请输入股票代码", parent=dialog)
                return
            from stock_tracker import add_to_watchlist
            add_to_watchlist(sym, var_name.get().strip(), var_notes.get().strip())
            dialog.destroy()
            self._refresh_table()

        ttk.Button(dialog, text="确定", command=do_add).place(x=70, y=140, width=70)
        ttk.Button(dialog, text="取消", command=dialog.destroy).place(x=160, y=140, width=70)

    def _remove_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        sym = self.tree.item(sel[0], "values")[0]
        from stock_tracker import remove_from_watchlist
        if remove_from_watchlist(sym):
            self._refresh_table()

    def _review_selected(self):
        sel = self.tree.selection()
        if not sel:
            return
        sym = self.tree.item(sel[0], "values")[0]
        # 切换到复盘标签页
        notebook = self.master
        for tab_id in notebook.tabs():
            if "复盘" in notebook.tab(tab_id, "text"):
                notebook.select(tab_id)
                # 设置代码
                for child in notebook.children.values():
                    if isinstance(child, ReviewTab):
                        child.var_symbol.set(sym)
                        child._start_review()
                break

    def _show_context(self, event):
        item = self.tree.identify_row(event.y)
        if item:
            self.tree.selection_set(item)
            self.context_menu.tk_popup(event.x_root, event.y_root)

    def _start_check(self):
        self.progress.start(10)
        self.lbl_status.config(text="正在检查...", foreground="blue")
        self.alert_text.delete("1.0", tk.END)
        thread = threading.Thread(target=self._run_check, daemon=True)
        thread.start()

    def _run_check(self):
        try:
            from stock_tracker import check_watchlist
            alerts = check_watchlist()
            self.check_result = alerts
        except Exception as e:
            self.after(0, lambda: self.alert_text.insert(tk.END, f"检查失败: {e}\n"))
            self.check_result = None
        finally:
            self.after(0, self._check_done)

    def _check_done(self):
        self.progress.stop()
        self._refresh_table()
        if not self.check_result:
            self.lbl_status.config(text="检查完成 — 未触发告警", foreground="green")
            self.alert_text.insert(tk.END, "所有关注股票未触发告警条件。\n")
            return
        total = sum(len(v) for v in self.check_result.values())
        self.lbl_status.config(
            text=f"检查完成 — {len(self.check_result)} 只触发, 共 {total} 条告警",
            foreground="red")
        for sym, items in self.check_result.items():
            self.alert_text.insert(tk.END, f"\n[{sym}]\n")
            for a in items:
                icon = "⚠" if a["level"] == "danger" else ("⚡" if a["level"] == "warning" else "ℹ")
                self.alert_text.insert(tk.END, f"  {icon} [{a['type']}] {a['message']}\n")
        self.alert_text.see("1.0")


# ============================================================================
# 主窗口
# ============================================================================
class MainWindow:
    """月亮花选择 主窗口"""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("月亮花选择 v0.5.1 - A股黄金选股 + 动态止盈 + 复盘追踪")
        self.root.geometry("1000x720")
        self.root.minsize(900, 600)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.diag_tab = DiagnoseTab(self.notebook, None)
        self.log_redirector = LogRedirector(self.diag_tab.log_text)
        self.diag_tab.log = self.log_redirector

        self.params_tab = ParamsTab(self.notebook, self.log_redirector)
        self.screen_tab = ScreenTab(self.notebook, self.log_redirector)
        self.profit_tab = ProfitTab(self.notebook, self.log_redirector)
        self.backtest_tab = BacktestTab(self.notebook, self.log_redirector, self.params_tab)
        self.review_tab = ReviewTab(self.notebook, self.log_redirector)
        self.tracker_tab = TrackerTab(self.notebook, self.log_redirector)

        self.notebook.add(self.screen_tab, text="  选股  ")
        self.notebook.add(self.profit_tab, text="  止盈  ")
        self.notebook.add(self.review_tab, text="  复盘  ")
        self.notebook.add(self.tracker_tab, text="  追踪  ")
        self.notebook.add(self.backtest_tab, text="  回测  ")
        self.notebook.add(self.params_tab, text="  参数  ")
        self.notebook.add(self.diag_tab, text="  日志  ")

        self.statusbar = ttk.Label(self.root, text="就绪", relief=tk.SUNKEN, anchor=tk.W)
        self.statusbar.pack(side=tk.BOTTOM, fill=tk.X)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        sys.stdout = self.log_redirector
        sys.stderr = self.log_redirector

    def _on_close(self):
        sys.stdout = self.log_redirector.stdout
        sys.stderr = self.log_redirector.stderr
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# ============================================================================
# 入口
# ============================================================================
if __name__ == "__main__":
    try:
        import akshare
        import pandas
        import numpy
    except ImportError as e:
        print(f"缺少依赖: {e}")
        print("请运行: pip install akshare pandas numpy")
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror("依赖缺失", f"请先安装依赖：\n{e}\n\n运行命令：pip install akshare pandas numpy")
        except Exception:
            pass
        sys.exit(1)

    app = MainWindow()
    app.run()
