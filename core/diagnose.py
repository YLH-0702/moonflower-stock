#!/usr/bin/env python3
"""选股诊断：逐关显示通过数量"""
import sys
sys.path.insert(0, ".")
from golden_screener import (
    get_all_stocks_basic, get_historical_roe, filter_st_stocks,
    get_price_data, get_deducted_profit_data, get_dividend_data,
    _find_column, _compute_industry_stats,
    ANNUAL_DATES, TTM_DATE, ROE_MIN, PE_DISCOUNT, PB_MAX,
    DEDUCTED_RATIO_MIN, CASHFLOW_RATIO_MIN,
)
import pandas as pd
import numpy as np

print("=" * 60)
print("选股诊断 — 逐关统计")
print("=" * 60)

# Step 1
df = get_all_stocks_basic()
code_col = _find_column(df, ["股票代码", "code"])
name_col = _find_column(df, ["股票简称", "name"])
eps_col = _find_column(df, ["每股收益", "EPS"])
bvps_col = _find_column(df, ["每股净资产", "BVPS"])
profit_col = _find_column(df, ["净利润", "net_profit"])
cf_col = _find_column(df, ["每股经营现金流", "cashflow", "经营现金流"])
industry_col = _find_column(df, ["所处行业", "industry"])
print(f"初始: {len(df)} 只")

# Step 2: ROE
df = get_historical_roe(df)
roe_years = [f"ROE_{yr}" for yr in [ANNUAL_DATES[0][:4], ANNUAL_DATES[1][:4], ANNUAL_DATES[2][:4]]]
roe_ttm = "ROE_TTM"

df_st = filter_st_stocks(df.copy())
print(f"ST过滤: {len(df)} -> {len(df_st)}")

for col in roe_years:
    if col in df_st.columns:
        mask = df_st[col].fillna(0) >= ROE_MIN
        print(f"  {col}>={ROE_MIN}%: {mask.sum()}/{len(df_st)}")
        df_st = df_st[mask]

if roe_ttm in df_st.columns:
    mask = df_st[roe_ttm].fillna(0) >= ROE_MIN
    print(f"  {roe_ttm}>={ROE_MIN}%: {mask.sum()}/{len(df_st)}")
    df_st = df_st[mask]

print(f"\nROE+ST过关: {len(df_st)} 只")

# Step 3: 价格
symbols = df_st[code_col].astype(str).tolist()
prices = get_price_data(symbols)
df_st["calc_price"] = df_st[code_col].astype(str).map(prices)
print(f"获取价格: {df_st['calc_price'].notna().sum()}/{len(df_st)}")

# PE/PB
if eps_col and "calc_price" in df_st.columns:
    df_st["calc_pe"] = np.where(df_st[eps_col].fillna(0) > 0,
                                 df_st["calc_price"] / df_st[eps_col], np.nan)
if bvps_col and "calc_price" in df_st.columns:
    df_st["calc_pb"] = np.where(df_st[bvps_col].fillna(0) > 0,
                                 df_st["calc_price"] / df_st[bvps_col], np.nan)

industry_stats = _compute_industry_stats(df_st)

# PE
if industry_col and "calc_pe" in df_st.columns:
    df_st["_ind_avg_pe"] = df_st[industry_col].map(
        lambda x: industry_stats.get(str(x), {}).get("avg_pe") if pd.notna(x) else None)
    mask_pe = df_st["calc_pe"].fillna(float("inf")) < df_st["_ind_avg_pe"].fillna(float("inf")) * PE_DISCOUNT
    print(f"PE<行业{PE_DISCOUNT:.0%}: {mask_pe.sum()}/{len(df_st)}")
    df_st = df_st[mask_pe]

# PB
if "calc_pb" in df_st.columns:
    if industry_col:
        df_st["_ind_avg_pb"] = df_st[industry_col].map(
            lambda x: industry_stats.get(str(x), {}).get("avg_pb") if pd.notna(x) else None)
        mask_pb = (df_st["calc_pb"].fillna(float("inf")) < PB_MAX) | \
                  (df_st["calc_pb"].fillna(float("inf")) < df_st["_ind_avg_pb"].fillna(float("inf")))
    else:
        mask_pb = df_st["calc_pb"].fillna(float("inf")) < PB_MAX
    print(f"PB<{PB_MAX}或行业: {mask_pb.sum()}/{len(df_st)}")
    df_st = df_st[mask_pb]

print(f"PE+PB过关: {len(df_st)} 只")

# 扣非 + 分红
if len(df_st) > 0:
    remaining = df_st[code_col].astype(str).tolist()
    deducted_data = get_deducted_profit_data(remaining)
    dividends = get_dividend_data(remaining)

    reasons = {}
    pass_count = 0
    for _, row in df_st.iterrows():
        sym = str(row[code_col])
        ok = True

        # 扣非
        if sym in deducted_data:
            net, ded = deducted_data[sym]
            ratio = ded / net if net > 0 else 0
            if ratio < DEDUCTED_RATIO_MIN:
                ok = False
                reasons[f"扣非比{ratio:.1%}"] = reasons.get(f"扣非不达标", 0) + 1

        # 分红/现金流
        if ok:
            has_div = sym in dividends and dividends[sym] > 0
            if not has_div:
                cf_val = row.get(cf_col) if cf_col else None
                if cf_val is None or pd.isna(cf_val) or cf_val <= 0:
                    ok = False
                    reasons["无股息且现金流<=0"] = reasons.get("无股息且现金流<=0", 0) + 1

        if ok:
            pass_count += 1

    print(f"扣非+分红过关: {pass_count}/{len(df_st)} 只")

    if reasons:
        print(f"淘汰原因:")
        for k, v in reasons.items():
            print(f"  {k}: {v} 只")

    if pass_count > 0:
        print(f"\n最终候选 {pass_count} 只:")
        for _, r in df_st.iterrows():
            if r.get("_status", "") != "淘汰":
                pe = round(r["calc_pe"], 1) if pd.notna(r.get("calc_pe")) else "-"
                pb = round(r["calc_pb"], 1) if pd.notna(r.get("calc_pb")) else "-"
                print(f"  {str(r[code_col]):<8} {str(r.get(name_col, '')):<10} PE={pe} PB={pb}")
else:
    print("PE+PB后无剩余")
