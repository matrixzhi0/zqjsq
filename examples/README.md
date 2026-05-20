# Demo Cases

本目录存放可复现的 demo 输入和标准答案。

## Cases

- `single_fixed_ytm`
  - 固定利率债，按 `ciop` 的 YTM 重算单券指标
- `single_zero_coupon_ytm`
  - 贴现/零息债，验证零息路径
- `single_local_gov_schedule`
  - 地方债显式现金流路径
- `portfolio_holdings_ytm`
  - 简易头寸串，按 YTM 聚合组合并做平行冲击
- `portfolio_positions_curve`
  - 头寸表 + 曲线，按曲线重估组合

## Files

- `curve_base.csv`
  - 曲线示例输入
- `positions_curve.csv`
  - 头寸表示例输入
- `demo_cases.json`
  - case manifest
- `golden/*.json`
  - 标准答案

## Refresh golden answers

```bash
py -3 scripts/generate_demo_answers.py --db-config config/db.toml
```

## Validate golden answers

```bash
py -3 scripts/generate_demo_answers.py --db-config config/db.toml --validate
```
