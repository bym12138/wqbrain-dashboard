# WorldQuant BRAIN Alpha 研究模板与速查（通用开源入门版）

> 本文件供本地驾驶舱的「模板 / 诊断 / 纪律」模块读取，**严禁写入任何个人 Alpha ID 或凭据**。你可以在日常研究中按需补充自己的通用经验。

---

## 4. 常用入门骨架模板

### 4.1 基础 FastExpr 模板

```fastexpr
-- 模板 1：波动率缩放短周期反转（Price Volume）
winsorize(-returns / ts_std_dev(returns, 20), std=3)

-- 模板 2：无量纲比率 + 自身历史分位 + 行业内排名（Fundamental / Analyst / News）
group_rank(ts_rank(ts_backfill(numerator, 120) / ts_backfill(denominator, 120), 126), industry)

-- 模板 3：对称对数比 + 去极值标准化（Option / Spread）
zscore(winsorize(log(ts_backfill(field_a, 20) / ts_backfill(field_b, 20)), std=4))

-- 模板 4：零中心化 + 尾部聚焦（提升收益率与 Fitness）
signed_power(group_rank(signal, industry) - 0.5, 2)

-- 模板 5：多维度缺数兼容线性合并（先各自零中心化再合并）
a = group_rank(signal_1, industry) - 0.5;
b = group_rank(signal_2, industry) - 0.5;
add(a, b, filter=true)
```

---

## 6. 常见回测症状与排查指南

| 症状 | 常见原因 | 排查与修复方向 |
|---|---|---|
| Sub-Universe（大盘子池）偏低 | 绝对差值被高波动小盘股吸走权重，或信号只在小票有效 | 改做无量纲比率或 `log(A/B)` 消除基数差；若大盘子池明显更强可切 `TOP1000` / `TOP500` |
| Fitness < 1.0 但 Sharpe 达标 | 换手偏高或 `rank` 抹平了尾部强弱差距 | 匹配信号周期调大 `decay`；确认尾部无毒后改 `zscore(winsorize)` 或 `signed_power(rank-0.5, 2)` |
| 换手异常高 / 权重集中报错 | 字段偶发缺失导致仓位清零闪烁，或极端值占满仓位 | 加 `ts_backfill(x, N)` + `nanHandling=ON` + `group_rank` / `winsorize` |
| 与已有因子自相关 >= 0.70 | 落在同一财务维度或同一底层驱动逻辑 | 换报表维度（如利润表转现金流/资产负债表）或换周期与数据源，不靠硬调窗口磨相关 |
| 样本内强但最近一年 Test 衰减 | 吃到了单年风格/行业红利或参数过拟合 | 收紧中性化层级（如 `SECTOR` → `INDUSTRY/SUBINDUSTRY`），检查参数高原平滑性 |
| `UNITS` 单位校验警告 | 不同量纲字段直接相加减，或分母硬加常数 | 改写为同量纲无单位比率或 `log(A/B)`，避免随意加绝对常数 |

---

## 10. 通用研究纪律

1. 先提金融/经济学假设，再用 3–7 个算子的最简原型探路，不盲目堆复杂公式。
2. 每轮只改一个变量做控制实验，明确每个算子和设置（窗口、中性化、`decay`）的因果作用。
3. 回填天数与回看窗口必须匹配数据更新频率（日频常用 20d 回填，季频常用 120d 回填）。
4. 防过拟合先看样本外（Test）、逐年稳健性和邻近参数高原，连续 5–6 轮无真信号果断止损。
5. 组合构建看 4 年日收益率相关性而非累计 PnL 曲线，通过跨信息源与跨周期实现分散化。

---
