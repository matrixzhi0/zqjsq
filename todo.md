# 组合模拟 — 用公司自有数据跑通项目的操作指南

> 核心结论：项目的数据加载层（scripts/）和数据消费层（src/）完全分离。所有核心代码只读 MySQL 表，不直接调 Wind/THS API。只需用公司数据填充 MySQL 表，匹配字段名和格式，代码不用改。

---

## 第一步：理解哪些表必须填充，哪些可选

```
【必须】ibh_fct_bond_daily_features   ← Fair Value Panel / 回测 / 策略面板都读这张表
【必须】ciop                          ← 同上，估值数据（收益率、净价、久期等）
【必须】wind_time_series_values       ← 基准曲线数据（国债/CDB/FR007）
【必须】wind_time_series_catalog      ← 曲线元数据（期限标签、曲线类型）

【强烈建议】wind_bond_issue_primary   ← 债券一级发行条款（到期日、付息频率等），提升条款准确性
【强烈建议】local_gov_bond_basic_info ← 静态债券基本信息，提升条款准确性
【强烈建议】wind_local_gov_bond_cashflow ← 地方债显式现金流，精确计算现金流

【仅CDB策略对比需要】wind_frn_terms / wind_frn_cashflow / cfets_daily
【仅THS脚本写入，暂未被核心读取】ths_date_series_values → 可忽略
```

---

## 第二步：按表逐一准备数据（最小字段集）

### 表1：`ibh_fct_bond_daily_features`

```sql
CREATE TABLE ibh_fct_bond_daily_features (
    windcode        VARCHAR(32) NOT NULL,   -- 债券代码，如 '230003.IB'
    trade_date      DATE NOT NULL,          -- 交易日 YYYY-MM-DD
    coupon_rate_pct DOUBLE NOT NULL,        -- 票面利率(%)，如 2.85
    remaining_term_years DOUBLE NOT NULL,   -- 剩余期限(年)，如 4.53
    issue_date      DATE NOT NULL,          -- 发行日/起息日
    bond_short_name VARCHAR(128),           -- 债券简称，如 '23国债03'
    bond_type_cfets VARCHAR(32),            -- ⚠️ 必须是中文: '国债'/'地方政府债'/'金融债'
    rate_type       VARCHAR(32),            -- ⚠️ 必须是中文: '固定利率' (HEX=E59BBAE5AE9AE588A9E78E87)
    issuer_name     VARCHAR(128),           -- 发行人，如 '中华人民共和国财政部'
    trade_market    VARCHAR(32),            -- 交易市场，.IB结尾的代码会被判为银行间
    PRIMARY KEY (windcode, trade_date)
) CHARACTER SET utf8mb4;
```

**⚠️ 关键陷阱**：
- `rate_type` 必须是中文字符串 `'固定利率'`。代码用 `HEX(rate_type) = 'E59BBAE5AE9AE588A9E78E87'` 过滤，如果你写成 `'FIXED'` 或 `'Fixed Rate'`，**Fair Value Panel 会返回零行**。
- `bond_type_cfets` 必须与 `configs/universe.yaml` 里的 `labels` 匹配。当前设置是：`国债` → treasury桶、`地方政府债` → local_gov桶、`金融债` → CDB桶
- `remaining_term_years` 必须 > 0 且非 NULL

### 表2：`ciop`

```sql
CREATE TABLE ciop (
    code            VARCHAR(32) NOT NULL,   -- 债券代码，与 windcode 一致
    date            DATE NOT NULL,          -- 估值日期，与 trade_date 对齐
    YIELD_CNBD      DOUBLE NOT NULL,        -- 中债估值收益率(%)，如 2.3500
    NET_CNBD        DOUBLE NOT NULL,        -- 中债净价，如 100.5234
    MODIDURA_CNBD   DOUBLE,                 -- 修正久期，可 NULL
    CNVXTY_CNBD     DOUBLE,                 -- 凸性，可 NULL
    VOBP_CNBD       DOUBLE,                 -- DV01/BP价值，可 NULL
    PRIMARY KEY (code, date)
) CHARACTER SET utf8mb4;
```

**⚠️ 注意**：代码通过 `JOIN ciop c ON c.code = f.windcode AND c.date = f.trade_date` 关联。**两张表的 code 和 trade_date/date 必须精准对齐**，且 `YIELD_CNBD IS NOT NULL AND NET_CNBD IS NOT NULL`。

### 表3：`wind_time_series_values` + `wind_time_series_catalog`

这是**最关键也最容易出错的部分**——曲线数据。

```sql
-- 数值表
CREATE TABLE wind_time_series_values (
    source      VARCHAR(32) NOT NULL,       -- ⚠️ 必须是: 'WindEDB_TB_ytm'/'WindEDB_CDB_ytm'/'WindEDB_FR007'
    mode        VARCHAR(8) NOT NULL,        -- 'edb' 或 'wsd'
    wind_code   VARCHAR(64) NOT NULL,       -- Wind内部代码，见下方说明
    field_name  VARCHAR(64) NOT NULL,       -- 默认 'close'
    obs_time    DATE NOT NULL,              -- 观测日期
    value_num   DECIMAL(30,12),             -- 收益率(%)，如 2.85
    value_text  TEXT,
    fetched_at  DATETIME NOT NULL,
    PRIMARY KEY (source, wind_code, field_name, obs_time)
) CHARACTER SET utf8mb4;

-- 元数据表
CREATE TABLE wind_time_series_catalog (
    source          VARCHAR(32) NOT NULL,
    mode            VARCHAR(8) NOT NULL,
    wind_code       VARCHAR(64) NOT NULL,
    curve_family    VARCHAR(32),            -- 'TB'/'CDB'/'FR007'
    curve_kind      VARCHAR(32),            -- 'ytm'/'active'/'fixing'/'spot'
    issuer_bucket   VARCHAR(32),            -- 'treasury'/'policy_bank'/'repo'
    tenor_label     VARCHAR(16),            -- '3M','1Y','5Y','10Y' 等
    tenor_years     DECIMAL(18,12) NOT NULL,-- 对应年数: 3M=0.25, 1Y=1.0, 5Y=5.0
    display_name    VARCHAR(128),
    metadata_source VARCHAR(32) NOT NULL,   -- 'source_mapping' 或 'code_regex'
    updated_at      DATETIME NOT NULL,
    PRIMARY KEY (source, wind_code)
) CHARACTER SET utf8mb4;
```

**核心SQL查询**（`curve_repository.py:124-144`）：
```sql
SELECT v.source, v.obs_time, v.wind_code, c.tenor_label, c.tenor_years,
       c.curve_family, c.curve_kind, v.value_num
FROM wind_time_series_values v
JOIN wind_time_series_catalog c
  ON c.source = v.source AND c.wind_code = v.wind_code
WHERE v.source IN ('WindEDB_TB_ytm', 'WindEDB_CDB_ytm', ...)
  AND v.field_name = 'close'
  AND v.obs_time BETWEEN start AND end
  AND v.value_num IS NOT NULL
  AND c.tenor_years IS NOT NULL
```

**你不需要使用那些硬编码的 Wind 代码（M1004136 等）**。你只需要：
- 每个 `source` 下，为一个期限（如 1Y、5Y、10Y）分配唯一 `wind_code`（可以自己定，如 `TB_1Y`, `CDB_5Y`）
- 在 `wind_time_series_catalog` 中填对 `tenor_years`（如 1Y=1.0, 5Y=5.0）
- 确保每个日期至少有 **2 个节点**（代码要求 `ZeroCurve requires at least two nodes`）

**⚠️ source 名称必须与 `universe.yaml` 中的 `benchmark_source` 完全一致**：
- Treasury：`WindEDB_TB_ytm`
- CDB：`WindEDB_CDB_ytm`
- FR007：`WindEDB_FR007`

如果你想改成自己的 source 名，只需要修改 `configs/universe.yaml` 对应行的 `benchmark_source` 字段。

### 表4：`wind_bond_issue_primary`（强烈建议，提升条款准确性）

```sql
CREATE TABLE wind_bond_issue_primary (
    windcode            VARCHAR(32) PRIMARY KEY,
    bondshortname       VARCHAR(128),
    bond_type           VARCHAR(32),
    issuername          VARCHAR(128),
    issuesartdate       DATE,
    paydate             DATE,
    intereststartdate   DATE,        -- 起息日
    duedate             DATE,        -- ⚠️ 到期日（最重要字段）
    bondterm            DOUBLE,      -- 期限(年)
    payinterestnum      INT,         -- 年付息次数: 1/2/4
    issueprice          DOUBLE,
    parvalue            DOUBLE,      -- 面值，默认100
    weightedrate        DOUBLE,      -- 票面利率(%)
    incomeratio         DOUBLE,      -- 票面利率备选
    ratetype            VARCHAR(32),
    listplace           VARCHAR(32)
) CHARACTER SET utf8mb4;
```

### 表5：`local_gov_bond_basic_info`（强烈建议）

```sql
CREATE TABLE local_gov_bond_basic_info (
    `index`             VARCHAR(32) PRIMARY KEY,  -- ⚠️ 列名是 `index`（SQL保留字，需反引号）
    SEC_NAME            VARCHAR(128),
    ISSUERUPDATED       VARCHAR(128),
    CARRYDATE           DATE,
    ISSUE_FIRSTISSUE    DATE,
    MATURITYDATE        DATE,        -- ⚠️ 到期日
    TERM                DOUBLE,
    COUPONRATE          DOUBLE,
    INTERESTFREQUENCY   INT,         -- 付息频率
    REPAYMENTMETHOD     VARCHAR(255),
    CLAUSE              VARCHAR(255),
    CLAUSEITEM          VARCHAR(255),
    PREPAYMENTDATE      DATE,
    PREPAYPORTION       DOUBLE,
    PREPAYMETHOD        VARCHAR(255)
) CHARACTER SET utf8mb4;
```

### 表6：`wind_local_gov_bond_cashflow`（需要精确现金流时）

```sql
CREATE TABLE wind_local_gov_bond_cashflow (
    wind_code           VARCHAR(32) NOT NULL,
    cashflow_date       DATE NOT NULL,
    payable_interest    DECIMAL(20,8),  -- 每百元利息
    payable_principal   DECIMAL(20,8),  -- 每百元本金
    cash_flow           DECIMAL(20,8),  -- 每百元现金流合计
    interest_frequency  INT,            -- 付息频率
    cash_type           VARCHAR(64) DEFAULT '',
    coupon_rate         DECIMAL(20,8),
    source              VARCHAR(32) DEFAULT 'WindBondDataWeb',
    fetched_at          DATETIME NOT NULL,
    PRIMARY KEY (wind_code, cashflow_date, cash_type)
) CHARACTER SET utf8mb4;
```

---

## 第三步：分阶段验证，先最小化跑通

### Phase A — 最小化验证（只需3张表）

**目标**：跑通 `build_fixed_fair_value_panel.py`（四步面板的第一步）

**需要准备的3张表**：
1. `ibh_fct_bond_daily_features` — 至少包含1个交易日的数据
2. `ciop` — 与上表对齐
3. `wind_time_series_values` + `wind_time_series_catalog` — 至少覆盖查询日期区间

**验证命令**：
```bash
# 先用单券demo验证数据库连通性和定价逻辑
python -m china_bond_calculator.demo \
  --db-config config/db.toml \
  --code YOUR_BOND_CODE \
  --trade-date 2025-06-30

# 然后跑一天的面板验证
python scripts/build_fixed_fair_value_panel.py \
  --db-config config/db.toml \
  --start-date 2025-06-30 \
  --end-date 2025-06-30
```

### Phase B — 提升条款准确性

**目标**：减少定价误差

**追加准备**：`wind_bond_issue_primary` + `local_gov_bond_basic_info`

**验证**：跑回测脚本看误差分布
```bash
python scripts/backtest_calculator.py \
  --db-config config/db.toml \
  --trade-date 2025-06-30
```

### Phase C — 完整四步面板

**目标**：产出全套研究面板

**追加准备**：`wind_local_gov_bond_cashflow` +（可选）`wind_frn_terms`/`wind_frn_cashflow`/`cfets_daily`

**验证**：依次运行四个 build 脚本

---

## 第四步：你公司数据 → MySQL 的映射要点

| 你的数据里可能叫 | 代码期望的字段名 | 注意 |
|-----------------|----------------|------|
| 债券代码（如 230003.IB） | `windcode` / `code` | 保持一致即可 |
| 收益率（如 2.35%） | `YIELD_CNBD`（ciop表） | **存百分数**，不是小数（2.35 不是 0.0235） |
| 净价（如 100.52） | `NET_CNBD` | — |
| 票面利率（如 2.85%） | `coupon_rate_pct` | **百分数**，代码内 `/100.0` 转小数 |
| 剩余期限 | `remaining_term_years` | **年**为单位，如 4.5 年 |
| 利率类型 | `rate_type` | **必须是中文** `'固定利率'`，否则被过滤 |
| 债券类型 | `bond_type_cfets` | **必须匹配 universe.yaml** 的 labels |
| 曲线收益率值 | `value_num`（values表） | **百分数**（2.85 不是 0.0285），代码内 `/100.0` 转小数 |
| 期限映射 | `tenor_years`（catalog表） | **精确**：3M=0.25, 6M=0.5, 1Y=1.0, 5Y=5.0 |
| 日期字段 | 所有 DATE 列 | **YYYY-MM-DD** 格式 |

---

## 第五步：可能遇到的具体问题和解决

**Q1: Fair Value Panel 跑出0行结果**

检查：
```sql
-- 1. rate_type 是不是'固定利率'这几个中文字？
SELECT DISTINCT HEX(rate_type), rate_type FROM ibh_fct_bond_daily_features LIMIT 10;
-- 期望 HEX = E59BBAE5AE9AE588A9E78E87

-- 2. coupon_rate_pct 是不是 NOT NULL？
SELECT COUNT(*) FROM ibh_fct_bond_daily_features WHERE coupon_rate_pct IS NULL;

-- 3. ciop 里有没有对应的 YIELD_CNBD 和 NET_CNBD？
SELECT COUNT(*) FROM ciop WHERE YIELD_CNBD IS NULL OR NET_CNBD IS NULL;

-- 4. ibh 和 ciop 的 code + date 能 JOIN 上吗？
SELECT COUNT(*) FROM ibh_fct_bond_daily_features f
JOIN ciop c ON c.code = f.windcode AND c.date = f.trade_date;
```

**Q2: 到期日推断错误导致定价异常**

给 `wind_bond_issue_primary` 表填上 `duedate` 和 `payinterestnum`，代码在构建条款时优先用这张表的数据（`data.py:392-393`）。

**Q3: 曲线查不到（curve_date_lag_days 很大或为 None）**

检查 `wind_time_series_catalog.tenor_years IS NOT NULL`（代码有 `AND c.tenor_years IS NOT NULL` 过滤），以及 `value_num IS NOT NULL`。

**Q4: 想改用自己命名的曲线来源**

编辑 `configs/universe.yaml`：
```yaml
benchmark_source: "MyCompany_TB_Curve"   # 改成你的 source 名
```
然后在 `wind_time_series_values` 和 `wind_time_series_catalog` 表的 `source` 列使用同名。

---

**总结**：核心工作量是把公司的债券日频数据、估值数据、曲线数据灌入上述 3 张核心 MySQL 表（Phase A），字段名和格式对齐即可跑通第一阶段。不需要改代码，不需要装 Wind 终端，不需要 THS API。
