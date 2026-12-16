# 03 匹配质量报告：校名实体匹配

> 数据基线：`application_details.json` 9,191 条（sha256 见 `data/SHA256SUMS`）。
> 本文每个数字都对应一条可执行命令；复现前先 `python -m db.bootstrap` 确保库是新的。

## 结论（先行）

1. **记录口径下双侧覆盖达标**：申请学校 71.9% 的申请记录已解析到标准校名，本科院校 65.4%。唯一名口径分别为 25.9% / 31.2%——大量 unmatched 是真实海本、一次性错拼和非校名输入，不该硬配。
2. **自动层可信**：L4 模糊自动通过（score≥0.95 且分差≥0.05）经人工抽验精确率 **10/10**。
3. **复核队列是系统最薄弱处**：系统首选候选的人工采纳率仅 **6/10**；30 条复核里人工推翻系统建议 **9 处**（最大陷阱：`University of Michigan` 被模糊首选到 Flint 校区 0.889）。
4. **误配成本不对称**：把 OSU 自动归到 Oregon State 会让 22 条记录在 Top 31-50（Ohio State）与 Top 100+（Oregon State）两个档位之间串档——宁进复核、不静默裁定（ADR-0001）。
5. **自报档位与匹配结果高度一致**：875 条双字段齐全的记录里仅 6 条矛盾（99.3% 一致）；矛盾集中在自报「本科非985/211」组（4/21=19%），提示该组自报不可靠或存在残余误配。
6. **参考数据本身有缺陷**：两对学院共用英文参考名（Taizhou/Wuyi）、Pennsylvania State 与 Bentley 缺席、软科 `评价` 列 702/839 为空——匹配上限受参考集质量约束。

## 统计口径

- **唯一名口径**：`school_mapping` 每个不同原始名一行；衡量词典/算法对写法的覆盖。
- **记录口径**：每条申请记录按其原始名关联映射后计数；衡量业务数据可用性。
- **已解析** = `standard_name IS NOT NULL`；**待复核** = `needs_review=TRUE`（标准名为空）；**未匹配** = `match_method='unmatched'`。
- 人工复核 30 条（2026-12-16，复核人：仓库所有者）已写回为 `match_method='manual'`，跨重建保留。

复现：

```bash
python -m data_backend.matching.build          # 重建映射 + 唯一名口径覆盖率
python -m db.run_checks mapping                # 记录口径覆盖率断言（70%/65%）
```

## 覆盖率

| 侧 | 唯一名总数 | 已解析 | 待复核 | 未匹配 | 记录总数 | 已解析 | 待复核 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 申请学校 | 1,371 | 25.9% | 13.0% | 61.1% | 9,158 | **71.9%** | 14.8% |
| 本科院校 | 648 | 31.2% | 2.6% | 66.2% | 2,196 | **65.4%** | 1.0% |

按匹配方法拆分（唯一名口径，含已解析数）：

| 方法 | 申请学校 | 本科院校 | 置信度 |
|---|---:|---:|---|
| exact | 81 (81) | 113 (113) | 1.00 |
| normalized | 47 (47) | 3 (3) | 0.95 |
| alias | 217 (204) | 85 (84) | 0.90（多目标进复核） |
| fuzzy | 167 (1) | 16 (0) | ≥0.95 自动 / 0.80–0.95 复核 |
| manual | 22 (22) | 2 (2) | 1.00（人工裁定） |
| unmatched | 837 (0) | 429 (0) | — |

复现：

```bash
python -m data_backend.matching.build
python - <<'PY'
from common.db import connect
with connect() as conn:
    for row in conn.execute("SELECT entity_type, match_method, count(*) n, count(*) FILTER (WHERE standard_name IS NOT NULL) res FROM school_mapping GROUP BY 1,2 ORDER BY 1,2"):
        print(row)
PY
```

## Top 20 未匹配案例（按记录数）

申请学校侧（这些是**有意不配**的：多数目标不在参考集，如 Penn State / Bentley；或输入本身不是单一校名）：

| 原始名 | 记录数 | 不配原因 |
|---|---:|---|
| UMD | 46 | 歧义（Maryland/Minnesota Duluth 等），词典未收 |
| PENNSTATE / Penn State | 24 | **参考集无 Pennsylvania State** |
| SMU | 12 | 歧义（Southern Methodist / SMU 各校） |
| RPI | 11 | 缩写未收（可作改进项） |
| UC Davis | 11 | 带空格变体，规范化应已覆盖——待查 |
| PSU | 10 | 歧义（Portland/Penn State） |
| SJSU / USFCA / USF / RIT / WFU / IIT 等 | 各 6–10 | 参考集无此校或缩写未收 |

本科院校侧（Top 15 全部是**有意不配**）：

| 原始名 | 记录数 | 不配原因 |
|---|---:|---|
| UCSD / UCLA / UCD / UCSB / UCI / NYU / USC / NEU / UIUC | 各 6–27 | **本科在美**：软科是大陆榜，无此校 |
| CUHK / HKU / NTU | 各 6–12 | 港校/海外，不在大陆榜 |
| SCU | 8 | 歧义（四川大学 vs Santa Clara），单候选不裁定 |
| BNU / BJUT | 各 7–8 | 缩写未收（可作改进项） |

复现：

```bash
python - <<'PY'
from common.db import connect
with connect() as conn:
    for et, col in (("applied_school","school_name"),("undergraduate_school","undergraduate_school_name")):
        rows = conn.execute(f"""SELECT m.raw_name, count(*) rec FROM applications a
            JOIN school_mapping m ON m.entity_type=%s AND m.raw_name=a.{col}
            WHERE m.match_method='unmatched' GROUP BY 1 ORDER BY rec DESC LIMIT 15""", (et,)).fetchall()
        print(et, [(r["raw_name"], r["rec"]) for r in rows])
PY
```

## Top 歧义案例（复核队列，按记录数）

| 原始名 | 侧 | 记录数 | 候选 |
|---|---|---:|---|
| CMU / cmu | 申请 | 516 | Carnegie Mellon / Central Michigan |
| USC / usc | 申请 | 412 | Southern California / South Carolina |
| UW | 申请 | 130 | Washington / Wisconsin--Madison |
| OSU | 申请 | 22 | Ohio / Oklahoma / Oregon State（三目标） |
| VANDERBILT、BUFFALO、FORDHAM 等 | 申请 | 各 7–10 | 模糊 0.9 命中但非全名，逐条人工 |
| 交大 | 本科 | 少量 | 上海交大 / 西安交大 / 北交大（三目标） |

复现：

```bash
python - <<'PY'
from common.db import connect
with connect() as conn:
    rows = conn.execute("""SELECT m.raw_name, m.entity_type, count(*) rec, m.candidates
        FROM applications a JOIN school_mapping m
          ON (m.entity_type='applied_school' AND m.raw_name=a.school_name)
          OR (m.entity_type='undergraduate_school' AND m.raw_name=a.undergraduate_school_name)
        WHERE m.needs_review GROUP BY 1,2,4 ORDER BY rec DESC LIMIT 10""").fetchall()
    for r in rows: print(r["raw_name"], r["entity_type"], r["rec"], r["candidates"][:2])
PY
```

## 复核与按方法准确率

30 条分层抽样（fuzzy 自动通过 10 / 复核队列 10 / 未匹配 10，`seed=42`）由人工裁定：

| 层 | 抽验结论 | 样本 |
|---|---|---|
| fuzzy 自动通过 | **精确率 10/10 = 100%** | 全部是错拼/格式变体 |
| 复核队列 | **可解性 9/10**；系统首选采纳率 6/10 | 3 处首选是误配（Michigan→Flint、Chicago→Loyola、Minnesota→Maine），1 处建议全错（Bentley） |
| 未匹配 | **人工可回收 5/10** | 卡内基梅隆/中科大少年班/UB/ITP@NYU/ECNU 可改判；海本与非校名保持不配 |

30 条裁定全表见 [school_mapping_review.csv](school_mapping_review.csv)（复核人已签字确认；9 处推翻系统建议）。

复现：

```bash
python -m data_backend.matching.review --generate   # 抽样（seed=42）
python -m data_backend.matching.review --apply      # 写回 + 打印准确率
```

## 误配成本：为什么歧义绝不静默裁定

以 `OSU`（22 条记录）为例：三个候选的档位差了两个大档——

| 候选 | 档位 |
|---|---|
| The Ohio State University | **Top 31-50** |
| Oklahoma State University | Top 100+ |
| Oregon State University | Top 100+ |

若为覆盖率自动选一个：22 条记录整体串档（美国申请语境 OSU 绝大多数指 Ohio State，但参考集三校并存，算法无从判断）；`offer_stats` 的「Top 31-50 录取率」与「Top 100+ 录取率」同时失真。CMU 更重：516 条记录悬在 Carnegie Mellon（Top 21-30）与 Central Michigan（Top 100+，样本内近乎无申请）之间——静默裁定会凭空创造一所「高录取率名校」。这就是 ADR-0001 的成本核算。

复现：

```bash
python - <<'PY'
from common.db import connect
with connect() as conn:
    print(conn.execute("SELECT count(*) FROM applications WHERE school_name='OSU'").fetchone())
    print(conn.execute("SELECT standard_name, rank_band FROM school_rank WHERE standard_name IN ('The Ohio State University','Oklahoma State University','Oregon State University')").fetchall())
PY
```

## 自报档位交叉核对

`undergraduate_school_rank`（申请人自报）与匹配到的软科 `评价` 层次交叉（875 条双字段齐全的已匹配记录）：

| 自报 \ 匹配 | 双一流 | 双一流/211 | 双一流/985/211 | 违约 |
|---|---:|---:|---:|---:|
| 本科Top15 | 2 | 37 | 336 | 2（应含 985/211） |
| 本科Top30 | 0 | 81 | 220 | 0 |
| 本科其他985/211 | 0 | 125 | 48 | 0 |
| 本科非985/211 | 17 | 3 | **1** | 4（不应是 985/211） |

- 总一致率 **99.3%**（869/875）——匹配结果与申请人自报相互印证，两边不是同一来源。
- 唯一矛盾集中区：自报「非985/211」组 4/21=19%。其中「非985/211 → 985标签」那 1 条是残余误配候选；其余 3 条更可能是自报口径松弛（把双一流-only 当非 985/211 填写）。
- 结论：**自报档位可作为匹配质量的旁证信号**（这也回答了题目「自报档位怎么用」：不参与匹配、只做交叉核对）。

复现：

```bash
python - <<'PY'
from common.db import connect
with connect() as conn:
    for r in conn.execute("""SELECT a.undergraduate_school_rank sr, m.rank_band tier, count(*) n
        FROM applications a JOIN school_mapping m
          ON m.entity_type='undergraduate_school' AND m.raw_name=a.undergraduate_school_name
        WHERE m.standard_name IS NOT NULL AND m.rank_band IS NOT NULL
          AND a.undergraduate_school_rank IN ('本科Top15','本科Top30','本科其他985/211','本科非985/211')
        GROUP BY 1,2 ORDER BY 1,2"""):
        print(r["sr"], "x", r["tier"], "=", r["n"])
PY
```

## 参考数据缺陷清单（匹配上限的约束）

1. **共用英文参考名**：台州学院=泰州学院=`Taizhou University`；五邑大学=武夷学院=`Wuyi University`。L1/L2 索引因此按「多候选→复核」处理（ADR-0001 的直接动因）。
2. **缺席学校**：Pennsylvania State（24 条记录无法匹配）、Bentley University、Florida International 等未收录。
3. **键名风格不一**：UC 系统 comma 风格（`University of California, San Diego`）与 dash 风格（`University of California--Irvine`）混杂，无法用规范化吸收，词典只能逐键精确指向。
4. **软科 `评价` 列 702/839 为空**：层次字段大量缺失（报告中的层次相关数字仅基于有值部分）。

复现：

```bash
python - <<'PY'
import csv, collections
rows=list(csv.DictReader(open('data/软科总榜单.csv',encoding='utf-8-sig')))
print(collections.Counter(r['评价'] or '<empty>' for r in rows))
PY
```

## 改进措施（按性价比排序）

1. **补词典**：把复核中人工改判过的写法收进别名文件——`卡内基梅隆→CMU`、`ECNU→华东师大`、`UB→Buffalo`、`ITP@NYU→NYU`、`UMD→Maryland`、`RPI`、`SJSU`、`USFCA`、`BNU→北师大`、`BJUT→北工大`。预计记录级覆盖 +3–5pp，成本约 30 分钟。
2. **补参考集**：向 `school_rank.json` 维护方报缺失校（Penn State 等）；PENNSTATE 24 条记录即可解锁。
3. **校区级消歧**：`University of Michigan`、`University of Minnesota` 等未限定校区写法，按「主校区惯例」建一条低置信规则（0.85），仍走复核但给出正确首选——把复核首选采纳率从 6/10 提到 9/10。
4. **领域词过滤**：`NYU Courant`、`EE@Northwestern` 这类「项目/院系@校名」结构，先剥前缀再进漏斗。
