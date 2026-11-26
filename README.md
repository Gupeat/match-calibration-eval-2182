# 匹配校准评估集（候选交付）

本仓库为【S6-CAL-010】的候选交付：构建 4000 对“需求卡—候选会员”匹配校准评估集，定义 0–3 相关性标注规范，并提供可复现的真实 PostgreSQL 16 迁移、独立重算验证器和反例验收。

## 重要声明：独立 AI 标注

- 两名标注员 A、B 是互相不可见的独立标注会话；每批一个会话，只读规范与该批材料，不读对方输出、生产分、排名或脚本。第三人裁决是另一个独立会话，只读分歧材料。
- 所有需求卡、候选、证据文本均为虚构，不包含真实企业名称、真实个人信息、联系方式或外部链接。
- kappa 衡量两个独立标注会话之间的一致性，`不是真人标注`，不能用于证明真实业务标注质量。原始标注、裁决、会话记录与哈希随包交付。
- 最终标签与反馈事件映射的参考一致率为 3964/4000（99.1%），36 对刻意偏离；该比率只作披露，不参与标签生成。事件只决定入集与材料中的证据叙述，`relevance` 只来自原始标注文件；高一致率反映证据叙述较明确，不代表真人标注可靠性。

## 范围

包含：

- Alembic 迁移：`calib.match_eval` 表、标准列、9 个特征列、分数、排名、两个原始标注列、最终等级、标注来源和裁决记录。
- 4000 对虚构评估数据（200 张需求卡 × 每卡 20 个候选），CSV 与数据库同一数据源。
- 0/1/2/3 四级相关性标注规范，每级 3 个正例和 3 个反例，共 24 个示例。
- 从原始标注列重算 Cohen's kappa 的脚本，门槛 0.60。
- 从 9 个特征独立重算 `production_score` 和 `production_rank` 的验证器。
- 真实 PostgreSQL 16 上可复跑的验收脚本（启动时写 started 记录，结束时写 PASS/FAIL），以及事务内负例探针。

不包含：

- 真实标注、真实客户反馈或真实 S3-MATCH 服务调用。
- 对外 HTTP 接口、鉴权、配额或发布流程。
- 生产撮合算法本身；本仓库只消费特征并验证校准集。

## 快速开始

要求 Python 3.11+、PostgreSQL 16。依赖见 `pyproject.toml`。

```bash
python -m venv .venv
# 激活虚拟环境后安装
pip install -e ".[test]"

# 指向一个 PostgreSQL 16 数据库；仅使用环境变量，不写入配置文件
export DATABASE_URL="postgresql+psycopg2://USER:PASSWORD@127.0.0.1:5432/DBNAME"
alembic upgrade head

# 不连接现成数据库时，运行临时 PostgreSQL 16 全量验收
python scripts/run_acceptance.py
```

`run_acceptance.py` 会启动临时 PostgreSQL 16、执行迁移、跑测试、重算与扫描，并把证据写入 `artifacts/`。启动时写 `artifacts/acceptance-started.json`（STARTED，不是失败记录），结束时写最终 PASS/FAIL。

## 数据与表结构

- 数据文件：`data/match_eval_4000.csv`（UTF-8，4000 行 + 表头）；反馈事件侧表 `data/feedback-events.csv`；反馈汇总 `data/feedback-summary.json`；可阅读材料 `data/demand-cards.json`、`data/candidates.json`、`data/annotation/materials/batch-01.txt…batch-08.txt`。
- 标注来源：两名标注员 A、B 由独立会话按批标注，原始结果在 `data/annotation/raw/annotator-a.jsonl` 与 `annotator-b.jsonl`；A!=B 的 25 对由独立裁决会话 `ADJ-01` 裁决，结果在 `data/annotation/raw/adjudicator.jsonl`。最终 `relevance` 只来自这些原始文件，不由事件公式重造。
- 业务反馈事件仍为模拟记录，只用于决定哪些配对进入评估集并作为材料中的证据叙述；无反馈配对排除。事件映射只计算参考一致率，不决定标签。
- 一致性规则：A==B 记为 `consensus`，最终等级取一致值；A!=B 记为 `adjudicated`，最终等级取第三人裁决值。kappa、分歧数、裁决数、raw 哈希与会话记录见 `data/annotation/annotation-summary.json` 与 `data/annotation/sessions.json`。
- 表：`calib.match_eval`，主键 `id`，标准列包括 `org_id`、`site_id`、`created_at`、`created_by`、`updated_at`、`deleted_at`（软删除）。
- 唯一约束：`(demand_pid, candidate_pid)`、`(demand_pid, production_rank)`。
- 标注来源：`consensus`（A/B 一致）或 `adjudicated`（A/B 不一致，由 ADJ-01 裁决）。
- `is_simulated` 固定为 `true`；`dataset_version` 当前为 `sim-calib-1`。

### 相关性等级

| 等级 | 业务证据 |
| --- | --- |
| 3 | 进入撮合或成交 |
| 2 | 会员经理复核采纳 |
| 1 | 会员表示感兴趣 |
| 0 | 复核驳回或会员不感兴趣；无反馈不入集 |

完整定义、边界和 24 个示例见 `docs/ANNOTATION-SPEC.md`。

### 分数与排名

`production_score` 为 9 个特征分项的加权和，权重合计 1.00：

| 特征列 | 权重 |
| --- | --- |
| `label_match_score` | 0.18 |
| `track_similarity` | 0.14 |
| `market_overlap` | 0.10 |
| `cooperation_overlap` | 0.10 |
| `semantic_similarity` | 0.16 |
| `activity_score` | 0.10 |
| `historical_success_rate` | 0.12 |
| `learning_behavior_bonus` | 0.05 |
| `event_participation_bonus` | 0.05 |

分数保留 4 位小数；每张需求卡内按分数降序排名 1–20，同分按 `candidate_pid` 升序打破平局。验证器从 9 个原始特征重算分数和排名，不信任落库值。

## 标注流程

1. 两名标注员 A、B 由互相不可见的独立会话按批生成原始等级；每批只读规范与该批材料。
2. 从原始 `annotator_a_label`、`annotator_b_label` 两列重算未加权 Cohen's kappa，门槛 0.60。
3. A==B 记为 `consensus`，最终等级取一致值。
4. A!=B 必须由独立裁决会话 `ADJ-01` 给出最终等级，并在 `adjudication_note` 记录 `A=`、`B=`、证据要点与理由。
5. 无反馈配对不进入评估集；事件映射只作参考一致率，不覆盖独立标注结果。

## S3-MATCH 对接点

本单不调用真实 S3-MATCH。对接点定义在 `app/s3_match.py`：

- 生产适配器实现 `CandidateSource.candidates_for(demand_pid)`，返回候选 `candidate_pid` 和 9 个原始特征值。
- 评分和排名由 `app/calibration.py` 统一计算；适配器不得直接提供 `production_score` 或 `production_rank`。
- 真实接入时，反馈事件应由反馈适配器从业务系统读取，保留原始证据，并按本规范映射为 3/2/1/0；本单**不实现**该真实适配器。
- 本单的反馈事件由生成脚本模拟并保存在 `data/feedback-events.csv`，用于决定哪些配对进入评估集并提供材料证据；不得把模拟事件当作真实客户反馈，也不得用事件映射覆盖独立标注结果。
- 当前 `CsvCandidateSource` 只是读取虚构 CSV 的接口桩，用于测试；替换为真实 S3-MATCH 适配器时不应改变评估集 schema。

## 验证与证据

```bash
# 1) 生成器可逐字节复现
python scripts/generate_eval_set.py --check

# 2) 从原始标注列重算 kappa（可加 --database-url）
python scripts/compute_kappa.py

# 3) 原始标注/裁决与 CSV 逐行一致性
python scripts/check_feedback.py

# 4) 规范计数与边界校验
python scripts/check_spec.py

# 5) PII 扫描
python scripts/scan_pii.py

# 6) 数据库独立重算（需要 DATABASE_URL）
python scripts/validate_eval.py --database-url "$DATABASE_URL"

# 7) 全量验收（临时 PG16，写 started 记录后给最终 PASS/FAIL）
python scripts/run_acceptance.py
```

验收证据包括：迁移 revision 与 PostgreSQL 版本、4000/200/20 行统计、kappa 重算值、裁决覆盖、raw 标注与 CSV 逐行一致性、无反馈排除计数、规范 12 正 + 12 反、PII 扫描、CSV 哈希/大小，以及事务内负例导致验证器失败的结果。详见 `artifacts/ACCEPTANCE.md` 和 `artifacts/evidence-manifest.json`。

## 已知限制

- 标注员和裁决员是独立 AI 标注会话，不是真人；反馈事件也是模拟的。任务未提供真人标注资源，本候选明确声明这是独立 AI 标注流程，不构成真人标注质量证明。
- 本单没有真实反馈适配器；真实接入时必须由业务系统提供事件与原始证据，不能复用这里的模拟 CSV 冒充真实反馈。
- S3-MATCH 仅有接口桩，没有真实服务联调；真实接入需要实现 `CandidateSource` 并补充契约测试。
- 生成 400 个虚构候选池，实际交付集使用其中 385 个；200 张需求卡与候选均为本单虚构材料，卡面正文在 `data/demand-cards.json`，候选简况在 `data/candidates.json`；不代表真实供给规模。
- 单个组织/站点维度的多租户行级隔离不在本单范围；标准列已预留，但本单不实现鉴权。
- 未引入 HTTP/API 运行面；统一约定中的 FastAPI 等组件在本单无对应需求。
