#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
单只股票追踪模块 — stock_tracker.py
=====================================
管理关注列表，定期检查价格/PE变动，生成告警。

用法：
    from stock_tracker import (
        load_watchlist, save_watchlist,
        add_to_watchlist, remove_from_watchlist, get_watchlist,
        check_watchlist, get_watchlist_summary,
    )

    也可直接运行：
    python stock_tracker.py           # 检查所有关注
    python stock_tracker.py add 000001 平安银行
    python stock_tracker.py remove 000001
    python stock_tracker.py list      # 列出所有关注

依赖：pip install akshare pandas numpy
"""

import sys
import os
import json
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any

import pandas as pd
import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

WATCHLIST_FILE = os.path.join(SCRIPT_DIR, "watchlist.json")

# 告警阈值
ALERT_PRICE_CHANGE_PCT = 5.0
ALERT_PRICE_CHANGE_5D = 10.0
ALERT_PE_HIGH = 50
ALERT_APPROACH_52W_HIGH = 0.95
ALERT_APPROACH_52W_LOW = 1.05


def load_watchlist() -> Dict[str, Dict[str, Any]]:
    if not os.path.exists(WATCHLIST_FILE):
        return {}
    try:
        with open(WATCHLIST_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}


def save_watchlist(data: Dict[str, Dict[str, Any]]):
    with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def add_to_watchlist(symbol: str, name: str = "", notes: str = "") -> Dict[str, Any]:
    wl = load_watchlist()
    today = datetime.now().strftime("%Y-%m-%d")
    if symbol in wl:
        if name:
            wl[symbol]["name"] = name
        if notes:
            wl[symbol]["notes"] = notes
    else:
        wl[symbol] = {
            "name": name or symbol,
            "added_date": today,
            "notes": notes,
            "last_price": None,
            "last_pe": None,
            "last_check": None,
            "price_52w_high": None,
            "price_52w_low": None,
            "alerts": [],
        }
    save_watchlist(wl)
    return wl[symbol]


def remove_from_watchlist(symbol: str) -> bool:
    wl = load_watchlist()
    if symbol not in wl:
        return False
    del wl[symbol]
    save_watchlist(wl)
    return True


def get_watchlist() -> Dict[str, Dict[str, Any]]:
    return load_watchlist()


def _get_current_price(symbol: str) -> Optional[Dict[str, Any]]:
    import akshare as ak
    try:
        end = datetime.now().strftime("%Y%m%d")
        start = (datetime.now() - timedelta(days=400)).strftime("%Y%m%d")
        df = ak.stock_zh_a_hist(symbol=symbol, period="daily", start_date=start, end_date=end, adjust="qfq")
        if df.empty:
            return None

        date_col = close_col = high_col = low_col = None
        for c in df.columns:
            cs = str(c)
            if "日期" in cs or c == "date":
                date_col = c
            elif "收盘" in cs or c == "close":
                close_col = c
            elif "最高" in cs or c == "high":
                high_col = c
            elif "最低" in cs or c == "low":
                low_col = c

        if not close_col:
            return None

        closes = df[close_col].dropna()
        if len(closes) == 0:
            return None

        result = {
            "price": float(closes.iloc[-1]),
            "date": str(df[date_col].iloc[-1])[:10] if date_col else "",
        }

        df_1y = df.tail(min(250, len(df)))
        if high_col:
            result["high_52w"] = float(df_1y[high_col].max())
        if low_col:
            result["low_52w"] = float(df_1y[low_col].min())
        if "high_52w" not in result:
            result["high_52w"] = float(df_1y[close_col].max())
        if "low_52w" not in result:
            result["low_52w"] = float(df_1y[close_col].min())

        if len(closes) >= 2:
            result["change_1d"] = float((closes.iloc[-1] / closes.iloc[-2] - 1) * 100)
        if len(closes) >= 6:
            result["change_5d"] = float((closes.iloc[-1] / closes.iloc[-6] - 1) * 100)
        if len(closes) >= 21:
            result["change_20d"] = float((closes.iloc[-1] / closes.iloc[-21] - 1) * 100)
        for ma in [5, 20, 60]:
            if len(closes) >= ma:
                result[f"MA{ma}"] = float(closes.rolling(ma).mean().iloc[-1])

        return result
    except Exception as e:
        print(f"  [获取价格失败 {symbol}]: {e}")
        return None


def _get_current_pe(symbol: str) -> Optional[float]:
    import akshare as ak
    try:
        df = ak.stock_financial_abstract(symbol=symbol)
        if df.empty:
            return None
        indicator_col = None
        for c in df.columns:
            if "指标" in str(c) or "indicator" in str(c).lower():
                indicator_col = c
                break
        if not indicator_col:
            return None
        date_cols = [c for c in df.columns if str(c).isdigit()]
        latest = date_cols[0] if date_cols else None
        eps_val = None
        for pat in ["基本每股收益", "EPS"]:
            mask = df[indicator_col].astype(str).str.contains(pat, na=False)
            if mask.any() and latest:
                try:
                    v = float(df.loc[mask.idxmax(), latest])
                    if not np.isnan(v) and v > 0:
                        eps_val = v
                        break
                except (ValueError, TypeError):
                    pass
        if not eps_val:
            return None
        price_data = _get_current_price(symbol)
        if not price_data or not price_data.get("price"):
            return None
        return round(price_data["price"] / eps_val, 2)
    except Exception as e:
        print(f"  [获取 PE 失败 {symbol}]: {e}")
        return None


def check_watchlist() -> Dict[str, List[Dict[str, Any]]]:
    wl = load_watchlist()
    if not wl:
        return {}
    all_alerts: Dict[str, List[Dict[str, Any]]] = {}
    today = datetime.now().strftime("%Y-%m-%d")

    print(f"\n{'='*50}")
    print(f"  追踪检查开始 — {today}")
    print(f"{'='*50}")

    for symbol, info in wl.items():
        print(f"\n  [{symbol}] {info.get('name', symbol)}")
        alerts: List[Dict[str, Any]] = []

        price_data = _get_current_price(symbol)
        if not price_data:
            print(f"    ⚠ 价格数据获取失败，跳过")
            continue

        price = price_data.get("price", 0)
        print(f"    当前价: {price:.2f}")

        chg_1d = price_data.get("change_1d")
        if chg_1d is not None and abs(chg_1d) >= ALERT_PRICE_CHANGE_PCT:
            level = "warning" if abs(chg_1d) < 8 else "danger"
            d = "↑" if chg_1d > 0 else "↓"
            alerts.append({"type": "涨跌幅", "level": level,
                "message": f"单日涨跌 {d}{abs(chg_1d):.1f}%",
                "timestamp": today, "data": {"change_1d": chg_1d, "price": price}})
            print(f"    ⚠ 单日涨跌: {chg_1d:+.1f}%")

        chg_5d = price_data.get("change_5d")
        if chg_5d is not None and abs(chg_5d) >= ALERT_PRICE_CHANGE_5D:
            d = "↑" if chg_5d > 0 else "↓"
            alerts.append({"type": "5日涨跌", "level": "warning",
                "message": f"5日累计涨跌 {d}{abs(chg_5d):.1f}%",
                "timestamp": today, "data": {"change_5d": chg_5d, "price": price}})
            print(f"    ⚠ 5日累计涨跌: {chg_5d:+.1f}%")

        high_52w = price_data.get("high_52w")
        low_52w = price_data.get("low_52w")
        if high_52w and price >= high_52w * ALERT_APPROACH_52W_HIGH:
            alerts.append({"type": "接近52周高点", "level": "info",
                "message": f"价格接近52周高点 {high_52w:.2f}",
                "timestamp": today, "data": {"price": price, "high_52w": high_52w}})
            print(f"    ℹ 接近52周高点: {high_52w:.2f}")
        if low_52w and price <= low_52w * ALERT_APPROACH_52W_LOW:
            alerts.append({"type": "接近52周低点", "level": "warning",
                "message": f"价格接近52周低点 {low_52w:.2f}",
                "timestamp": today, "data": {"price": price, "low_52w": low_52w}})
            print(f"    ⚠ 接近52周低点: {low_52w:.2f}")

        for ma in [20, 60]:
            ma_val = price_data.get(f"MA{ma}")
            if ma_val:
                if price < ma_val * 0.95:
                    alerts.append({"type": f"跌破MA{ma}", "level": "warning",
                        "message": f"价格跌破 MA{ma} ({ma_val:.2f}) 5%以上",
                        "timestamp": today, "data": {"price": price, f"MA{ma}": ma_val}})
                    print(f"    ⚠ 跌破 MA{ma}: {ma_val:.2f}")
                elif price > ma_val * 1.10:
                    alerts.append({"type": f"突破MA{ma}", "level": "info",
                        "message": f"价格突破 MA{ma} ({ma_val:.2f}) 10%以上",
                        "timestamp": today, "data": {"price": price, f"MA{ma}": ma_val}})
                    print(f"    ℹ 突破 MA{ma}: {ma_val:.2f}")

        pe = _get_current_pe(symbol)
        if pe is not None:
            print(f"    PE(TTM): {pe:.1f}")
            if pe >= ALERT_PE_HIGH:
                level = "warning" if pe < 80 else "danger"
                alerts.append({"type": "PE过高", "level": level,
                    "message": f"PE(TTM)={pe:.1f}，估值偏高",
                    "timestamp": today, "data": {"pe": pe}})
                print(f"    ⚠ PE 偏高: {pe:.1f}")

        wl[symbol]["last_price"] = price
        wl[symbol]["last_pe"] = pe
        wl[symbol]["last_check"] = today
        wl[symbol]["price_52w_high"] = high_52w
        wl[symbol]["price_52w_low"] = low_52w
        if alerts:
            wl[symbol]["alerts"] = (wl[symbol].get("alerts", []) + alerts)[-20:]
            all_alerts[symbol] = alerts

    save_watchlist(wl)
    total_alerts = sum(len(v) for v in all_alerts.values())
    print(f"\n{'='*50}")
    print(f"  检查完成: {len(wl)} 只关注, {len(all_alerts)} 只有告警, 共 {total_alerts} 条告警")
    print(f"{'='*50}\n")
    return all_alerts


def get_watchlist_summary() -> str:
    wl = load_watchlist()
    if not wl:
        return "关注列表为空。"

    lines = []
    lines.append(f"{'代码':<8} {'名称':<10} {'最新价':<10} {'PE':<8} {'52周高':<10} {'52周低':<10} {'关注日':<12} {'备注'}")
    lines.append("-" * 80)

    for sym, info in wl.items():
        price = info.get("last_price")
        pe = info.get("last_pe")
        h52 = info.get("price_52w_high")
        l52 = info.get("price_52w_low")
        p_s = f"{price:.2f}" if price is not None else "-"
        pe_s = f"{pe:.1f}" if pe is not None else "-"
        h_s = f"{h52:.2f}" if h52 is not None else "-"
        l_s = f"{l52:.2f}" if l52 is not None else "-"
        lines.append(f"{sym:<8} {info.get('name', sym):<10} {p_s:<10} {pe_s:<8} {h_s:<10} {l_s:<10} {info.get('added_date', '-'):<12} {info.get('notes', '')[:12]}")

    has_alert = any(info.get("alerts") for info in wl.values())
    if has_alert:
        lines.append("")
        lines.append("── 最近告警 ──")
        for sym, info in wl.items():
            alerts = info.get("alerts", [])
            if alerts:
                latest = alerts[-1]
                lines.append(f"  [{sym}] {latest['message']} ({latest['timestamp']})")

    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        alerts = check_watchlist()
        if not alerts:
            print("关注列表为空或未触发任何告警。")
        sys.exit(0)

    cmd = sys.argv[1].lower()

    if cmd == "add":
        if len(sys.argv) < 3:
            print("用法: python stock_tracker.py add <代码> [名称] [备注]")
            sys.exit(1)
        symbol = sys.argv[2].strip()
        name = sys.argv[3].strip() if len(sys.argv) > 3 else ""
        notes = sys.argv[4].strip() if len(sys.argv) > 4 else ""
        result = add_to_watchlist(symbol, name, notes)
        print(f"已添加关注: [{symbol}] {result['name']}")

    elif cmd == "remove":
        if len(sys.argv) < 3:
            print("用法: python stock_tracker.py remove <代码>")
            sys.exit(1)
        symbol = sys.argv[2].strip()
        if remove_from_watchlist(symbol):
            print(f"已移除关注: [{symbol}]")
        else:
            print(f"未找到 [{symbol}]")

    elif cmd == "list":
        print(get_watchlist_summary())

    elif cmd == "check":
        alerts = check_watchlist()
        if not alerts:
            print("未触发任何告警。")

    else:
        print(f"未知命令: {cmd}")
        print("可用命令: add, remove, list, check")
