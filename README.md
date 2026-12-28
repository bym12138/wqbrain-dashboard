# WorldQuant BRAIN Offline Alpha Research Dashboard

一套面向 **WorldQuant BRAIN** 研究者的**本地离线可视化驾驶舱与研究工具箱**。  
单文件零外链（Zero-CDN）生成离线 HTML 看板，支持从 BRAIN 账号同步个人 Alpha 数据，提供 **4 年日收益相关性热力图、5 年 PnL 对比、4,367 字段毫秒检索、FastExpr 表达式 AST 分步拆解、错题本、提交前体检与美东 Streak 守护**。

> **隐私与安全声明**
> - 本项目**绝不自动提交任何 Alpha**（代码库内刻意不包含 `submit` 调用，所有提交均需人工在官网确认）。
> - 登录凭据、个人 Alpha 数据与研究笔记全部默认在 `.gitignore` 中隔离，仅存于你本地硬盘；仓库仅包含通用工具代码、中文术语词典与虚构 Demo 示例。

---

## 界面预览（Demo 示例数据）

> 以下截图均由 `python3 build_dashboard.py --demo` 使用虚构示例数据生成，不含任何个人真实 Alpha。

### 1. 已上线组合总览 & 金字塔倍率覆盖
![已上线组合总览](docs/screenshots/01-portfolio-overview.png)

### 2. 5 年累计 PnL 净值对比 & 4 年日收益相关性热力图
![PnL 曲线与相关性热力图](docs/screenshots/02-pnl-and-correlation.png)

### 3. FastExpr 表达式 AST 分步拆解实验室
![FastExpr 表达式拆解实验室](docs/screenshots/03-expression-lab.png)

### 4. 数据集探索地图 & 4,367 字段毫秒检索
![数据集与 4367 字段地图](docs/screenshots/04-datasets-fields.png)

### 5. 错题复盘库 & 模板速查
![错题复盘库](docs/screenshots/05-error-notebook.png)

---

## 核心功能一览

1. **护眼双主题单文件看板（`dashboard/index.html`）**
   - 默认暖米纸浅色主题（`#F3EEE3`）+ 右上角一键切换暖炭暗夜模式，零外部 CDN，离线双击即可打开。
2. **总览与组合分析**
   - ACTIVE 列表、USA `delay=1` 金字塔倍率覆盖表、多因子累计 PnL 曲线对比、基于日期对齐的 **4 年日收益率相关性热力图**。
3. **数据集 & 4,367 字段地图**
   - 覆盖 USA `TOP3000` `delay=1` 常用数据集与 4,367 个字段（含中文注释），支持毫秒级搜索、覆盖率/热度筛选与使用状态高亮，并可点击字段记录笔记。
4. **FastExpr 表达式拆解实验室（Expression Lab）**
   - 自动解析 FastExpr 语法树（AST），生成 `Step 1 → N` 逐层变换链路卡片；悬停/点击算子与字段浮现中文白话解释，帮你快速读懂复杂表达式；支持查看单条净值曲线与对 ACTIVE 的日收益相关性。
5. **错题本、候选池与研究模板**
   - 按常见失败原因（`Sub-Universe`、`Sharpe`、`Fitness`、换手异常、高相关、样本外衰减等）自动归类历史模拟记录；候选池按**独立信号簇**去重计数（避免同信号调参变体重复计数）。
6. **本地笔记双向同步 & 美东 Streak 日历**
   - 网页内随手记录的笔记存入浏览器 `localStorage`，支持导出并通过 `--merge-notes` 永久合并回本地 JSON；内置北京/美东双时钟与近 28 天美东打卡日历。

---

## 30 秒免登录体验（Demo 模式）

无需配置 BRAIN 账号，克隆后即可用内置的虚构示例数据预览完整看板效果：

```bash
git clone https://github.com/bym12138/wqbrain-dashboard.git
cd wqbrain-dashboard

python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 用内置虚构 Demo 数据生成看板并自动用浏览器打开
python3 build_dashboard.py --demo --open
```

---

## 连接你自己的 WorldQuant BRAIN 账号

### 1. 配置本地登录凭据（不会被 Git 追踪）

```bash
cp config/brain_user_config.example.json config/brain_user_config.json
```

编辑 `config/brain_user_config.json`，填入你的 BRAIN 邮箱和密码（或者直接通过环境变量 `WQ_BRAIN_USERNAME` / `WQ_BRAIN_PASSWORD` 传入）：

```json
{
  "credentials": {
    "email": "your_email@example.com",
    "password": "your_password"
  }
}
```

*(推荐启用内置防泄露 Git Hook，防止以后误提交凭据或个人 Alpha ID：)*
```bash
git config core.hooksPath .githooks
```

### 2. 一键同步全部 Alpha 并生成你的个人看板

```bash
# 首次运行可先检查配置和依赖（不联网）
python3 run_evolve_skill.py --check

# 同步平台上所有 Alpha 的指标、检查项与 PnL，并自动生成 dashboard/index.html
python3 run_evolve_skill.py

# 打开生成的离线看板
python3 build_dashboard.py --open
```

如果后续你在浏览器看板里写了笔记，点击页面里的「导出笔记 JSON」，再运行以下命令即可合并到本地 `config/alpha_notes.json`：

```bash
python3 build_dashboard.py --merge-notes ~/Downloads/alpha_notes_export.json --open
```

---

## 其他附带实用脚本

| 脚本 | 作用 | 常用命令 |
|---|---|---|
| `build_dashboard.py` | 生成离线看板 HTML（支持 `--demo` / `--open` / `--merge-notes`） | `python3 build_dashboard.py --open` |
| `run_evolve_skill.py` | 拉取平台全量 Alpha 到本地 `alpha_db.json`，写日志、刷新看板并备份 | `python3 run_evolve_skill.py` |
| `check_submission.py` | 提交前体检（核对平台检查项、4Y 日收益自相关与候选池独立信号数；**不会提交**） | `python3 check_submission.py <alpha_id>` / `--stockpile` |
| `run_batch_sim.py` | 批量回测运行器（支持断点续跑、缓存复用、默认隐藏 Test 年防过拟合） | `python3 run_batch_sim.py examples/demo_batch.json --dry-run` |
| `run_daily_streak.py` | 按美东时间（`America/New_York`）检查当日是否已有模拟，未模拟则跑 1 条轻量保活 | `python3 run_daily_streak.py` |
| `backup_private.py` | 将不进 Git 的个人笔记与研究日志打包备份至 `backups/private/`（保留最近 60 份） | `python3 backup_private.py` |

> **macOS 每日定时保活（可选）**：`config/com.wqbrain.daily-streak.plist` 提供了 `launchd` 配置模板，将其中 `/path/to/wqbrain-dashboard` 替换为你的实际路径后复制到 `~/Library/LaunchAgents/` 即可。WorldQuant BRAIN 按**美东时间 00:00**（冬令时北京时间 13:00 / 夏令时 12:00）切日，模板默认在北京时间 15:00 检查。

---

## 新手入门 & 顾问面试小建议

> 📄 完整版备考与面试复盘笔记见：[docs/interview-experience.md](docs/interview-experience.md)

如果你正在入门 WorldQuant BRAIN 或准备顾问面试，可以按这条最省力的路线来：

1. **打牢官方基础**：把官网的 **Tutorial** 亲手做一遍，再把 **Learn** 板块系统看一遍，基础指标、回测规则和大部分高频操作符基本就够用了。
2. **重理解、不死背**：与其背十几个复杂表达式，不如挑 **2–3 个不同数据源/不同周期的代表作**，彻底讲清楚：
   - 背后的**经济学/市场直觉**（赚的是什么钱）；
   - 每个算子**为什么这样写**（例如：为什么用比率或 `log(A/B)` 消除规模/波动基数差、什么时候用 `rank` 什么时候用 `zscore(winsorize)`、为什么 `group_rank - 0.5` 零中心化后再用 `signed_power`、为什么 `ts_backfill` 和 `decay` 要匹配数据更新频率和信号周期）；
   - 真实的**排坑与迭代过程**（如修复大盘子池 Sub-Universe、平衡换手与单笔毛利 Margin、降低日收益自相关、排查过拟合与样本外衰减）。
3. **善用表达式拆解实验室**：把不熟悉的公式放进本看板的 Expression Lab 里看逐层 AST 拆解和中文词典释义，很快就能形成直觉。

---

## 运行单元测试

```bash
python3 -m unittest discover -s tests
```

---

## 项目结构

```text
wqbrain-dashboard/
├── build_dashboard.py              # 单文件离线看板生成器（支持 --demo）
├── run_evolve_skill.py             # 一键同步平台 Alpha + 刷新看板 + 本地备份
├── check_submission.py             # 提交前自相关与检查项体检（绝不自动提交）
├── run_batch_sim.py                # 可断点续跑的批量回测脚本
├── run_daily_streak.py             # 美东时区每日 Streak 守护脚本
├── backup_private.py               # 私有笔记/日志本地 zip 备份
├── wqlib/                          # 核心共享库（API、相关性、检查项、候选分簇）
├── config/
│   ├── brain_user_config.example.json  # 登录凭据配置模板
│   ├── submission_rules.json           # 提交体检阈值配置
│   ├── dashboard_glossary.json         # 中文量化术语与算子词典
│   ├── field_desc_zh.json              # USA TOP3000 D1 字段中文释义
│   └── com.wqbrain.daily-streak.plist  # macOS launchd 定时任务模板
├── examples/
│   ├── demo_alpha_db.json          # 虚构 Demo 回测库（供 --demo 免登录预览）
│   ├── demo_alpha_notes.json       # 虚构 Demo 笔记
│   └── demo_batch.json             # 批量回测配置示例
├── .agents/skills/wq-alpha-research/
│   ├── SKILL.md                    # 通用入门模板、诊断表与研究纪律
│   ├── scripts/evolve_skill.py     # 核心同步逻辑
│   └── references/                 # USA TOP3000 D1 字段目录
├── .githooks/pre-commit            # 防泄露 Git 钩子（拦截凭据与个人 Alpha ID）
└── tests/                          # 单元测试
```

---

## License

[MIT](./LICENSE)
