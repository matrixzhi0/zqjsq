# China Bond Calculator Migration Guide

## 1. 文档目标

本文档面向后续代码移植和生产化接入，覆盖以下内容：

1. 债券计算器体系下各模块、类、函数、关键数据结构的职责说明
2. 数据库依赖表、字段定义、字段用途、必需/可选程度
3. SQL 库账号密码的配置文件管理方式
4. 当前实现边界、迁移时必须补充的事项、推荐的落地顺序

本文档基于当前代码目录：

- `src/china_bond_calculator`
- `scripts`
- `tests`

## 2. 系统总览

当前系统分成 6 个层次：

1. **约定层**
   - 定义中国市场债券口径，例如 `PBOC_YTM`、`CFETS_CNBD`
2. **曲线层**
   - 维护零息曲线、插值、平行估值利差
3. **条款/主数据层**
   - 从 SQL 装载债券条款、估值参考、可选的真实现金流表
4. **单券定价层**
   - 支持 `YTM -> 价格/久期/DV01/凸性`
   - 支持 `曲线 -> 价格 -> 隐含 YTM/久期/DV01/凸性`
5. **组合层**
   - 把多只券的单券结果汇总为组合结果
6. **CLI / 脚本层**
   - 提供 demo、回测、数据清洗、现金流落库等工具

## 3. 目录说明

### 3.1 运行时主模块

- `src/china_bond_calculator/conventions.py`
- `src/china_bond_calculator/curve.py`
- `src/china_bond_calculator/models.py`
- `src/china_bond_calculator/data.py`
- `src/china_bond_calculator/pricer.py`
- `src/china_bond_calculator/portfolio.py`
- `src/china_bond_calculator/demo.py`

### 3.2 数据/回测脚本

- `scripts/backtest_calculator.py`
- `scripts/backtest_loaded_cashflow_bonds.py`
- `scripts/load_wind_local_gov_cashflows.py`
- `scripts/export_missing_wind_cashflow_targets.py`

### 3.3 测试

- `tests/test_pricer.py`
- `tests/test_portfolio.py`
- `tests/test_db_integration.py`

## 4. 数据结构说明

### 4.1 `models.py`

#### `RateType`

债券利率类型枚举：

- `fixed`
- `zero`
- `floating`

当前生产主线支持 `fixed` 和 `zero`，`floating` 仅保留数据结构入口，尚未完整实现。

#### `CouponDayCount`

票息计息日计数基准：

- `actual_actual`
- `actual_365`
- `30_360`

当前主线主要使用 `ACT/ACT`。

#### `BusinessDayAdjustment`

支付日顺延规则：

- `unadjusted`
- `following`
- `modified_following`
- `preceding`

#### `CalendarName`

工作日日历枚举：

- `china_ib`
- `none`

#### `PaymentDateMode`

支付日口径枚举：

- `contract`
  - 合同日，不顺延
- `expected`
  - 预测口径，按规则顺延
- `realized`
  - 回测口径，允许注入实际支付日 override

#### `ExplicitCashflow`

显式现金流结构，用于分期还本/提前偿还等不能按普通 bullet 处理的债券。

字段：

- `payment_date`
- `amount`
- `interest_amount`
- `principal_amount`
- `contract_date`

用途：

- 给地方政府债的真实现金流估值
- 后续也可用于分期还本金融债、资产支持证券等

#### `BondTerms`

单券条款对象，是整个系统的核心输入。

关键字段：

- 识别字段：`code`、`name`、`issue_code`
- 日期字段：`issue_date`、`maturity_date`、`first_coupon_date`、`last_coupon_date`
- 利率字段：`coupon_rate`、`coupon_frequency`、`rate_type`
- 结算/计息字段：`settlement_lag`、`day_count`、`business_day_adjustment`、`calendar`
- 市场字段：`currency`、`market`、`issuer_name`、`bond_type`
- 支付日字段：`payment_date_mode`、`payment_date_overrides`
- 结构化现金流字段：`explicit_cashflows`
- 其他：`face_amount`、`original_tenor_years`、`source_table`、`metadata`

属性：

- `is_zero_coupon`
  - 判断是否按贴现/零息处理

#### `PricingResult`

单券定价输出。

字段：

- `clean_price`
- `dirty_price`
- `accrued_interest`
- `ytm`
- `modified_duration`
- `dv01`
- `convexity`

#### `BondPosition`

组合层头寸对象。

字段：

- `terms`
- `face_amount`
- `base_ytm`
- `position_id`
- `metadata`

说明：

- `base_ytm` 在 `price_positions_from_ytm()` 路径使用
- `price_positions_from_curve()` 路径中不使用 `base_ytm`

#### `PositionPricingResult`

组合中单个头寸的估值输出。

除了单券价格指标外，还包含按头寸面值换算后的：

- `clean_value`
- `dirty_value`
- `accrued_value`
- `dv01_value`
- `convexity_value`

#### `PortfolioPricingResult`

组合汇总结果。

字段：

- `total_face_amount`
- `total_clean_value`
- `total_dirty_value`
- `total_accrued_value`
- `total_dv01`
- `total_convexity_value`
- `weighted_modified_duration`
- `weighted_convexity`

#### `YieldScenario`

YTM 冲击场景对象，当前用于 YTM 模式组合情景分析。

字段：

- `parallel_shift_bp`
- `issuer_shifts_bp`
- `code_shifts_bp`
- `bond_type_shifts_bp`

函数：

- `shift_bp_for(position)`
  - 根据 code / issuer / bond_type 汇总该头寸的收益率冲击

#### `PortfolioScenarioResult`

场景前后组合结果及 PnL。

## 5. 约定层函数说明

### 5.1 `conventions.py`

#### `MarketConvention`

市场/口径枚举：

- `PBOC_YTM`
- `CFETS_CNBD`

#### `DayCountConvention`

约定层日计数枚举：

- `PBOC_ACTUAL_ACTUAL`
- `ISDA_ACTUAL_ACTUAL`

#### `CompoundingConvention`

复利口径枚举：

- `PERIODIC`
- `ANNUAL`
- `CONTINUOUS`

#### `ChinaBondConvention`

约定对象，字段：

- `name`
- `day_count`
- `risk_bump_bp`
- `clean_price_quote`
- `yield_compounding`
- `notes`

#### 预定义对象

- `PBOC_YTM`
  - 人行到期收益率互算口径
- `CFETS_CNBD`
  - CFETS/中债估值输出口径，风险指标默认 1bp bump

## 6. 曲线层函数说明

### 6.1 `curve.py`

#### `CurveNode`

零息曲线节点：

- `tenor_years`
- `zero_rate`

#### `InterpolationMethod`

支持：

- `linear`
- `hermite`

#### `ZeroCurve.__init__(nodes, interpolation, compounding, spread_curve, valuation_spread)`

用途：

- 构建基础零息曲线
- 可叠加一条 `spread_curve`
- 可叠加一个平行 `valuation_spread`

输入说明：

- `nodes`
  - 至少 2 个节点
- `interpolation`
  - `linear` 或 `hermite`
- `compounding`
  - 当前主要使用年复利
- `spread_curve`
  - 可选的点差曲线
- `valuation_spread`
  - 平行点差，以小数表示，如 `0.0015 = 15bp`

#### `ZeroCurve.nodes`

用途：

- 导出当前曲线节点
- 用于复制曲线、叠加 spread

#### `ZeroCurve.with_valuation_spread(valuation_spread)`

用途：

- 在当前曲线基础上再叠加一个平行利差
- 当前头寸表里的 `valuation_spread_bp` 就走这个接口

#### `ZeroCurve.zero_rate(tenor_years)`

用途：

- 给定年限，返回该年限的零息利率

逻辑：

- 曲线外侧使用端点平坦外推
- 曲线内部使用线性或 Hermite 插值
- 最后叠加 `spread_curve` 和 `valuation_spread`

#### `ZeroCurve.discount_factor(tenor_years)`

用途：

- 计算贴现因子

说明：

- 连续复利：`exp(-r*t)`
- 年复利：`(1+r)^(-t)`

#### `ZeroCurve._linear_interpolate(index, tenor_years)`

内部函数，线性插值。

#### `ZeroCurve._build_slopes()`

内部函数，Hermite 插值斜率构造。

#### `ZeroCurve._hermite_interpolate(index, tenor_years)`

内部函数，Hermite 插值计算。

## 7. 数据加载层函数说明

### 7.1 `data.py`

#### `DatabaseConfig.from_env()`

作用：

- 从环境变量读取数据库配置

依赖环境变量：

- `BOND_DB_HOST`
- `BOND_DB_USER`
- `BOND_DB_PASSWORD`
- `BOND_DB_NAME`

#### `DatabaseConfig.from_toml(path)`

作用：

- 从 TOML 文件读取数据库配置

推荐文件：

- `config/db.toml`

#### `DatabaseConfig.from_env_or_file(path=None)`

作用：

- 优先读环境变量
- 环境变量不完整时，回退到 `BOND_DB_CONFIG` 或 `config/db.toml`

迁移建议：

- 所有 CLI / 脚本都应走这个入口

#### `FeatureSnapshot`

来自 `ibh_fct_bond_daily_features` 的券日快照。

#### `PrimaryIssueSnapshot`

来自 `wind_bond_issue_primary` 的发行条款候选。

#### `CiopSnapshot`

来自 `ciop` 的估值快照。

属性：

- `yield_decimal`
  - 把 `yield_pct` 转成小数

#### `BondSample`

把 feature、ciop、terms、primary issue 整合在一起的单券样本对象。

#### `ExplicitCashflowSchedule`

从 `wind_local_gov_bond_cashflow` 聚合得到的显式现金流表。

字段：

- `code`
- `interest_frequency`
- `cashflows`
- `source_table`

#### `to_ql_date(value)`

把 Python `date` 转成 QuantLib `Date`。

#### `BondDataRepository.__init__(config)`

作用：

- 初始化数据库配置
- 初始化 `ChinaBondPricer`
- 初始化显式现金流缓存

#### `BondDataRepository._connect()`

作用：

- 打开 MySQL 连接

#### `fetch_feature_snapshot(code, trade_date=None)`

作用：

- 从 `ibh_fct_bond_daily_features` 读取券日快照

返回：

- `FeatureSnapshot`

#### `fetch_ciop_snapshot(code, trade_date=None)`

作用：

- 从 `ciop` 读取估值参考

返回：

- `CiopSnapshot`

#### `pick_joined_sample(code=None, trade_date=None)`

作用：

- 如果指定 `code`，读取该券的 feature + ciop
- 如果不指定，自动挑最近可用样本

#### `build_sample(code=None, trade_date=None)`

作用：

- 构造完整 `BondSample`

内部流程：

1. 取 feature + ciop
2. 推断/匹配到期日
3. 匹配发行主表
4. 推断利率类型
5. 挂载显式现金流表
6. 构造 `BondTerms`

#### `build_positions(holdings, trade_date)`

作用：

- 把 `{code: face_amount}` 转成组合头寸列表

#### `build_positions_from_rows(rows, trade_date)`

作用：

- 把头寸表行转成组合头寸列表

当前支持的行字段：

- `code`
- `face_amount`
- `position_id` 可选
- `valuation_spread_bp` 可选

#### `build_terms_from_snapshots(feature, ciop, primary_issue=None, inferred_maturity_date=None, inferred_original_tenor_years=None)`

作用：

- 统一构造 `BondTerms`
- 这是目前主线最重要的条款构造入口

说明：

- 如果存在显式现金流表，会优先挂到 `terms.explicit_cashflows`
- 如果显式现金流表里带 `interest_frequency`，优先使用它

#### `preload_explicit_cashflow_schedules()`

作用：

- 一次性加载 `wind_local_gov_bond_cashflow` 全表到内存缓存
- 适用于大规模回测

#### `lookup_explicit_cashflow_schedule(code)`

作用：

- 按券代码加载单只债的显式现金流表
- 适用于普通在线定价

#### `infer_rate_type(feature, primary_issue)`

作用：

- 判断是固定利率、贴现/零息还是其他类型

当前规则：

- 名称或条款含“贴现/零息”则视为 `zero`
- 票息为 0 也视为 `zero`
- 其余默认 `fixed`

#### `infer_coupon_frequency(feature, ciop, maturity_date, preferred_frequency=None)`

作用：

- 在 `{1,2,4}` 等候选频率中，选出使价格最接近 `ciop.net_price` 的频率

用途：

- 主数据不完整时的兜底推断

#### `lookup_primary_issue(feature, inferred_maturity_date, inferred_original_tenor_years)`

作用：

- 在 `wind_bond_issue_primary` 中匹配最合理的发行条款

匹配步骤：

1. 精确代码
2. 同根代码
3. 起息日/到期日窗口

#### `infer_maturity_date(feature)`

作用：

- 当条款表缺失时，根据 `issue_date + remaining_term_years` 推断到期日

逻辑：

- 优先 snap 到标准期限
- 否则直接按剩余年限换算日期

#### `_score_primary_candidate(...)`

内部函数，给主表候选打分。

#### `_fetch_primary_issue_rows(where_clause, params)`

内部函数，从 `wind_bond_issue_primary` 拉候选条款行。

#### `_select_primary_candidate(rows, feature, inferred_maturity_date, inferred_original_tenor_years, max_match_score)`

内部函数，从候选集里选出最优条款。

#### `_build_primary_issue_snapshot(row, feature, inferred_maturity_date, inferred_original_tenor_years)`

内部函数，把 SQL 行转成 `PrimaryIssueSnapshot`。

#### `_extract_code_root(code)`

内部函数，取 6 位代码根。

#### `_normalize_bond_name(name)`

内部函数，统一债券简称用于匹配。

#### `_name_penalty(left, right)`

内部函数，债券简称匹配惩罚项。

#### `_contains_token(value, tokens)`

内部函数，关键词判断。

#### `_snap_standard_tenor(original_term_years)`

内部函数，期限 snap 到常见标准期限。

#### `_add_standard_tenor(start, tenor_years)`

内部函数，用 QuantLib 日期运算加上标准期限。

## 8. 单券定价层函数说明

### 8.1 `pricer.py`

#### `Cashflow`

内部现金流对象：

- `contract_date`
- `payment_date`
- `amount`

#### `to_ql_date(value)` / `to_py_date(value)`

Python 日期和 QuantLib 日期互转。

#### `ChinaBondPricer.settlement_date(terms, trade_date)`

作用：

- 按 `settlement_lag` 计算交割日

注意：

- 在回测对 `ciop` 时，通常直接用估值日而不是 `T+1`

#### `build_schedule(terms)`

作用：

- 构造合同计息日历

适用：

- 固息/零息普通债

#### `build_payment_schedule(terms)`

作用：

- 在合同日历基础上，生成实际支付日历

说明：

- `expected` 模式会做规则顺延
- `realized` 模式可叠加 override

#### `accrued_interest(terms, settlement_date, convention)`

作用：

- 计算应计利息

逻辑：

- 有显式现金流表时，按显式现金流的相邻支付日推算
- 零息债走贴现应计
- 其余按合同计息日历

#### `price_from_ytm(terms, ytm, settlement_date, convention)`

作用：

- 给定 YTM，计算净价、全价、应计、久期、DV01、凸性

#### `clean_price_from_ytm(terms, ytm, settlement_date, convention)`

作用：

- 给定 YTM，直接算净价

#### `ytm_from_clean_price(terms, clean_price, settlement_date, convention, lower_bound, upper_bound, tolerance, max_iter)`

作用：

- 给定净价，反推出 YTM

实现：

- 二分法

#### `price_from_curve(terms, settlement_date, curve, convention)`

作用：

- 给定曲线，先按现金流贴现算价格，再反推隐含 YTM 和风险指标

说明：

- 当前是单条折现曲线 + 可选平行估值利差
- 不是多曲线 bootstrapping 模式

#### `modified_duration_from_ytm(terms, ytm, settlement_date, convention)`

作用：

- 数值法修正久期

定义：

- 对脏价做 1bp 中心差分

#### `convexity_from_ytm(terms, ytm, settlement_date, convention)`

作用：

- 数值法凸性

#### `_dirty_price_from_ytm(terms, ytm, settlement_date, convention)`

内部函数，给定 YTM 计算全价。

分支：

- 显式现金流表
- 零息债
- 普通固息债

#### `_zero_coupon_dirty_price_from_ytm(terms, ytm, settlement_date, convention)`

内部函数，零息债全价。

#### `_remaining_cashflows(terms, settlement_date)`

内部函数，只返回估值日之后的未来现金流。

这是“是否已经到期/剩余期限如何处理”的核心函数之一。

#### `_coupon_bracket(terms, settlement_date)`

内部函数，返回当前估值日所在计息区间的 `[上一付息日, 下一付息日]`。

#### `_coupon_amount(terms)`

内部函数，单期票息金额。

#### `_zero_coupon_accrued_interest(terms, settlement_date)`

内部函数，贴现债应计。

#### `_payment_date_for_contract_date(terms, contract_date)`

内部函数，合同日映射到支付日。

#### `_explicit_schedule_dirty_price_from_ytm(terms, ytm, settlement_date)`

内部函数，显式现金流债的 YTM 定价。

说明：

- 这是地方债提前偿还/分期还本进入主线后的关键函数

#### `_explicit_schedule_accrued_interest(terms, settlement_date)`

内部函数，显式现金流债的应计利息。

#### `_explicit_cashflow_bracket(terms, settlement_date)`

内部函数，显式现金流模式下找当前期区间。

#### `_adjust_business_day(value, terms)`

内部函数，按工作日规则顺延。

#### `_ql_calendar(name)`

内部函数，返回 QuantLib 日历对象。

#### `_year_fraction(start, end, day_count)`

内部函数，当前主要走 Actual/Actual。

#### `_actual_actual_isda(start, end)`

内部函数，按逐年分段方式计算年化因子。

#### `_is_leap_year(year)`

内部函数，闰年判断。

## 9. 组合层函数说明

### 9.1 `portfolio.py`

#### `PortfolioPricer.__init__(bond_pricer=None)`

作用：

- 注入或创建单券定价器

#### `price_positions_from_ytm(positions, settlement_date, convention)`

作用：

- 用头寸表里已有的 `base_ytm` 估值组合

#### `price_positions_from_curve(positions, settlement_date, curve, convention)`

作用：

- 用给定曲线重估组合

当前实现：

- 组合所有头寸共用一条基准曲线
- 每个头寸可通过 `metadata["valuation_spread_bp"]` 再叠一个平行利差

当前还**没有**：

- 自动按券种/评级/期限选择不同曲线
- 多条曲线映射
- spread curve 分段映射

#### `_position_result(position, index, pricing)`

内部函数，把单券估值结果换算成头寸金额结果。

#### `_aggregate_positions(priced_positions, settlement_date, convention)`

内部函数，汇总组合总值、总 DV01、加权久期等。

#### `apply_yield_scenario(positions, settlement_date, scenario, convention)`

作用：

- 对已有 YTM 头寸做收益率冲击情景分析

说明：

- 当前是 YTM 模式场景，不是曲线场景

## 10. CLI / Demo 函数说明

### 10.1 `demo.py`

#### `parse_date(value)`

字符串转 `date`。

#### `parse_curve_nodes(raw)`

把 `0.5:0.015,1:0.016` 形式的字符串转成曲线节点列表。

#### `parse_holdings(raw)`

把 `809239.IB:1000000,809236.IB:500000` 转成 `{code: face_amount}`。

#### `load_curve_nodes_from_file(path)`

从 CSV 读取曲线。

当前要求字段：

- `tenor_years`
- `zero_rate`

#### `load_position_rows_from_file(path)`

从 CSV 读取头寸表。

当前支持字段：

- `code`
- `face_amount`
- `position_id`
- `valuation_spread_bp`

#### `build_curve(args)`

根据 `--curve` 或 `--curve-file` 构造 `ZeroCurve`。

#### `position_payload(portfolio_result)`

把组合中的逐券输出整理成 JSON 友好格式。

#### `main()`

CLI 主入口。

当前支持三种用法：

1. 单券估值
2. `--holdings` 简易组合
3. `--positions-file` + `--curve-file` 的头寸表 + 曲线估值

## 11. 数据库表和字段定义

本节只写当前代码真正用到的表和字段，不覆盖整个 schema 的所有字段。

### 11.1 运行时强依赖表

#### `ibh_fct_bond_daily_features`

用途：

- 单券券日主特征表
- 是运行时最重要的债券主表

当前代码读取字段：

| 字段 | 必需 | 含义 | 用途 |
|---|---|---|---|
| `windcode` | 是 | 债券代码 | 主键/关联 key |
| `trade_date` | 是 | 券日 | feature 与 ciop 对齐 |
| `coupon_rate_pct` | 是 | 票面利率(%) | 定价、零息识别 |
| `remaining_term_years` | 是 | 剩余年限 | 推断原始期限/到期日 |
| `issue_date` | 是 | 起息/发行相关日期 | 推断到期与条款匹配 |
| `bond_short_name` | 否 | 债券简称 | 主表匹配、输出 |
| `bond_type_cfets` | 否 | 债券类型 | 输出、分桶 |
| `rate_type` | 否 | 原始利率类型 | 识别 zero/fixed/floating |
| `issuer_name` | 否 | 发行人 | 输出、场景 |
| `trade_market` | 否 | 交易市场 | 市场口径 |

推荐索引：

- `(windcode, trade_date)`
- `(trade_date, windcode)`

#### `ciop`

用途：

- 券日估值参考表
- 当前作为真值/样本值来源

当前代码读取字段：

| 字段 | 必需 | 含义 | 用途 |
|---|---|---|---|
| `code` | 是 | 债券代码 | join key |
| `date` | 是 | 估值日 | join key |
| `YIELD_CNBD` | 是 | 中债估值收益率 | `base_ytm` / 回测 |
| `NET_CNBD` | 是 | 中债净价 | 回测价格 |
| `MODIDURA_CNBD` | 是 | 修正久期 | 回测风险 |
| `CNVXTY_CNBD` | 是 | 凸性 | 回测风险 |
| `VOBP_CNBD` | 是 | BP 价值 | 回测 DV01 |

推荐索引：

- `(code, date)`

### 11.2 运行时可选增强表

#### `wind_bond_issue_primary`

用途：

- 补齐精确条款
- 降低仅靠剩余期限推断带来的误差

当前代码读取字段：

| 字段 | 必需 | 含义 | 用途 |
|---|---|---|---|
| `windcode` | 否 | Wind 代码 | 匹配 |
| `bondshortname` | 否 | 债券简称 | 匹配 |
| `bond_type` | 否 | 债券类型 | 补充 |
| `issuername` | 否 | 发行人 | 补充 |
| `issuesartdate` | 否 | 发行起始日 | 匹配 |
| `paydate` | 否 | 缴款日 | 备用 |
| `intereststartdate` | 否 | 起息日 | 精确条款 |
| `duedate` | 否 | 到期日 | 精确条款 |
| `bondterm` | 否 | 原始期限 | 匹配 |
| `payinterestnum` | 否 | 每年付息次数 | 精确条款 |
| `issueprice` | 否 | 发行价格 | zero 判断 |
| `parvalue` | 否 | 面值 | 条款 |
| `weightedrate` / `incomeratio` | 否 | 票面利率 | 条款 |
| `ratetype` | 否 | 利率类型 | zero/fixed 判断 |
| `listplace` | 否 | 上市地点 | 备用 |

推荐索引：

- `(windcode)`
- `(intereststartdate, duedate)`

#### `wind_local_gov_bond_cashflow`

用途：

- 地方债/摊还债显式现金流表
- 是解决“提前偿还/分期还本券不能按 bullet 算”的关键增强表

当前代码读取字段：

| 字段 | 必需 | 含义 | 用途 |
|---|---|---|---|
| `wind_code` | 是 | 债券代码 | join key |
| `cashflow_date` | 是 | 现金流支付日 | 贴现 |
| `payable_interest` | 是 | 应付利息 | 显式应计 |
| `payable_principal` | 是 | 应付本金 | 分期还本 |
| `cash_flow` | 是 | 利息+本金 | 贴现现金流 |
| `interest_frequency` | 否 | 利息频率 | 频率口径 |
| `sec_name` | 否 | 债券简称 | 输出 |
| `carry_date` | 否 | 起息日 | 参考 |
| `maturity_date` | 否 | 到期日 | 参考 |
| `term_years` | 否 | 原始期限 | 参考 |
| `repayment_method` | 否 | 偿还方式 | 分类 |
| `clause` | 否 | 特殊条款 | 分类 |
| `clause_item` | 否 | 特殊条款明细 | 分类 |
| `prepayment_date` | 否 | 提前偿还日期 | 参考 |
| `prepay_portion` | 否 | 提前偿还比例 | 参考 |
| `prepay_method` | 否 | 提前偿还方式 | 参考 |
| `cash_type` | 否 | 现金流类型 | 主键一部分 |
| `coupon_rate` | 否 | 对应期票息 | 参考 |
| `source` | 否 | 数据源 | 审计 |
| `fetched_at` | 否 | 入库时间 | 审计 |

推荐索引：

- 主键 `(wind_code, cashflow_date, cash_type)` 已存在
- 可考虑附加 `(wind_code, cashflow_date)`

### 11.3 只在数据准备脚本中使用的表

#### `local_gov_bond_basic_info`

用途：

- 识别地方债提前偿还条款
- 为 Wind 现金流抓取准备目标清单

当前脚本读取字段：

- `SEC_NAME`
- `CARRYDATE`
- `MATURITYDATE`
- `TERM`
- `INTERESTFREQUENCY`
- `REPAYMENTMETHOD`
- `CLAUSE`
- `CLAUSEITEM`
- `PREPAYMENTDATE`
- `PREPAYPORTION`
- `PREPAYMETHOD`

#### `cfets_daily`

用途：

- 地方债交易代码与简称映射
- 异常券排查

当前脚本读取字段：

- `交易代码`
- `债券简称`
- `债券类型`
- `交易日期`

## 12. 头寸表和曲线文件定义

### 12.1 头寸表 CSV

当前 `demo`/API 支持的最小字段：

| 字段 | 必需 | 含义 |
|---|---|---|
| `code` | 是 | 债券代码 |
| `face_amount` | 是 | 头寸面值 |
| `position_id` | 否 | 头寸主键 |
| `valuation_spread_bp` | 否 | 个券估值利差，单位 bp |

### 12.2 曲线 CSV

当前支持的最小字段：

| 字段 | 必需 | 含义 |
|---|---|---|
| `tenor_years` | 是 | 年限 |
| `zero_rate` | 是 | 零息利率，小数表示 |

### 12.3 当前曲线映射规则

当前实现是：

- 所有头寸共用同一条基准零息曲线
- 个券只允许通过 `valuation_spread_bp` 做平行加点

即：

`bond_curve = base_zero_curve + valuation_spread_bp`

**当前没有自动按券种/评级/期限选择不同曲线。**

## 13. 数据库配置文件

### 13.1 推荐文件

- `config/db.toml`

### 13.2 模板文件

- `config/db.example.toml`

内容：

```toml
[database]
host = "127.0.0.1"
user = "replace_me"
password = "replace_me"
database = "finance"
charset = "utf8mb4"
```

### 13.3 当前加载顺序

1. 环境变量
   - `BOND_DB_HOST`
   - `BOND_DB_USER`
   - `BOND_DB_PASSWORD`
   - `BOND_DB_NAME`
2. `BOND_DB_CONFIG`
3. `config/db.toml`

### 13.4 安全建议

- `config/db.toml` 不要入库
- 已在 `.gitignore` 中忽略
- 生产环境建议改成：
  - K8s Secret
  - Vault
  - CI/CD 注入环境变量

## 14. 当前已完成能力

- 固定利率债
- 贴现/零息债
- 净价/全价/YTM 互算
- 应计利息
- 修正久期、DV01、凸性
- 组合聚合
- 组合 YTM 情景
- 头寸表 + 曲线重估
- 地方债显式现金流主线接入

## 15. 当前未完成或需谨慎的能力

### 15.1 尚未完整支持

- FRN
- 含权债
- 真正的多曲线映射
- key-rate DV01 / curve DV01
- spread curve 分段建模
- 自动识别不同券种应走哪条曲线

### 15.2 当前容易出问题的地方

- `wind_bond_issue_primary` 匹配失败时，条款会退化成推断值
- 部分国债/政金债需要实际兑付日才能把残差进一步压低
- 曲线模式当前是单条曲线，不是多曲线体系

## 16. 建议迁移顺序

1. 先迁移 `models.py + conventions.py + curve.py + pricer.py`
2. 再迁移 `data.py`
3. 然后迁移 `portfolio.py`
4. 最后迁移 `demo.py` 和脚本

原因：

- 前四步构成核心运行时
- CLI 和回测脚本是外围能力

## 17. 迁移前还建议补充的内容

### 17.1 必补

- `curve_name` / `spread_curve_name` 显式映射
- FRN 条款模型
- 真实支付日数据源
- 数据表索引检查

### 17.2 建议补

- 统一 logging
- 统一异常码
- 输出 schema 版本号
- 文档化 API 协议
- 数据质量检查脚本

### 17.3 建议新增表/字段

如果后续要上生产，建议把头寸估值输入也表化：

#### `portfolio_positions_snapshot`

建议字段：

- `as_of_date`
- `portfolio_id`
- `position_id`
- `code`
- `face_amount`
- `book_cost`
- `curve_name`
- `spread_curve_name`
- `valuation_spread_bp`
- `strategy_bucket`

#### `market_zero_curve_snapshot`

建议字段：

- `as_of_date`
- `curve_name`
- `tenor_years`
- `zero_rate`
- `curve_type`
- `compounding`
- `interpolation`

这样就能把“头寸表 + 曲线”从 CSV 方案平滑迁到数据库方案。

## 18. 当前迁移结论

如果你下一步要移植现有代码，当前最需要注意的不是公式本身，而是下面 5 件事：

1. 先统一数据库配置，不要再把账号密码放进脚本默认值
2. 明确哪些债券允许按 bullet 算，哪些必须走显式现金流
3. 确认你的目标环境是否需要多曲线映射，而不是单曲线 + 平行利差
4. FRN/含权如果要上生产，必须单独补条款模型
5. 回测口径和预测口径必须分开，尤其是实际支付日和未来 fixing 不能泄漏

如果只迁移当前已实现范围，那么核心主线已经足够移植：

- 固息/零息
- 地方债显式现金流
- 单曲线 + 个券平行利差
- 组合聚合和基础风险

## 19. 数据类型与平台对接

原有代码通过 WIND API 落地本地数据库后访问并计算；落地数据挖掘平台后，计算引擎将不再直接依赖 WIND API，而是统一从数据挖掘平台读取债券静态信息、现金流信息、市场估值与曲线信息、头寸信息及交易信息，完成单券估值、组合估值、风险指标计算和情景分析。为此需完成数据字段映射、数据接口适配、历史回测口径校验以及生产环境配置切换等对接任务。

建议按以下数据类型进行平台对接：

| 数据类型 | 主要内容 | 典型字段 | 主要用途 | 迁移后来源 |
| --- | --- | --- | --- | --- |
| 债券静态信息 | 债券主数据、发行条款、发行人信息 | `code`、`name`、`issuer_name`、`bond_type`、`issue_date`、`maturity_date`、`coupon_rate`、`coupon_frequency`、`rate_type`、`day_count`、`face_amount` | 构造 `BondTerms`，决定价格、应计、久期、DV01 的基础计算逻辑 | 数据挖掘平台债券主表 |
| 债券现金流信息 | 兑息兑付计划、分期还本、提前偿还、实际支付日 | `cashflow_date`、`interest_amount`、`principal_amount`、`cash_flow`、`repayment_method`、`clause`、`prepayment_date` | 支持地方债、分期还本债、提前偿还债的显式现金流定价 | 数据挖掘平台现金流表 |
| 市场估值信息 | 某时点个券估值、参考收益率、参考净价/久期/DV01 | `trade_date`、`yield`、`net_price`、`dirty_price`、`modified_duration`、`convexity`、`vobp` | 作为回测真值、校验口径、初始化 `base_ytm` | 数据挖掘平台估值表 |
| 市场曲线信息 | 零息曲线、收益率曲线、利差曲线、曲线定义 | `curve_name`、`as_of_date`、`tenor_years`、`zero_rate`、`curve_type`、`compounding`、`interpolation` | 曲线贴现定价、情景分析、组合重估 | 数据挖掘平台曲线表 |
| 市场辅助信息 | 基准利率、fixing、日历、节假日、结算规则 | `fixing_date`、`fixing_rate`、`calendar_name`、`settlement_lag`、`business_day_adjustment` | 支持 FRN、实际支付日、交割日和节假日处理 | 数据挖掘平台市场基础表 |
| 头寸信息 | 某时点组合持仓快照 | `as_of_date`、`portfolio_id`、`position_id`、`code`、`face_amount`、`book_cost`、`valuation_spread_bp`、`curve_name` | 组合估值、组合久期/DV01、组合情景分析 | 数据挖掘平台头寸表 |
| 交易信息 | 买卖流水、成交价格、成交收益率、方向、数量 | `trade_id`、`trade_date`、`portfolio_id`、`code`、`side`、`face_amount`、`clean_price`、`yield`、`settlement_date` | 还原持仓变化、交易后组合模拟、PnL 归因 | 数据挖掘平台交易流水表 |
| 主体与信用信息 | 主体评级、债项评级、行业、区域等 | `issuer_name`、`issuer_rating`、`bond_rating`、`industry`、`region` | 后续做信用分层、曲线映射、spread 规则 | 数据挖掘平台主体信息表 |

## 20. 债券计算器类功能介绍

债券计算器以 QuantLib 为底层能力，以中国债券市场口径为约束，面向“单券定价、组合估值、风险指标、情景分析、回测校验”五类核心任务提供统一计算服务。系统在设计上区分回测信息与预测信息，区分合同计息日与实际支付日，区分普通 bullet 债与显式现金流债，避免在中国市场环境下出现由日计数、节假日顺延、提前偿还和分期还本导致的系统性估值偏差。

建议将债券计算器类功能按下表进行说明：

| 功能模块 | 功能说明 | 主要输入 | 主要输出 | 适用场景 |
| --- | --- | --- | --- | --- |
| 单券 YTM 定价 | 基于债券条款、估值日和到期收益率计算净价、全价、应计利息，并支持价格与收益率互算 | 债券静态信息、估值日、YTM | `clean_price`、`dirty_price`、`accrued_interest`、`ytm` | 单券估值、成交校验、估值复核 |
| 单券显式现金流定价 | 对地方债、分期还本债、提前偿还债按真实现金流表逐笔贴现，不再按一次还本的普通附息债处理 | 债券现金流信息、估值日、YTM 或曲线 | `clean_price`、`dirty_price`、`accrued_interest`、`cashflow_pv` | 地方债、分期还本债、结构化现金流债 |
| 曲线贴现定价 | 基于零息曲线或收益率曲线，对未来现金流贴现并反推出隐含 YTM 和估值结果 | 曲线信息、债券条款、估值日、估值利差 | `curve_price`、`implied_ytm`、`discount_factor` | 市场情景重估、曲线估值、组合重估 |
| 风险指标计算 | 基于 YTM 或曲线定价结果计算修正久期、DV01、凸性等基础利率风险指标 | 债券条款、估值结果、风险 bump | `modified_duration`、`dv01`、`convexity` | 风险暴露、敏感性分析、限额监控 |
| 组合估值 | 将多只债券头寸聚合为组合结果，计算组合净值、全价、应计、总 DV01 和加权久期 | 头寸信息、债券条款、估值参数 | `total_clean_value`、`total_dirty_value`、`total_dv01`、`weighted_modified_duration` | 组合估值、账户估值、日常风控 |
| 组合情景分析 | 对头寸表施加平行收益率冲击、分券冲击或曲线重估，输出组合前后估值变化和 PnL | 头寸信息、场景参数、曲线信息 | `scenario_value`、`scenario_pnl`、`scenario_dv01` | 压力测试、情景分析、投资决策支持 |
| 回测校验 | 将模型计算结果与市场估值或标准答案进行对比，识别异常债券和未覆盖条款 | 市场估值信息、债券条款、历史样本 | 误差分布、异常样本清单、回测报告 | 模型校验、迁移验收、生产前测试 |
| 数据接入与对接 | 从本地数据库或数据挖掘平台读取债券、市场、头寸和交易数据，并转换为计算引擎可识别的输入对象 | 平台表、字段映射、配置文件 | 标准化 `BondTerms`、`BondPosition`、曲线对象 | 系统集成、平台迁移、接口联调 |

债券计算器当前已覆盖的核心能力包括：固定利率债和零息债定价、地方债显式现金流定价、净价/全价/YTM 互算、修正久期/DV01/凸性计算、头寸表加曲线的组合估值，以及基于历史样本和 golden answers 的回测校验。后续如需进一步覆盖 FRN、含权债、多曲线映射、key-rate DV01 和信用利差曲线，可在现有框架上继续扩展条款层、曲线层和风险层。
