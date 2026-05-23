#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
止盈监控 — 每日运行入口
========================
用法：
    python run_example.py

这个脚本演示如何调用 check_profit_taking()，
你可以在此基础上接入飞书通知、GUI 界面等。

前置步骤：
    1. 安装依赖：pip install akshare pandas numpy
    2. 在下方 HOLDINGS 中填入你的真实持仓
    3. 每天收盘后（15:30 之后）运行本脚本
"""

from profit_taking import check_profit_taking

# ============================================================================
# 配置你的持仓（请替换为真实数据）
# ============================================================================

HOLDINGS = {
    # "股票代码": {
    #     "name":              "股票名称",
    #     "quantity":           当前持仓数量（股）,
    #     "initial_quantity":   初始买入数量（股）,
    #     "cost_price":         成本价（元）,
    #     "current_price":      当日收盘价（元）,
    #     "batch_taken_levels": 已触发的分批止盈级别列表,
    #     "current_pe":         当前 PE(TTM)，不知道可以填 None,
    # },
    #
    # 示例（请替换）：
    # "000001": {
    #     "name": "平安银行",
    #     "quantity": 1000,
    #     "initial_quantity": 1000,
    #     "cost_price": 12.50,
    #     "current_price": 18.20,
    #     "batch_taken_levels": [],
    #     "current_pe": 7.8,
    # },
    # "600519": {
    #     "name": "贵州茅台",
    #     "quantity": 100,
    #     "initial_quantity": 100,
    #     "cost_price": 1600.00,
    #     "current_price": 1850.00,
    #     "batch_taken_levels": [30],  # 之前已经触发了第一次分批止盈
    #     "current_pe": 28.5,
    # },
}

# ============================================================================
# 主流程
# ============================================================================

if __name__ == "__main__":
    if not HOLDINGS:
        print("请先在 HOLDINGS 字典中填入你的真实持仓数据！")
        print("格式参考脚本中的注释。")
        exit(0)

    print("=" * 60)
    print("止盈监控 — 每日检查")
    print(f"检查日期: {__import__('datetime').datetime.now().strftime('%Y-%m-%d')}")
    print(f"持仓数量: {len(HOLDINGS)} 只")
    print("=" * 60)

    results = check_profit_taking(HOLDINGS)

    # ---- 输出结果 ----
    if not results:
        print("\n✅ 所有持仓均未触发止盈条件，无需操作。")
    else:
        print("\n⚠️  止盈触发！以下是操作建议：\n")
        for i, r in enumerate(results, 1):
            print(f"{'─' * 50}")
            print(f"#{i} {r['symbol']} {r['name']}")
            print(f"  操作: {r['action']}")
            print(f"  卖出: {r['sell_quantity']} 股 ({r['sell_ratio']})")
            print(f"  剩余: {r['remaining']} 股")
            print(f"  触发规则: {', '.join(r['triggered_rules'])}")
            print(f"  执行时机: 次日开盘")
            for reason in r["reasons"]:
                print(f"    → {reason}")

            # 如果触发了分批止盈，提醒更新 batch_taken_levels
            if r.get("batch_taken_levels"):
                print(f"  ⚡ 分批止盈级别已更新: {r['batch_taken_levels']}")
                print(f"     请在下一次运行前，将持仓记录中的 batch_taken_levels 更新为此值。")

        print(f"\n{'═' * 50}")
        print(f"合计: {len(results)} 只股票需要操作")
        print(f"\n💡 提示: 请于次日开盘时执行上述卖出操作。")

    # ---- 接入飞书通知（占位） ----
    # 如果你需要飞书通知，取消下面的注释并配置 webhook URL：
    #
    # import requests
    # FEISHU_WEBHOOK = "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxx"
    #
    # if results:
    #     text = "止盈提醒:\n"
    #     for r in results:
    #         text += f"{r['symbol']} {r['name']}: {r['action']} {r['sell_quantity']}股\n"
    #     requests.post(FEISHU_WEBHOOK, json={
    #         "msg_type": "text",
    #         "content": {"text": text}
    #     })
