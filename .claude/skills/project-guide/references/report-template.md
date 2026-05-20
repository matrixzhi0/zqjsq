# PROJECT_GUIDE.md 输出模板

生成的 `PROJECT_GUIDE.md` 按以下章节结构组织。

---

## 1. 项目总览

```
# {项目名} — 项目导读

## 项目简介
{从 README.md 和 pyproject.toml 提炼，一句话说明项目是什么、解决什么问题}

## 技术栈
- 语言: {Python 版本}
- 核心依赖: {列出 5-8 个关键依赖及其用途}
- 入口点: {CLI 命令或入口脚本}
```

## 2. 目录地图

```
## 目录结构

{缩进树形图，每个一级/二级目录附一句话职责说明}

├── src/                   ← 核心计算库（中国债券计算器）
│   ├── china_bond_calculator/  ← 主包
│   │   ├── models.py           ← 数据模型定义
│   │   ├── pricer.py           ← 债券定价引擎
│   │   ...
├── scripts/               ← 业务脚本（数据加载、回测、面板构建）
├── configs/               ← YAML 业务配置
├── config/                ← 数据库连接配置
├── tests/                 ← 单元测试与集成测试
├── data_contracts/        ← 数据 Schema 定义
├── docs/                  ← 技术文档
├── examples/              ← 示例输入与 golden 答案
├── outputs/               ← 计算输出（CSV 报告）
├── artifacts/             ← 运行产物（JSON 报告）
```

## 3. 模块依赖关系

```
## 模块依赖图

{用 mermaid 画出 src/ 内部模块间的 import 关系，标注方向}

{★ 必须配以详细中文文字描述，不能只放图。要求如下：}

### 依赖关系详解

{逐模块用中文详细说明依赖关系，每个核心模块写一段 100-200 字的分析。格式如下：}

#### models.py — 数据模型的基石
{说明 models.py 处于依赖树的最底层，不依赖任何内部模块，被哪些模块依赖。
解释为什么几乎所有模块都需要 models.py——因为它定义了 BondTerms、PricingResult 
等贯穿全系统的数据结构。描述具体哪些类被谁使用。}

#### conventions.py — 市场惯例的定义者
{说明 conventions.py 与 models.py 同为底层模块，定义了 PBOC_YTM 和 CFETS_CNBD 
两种中国债券市场特有的定价惯例。解释计息方式、复利方式、风险指标计算方式分别
受此模块影响，被 pricer、curve 等模块依赖的原因。}

#### pricer.py — 定价引擎的核心
{说明 pricer 处于依赖图的中间层，向上依赖 models+conventions+curve，
向下被 portfolio+data+research 依赖。解释为什么这样设计——pricer 是"计算"的
中心枢纽，所有定价相关操作都经过它。}

#### data.py — 数据仓库的枢纽
{说明 data.py 是最复杂的模块，依赖 models+conventions+pricer，
是连接"外部数据(MySQL)"和"内部计算(prcer)"的桥梁。解释 BondDataRepository 
为什么需要依赖 ChinaBondPricer（用于条款推断时的试算验证）。}

#### portfolio.py — 组合层的编排者
{说明 portfolio 依赖 pricer+models+conventions，被 demo+research 依赖。
解释它位于 pricer 之上，负责"多券汇总"而非"单券计算"。}

### 核心模块职责

| 文件 | 职责 | 被谁依赖 | 依赖强度 |
|------|------|----------|----------|
| models.py | 数据模型定义 | 几乎所有模块 | 强依赖(编译级) |
| conventions.py | 市场惯例定义 | pricer.py, curve.py, data.py | 强依赖(编译级) |
| curve.py | 收益率曲线构建 | pricer.py, portfolio.py, research/* | 强依赖(编译级) |
| pricer.py | 债券定价引擎 | portfolio.py, data.py, research/*, demo.py | 强依赖(编译级) |
| portfolio.py | 组合层面计算 | demo.py, research/eve_panel.py | 强依赖(编译级) |
| data.py | 数据仓库层 | demo.py, research/*, scripts/* | 强依赖(编译级) |
```


## 4. 类继承与字段级分析

```
## 类继承与数据结构

### 类继承树

{用 ASCII 或 mermaid classDiagram 画出核心类的继承关系}
{dataclass 本身不继承，但要标注组合关系}

### 核心 dataclass 字段说明

#### {类名1}（定义于 {文件:行号}）

| 字段 | 类型 | 默认值 | 含义 | 约束（来源） |
|------|------|--------|------|-------------|
| code | str | - | 债券代码 | BondTerms.__post_init__ 无显式约束 |
| issue_date | date | - | 发行日 | must be < maturity_date |
| coupon_rate | float | - | 票面利率 | must be >= 0 |
| ... | ... | ... | ... | ... |

#### {类名2}
...

### 类间组合关系

{用文本描述：A 包含 B，C 持有 D 的列表等}
- BondPosition 包含 BondTerms (terms 字段)
- PortfolioPricingResult 包含 list[PositionPricingResult]
- BondSample 包含 FeatureSnapshot + CiopSnapshot + BondTerms
```

## 5. 数据流全景

```
## 数据流

{用 mermaid flowchart 画出从数据源到最终输出的完整链路}

{★ 必须配以详细中文文字描述，不能只放图和表格。要求如下：}

### 数据链路详解

{用叙事方式写出至少 3 条主要数据链路，每条至少 200 字中文描述。格式如下：}

#### 链路 1：从 Wind API 到公平价值面板

{详细描述一段债券行情数据的完整旅程：}
Wind API (WindPy EDB/WSD) → 原始 JSON 响应 → flatten_wind_response() 解析为
WindTimeSeriesPoint → 写入 MySQL wind_time_series_values 表 → WindCurveRepository
从 MySQL 读取曲线点 → 构建 CurveSnapshot → to_zero_curve() 转为 ZeroCurve →
同时 BondDataRepository 从 ibh_fct_bond_daily_features + ciop 表读取债券行情 →
build_terms_from_snapshots() 构建 BondTerms → 综合 curve + terms 输入到
FairValuePanel → 对每日每券计算 yield_spread_bp → 输出 FixedFairValueRecord
→ 写入 outputs/fixed_fair_value_panel.csv。

{说明数据在每个环节的存在形式：}
- Wind API 阶段: JSON 数组，每个元素包含 wind_code + obs_time + value
- MySQL 阶段: 行式存储，每行一券一日一字段
- Python 阶段: WindTimeSeriesPoint dataclass → CurvePoint dataclass → CurveNode dataclass
- 计算阶段: BondTerms + ZeroCurve → PricingResult → FixedFairValueRecord
- 输出阶段: CSV 行（字符串化）

{说明为什么需要每个转换：}
- Wind API → MySQL: 持久化，避免重复拉取，支持历史回溯
- MySQL → dataclass: 类型安全，方便 IDE 提示和重构
- dataclass → 计算结果: 核心业务价值所在
- 计算结果 → CSV: 便于 Excel 查看、其他工具消费

#### 链路 2：从 MySQL 持仓到组合冲击场景 PnL
{同样详细描述，至少 200 字}

#### 链路 3：从公平价值面板到 EVE 面板
{同样详细描述，至少 200 字}

### 数据链路详表

| 阶段 | 模块/脚本 | 输入 | 输出 | 下游消费者 |
|------|-----------|------|------|------------|
| 数据加载 | load_wind_*.py | Wind API | JSON artifacts | 回测/面板 |
| 曲线构建 | curve.py | 债券行情 | 收益率曲线 | pricer.py |
| 定价计算 | pricer.py | 债券 + 曲线 | 价格/久期 | portfolio.py |
| ...
```

## 6. 方法级调用链

```
## 核心业务流程（方法级）

选取 5-7 个核心流程，逐层追踪到具体方法：

★ 每个流程必须包含两部分：
  1. 缩进文本调用树（标注 文件::方法(入参) → 返回值）
  2. 详细中文文字描述（至少 300 字，解释每个步骤的职责和数据形态变化）

### 流程 1: {流程名，如"单券定价 — 从债券代码到完整定价结果"}

{第一步：缩进调用树}

demo.py::main()
  └─ data.py::BondDataRepository.build_sample(code, trade_date) → BondSample
      ├─ pick_joined_sample(code, trade_date) → (FeatureSnapshot, CiopSnapshot)
      │   ├─ fetch_feature_snapshot(code, trade_date) → FeatureSnapshot
      │   │   └─ _connect() → pymysql.Connection
      │   └─ fetch_ciop_snapshot(code, trade_date) → CiopSnapshot
      └─ build_terms_from_snapshots(feature, ciop) → (BondTerms, PrimaryIssueSnapshot, float, float)
          ├─ infer_maturity_date(feature) → (date, float)
          ├─ lookup_primary_issue(feature, maturity_date, tenor) → PrimaryIssueSnapshot | None
          └─ infer_coupon_frequency(feature, ciop, maturity_date, preferred) → (int, float)
  └─ ChinaBondPricer.price_from_ytm(terms, ytm, settlement_date, convention) → PricingResult
      ├─ _dirty_price_from_ytm(terms, ytm, settlement_date, convention) → float
      │   ├─ _remaining_cashflows(terms, settlement_date) → list[Cashflow]
      │   └─ _coupon_bracket(terms, settlement_date) → (date, date)
      ├─ accrued_interest(terms, settlement_date, convention) → float
      ├─ modified_duration_from_ytm(terms, ytm, settlement_date, convention) → float
      └─ convexity_from_ytm(terms, ytm, settlement_date, convention) → float

{第二步：详细中文文字描述，至少 300 字}

**业务目的**：{这个流程要解决什么问题——例如"给定一个债券代码和交易日，输出该债券的完整定价结果（净价、全价、YTM、久期、DV01、凸性），并与 CIOP 基准做对比"。}

**逐步解析**：

1. **入口层 — demo.py::main()**：{CLI 解析参数后，创建 BondDataRepository 实例，调用其 build_sample() 方法。这一步的输入是债券代码字符串和交易日日期，输出是一个完整的 BondSample 对象。}

2. **数据获取 — pick_joined_sample()**：{分别查询 ibh_fct_bond_daily_features 和 ciop 两张 MySQL 表，获取行情快照和官方报价。这一步为什么需要两张表？因为 feature 表提供债券基本条款（票面利率、发行日等），ciop 表提供官方 YTM 和净价作为计算基准。}

3. **条款构建 — build_terms_from_snapshots()**：{整个流程中最复杂的步骤。将数据库中的原始字段组装成 BondTerms 对象，涉及：到期日推断（从剩余期限反推）、一级发行信息匹配（三级降级策略）、利率类型判断（固定/零息/浮息）、付息频率推断（试算 1/2/4 次/年，选 CIOP 净价误差最小的）。这一步之所以复杂，是因为中国债券市场数据分散在多个表中，且部分字段缺失需要推断。}

4. **定价计算 — price_from_ytm()**：{有了 BondTerms 和 CIOP YTM，调用核心定价引擎。先构造剩余现金流（QuantLib 生成付息日程），再以 YTM 折现得全价，减去应计利息得净价，最后数值微分求久期和凸性。}

5. **结果输出**：{将计算结果与 CIOP 基准做差，输出 JSON。}

**数据形态变化**：
债券代码字符串 → MySQL 行 (dict) → FeatureSnapshot/CiopSnapshot dataclass → BondTerms dataclass → Cashflow 列表 → PricingResult dataclass → JSON 字符串。

### 流程 2: {流程名，如"组合 YTM 定价 + 冲击场景"}
{同样格式：调用树 + 至少 300 字中文描述}
...

### 流程 3: 曲线定价
{同样格式}
...

### 流程 4: 公平价值面板生成
{同样格式}
...

### 流程 5: EVE 面板生成
{同样格式}
...

### 流程 6: 回测计算
{同样格式}
...

### 流程 7: 数据加载链路
{同样格式}
...
```

## 7. 配置与代码关联

```
## 配置与代码关联

| 配置文件 | 用途 | 被哪些脚本/模块读取 | 关键配置项 |
|----------|------|---------------------|------------|
| configs/backtest.yaml | 回测参数 | backtest_calculator.py | start_date, end_date |
| configs/universe.yaml | 债券池定义 | backtest, panel 构建 | bond_types, filters |
| configs/strategies.yaml | 策略参数 | build_*_panel.py | ... |
| configs/shocks.yaml | 冲击场景 | build_fixed_eve_panel.py | ... |
| config/db.toml | 数据库连接 | data.py | host, port, database |
```

## 8. 数据库表结构

```
## 数据库表结构

{从代码中的 SQL 语句提取}

### 表一览

| 表名 | 用途 | 被哪些模块访问 |
|------|------|---------------|
| ibh_fct_bond_daily_features | 债券日度特征数据 | data.py |
| ciop | 银行间官方报价 | data.py |
| wind_bond_issue_primary | 一级发行信息 | data.py |
| wind_local_gov_bond_cashflow | 地方债现金流 | data.py |
| wind_time_series_values | Wind 时间序列数据 | curve_repository.py |
| ... | ... | ... |

### 表结构详述

#### ibh_fct_bond_daily_features
| 字段 | 类型 | 含义 | 来源 SQL |
|------|------|------|----------|
| windcode | VARCHAR | Wind 债券代码 | fetch_feature_snapshot() |
| trade_date | DATE | 交易日 | ... |
| coupon_rate_pct | DECIMAL | 票面利率(%) | ... |
| ... | ... | ... | ... |

### 表间关联

{用 mermaid erDiagram 或文本描述 JOIN 关系}
- ibh_fct_bond_daily_features.windcode = ciop.code
- wind_local_gov_bond_cashflow.wind_code → BondTerms.code
```

## 9. 错误处理路径

```
## 错误处理与边界条件

### 异常汇总

| 文件 | 方法 | 异常类型 | 触发条件 | 处理方式 |
|------|------|----------|----------|----------|
| models.py | BondTerms.__post_init__ | ValueError | maturity_date <= issue_date | 阻断，抛出 |
| pricer.py | ytm_from_clean_price | RuntimeError | 无法包围目标净价 | 阻断，抛出 |
| data.py | DatabaseConfig.from_env | RuntimeError | 环境变量未设置 | 阻断，抛出 |
| ... | ... | ... | ... | ... |

### 关键边界条件

- **YTM 反推边界扩展**：`pricer.py::ytm_from_clean_price()` 中，若初始终不能包围，每次上界扩展 +0.10，最多 20 次。
- **零息债判断**：`models.py::BondTerms.is_zero_coupon` — rate_type==ZERO 或 coupon_frequency==0 或 coupon_rate==0.0。
- **付息频率推断**：`data.py::infer_coupon_frequency()` 试算 1/2/4 次/年，选 CIOP 净价误差最小的。
- **一级发行匹配**：`data.py::lookup_primary_issue()` 三级降级策略：精确匹配 → 代码前缀 → 时间窗口。
```

## 10. 测试覆盖映射

```
## 测试覆盖

### 覆盖总览

| 测试文件 | 覆盖的源码模块 | 测试场景 | 类型 |
|----------|---------------|----------|------|
| test_pricer.py | pricer.py | 定价/YTM互转/久期/凸性 | 单元测试 |
| test_portfolio.py | portfolio.py | 组合聚合/冲击场景 | 单元测试 |
| test_demo_goldens.py | demo.py, pricer.py, data.py | 标准输入输出回归 | 单元测试 |
| test_db_integration.py | data.py | 数据库连接/取数 | 集成测试(需 RUN_DB_TESTS=1) |
| test_calculator_adapter.py | research/calculator_adapter.py | 批量定价诊断 | 单元测试 |
| test_eve_panel.py | research/eve_panel.py | EVE 冲击计算 | 单元测试 |
| test_strategy_returns.py | research/strategy_returns.py | 策略收益计算 | 单元测试 |
| test_research_fair_value_panel.py | research/fair_value_panel.py | 公平价值面板 | 单元测试 |
| test_wind_time_series.py | wind_time_series.py | 数据解析/元数据推断 | 单元测试 |
| test_wind_frn.py | wind_frn.py | FRN 数据解析 | 单元测试 |
| test_ths_date_series.py | ths_date_series.py | THS API 数据解析 | 单元测试 |
| test_cdb_strategy_extensions.py | research/cdb_strategy_extensions.py | CDB 策略扩展 | 单元测试 |

### 测试覆盖缺口（如有）

{标注未被测试覆盖的源码模块或关键路径}
```

## 11. 业务分层

```
## 业务逻辑分层

{用 ASCII 分层图展示，从上到下}

┌──────────────────────────────────┐
│  输出展示层  ← outputs/, artifacts/  │
├──────────────────────────────────┤
│  业务编排层  ← scripts/build_*.py   │
├──────────────────────────────────┤
│  计算引擎层  ← pricer, curve, portfolio │
├──────────────────────────────────┤
│  数据获取层  ← load_*.py, wind_*.py  │
├──────────────────────────────────┤
│  数据定义层  ← models, data_contracts │
└──────────────────────────────────┘

每层说明：
- **数据定义层**: 定义数据结构和 Schema，不包含业务逻辑。新人应从此层开始阅读。
- ...
```

## 12. 推荐阅读顺序

```
## 新人阅读路线

按以下顺序阅读，由浅入深、从数据到逻辑：

### 第一阶段：理解数据模型（先知道"是什么"）
1. `data_contracts/*.yaml` — 了解系统处理哪些数据
2. `src/china_bond_calculator/models.py` — 核心数据结构（重点关注 dataclass 字段和校验逻辑）
3. `src/china_bond_calculator/conventions.py` — 日期与计息规则
**理由**: 先建立"数据长什么样"的全局认知。models.py 中的 __post_init__ 校验是理解数据约束的关键。

### 第二阶段：理解计算引擎（再知道"怎么算"）
4. `src/china_bond_calculator/curve.py` — 曲线构建
5. `src/china_bond_calculator/pricer.py` — 债券定价（关注方法级调用链中标注的核心方法）
**理由**: 从底层工具逐步到上层组合逻辑。

### 第三阶段：理解组合与数据链路（知道"数据从哪来、怎么汇总"）
6. `src/china_bond_calculator/portfolio.py` — 组合计算
7. `src/china_bond_calculator/data.py` — 数据仓库层（最复杂，重点关注条款构建编排方法）
8. `src/china_bond_calculator/wind_time_series.py` — Wind 数据适配
**理由**: 理解数据如何流入系统，组合如何聚合。

### 第四阶段：理解研究面板（知道"业务做什么"）
9. `src/china_bond_calculator/research/curve_repository.py` — 曲线存储
10. `src/china_bond_calculator/research/fair_value_panel.py` — 公平价值面板
11. `src/china_bond_calculator/research/eve_panel.py` — EVE 面板
12. `src/china_bond_calculator/research/strategy_returns.py` — 策略收益
**理由**: fair_value_panel → eve_panel / strategy_returns 是上游到下游的依赖链。

### 第五阶段：理解配置与编排（知道"怎么跑"）
13. `configs/*.yaml` — 配置驱动理解
14. `scripts/build_*_panel.py` — 面板构建编排
15. `scripts/backtest_calculator.py` — 回测引擎
**理由**: 配置 → 调用研究模块 → 输出，完整的端到端流程。

### 第六阶段：验证理解
16. `tests/` — 对照测试覆盖表，通过测试用例验证理解
17. `docs/*.md` — 补充技术细节
**理由**: 测试是最准确的"规格说明书"。先看单元测试（核心逻辑），再看集成测试（端到端）。
```
