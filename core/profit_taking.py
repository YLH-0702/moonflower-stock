#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
动态止盈监控模块 — profit_taking.py
=====================================
每日收盘后运行，检查持仓股票是否触发以下止盈条件，输出卖出建议。

四条止盈规则：
  1. 移动止盈（Trailing Stop）
     当日收盘价从过去20个交易日的最高点回撤超过 8%，次日开盘全仓卖出。

  2. 估值止盈（PE Percentile）
     当前 PE（TTM）超过自身近 3 年 80% 分位数，且 PE 绝对值 > 30，
     次日开盘卖出当前持仓的一半。

  3. 分批止盈（Batch Profit-taking）
     - 持仓盈利 ≥ 30%：卖出初始仓位的 1/3
     - 持仓盈利 ≥ 50%：再卖出初始仓位的 1/3
     剩余仓位跟随规则 1（移动止盈）。
     注：卖出量基于「初始仓位」，不是当前剩余仓位。

  4. 均线止盈（MA Stop）
     当日收盘价跌破 60 日均线，次日开盘全仓卖出。

用法：
    from profit_taking import check_profit_taking

    holdings = {
        "000001": {
            "name": "平安银行",
            "quantity": 1000,            # 当前持仓数量（股）
            "initial_quantity": 1000,    # 初始买入数量（股）
            "cost_price": 15.50,         # 成本价（元）
            "current_price": 16.20,      # 当日收盘价（元）
            "batch_taken_levels": [],    # 已触发的分批止盈级别，如 [30] 或 [30, 50]
        },
    }

    results = check_profit_taking(holdings)

依赖：
    pip install akshare pandas numpy
"""

import akshare as ak
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any
import time
import warnings

warnings.filterwarnings("ignore")

# ============================================================================
# 配置常量
# ============================================================================

# 移动止盈参数
TRAILING_LOOKBACK = 20        # 回看天数（20个交易日）
TRAILING_DRAWDOWN = 0.08      # 回撤阈值 8%

# 估值止盈参数
PE_LOOKBACK_YEARS = 3         # PE 分位数回溯年数
PE_PERCENTILE = 0.80          # 分位数阈值 80%
PE_ABSOLUTE_MIN = 30          # PE 绝对值下限

# 分批止盈参数
BATCH_LEVEL_1 = 0.30          # 第一档盈利 30%
BATCH_LEVEL_2 = 0.50          # 第二档盈利 50%
BATCH_SELL_RATIO = 1 / 3      # 每次卖出初始仓位的 1/3

# 均线止盈参数
MA_PERIOD = 60                # 60 日均线

# akshare 调用间隔（秒），避免请求过快被限制
API_SLEEP = 1.0

# 数据获取最大重试次数
MAX_RETRIES = 3


# ============================================================================
# 数据获取层
# ============================================================================

def _fetch_kline(symbol: str, days: int = 250) -> pd.DataFrame:
    """
    获取股票日K线数据（前复权）。

    Args:
        symbol: 6 位股票代码，如 "000001"
        days:   需要拉取的天数（自然日），实际会略微放大以保证足够交易日

    Returns:
        DataFrame，至少包含列：日期、收盘、最高、最低
        如果获取失败，返回空 DataFrame
    """
    end_date = datetime.now().strftime("%Y%m%d")
    # 放大日期范围：自然日 ≈ 交易日 × 1.6
    start_date = (datetime.now() - timedelta(days=int(days * 1.8))).strftime("%Y%m%d")

    for attempt in range(MAX_RETRIES):
        try:
            df = ak.stock_zh_a_hist(
                symbol=symbol,
                period="daily",
                start_date=start_date,
                end_date=end_date,
                adjust="qfq",         # 前复权
            )
            if df is not None and len(df) > 0:
                # 统一列名（akshare 不同版本列名可能不同）
                col_map = {
                    "日期": "date",
                    "收盘": "close",
                    "最高": "high",
                    "最低": "low",
                    "开盘": "open",
                    "成交量": "volume",
                }
                df = df.rename(columns=col_map)
                # 确保 date 列为 datetime
                if "date" in df.columns:
                    df["date"] = pd.to_datetime(df["date"])
                    df = df.sort_values("date").reset_index(drop=True)
                return df
        except Exception as e:
            if attempt < MAX_RETRIES - 1:
                time.sleep(API_SLEEP * (attempt + 1))
            else:
                print(f"[警告] {symbol}: 日K线获取失败 ({e})")

    return pd.DataFrame()


def _fetch_pe_history(symbol: str) -> pd.Series:
    """
    获取股票近几年的 PE（TTM）历史序列。

    尝试以下途径（按优先级）：
      1. ak.stock_zh_valuation_baidu() — 百度估值数据
      2. ak.stock_a_pe_lg() — 乐咕乐股 PE 数据
      3. 从日K线中提取 PE 列（部分 akshare 版本含此列）

    Returns:
        pd.Series，index 为日期，values 为 PE 值。失败返回空 Series。
    """
    # ---- 途径 1：百度估值 ----
    for attempt in range(MAX_RETRIES):
        try:
            df = ak.stock_zh_valuation_baidu(
                symbol=symbol, indicator="市盈率"
            )
            if df is not None and len(df) > 0:
                # 列名可能为 ['date', 'pe'] 或 ['日期', '市盈率']
                if "date" in df.columns and "pe" in df.columns:
                    s = df.set_index("date")["pe"]
                elif "日期" in df.columns and "市盈率" in df.columns:
                    s = df.set_index("日期")["市盈率"]
                else:
                    s = pd.Series(dtype=float)
                s = pd.to_numeric(s, errors="coerce").dropna()
                if len(s) > 30:
                    return s.sort_index()
            break
        except Exception:
            if attempt < MAX_RETRIES - 1:
                time.sleep(API_SLEEP)
            else:
                break

    # ---- 途径 2：乐咕乐股 ----
    for attempt in range(MAX_RETRIES):
        try:
            df = ak.stock_a_lg_indicator(symbol=symbol)
            if df is not None and len(df) > 0:
                pe_cols = [c for c in df.columns if "pe" in c.lower() or "市盈" in c]
                date_cols = [c for c in df.columns if "date" in c.lower() or "日期" in c]
                if pe_cols and date_cols:
                    s = df.set_index(date_cols[0])[pe_cols[0]]
                    s = pd.to_numeric(s, errors="coerce").dropna()
                    if len(s) > 30:
                        return s.sort_index()
            break
        except Exception:
            if attempt < MAX_RETRIES - 1:
                time.sleep(API_SLEEP)
            else:
                break

    # ---- 途径 3：日K线中的 PE 列（兜底） ----
    try:
        df = _fetch_kline(symbol, days=750)
        pe_candidates = [
            c for c in df.columns if "pe" in c.lower() or "市盈" in c
        ]
        if pe_candidates and "date" in df.columns:
            s = df.set_index("date")[pe_candidates[0]]
            s = pd.to_numeric(s, errors="coerce").dropna()
            if len(s) > 30:
                return s.sort_index()
    except Exception:
        pass

    return pd.Series(dtype=float)


# ============================================================================
# 止盈规则实现
# ============================================================================

def _rule_trailing_stop(
    symbol: str,
    current_price: float,
    df_kline: pd.DataFrame,
) -> Tuple[bool, float, str]:
    """
    规则 1：移动止盈 — 从 20 日最高点回撤超过 8%。

    Args:
        symbol:        股票代码
        current_price: 当日收盘价
        df_kline:      K 线 DataFrame，需包含 high 列

    Returns:
        (是否触发, 回撤百分比, 诊断信息)
    """
    if df_kline.empty or "high" not in df_kline.columns:
        return False, 0.0, "[移动止盈] 数据不足，跳过检查"

    if len(df_kline) < TRAILING_LOOKBACK:
        return False, 0.0, f"[移动止盈] 仅 {len(df_kline)} 个交易日 < {TRAILING_LOOKBACK}，跳过"

    # 取最近 20 个交易日（不含当日）的最高价
    recent_high = df_kline["high"].iloc[-TRAILING_LOOKBACK:].max()
    if recent_high <= 0:
        return False, 0.0, "[移动止盈] 最高价异常，跳过"

    drawdown = (recent_high - current_price) / recent_high

    if drawdown >= TRAILING_DRAWDOWN:
        info = (
            f"[移动止盈] 触发！20日最高价={recent_high:.2f}，"
            f"当前收盘价={current_price:.2f}，回撤={drawdown:.2%} > {TRAILING_DRAWDOWN:.0%}"
        )
        return True, drawdown, info
    else:
        info = (
            f"[移动止盈] 未触发。20日最高价={recent_high:.2f}，"
            f"回撤={drawdown:.2%} < {TRAILING_DRAWDOWN:.0%}"
        )
        return False, drawdown, info


def _rule_pe_stop(
    symbol: str,
    current_pe: Optional[float],
    pe_history: pd.Series,
) -> Tuple[bool, Optional[float], str]:
    """
    规则 2：估值止盈 — PE 超过近 3 年 80% 分位数且 PE > 30。

    Args:
        symbol:      股票代码
        current_pe:  当前 PE（TTM），None 表示未知
        pe_history:  PE 历史序列，index=日期

    Returns:
        (是否触发, PE分位数边界值, 诊断信息)
    """
    if current_pe is None:
        return False, None, "[估值止盈] 当前 PE 未知，跳过检查"

    if current_pe <= PE_ABSOLUTE_MIN:
        info = f"[估值止盈] PE={current_pe:.2f} ≤ {PE_ABSOLUTE_MIN}，不触发"
        return False, None, info

    if pe_history.empty or len(pe_history) < 30:
        return False, None, f"[估值止盈] PE 历史数据不足 ({len(pe_history)} 条)，跳过检查"

    # 取近 3 年的 PE 数据
    cutoff_date = datetime.now() - timedelta(days=PE_LOOKBACK_YEARS * 365)
    recent_pe = pe_history[pe_history.index >= cutoff_date]
    if len(recent_pe) < 20:
        return False, None, f"[估值止盈] 近 {PE_LOOKBACK_YEARS} 年仅 {len(recent_pe)} 条 PE 记录，跳过"

    percentile_80 = recent_pe.quantile(PE_PERCENTILE)

    if current_pe > percentile_80:
        info = (
            f"[估值止盈] 触发！当前PE={current_pe:.2f} > "
            f"近{PE_LOOKBACK_YEARS}年{PE_PERCENTILE:.0%}分位={percentile_80:.2f}，"
            f"且 PE > {PE_ABSOLUTE_MIN}"
        )
        return True, percentile_80, info
    else:
        info = (
            f"[估值止盈] 未触发。PE={current_pe:.2f}，"
            f"{PE_PERCENTILE:.0%}分位={percentile_80:.2f}"
        )
        return False, percentile_80, info


def _rule_batch_profit(
    initial_quantity: int,
    current_quantity: int,
    cost_price: float,
    current_price: float,
    batch_taken_levels: List[int],
) -> Tuple[int, List[int], str]:
    """
    规则 3：分批止盈。

    Args:
        initial_quantity:    初始买入数量
        current_quantity:    当前持仓数量
        cost_price:          成本价
        current_price:       当日收盘价
        batch_taken_levels:  已触发的分批止盈级别列表，如 [30]

    Returns:
        (建议卖出数量, 更新后的已触发级别列表, 诊断信息)
    """
    if current_quantity <= 0:
        return 0, batch_taken_levels, "[分批止盈] 当前持仓为 0，跳过"

    profit_rate = (current_price - cost_price) / cost_price
    sell_qty = 0
    triggered = []
    new_levels = list(batch_taken_levels)

    # 检查第一档：盈利 ≥ 30%
    if profit_rate >= BATCH_LEVEL_1 and 30 not in new_levels:
        qty = int(initial_quantity * BATCH_SELL_RATIO)
        # 不能卖出超过当前持仓
        qty = min(qty, current_quantity)
        if qty > 0:
            sell_qty += qty
            triggered.append(30)
            new_levels.append(30)

    # 检查第二档：盈利 ≥ 50%
    if profit_rate >= BATCH_LEVEL_2 and 50 not in new_levels:
        qty = int(initial_quantity * BATCH_SELL_RATIO)
        qty = min(qty, current_quantity - sell_qty)
        if qty > 0:
            sell_qty += qty
            triggered.append(50)
            new_levels.append(50)

    if triggered:
        info = (
            f"[分批止盈] 触发！盈利={profit_rate:.2%}，"
            f"触发级别={triggered}，建议卖出={sell_qty}股"
        )
    else:
        info = (
            f"[分批止盈] 未触发。盈利={profit_rate:.2%}，"
            f"已触发级别={batch_taken_levels}"
        )

    return sell_qty, new_levels, info


def _rule_ma_stop(
    symbol: str,
    current_price: float,
    df_kline: pd.DataFrame,
) -> Tuple[bool, float, str]:
    """
    规则 4：均线止盈 — 收盘价跌破 60 日均线。

    Args:
        symbol:        股票代码
        current_price: 当日收盘价
        df_kline:      K 线 DataFrame，需包含 close 列

    Returns:
        (是否触发, 60日均线值, 诊断信息)
    """
    if df_kline.empty or "close" not in df_kline.columns:
        return False, 0.0, "[均线止盈] 数据不足，跳过检查"

    if len(df_kline) < MA_PERIOD:
        return False, 0.0, f"[均线止盈] 仅 {len(df_kline)} 个交易日 < {MA_PERIOD}，跳过"

    # 取最近 60 个交易日的收盘价（不含当日），计算均值
    ma60 = df_kline["close"].iloc[-MA_PERIOD:].mean()

    if current_price < ma60:
        info = (
            f"[均线止盈] 触发！收盘价={current_price:.2f} < "
            f"60日均线={ma60:.2f}"
        )
        return True, ma60, info
    else:
        info = (
            f"[均线止盈] 未触发。收盘价={current_price:.2f}，"
            f"60日均线={ma60:.2f}"
        )
        return False, ma60, info


# ============================================================================
# 综合决策引擎
# ============================================================================

def _resolve_sell_quantity(
    triggered_rules: List[Dict[str, Any]],
    current_quantity: int,
) -> int:
    """
    合并多条规则的卖出量。

    规则：
      - 全仓卖出型（移动止盈、均线止盈）→ 卖出量 = 当前持仓
      - 减仓型（估值止盈 → 卖一半；分批止盈 → 固定数量）
      - 最终卖出量取 max(各规则建议卖出量)，且不超过当前持仓

    Args:
        triggered_rules: 已触发的规则列表，每项含 "sell_qty" 字段
        current_quantity: 当前持仓数量

    Returns:
        最终建议卖出数量
    """
    sell_qty = 0
    for rule in triggered_rules:
        sell_qty = max(sell_qty, rule.get("sell_qty", 0))
    return min(sell_qty, current_quantity)


def check_profit_taking(
    holding_dict: Dict[str, Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    每日收盘后运行，检查所有持仓是否触发止盈条件。

    Args:
        holding_dict: 持仓字典，格式如下：
            {
                "000001": {
                    "name": "平安银行",                # str，股票名称
                    "quantity": 1000,                  # int，当前持仓数量
                    "initial_quantity": 1000,          # int，初始买入数量
                    "cost_price": 15.50,               # float，成本价
                    "current_price": 16.20,            # float，当日收盘价
                    "batch_taken_levels": [],          # List[int]，已触发的分批止盈级别
                    "current_pe": None,                # Optional[float]，当前 PE(TTM)，None 表示未知
                },
            }

    Returns:
        卖出建议列表，每项包含：
        [
            {
                "symbol": "000001",
                "name": "平安银行",
                "action": "卖出",           # "卖出" 或 "减仓"
                "sell_quantity": 500,       # 建议卖出数量（股）
                "remaining": 500,           # 剩余持仓（股）
                "sell_ratio": "50.0%",      # 卖出比例（相对于当前持仓）
                "reasons": [               # 触发的规则明细
                    "移动止盈: 回撤 10.2% > 8%",
                ],
                "details": {               # 详细诊断信息
                    "trailing": { ... },
                    "pe_stop": { ... },
                    "batch": { ... },
                    "ma_stop": { ... },
                },
            },
        ]
        如果没有任何触发，返回空列表。
    """
    results: List[Dict[str, Any]] = []

    for symbol, holding in holding_dict.items():
        print(f"\n{'='*60}")
        print(f"检查 {symbol} {holding.get('name', '')} ...")

        # ---- 提取持仓信息 ----
        name = holding.get("name", symbol)
        current_quantity = int(holding.get("quantity", 0))
        initial_quantity = int(holding.get("initial_quantity", current_quantity))
        cost_price = float(holding.get("cost_price", 0))
        current_price = float(holding.get("current_price", 0))
        batch_taken_levels = list(holding.get("batch_taken_levels", []))
        current_pe = holding.get("current_pe", None)

        if current_quantity <= 0:
            print(f"  → 持仓为 0，跳过")
            continue
        if current_price <= 0 or cost_price <= 0:
            print(f"  → 价格数据异常，跳过")
            continue

        # ---- 获取历史数据 ----
        # K 线（用于规则 1 和 4）：至少需要 max(20, 60)=60 个交易日
        df_kline = _fetch_kline(symbol, days=120)
        if not df_kline.empty:
            print(f"  K线数据: {len(df_kline)} 条")
        else:
            print(f"  K线数据: 获取失败，规则1/4将跳过")

        # PE 历史（用于规则 2）：只在当前 PE 已知时才获取
        pe_history = pd.Series(dtype=float)
        if current_pe is not None:
            pe_history = _fetch_pe_history(symbol)
            if not pe_history.empty:
                print(f"  PE历史: {len(pe_history)} 条")
            else:
                print(f"  PE历史: 获取失败，估值止盈将跳过")

        # 避免请求过快
        time.sleep(API_SLEEP)

        # ---- 规则检查 ----
        triggered_rules: List[Dict[str, Any]] = []
        details: Dict[str, Any] = {}

        # 规则 1：移动止盈
        triggered, drawdown, info = _rule_trailing_stop(symbol, current_price, df_kline)
        print(f"  {info}")
        details["trailing"] = {
            "triggered": triggered,
            "drawdown": round(drawdown, 4),
            "info": info,
        }
        if triggered:
            triggered_rules.append({
                "name": "移动止盈",
                "sell_qty": current_quantity,
                "info": info,
            })

        # 规则 2：估值止盈
        triggered, pe_boundary, info = _rule_pe_stop(symbol, current_pe, pe_history)
        print(f"  {info}")
        details["pe_stop"] = {
            "triggered": triggered,
            "pe_boundary": pe_boundary,
            "current_pe": current_pe,
            "info": info,
        }
        if triggered:
            triggered_rules.append({
                "name": "估值止盈",
                "sell_qty": current_quantity // 2,
                "info": info,
            })

        # 规则 3：分批止盈
        sell_qty, new_levels, info = _rule_batch_profit(
            initial_quantity, current_quantity, cost_price, current_price,
            batch_taken_levels,
        )
        print(f"  {info}")
        details["batch"] = {
            "triggered": sell_qty > 0,
            "sell_qty": sell_qty,
            "new_levels": new_levels,
            "info": info,
        }
        if sell_qty > 0:
            triggered_rules.append({
                "name": "分批止盈",
                "sell_qty": sell_qty,
                "info": info,
            })

        # 规则 4：均线止盈
        triggered, ma60_val, info = _rule_ma_stop(symbol, current_price, df_kline)
        print(f"  {info}")
        details["ma_stop"] = {
            "triggered": triggered,
            "ma60": round(ma60_val, 2),
            "info": info,
        }
        if triggered:
            triggered_rules.append({
                "name": "均线止盈",
                "sell_qty": current_quantity,
                "info": info,
            })

        # ---- 综合决策 ----
        if not triggered_rules:
            print(f"  → 未触发任何止盈条件")
            continue

        final_sell_qty = _resolve_sell_quantity(triggered_rules, current_quantity)
        remaining_qty = current_quantity - final_sell_qty
        sell_ratio = final_sell_qty / current_quantity if current_quantity > 0 else 0

        action = "卖出" if final_sell_qty >= current_quantity else "减仓"

        result = {
            "symbol": symbol,
            "name": name,
            "action": action,
            "sell_quantity": final_sell_qty,
            "remaining": remaining_qty,
            "sell_ratio": f"{sell_ratio:.1%}",
            "reasons": [r["info"] for r in triggered_rules],
            "triggered_rules": [r["name"] for r in triggered_rules],
            "details": details,
            # 回传更新后的分批止盈级别，方便调用方更新持仓记录
            "batch_taken_levels": new_levels,
        }
        results.append(result)

        print(f"  → 建议{action} {final_sell_qty} 股（{sell_ratio:.1%}），"
              f"剩余 {remaining_qty} 股")
        print(f"  → 触发规则: {[r['name'] for r in triggered_rules]}")

    # ---- 汇总 ----
    print(f"\n{'='*60}")
    if results:
        total_sell = sum(r["sell_quantity"] for r in results)
        print(f"止盈检查完成：{len(results)} 只股票触发止盈，共建议卖出 {total_sell} 股")
    else:
        print("止盈检查完成：无触发")
    print(f"  价格数据: 最新交易日收盘价 (通过东方财富日K线)")
    print(f"{'='*60}")

    return results


# ============================================================================
# 自检入口
# ============================================================================

if __name__ == "__main__":
    print("=" * 60)
    print("止盈监控模块 — 自检")
    print("=" * 60)
    print("依赖: akshare, pandas, numpy")
    print("请确保已安装: pip install akshare pandas numpy")
    print()

    try:
        import akshare
        print(f"akshare 版本: {akshare.__version__}")
    except Exception as e:
        print(f"akshare 导入失败: {e}")
        print("请运行: pip install akshare")
        exit(1)

    print("\n模块加载成功，可以导入使用：")
    print("  from profit_taking import check_profit_taking")
