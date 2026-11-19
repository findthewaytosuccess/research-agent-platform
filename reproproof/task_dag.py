"""V1 planning data. The validator never consults a tool registry or executes a node."""
from datetime import datetime, timezone
import re
from uuid import uuid4


KINDS = (
    "clarify_requirements", "literature_search", "evidence_review", "experiment_design",
    "experiment_execution", "independent_verification", "scientific_plotting",
    "report_writing", "other",
)
TASK_FIELDS = {"id", "kind", "title", "description", "depends_on", "expected_outputs"}
TASK_ID = re.compile(r"T(?:[1-9]|1[0-2])")


class TaskPlanError(ValueError):
    """Messages are local constants or schema field names, never rejected input."""

    def __init__(self, code, detail):
        self.code = code
        super().__init__(f"{code}: {detail}")


def _text(value, field, limit, code="DRAFT_INVALID"):
    if type(value) is str:
        value = value.strip()
        if 1 <= len(value) <= limit:
            return value
    raise TaskPlanError(code, f"{field} must contain 1..{limit} characters.")


def normalize_question(value):
    return _text(value, "question", 1600, "INPUT_INVALID")


def _items(value, field, minimum, maximum):
    if type(value) is not list or not minimum <= len(value) <= maximum:
        raise TaskPlanError("DRAFT_INVALID", f"Invalid {field} list type or size.")
    return value


def _identifier(value):
    if type(value) is not str or not TASK_ID.fullmatch(value):
        raise TaskPlanError("DRAFT_INVALID", "Task identifiers must be T1 through T12.")
    return value


def topological_sort(tasks):
    """Pick the first eligible node in declaration order after every removal."""
    parents = {}
    for task in tasks:
        identifier = _identifier(task["id"])
        if identifier in parents:
            raise TaskPlanError("DRAFT_INVALID", "Duplicate task ID.")
        dependencies = [_identifier(item) for item in task["depends_on"]]
        parents[identifier] = set(dependencies)
        if identifier in dependencies or len(parents[identifier]) != len(dependencies):
            raise TaskPlanError("DAG_INVALID", "Repeated or self dependency.")
    if any(deps - parents.keys() for deps in parents.values()):
        raise TaskPlanError("DAG_INVALID", "Unknown dependency.")
    order, done = [], set()
    while len(done) < len(parents):
        for identifier, deps in parents.items():
            if identifier not in done and deps <= done:
                done.add(identifier)
                order.append(identifier)
                break
        else:
            raise TaskPlanError("DAG_INVALID", "Task dependencies contain a cycle.")
    return order


def validate_draft(draft):
    """Return a normalized independent copy. Only the fixed-depth schema is traversed."""
    if type(draft) is not dict or draft.keys() != {"tasks", "open_questions"}:
        raise TaskPlanError("DRAFT_INVALID", "Expected only tasks and open_questions.")
    tasks = []
    for node in _items(draft["tasks"], "tasks", 1, 12):
        if type(node) is not dict or node.keys() != TASK_FIELDS:
            raise TaskPlanError("DRAFT_INVALID", "Unexpected or missing task field.")
        kind = node["kind"]
        if type(kind) is not str or kind not in KINDS:
            raise TaskPlanError("DRAFT_INVALID", "Unknown task kind.")
        if type(node["depends_on"]) is not list:
            raise TaskPlanError("DRAFT_INVALID", "depends_on must be an array.")
        if len(node["depends_on"]) > 12:
            raise TaskPlanError("DAG_INVALID", "Too many dependencies for this graph.")
        tasks.append({
            "id": _identifier(node["id"]), "kind": kind,
            "title": _text(node["title"], "title", 120),
            "description": _text(node["description"], "description", 500),
            "depends_on": [_identifier(item) for item in node["depends_on"]],
            "expected_outputs": [_text(item, "expected_output", 140) for item in
                                 _items(node["expected_outputs"], "expected_outputs", 1, 5)],
        })
    questions = [_text(item, "open_question", 250) for item in
                 _items(draft["open_questions"], "open_questions", 0, 8)]
    topological_sort(tasks)
    if all(task["kind"] == "clarify_requirements" for task in tasks) and not questions:
        raise TaskPlanError("DRAFT_INVALID", "A clarification plan needs an open question.")
    return {"tasks": tasks, "open_questions": questions}


def finalize(draft, question, provider, model):
    checked = validate_draft(draft)
    tasks = checked["tasks"]
    for task in tasks:
        task["approval_required"] = task["kind"] == "experiment_execution"
    clarify = all(task["kind"] == "clarify_requirements" for task in tasks)
    return {
        "schema_version": 1, "plan_id": str(uuid4()), "question": question,
        "mode": "plan_only", "status": "needs_clarification" if clarify else "proposed",
        "execution_allowed": False,
        "generator": {"provider": provider, "model": model,
                      "strategy": "fixed_offline_template" if provider == "offline" else "llm_json"},
        "tasks": tasks, "open_questions": checked["open_questions"],
        "topological_order": topological_sort(tasks),
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
