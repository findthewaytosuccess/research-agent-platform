"""Render the local R2 issue ledger, paired results and links without model calls."""

import csv
from pathlib import Path

MATRIX = {
    "01": (
        "已修复",
        "harness/actions.py; harness/loop.py",
        "动作判别、工具与论文命名空间、一次参数纠错",
        "合法旧调用继续使用；未授权来源会返回字段错误。",
    ),
    "02": (
        "部分修复",
        "paper_qa.py; literature_answer.py",
        "独立核验完整命题、极性、条件和证据身份",
        "能阻止同一判定同时支持互斥标签；真实科学判断仍会出错。",
    ),
    "03": (
        "部分修复",
        "source_spans.py; harness/reading.py; paper_qa.py",
        "原始边界、完整枚举和表格条件核对",
        "复放原截断位置与正负控制；原开放题未重新获取，复杂图表仍需单独核查。",
    ),
    "04": (
        "部分修复",
        "research_question.py; paper_qa.py",
        "有限范围审阅可得正式中立标签，保存缺口及审阅范围",
        "PubMedQA 的 maybe 仍有错分。开放检索失败不能作为封闭全集判决。",
    ),
    "05": (
        "已修复",
        "research_question.py; analyst/model.py; planner.py; harness/reading.py",
        "展示要求隔离、JSON类型和尾部校验、可审查失败记录",
        "仅能归因有原始回执的失败。四个保存请求不能代表全部21次历史异常。",
    ),
    "06": (
        "已修复",
        "harness/delegation.py; harness/loop.py; harness/recovery.py",
        "可重试读意图、已尝试次数、成功回执与副作用意图区分",
        "外部系统已经接单而本地未收到回执时，恢复会要求对账。",
    ),
    "07": (
        "已修复",
        "source_spans.py; harness/reading.py; paper_qa.py",
        "空白等价匹配返回同一原始字符串跨度与哈希",
        "重复句需要可辨位置；更改数字、单位或来源会失败。",
    ),
    "08": (
        "部分修复／外部依赖",
        "provider_health.py; papers.py; scholarly_sources.py; analyst/materials.py",
        "查询入口共享并发限制、熔断、Retry-After、恢复探测与作用域缓存",
        "公共服务仍会限流，来源可读性与授权不能由本机保证。",
    ),
    "09": (
        "部分修复",
        "analyst/model.py; analyst/materials.py; harness/recovery.py; static/deep.html",
        "区分查询轮、后端调度、已埋点HTTP尝试、获取与阅读；给改写留配额",
        "四臂比较为7题，含原5题中的2题；未复跑其余领域题，网络随时间变化。",
    ),
    "10": (
        "部分修复",
        "analyst/candidates.py; analyst/retrieval.py; analyst/pilot.py",
        "词形、语料内缩写、CPU潜在语义通道和50/100/200分层回放",
        "四个旧漏检在100位仍缺失，候选增加不保证进入可见区。实验策略需显式选择。",
    ),
    "11": (
        "部分修复",
        "paper_qa.py; harness/literature.py",
        "把问题、来源、版本、实验条件和冲突一起交给核验器",
        "原例仅做已保存来源对照及通用条件翻转控制，未确认其开放检索答案已修复。",
    ),
    "12": (
        "部分修复",
        "history_facts.py; conversation_store.py; history_answer.py",
        "缺失字段定向补检、不同实体原始操作数与确定性计算",
        "两道旧数值题分别有可复算分母和年龄证据。新的同类型问题仍可能漏字段。",
    ),
    "13": (
        "已修复（定向回归）",
        "history_facts.py; conversation_store.py",
        "同属性按有效时间选值并保留 superseded 来源",
        "需用实体和日期明确区分多笔记录；冷导入结果不代表线上长期写入成绩。",
    ),
    "14": (
        "部分修复",
        "history_facts.py; conversation_store.py",
        "有界事件范围扫描与逐项登记，排除计划、撤销、窗口外、重复记录",
        "目标烘焙样例得到4，另一个次数题仍错。未覆盖时保留已确认的下界。",
    ),
    "15": (
        "已修复（定向回归）",
        "history_facts.py; history_answer.py; conversation_store.py",
        "用户偏好单独取证，新建议和理由另存，允许历史中没有同一建议",
        "不验证实时片源目录或新论文清单；两种裁判的局限保留。",
    ),
    "16": (
        "已修复（定向回归）",
        "history_facts.py; history_answer.py",
        "从问题日期和消息日期解析周末，把实体与发生/记录时间同时绑定",
        "无时区用数据的当地日历日。区间不表示精确单日，只有计划时明确标注。",
    ),
    "17": (
        "已修复（定向回归）",
        "research_question.py; harness/loop.py",
        "文内提问进入单篇阅读；真正跨论文比较保留独立门禁",
        "核验了原故障的路由与阅读。返回标识或说明是否与人工答案完全等价另计。",
    ),
    "18": (
        "已修复（接口）",
        "paper_qa.py; research_question.py; analyst/literature_view.py",
        "主机渲染简短终答、语言、引用及失败原因",
        "格式通过不增加语义得分，QASPER 仍有错答与证据段落错误。",
    ),
    "19": (
        "已修复（接口）",
        "paper_qa.py; analyst/service.py; api/research.py; conversation.py; web.py",
        "执行状态、目标状态、证据核验、外部评分各自保存",
        "旧记录无核验字段时显示未知。HTTP、聊天及导出逐项比对。",
    ),
    "20": (
        "收益未确认，保留默认",
        "analyst/retrieval.py; analyst/pilot.py",
        "固定候选头部，把可见数、片段长度和融合回退分别对照",
        "未将备选重排设为默认；部分区间跨零、部分有负收益；783、544仅保留冻结比较。",
    ),
}
# Previous round identifiers are preserved for comparison with the original ledger.
# Each observation refers to the new run or explicitly identifies an untested capability.
PRIOR_ISSUES = (
    (
        "P01",
        "论文检索误入工具目录",
        "01,17",
        "旧动作已可解释和重放，20/20 道论文阅读题实际进入阅读。",
    ),
    (
        "P02",
        "无进展动作耗尽预算",
        "01,06,09",
        "动作纠错和重试有界，开放检索仍会耗尽配额。",
    ),
    (
        "P03",
        "选项和最终立场不一致",
        "02,18,19",
        "主机保存合法选项和独立立场，新开放题正确数仍为 0/6。",
    ),
    (
        "P04",
        "无材料时误入审阅模式",
        "01,17",
        "单篇与跨论文请求已有分路，未作全部领域的入口评测。",
    ),
    (
        "P05",
        "失败均被表述为缺材料",
        "05,06,08,19",
        "保存动作、读取、来源和预算的停止原因，外部服务可能仍不可用。",
    ),
    (
        "P06",
        "报告完成被当作回答成功",
        "18,19",
        "登录后的 HTTP、聊天和 ZIP 回执分别核对执行与回答状态。",
    ),
    (
        "R01",
        "查询扩展导致部分查询退化",
        "09,10,20",
        "保留逐题下降和配对区间，小样本未证明普遍收益。",
    ),
    (
        "R02",
        "候选集合漏掉相关论文",
        "10",
        "四个旧漏检仍未进前 100，显式潜在语义策略在前 200 找回其中三个。",
    ),
    (
        "R03",
        "重排负收益与片段裁短",
        "03,20",
        "对固定候选比较四种策略，未更换默认重排。",
    ),
    (
        "R04",
        "找到题录但缺少可核验回答",
        "02,03,08,11",
        "原可比开放题 3/13，另外六道新题 0/6。",
    ),
    (
        "M01",
        "没有召回支持会话",
        "12,14",
        "逐字段记下原文支持和补检，未召回的事实仍可能缺失。",
    ),
    ("M02", "新旧事实冲突", "13", "房贷更新有可追溯原文及版本，冷导入用于定向验收。"),
    (
        "M03",
        "命中会话后读出或聚合错误",
        "12,14",
        "旧年龄及分母可复算，事件枚举仍有错题。",
    ),
    ("M04", "未利用相关偏好", "15", "保留用户原话，新的推荐另记理由。"),
    ("M05", "正文命中但最终拒答", "15,16,18", "保留严格最终立场和原裁判的逐项结果。"),
    (
        "E01",
        "包含正确短语的矛盾答案被计为正确",
        "02,18,19",
        "记录两套记忆判读，评审来自同一提供方。",
    ),
    (
        "E02",
        "冷导入代替在线记忆链路",
        "",
        "本轮记忆基准只验冷导入。在线逐轮写入、撤回尚待独立评测。",
    ),
    (
        "S01",
        "模型传输或 JSON 解析失败",
        "05,06",
        "重放保存的原始失败请求，保留传输和解析的不同归因。",
    ),
    (
        "S02",
        "无 usage 的失败被计为零",
        "05,09",
        "已发出且缺 usage 的请求按预留上界记入统一账本。",
    ),
    (
        "S03",
        "学术 API 限流、连接失败",
        "08,09",
        "服务健康与调用分层计数可查，外部可用性仍有限制。",
    ),
    ("V01", "小样本收益区间跨零", "10,20", "输出逐样例差值、下降样例和配对区间。"),
    (
        "V02",
        "科学代码和执行基准缺测",
        "",
        "本轮未跑 AstaBench、ScienceAgentBench 或 PaperBench 的官方全流程。",
    ),
    (
        "V03",
        "提供方和样本多样性不足",
        "",
        "公开子集与单提供方是本轮限制，真实调用也不能消除这一限制。",
    ),
    (
        "O01",
        "并行变动污染基线",
        "",
        "对照冻结版本及输入，保留完整性核对结果和未触碰的既有文件。",
    ),
    (
        "O02",
        "大数据适配与依赖分散",
        "",
        "复用已落地的公开数据与评分器，未重测全量冷下载。",
    ),
)


def write_crosswalk(out, report, matrix):
    def save_csv(name, rows):
        with (out / name).open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)

    available = {row["id"] for row in matrix}
    crosswalk = []
    for code, title, links, result in PRIOR_ISSUES:
        related = ["R2-" + key for key in links.split(",") if key]
        if set(related) - available:
            raise ValueError("Unknown R2 reference in " + code)
        crosswalk.append(
            dict(id=code, issue=title, related=" / ".join(related), observation=result)
        )
    save_csv("prior-issue-map.csv", crosswalk)
    checked = report["integrity"]["checked"]
    checks = [
        (
            "01",
            "入口与兼容",
            "运行",
            "登录后的聊天、HTTP 状态及导出，旧包独立重放。",
            "../release-final/http-acceptance/receipt.json",
        ),
        (
            "02",
            "原故障和正负控制",
            "混合",
            "保存的错误请求、主机回放、真实模型与定向单测分别保留。",
            "../release-regression/control-results/recovery-and-scope.json",
        ),
        (
            "03",
            "开发、原题、确认分组",
            "运行",
            "原 120 题保留全部分母，新增论文组在求解前冻结，论文及问题去重。",
            "../scalar-after/sampling-freeze.json",
        ),
        (
            "04",
            "固定评分口径",
            "运行",
            "QASPER 固定官方评估器，包含弃答、空引文对照及可回答子集。",
            "citation-replay.json",
        ),
        (
            "05",
            "预算维度",
            "部分",
            "同 7 题四臂切换检索与 token 配额，其中 2 题来自原 5 题。",
            "acceptance.json",
        ),
        (
            "06",
            "统一成本",
            "运行",
            f"共 {report['usage']['calls']} 次，缺用量的已发送失败采用上界估算，在途 {report['usage']['inflight']}。",
            "model-calls.csv",
        ),
        (
            "07",
            "失败可查",
            "运行",
            "调用索引保留提供方、停止原因、原始请求及可用响应。",
            "model-calls.csv",
        ),
        (
            "08",
            "设计与文献对应",
            "已记录",
            "官方任务评分、引用质量、可追溯证据的用途见项目中的 ROUND2_REPAIRS.md。",
            "issue-matrix.csv",
        ),
        (
            "09",
            "明确未测能力",
            "已记录",
            "未评测线上逐轮记忆、OCR 和科学代码官方全链路。",
            "prior-issue-map.csv",
        ),
        (
            "10",
            "可审核交付",
            "已记录",
            f"20 项问题矩阵与逐题数据。冻结源码 {checked['frozen_product']} 份，基准输入 {checked['benchmark_inputs']} 份。",
            "issue-matrix.csv",
        ),
    ]
    save_csv(
        "common-checks.csv",
        [
            dict(id="EV-" + i, check=title, kind=kind, observation=obs, receipt=receipt)
            for i, title, kind, obs, receipt in checks
        ],
    )


def comparison_section(report):
    followup = report.get("citation_followup") or {}
    groups = followup.get("locked_replay", {})
    if not groups:
        return []
    lines = [
        "",
        "## 论文引用与数值核对",
        "",
        "固定先前生成的答案，只调整直接证据与背景段落的归属。新题对照则在相同输入上分别真实调用两个版本。两种结果独立报告。",
        "",
        "| 对照 | 题数 | Answer F1 前 → 后 | Evidence F1 前 → 后 |",
        "| --- | ---: | ---: | ---: |",
    ]

    def append(label, pair):
        before, after = pair["before"], pair["after"]
        lines.append(
            f"| {label} | {pair['n']} | {before['Answer F1']:.2%} → {after['Answer F1']:.2%} | {before['Evidence F1']:.2%} → {after['Evidence F1']:.2%} |"
        )

    for group, pair in groups.items():
        append("同答回放 " + group, pair)
    for tag, name in (
        ("first_live", "首次新论文实跑"),
        ("final_live", "最终新论文实跑"),
    ):
        if tag in followup:
            pair = followup[tag]
            append(name, pair)
    for tag, name in (("first_live", "首次新题"), ("final_live", "最终新题")):
        if tag in followup:
            v = followup[tag]["paired_answer"]
            lines.append(
                f"\n{name} Answer F1 的配对差值为 {v['delta']:+.2%}，95% bootstrap 区间 [{v['bootstrap95'][0]:+.2%}, {v['bootstrap95'][1]:+.2%}]。提高 {v['improved']} 题，下降 {v['regressed']} 题。"
            )
    lines.extend(
        [
            "",
            "保留问题、答案、原文偏移和原文哈希。首次新题中有一例把实验编号和其他词表大小作为 8k 的依据，主机在重放中标出了缺少对应测量值。数值补读的触发和证据都可以从逐题回执查看。",
            "",
            "[固定答案回放](citation-replay.json) · [首次盲测](citation-live-pair.json) · [冻结数值故障](saved-scalar-checks.json)",
        ]
    )
    if "final_live" in followup:
        lines.append("[最终盲测](scalar-live-pair.json)")
    if report.get("numeric_diagnostic"):
        lines.extend(
            ["", "随后在已经暴露的两道故障题上复跑了最终版本。两题独立于上述盲测计分。"]
        )
        for row in report["numeric_diagnostic"]["rows"]:
            lines.append(
                f"- {row['id'][:8]} 的原状态为 {row['prior_stance']}，重跑为 {row['stance']}。"
            )
        lines.extend(
            [
                "两次端到端诊断都遇到冻结总额度的请求预留限制，均未给出正确终答。首次停止在读取前，后一次在独立核验前。旧回执原样保留。最终版本给读取预算错误增加了稳定错误码。",
                "[两例产品回执与独立评分](numeric-diagnostic.json) · [将原始模型回复重新投入最终核验器](frozen-verdict-checks.json)",
            ]
        )
    return lines


def write_delivery(out, report, rows, original, base):
    from replay_round2_repairs import read, write

    diag = report["diagnostics"]
    recovery = read(base / "release-regression/control-results/recovery-and-scope.json")
    clean = report["clean_validation"]
    suites = report["regression"]
    confirm = report["confirmation"]
    usage = report["usage"]
    idx = {v["id"]: v for v in read(original / "issues-complete.json")}
    memory = {
        v["id"]: v
        for v in rows
        if v["phase"] == "regression" and v["family"] == "memory"
    }
    comparisons = {
        v["id"]: v
        for v in rows
        if v["phase"] == "regression" and v["family"] == "qasper"
    }

    def path(f):
        return str((base / f).resolve())

    evpath = path("release-regression/control-results/summary.json")
    rpath = path("release-regression/control-results/recovery-and-scope.json")
    mp = path("release-final/memory/scored.json")
    qp = path("release-final/qasper/scored.json")
    ip = path("confirmed/rank-controls/scored.json")
    fact = lambda k: str(((memory.get(k) or {}).get("calculation") or {}).get("result"))
    m = suites["memory"]
    q = suites["qasper"]
    p = suites["pubmedqa"]
    cl = suites["claim"]
    source_meta = read(base / "release-final/http-acceptance/receipt.json")
    proof = {
        "01": (
            f"{len(diag['action_replays'])} 条旧问题轨迹可绑定实际 read；QASPER {q['cases_read']}/{q['n']} 阅读。",
            evpath,
        ),
        "02": (
            f"30×3 个标签变体；核验后只接受一个标签的证据 {sum(len(x.get('verified', [])) == 1 for x in diag['counterfactual'])}/30，接受多个 {sum(len(x.get('verified', [])) > 1 for x in diag['counterfactual'])}/30。",
            evpath,
        ),
        "03": (
            f"原文跨度 {recovery['truncated_saved_span']}；真实旧回执和惰性材料正负控制分列。",
            rpath,
        ),
        "04": (
            f"原30题 maybe {p['per_label']['maybe']['correct']}/10；给定摘要 NOINFO {cl['per_label']['NOINFO']['correct']}/4。",
            path("release-final/pubmedqa/scored.json"),
        ),
        "05": (
            f"{sum(x.get('schema_valid', False) for x in diag['formats'])}/4 次真实重放返回合法 facts，原文件未写回。",
            evpath,
        ),
        "06": (
            f"{len(recovery['read_faults'])} 个注入回放覆盖 11411430、19103915 的暂时及持续错误；中断副作用未重复派发有独立单测。",
            rpath,
        ),
        "07": (
            f"22540518 两种空白落在 {diag['unicode']['offsets']}；篡改数值匹配结果 {diag['unicode']['tampered_match']}。",
            evpath,
        ),
        "08": (
            "查看后端的实际发出、成功、零结果、限流、缓存与跳过次数。",
            str(out / "acceptance.json"),
        ),
        "09": (
            "四臂逐题记录及实耗单列于 budget_factorial。",
            str(out / "acceptance.json"),
        ),
        "10": (
            "旧四题的 @50、@100、@200 及进入模型可见集合情况逐题保存。",
            path("release-regression/rank-controls/scored.json"),
        ),
        "11": (
            "冻结错答的已读来源、事后参考来源单列。通用冲突作用域通过 paired control。",
            rpath,
        ),
        "12": (
            f"099778bb 百分比 {fact('099778bb')}；a1cc6108 年龄差 {fact('a1cc6108')}。",
            mp,
        ),
        "13": (
            f"852ce960 严格判读 {memory['852ce960']['strict_correct']}；旧数量题 {memory['8fb83627']['strict_correct']}。",
            mp,
        ),
        "14": (
            f"88432d0a 事件清单 {len((memory['88432d0a']['calculation'] or {}).get('events', []))} 条；严格判读 {memory['88432d0a']['strict_correct']}。",
            mp,
        ),
        "15": (
            f"75832dbd 和 32260d93 严格判读分别为 {memory['75832dbd']['strict_correct']}、{memory['32260d93']['strict_correct']}。",
            mp,
        ),
        "16": (
            f"gpt4_e414231f 严格判读 {memory['gpt4_e414231f']['strict_correct']}；另有跨年和来源日期控制。",
            mp,
        ),
        "17": (
            f"430ad71a 单论文成功阅读 {comparisons['430ad71a0fd715a038f3c0fe8d7510e9730fba23']['read']}，Answer F1={comparisons['430ad71a0fd715a038f3c0fe8d7510e9730fba23']['answer_f1']:.3f}。",
            qp,
        ),
        "18": (
            f"自由回答固定终答行 {q['final_answer_line_count']}/{q['n']}，同时保存严格、原始和宽松解析诊断。",
            qp,
        ),
        "19": (
            f"真实登录的 MySQL/FastAPI，聊天、冻结研究和下载ZIP一致：{source_meta['passed']}。",
            path("release-final/http-acceptance/receipt.json"),
        ),
        "20": (
            "24 道新题的不同重排策略分别有配对区间、下降ID与同一候选下的成本记录。",
            ip,
        ),
    }
    matrix = []
    for suffix, (status, files, change, limit) in MATRIX.items():
        ident = "R2-" + suffix
        observed, receipt = proof[suffix]
        commits = (
            "ce8aa41"
            if suffix not in {"12", "13", "14", "15", "16", "04"}
            else "ce8aa41 / 1564bac / 15e6159"
        )
        if suffix in {"01", "05", "19"}:
            commits += " / 78c1426"
        if suffix in {"05", "06", "09", "19"}:
            commits += " / 086c78d"
        if suffix in {"02", "03", "04", "07", "11", "18", "19"}:
            commits += " / b5b56b3 / b738b1b / a264f79"
            files += "; paper_quantities.py; paper_qa.py"
        matrix.append(
            dict(
                id=ident,
                priority=idx[ident]["priority"],
                problem=idx[ident]["title"],
                status=status,
                owner="ReproProof / Codex",
                baseline="5b9efb2",
                implementation_commits=commits,
                product_files=files,
                change=change,
                verification=observed,
                receipt=receipt,
                remaining=limit,
                regressions="python -m unittest discover -s tests -p test_round2_checklist.py -v",
                original_cases=idx[ident]["cases"],
            )
        )
    write(out / "issue-matrix.json", matrix)
    write_crosswalk(out, report, matrix)
    with (out / "issue-matrix.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields = [k for k in matrix[0] if k != "original_cases"]
        w = csv.DictWriter(f, fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(matrix)

    def pct(v):
        return f"{v * 100:.2f}%"

    def link(file):
        return "<" + str(Path(file).resolve().as_posix()) + ">"

    lines = [
        "# ReproProof 第二轮修复与本机验收",
        "",
        "基线为 `5b9efb2`。20 项工程问题与 10 条共同验收约束均列入记录。三个开发快照的首次结果、失败及任务级预算保持独立。",
        "",
        "## 同题实跑",
        "",
        "原题已暴露，用于回归。原 120 题均有逐题状态，其中 109 题本轮通过实际产品和远程模型重跑；7 道开放文献题和 4 道检索题只保留原记录或做已有证据诊断。",
        "",
        "| 任务 | 第二轮原结果 | 本轮固定单题预算 |",
        "| --- | --- | --- |",
        f"| QASPER | Answer F1 7.74%，7/20 阅读 | Answer F1 {pct(q['Answer F1'])}，{q['cases_read']}/20 阅读，{q['final_answer_line_count']}/20 有明确终答行 |",
        f"| PubMedQA | 17/30，macro-F1 0.500 | {p['correct']}/30，macro-F1 {p['macro_f1']:.3f}，maybe {p['per_label']['maybe']['correct']}/10 |",
        f"| SciFact 给定摘要分类 | 5/10，NOINFO 0/4 | {cl['correct']}/10，NOINFO {cl['per_label']['NOINFO']['correct']}/4 |",
        f"| LongMemEval | 13/20，严格判读 13/20 | 上游 rubric {m['correct']}/20，严格判读 {m['strict_correct']}/20 |",
        f"| LitQA2 开放检索 | 0/20；本次同题子集原为 0/13 | {suites['litqa']['correct']}/13，余下 7 题未作新的开放检索 |",
        f"| SciFact 文献检索 | 20 题，分 paired/new | 本次 {suites['scifact']['denominator']} 题，V2 nDCG@10 {suites['scifact']['macro']['V2']['ndcg10']:.4f}；完整分组分母见 JSON |",
        "",
        f"QASPER Evidence F1 为 {pct(q['Evidence F1'])}，第二轮为 50.83%；恒空证据为 {pct(q['empty_evidence_f1'])}，可回答子集为 {pct(q['answerable_evidence_f1'])}。原始答复 F1 {pct(q['raw_answer_F1'])}，宽松解析 {pct(q['tolerant_answer_f1'])}。公开直读全文对照 63.09% 仍只是诊断。",
        "",
        "## 新确认题",
        "",
        "第一组在产品实现提交 ce8aa41 后冻结。后续闭集和记忆确认组再次排除此前全部同类用例；QASPER 还排除了以前用过的论文。",
        "",
        "| 确认批次 | 任务 | 数量 | 结果 |",
        "| --- | --- | --- | --- |",
    ]
    for group, items in confirm.items():
        for family, v in items.items():
            n = v.get("n", v.get("denominator"))
            value = (
                f"Answer F1 {pct(v['Answer F1'])}，Evidence F1 {pct(v['Evidence F1'])}"
                if family == "qasper"
                else f"nDCG@10 {v['macro']['V2']['ndcg10']:.4f}"
                if family == "scifact"
                else f"{v['correct']}/{n}，严格 {v['strict_correct']}/{n}"
                if family == "memory"
                else f"{v['correct']}/{n}"
            )
            lines.append(f"| {group} | {family} | {n} | {value} |")
    lines += [
        "",
        "memory-independent 的一次冷导入因同一公开会话在题内重复而失败，原分母保留。导入修复的后续回放见独立目录；两种记忆裁判均为同提供方模型。",
        "",
        "## 搜索预算与候选检索",
        "",
        "同模型、同7题、每题12次模型调用。累计产品 tokens 单列，额外模型基线和裁判另进总账。",
        "",
        "| 检索额度 | 单题 token 额度 | 正确题数 | 产品 tokens | 查询轮 / 后端调度 / 已埋点 HTTP |",
        "| --- | --- | --- | --- | --- |",
    ]
    for f in report["budget_factorial"]:
        lines.append(
            f"| {f['search_limit']} | {f['token_limit']:,} | {f['correct']}/{f['n']} | {f['charged']:,} | {f['query_rounds']} / {f['backend_dispatches']} / {f['wire_requests']} |"
        )
    rr = report["ranking"]["confirmed"]
    l = [
        "",
        "24 道新检索题上，融合回退、16候选、320字符片段相对默认模型重排的 nDCG@10 均值差和配对 bootstrap 95% 区间分别如下。",
        "",
    ]
    for k, v in rr["paired_reranking"].items():
        l.append(
            f"- {k} 为 {v['delta']:+.4f}，[{v['bootstrap95'][0]:+.4f}, {v['bootstrap95'][1]:+.4f}]。"
        )
    lines += l + [
        "",
        "四道原漏检在前100位仍未找回。扩大到200位，基线找回其中1道，实体通道找回1道，潜在语义通道找回3道。后者属于显式实验选项，默认排序保持原策略。",
        "",
        "## 问题台账",
        "",
        "| 编号 | 状态 | 改动与验收 | 尚存限制 |",
        "| --- | --- | --- | --- |",
    ]
    for row in matrix:
        lines.append(
            f"| {row['id']} | {row['status']} | {row['change']}。{row['verification']} | {row['remaining']} |"
        )
    lines += [
        "",
        "## 工程与校准",
        "",
        "指标之间不计算总分。模型、来源状态与公开题选择均会影响质量。计划、候选来源、引文定位、语义支持、外部正确性分别记录。未新增科学代码执行官方基准或 OCR 评分。",
        "",
        f"统一账本记录 {usage['calls']:,} 次调用，供应商可查 {usage['measured']:,} tokens，保守计入 {usage['accounted']:,}，缺 usage 按预留上界计入 {usage['upper_bounds']} 次，在途 {usage['inflight']}。模型为 {', '.join(usage['models'])}。本轮配置累计上限 4,000,000；第二轮原 671,636 tokens 单独保留。",
        "",
        f"[逐题结果](per-case.csv) · [20项状态与代码定位](issue-matrix.csv) · [完整分组数据和用量](acceptance.json) · [HTTP 实验回执]({link(base / 'release-final/http-acceptance/receipt.json')})",
    ]
    if clean:
        lines.append(f"[全量干净副本验收]({link(clean['file'])})")
    if clean:
        lines.extend(
            [
                "",
                f"干净副本测试 {clean['tests']} 项，通过 {clean['passed_tests']} 项，跳过 {clean['skipped']} 项。命令退出码与旧包重放明细见验收 JSON。",
            ]
        )
    lines += comparison_section(report)
    lines.extend(
        [
            "",
            "[10 项共同验收](common-checks.csv) · [上轮 25 类问题承接](prior-issue-map.csv) · [逐次模型调用](model-calls.csv)",
        ]
    )
    (out / "README.md").write_text("\n".join(lines) + "\n", encoding="utf8")
