"""Generate a plan as data; only the selected language-model client can make a request."""
import json
import os
from pathlib import Path
import re
import tempfile

from .task_dag import KINDS, TaskPlanError, finalize, normalize_question


CLARIFY = "clarify_requirements"
SEARCH = "literature_search"
REVIEW = "evidence_review"
DESIGN = "experiment_design"
RUN = "experiment_execution"
VERIFY = "independent_verification"
PLOT = "scientific_plotting"
REPORT = "report_writing"

# Each entry describes a future action, deliverable, and prerequisite to ask about.
STEPS = {
    SEARCH: ("确定文献检索范围", "围绕研究目标制定检索词、来源和纳入标准。", "候选文献及来源清单",
             "文献检索需要覆盖哪些年份、语言或研究对象？"),
    REVIEW: ("比较原文证据", "按研究条件与指标对照原文，为每条证据保留出处。", "带原文定位的证据矩阵",
             "哪些论文或版本应纳入比较？"),
    DESIGN: ("设计实验协议", "明确实验对象、基线、控制变量和可复核的指标定义。", "待审核的实验协议",
             "拟使用哪些数据、对照方法和评价指标？"),
    RUN: ("规划未来实验运行", "未来取得授权后，按冻结协议运行并保留原始观测。", "原始观测与运行记录",
          "可用的执行环境、预算和审批条件是什么？"),
    VERIFY: ("独立核验结果", "依据原始数据重新计算指标，并记录差异与缺项。", "独立核验记录",
             "请明确原始结果或 CSV、字段单位、分组口径与容差。"),
    PLOT: ("规划科研图表", "根据经核验的数据确定面板、轴、单位及误差定义。", "图表规格与绘图数据表",
           "图表应展示哪些指标及分组？"),
    REPORT: ("汇总带来源的报告", "将可定位的证据与局限写入报告，标明仍待验证的主张。", "研究报告草稿",
             "报告面向哪类读者，哪些资料可作为撰写依据？"),
    CLARIFY: ("明确研究目标", "确认研究对象、所需产物和工作范围后再细化计划。", "研究任务范围说明",
              "研究对象是什么，希望得到文献比较、实验方案、数据核验还是报告？"),
}


def _intents(clause):
    actions = set()
    if re.search(r"调研|检索|查找(?:相关)?(?:论文|文献)|搜索(?:相关)?(?:论文|文献)|文献综述", clause):
        actions.add(SEARCH)
    if re.search(r"(?:阅读|整理|比较|精读).{0,18}?(?:论文|文献)", clause):
        actions.add(REVIEW)
    design = re.search(r"设计.{0,28}?实验|实验设计|制定.{0,20}?实验方案|规划复现|复现方案", clause)
    if design:
        actions.add(DESIGN)
    if re.search(r"(?:运行|执行).{0,28}?实验", clause) or ("复现实验" in clause and not design):
        actions.add(RUN)
    if re.search(r"核验|复核|验证(?:已有)?(?:数据|结果)|重新核算", clause):
        actions.add(VERIFY)
    if re.search(r"绘图|画图|统计图|可视化", clause):
        actions.add(PLOT)
    if re.search(r"报告|整理综述|撰写总结", clause):
        actions.add(REPORT)
    return actions


def _select(question):
    # Separate a current-call restriction from a prohibition on a future task.
    text = re.sub(r"(?:本次|本轮)(?:只生成计划|不实际执行)|暂时不要执行(?!实验)", "，", question)
    positive, forbidden = set(), set()
    clauses = re.split(r"[，,。；;、！？!?\n]|并且|并|同时|然后|最后|但|以及", text)
    for clause in clauses:
        for phrase in re.split(r"(?=不要|无需|禁止|不(?!要))", clause):
            phrase = phrase.strip()
            if not phrase:
                continue
            negated = phrase.startswith(("不", "无需", "禁止"))
            actions = _intents(phrase)
            if negated and re.search(r"(?:安排|需要|新增|开展|做)(?:任何)?(?:新)?实验|(?:无需|禁止)(?:新)?实验", phrase):
                actions.update((DESIGN, RUN))
            (forbidden if negated else positive).update(actions)

    for action, prerequisites in ((SEARCH, (REVIEW,)), (RUN, (DESIGN, VERIFY)), (PLOT, (VERIFY,))):
        if action in positive:
            positive.update(prerequisites)
    if not positive or positive & forbidden:
        return [CLARIFY], bool(positive & forbidden)
    return [kind for kind in STEPS if kind in positive], False


def offline_draft(question):
    kinds, conflict = _select(question)
    ids = {kind: f"T{i}" for i, kind in enumerate(kinds, 1)}
    upstream = {REVIEW: SEARCH, DESIGN: REVIEW, RUN: DESIGN, VERIFY: RUN, PLOT: VERIFY}
    tasks, questions, used_as_parent = [], [], set()
    for kind in kinds:
        title, description, output, prerequisite = STEPS[kind]
        if kind == REPORT:
            dependencies = [task["id"] for task in tasks if task["id"] not in used_as_parent]
        else:
            parent = ids.get(upstream.get(kind))
            dependencies = [parent] if parent else []
        used_as_parent.update(dependencies)
        tasks.append({"id": ids[kind], "kind": kind, "title": title, "description": description,
                      "depends_on": dependencies, "expected_outputs": [output]})
        questions.append(prerequisite)
    if conflict:
        questions.insert(0, "请求中包含互相冲突的工作范围，请确认要保留或排除哪些步骤。")
    return {"tasks": tasks, "open_questions": questions}


PROMPT = (
    '请把用户研究目标组织为待执行任务。只返回 JSON 对象，顶层仅 tasks、open_questions。'
    '每个任务恰有 id、kind、title、description、depends_on、expected_outputs。'
    '1 至 12 个任务，id 为唯一的 T1 至 T12。depends_on 是任务 ID 数组，依赖必须构成无环图。'
    'kind 只从以下枚举选择：' + ', '.join(KINDS) + '。'
    'title 和 description 为非空字符串，上限分别为 120 和 500 字符。expected_outputs 为 1 至 5 个非空字符串，'
    '每项最多 140 字符。open_questions 是最多 8 个非空字符串，每项最多 250 字符。'
    '仅需澄清时列出具体问题。核验已有结果与文献检索可独立规划。尊重用户明确排除的动作。'
    '描述未来工作和资料缺口。不要执行研究、读文件、调用工具、提供已验证的结论或生成权限和状态字段。'
)


def _model_draft(question, provider):
    from .planner import live_client
    try:
        model, respond = live_client(provider, max_tokens=4096, timeout_seconds=35, audit_path=None)
    except Exception:
        raise TaskPlanError("MODEL_UNAVAILABLE", "无法初始化所选模型，请检查本机模型配置。") from None
    try:
        draft = respond([{"role": "system", "content": PROMPT}, {"role": "user", "content": question}])
    except Exception:
        raise TaskPlanError("MODEL_FAILED", "模型请求或 JSON 解码失败，请检查服务后重试。") from None
    return model, draft


def _literal(text):
    # A longer delimiter than every input run keeps even multiline Markdown literal.
    longest = max((len(run) for run in re.findall(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    return [fence, text, fence, ""]


def render_markdown(plan):
    generator = plan["generator"]
    lines = ["# 研究任务计划", "", "当前仅生成计划，所有步骤均待执行。", "",
             f"计划 ID：{plan['plan_id']}", "", f"状态：{plan['status']}", "",
             f"生成方式：{generator['provider']} / {generator['strategy']}", "",
             "## 研究问题", "", *_literal(plan["question"]), "## 任务（拓扑顺序）", ""]
    by_id = {task["id"]: task for task in plan["tasks"]}
    for identifier in plan["topological_order"]:
        task = by_id[identifier]
        lines.extend([f"### {identifier} · {task['kind']}（待执行）", "", *_literal(task["title"]),
                      *_literal(task["description"]), "依赖：" + ("、".join(task["depends_on"]) or "无"), ""])
        if task["approval_required"]:
            lines.extend(["未来执行实验前需要另行授权。", ""])
        lines.extend(["预期产物", ""])
        for output in task["expected_outputs"]:
            lines.extend(_literal(output))
    lines.extend(["拓扑顺序：" + " → ".join(plan["topological_order"]), "", "## 待确认问题", ""])
    for question in plan["open_questions"]:
        lines.extend(_literal(question))
    if not plan["open_questions"]:
        lines.append("当前计划没有列出额外问题。")
    return "\n".join(lines) + "\n"


def _write_file(path, payload, owned):
    # Publish a complete file without replacing a concurrently created name.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temporary = Path(temp.name)
        identity = os.fstat(temp.fileno())
        owned.append((temporary, identity))
        temp.write(payload)
    if os.name == "nt":
        # Windows rename fails for an existing destination, including on FAT.
        os.rename(temporary, path)
    else:
        os.link(temporary, path)
    owned.append((path, identity))
    temporary.unlink(missing_ok=True)


def _save(folder, files):
    owned = []
    directory_id = None
    try:
        folder.parent.mkdir(parents=True, exist_ok=True)
        try:
            folder.mkdir()
        except FileExistsError:
            raise TaskPlanError("OUTPUT_EXISTS", "请选择一个全新的输出目录。") from None
        directory_id = folder.stat()
        for name, payload in files.items():
            _write_file(folder / name, payload, owned)
    except OSError:
        for path, identity in reversed(owned):
            try:
                if os.path.samestat(identity, path.lstat()):
                    path.unlink()
            except OSError:
                pass
        try:
            if directory_id and os.path.samestat(directory_id, folder.lstat()):
                folder.rmdir()  # Only succeeds for our empty directory.
        except OSError:
            pass
        raise TaskPlanError("OUTPUT_IO_ERROR", "写入计划失败，请检查输出位置与文件系统。") from None


def plan_task(question, out, *, provider="offline", allow_remote=False):
    question = normalize_question(question)
    if provider not in ("offline", "local", "deepseek"):
        raise TaskPlanError("INPUT_INVALID", "不支持此规划 provider。")
    if provider == "deepseek" and allow_remote is not True:
        raise TaskPlanError("REMOTE_NOT_ALLOWED", "当前问题文本将发送给 DeepSeek，请显式指定 --allow-remote。")
    try:
        # Do not resolve the final component: even a dangling link is a conflict.
        folder = Path(out).absolute()
        folder.lstat()
    except FileNotFoundError:
        pass
    except (ValueError, OSError, TypeError):
        raise TaskPlanError("OUTPUT_IO_ERROR", "无法检查输出目录。") from None
    else:
        raise TaskPlanError("OUTPUT_EXISTS", "输出目标已存在，请选择新目录。")
    model, draft = (None, offline_draft(question)) if provider == "offline" else _model_draft(question, provider)
    plan = finalize(draft, question, provider, model)
    try:
        files = {"plan.json": (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                 "plan.md": render_markdown(plan).encode("utf-8")}
    except (ValueError, TypeError, OSError):
        raise TaskPlanError("OUTPUT_IO_ERROR", "无法序列化计划。") from None
    _save(folder, files)
    return {**{key: plan[key] for key in ("plan_id", "mode", "status", "execution_allowed", "topological_order")},
            "provider": provider, "task_count": len(plan["tasks"]), "output_dir": str(folder),
            "plan_json": str(folder / "plan.json"), "plan_markdown": str(folder / "plan.md")}
