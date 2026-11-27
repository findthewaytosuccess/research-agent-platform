"""HTTP contracts. Use exclude_unset when passing optional values to the existing services."""

from typing import Annotated, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Identifier = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Provider = Literal["auto", "offline", "deepseek", "local"]


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    @model_validator(mode='before')
    @classmethod
    def session_model_policy(cls, value):
        from ..auth.access import active_access, normalize_payload
        value = normalize_payload(value)
        if active_access.get() and isinstance(value, dict) and 'provider' in cls.model_fields and 'provider' not in value:
            value = {**value, 'provider': active_access.get().provider}
        return value


class ErrorResponse(BaseModel):
    error: str


class JobReceipt(BaseModel):
    id: str
    status: str
    chat_id: str


class PairedSpec(Payload):
    claim: dict
    parameters: dict


class JobRequest(Payload):
    question_limit: ClassVar[int] = 1600
    question: str = Field(description="科研问题，去除首尾空白后最多 1,600 字符。")
    sources: list[str] = Field(max_length=12)
    cases: list[str] = Field(max_length=5)
    max_actions: int = Field(ge=1, le=32)
    max_experiments: int = Field(ge=0, le=5)
    mode: Literal["agent", "legacy"] = "legacy"
    provider: Provider = "offline"
    intent_provider: Literal["auto", "model", "jev", "offline"] = "model"
    network: bool = True
    embedding: Literal["fastembed", "lexical"] = "fastembed"
    paper_limit: int = Field(default=5, ge=1, le=8)
    source_scope: Literal["auto", "selected", "expand"] = "auto"
    chat_id: str | None = None
    mcp_servers: list[str] = Field(default_factory=list, max_length=4)
    paper_refs: list[str] = Field(default_factory=list, max_length=4)
    upload_ids: list[str] = Field(default_factory=list)
    collection: str = "默认文库"
    folder_id: Identifier | None = None
    chat_project_id: Identifier | None = None
    reproduction_execute: bool = True
    plot_request: dict | None = None
    paired_spec: PairedSpec | None = None
    idea_id: str | None = None
    manuscript_run: str | None = None
    template_id: str | None = None
    template_stage: str = "default"
    submission_id: str = ""

    @field_validator("question")
    @classmethod
    def question_size(cls, value):
        limit = cls.question_limit
        if not 1 <= len(value.strip()) <= limit:
            raise ValueError(f"请输入 1–{limit} 字符的科研问题。")
        return value


class MemoryVersion(Payload):
    project: Identifier
    private: bool
    revision: int = Field(ge=0)


class TurnRequest(JobRequest):
    memory_at: MemoryVersion | None = None
    question_limit: ClassVar[int] = 16000
    question: str = Field(description="会话消息，去除首尾空白后最多 16,000 字符。")
    chat_id: Identifier
    request_id: Identifier
    dataset: str | None = None
    project_review: bool = False
    command: str | None = None
    target: str | None = None
    edit: list[dict] | None = None


class ChatCreate(Payload):
    title: str = "新研究"
    project_id: Identifier | None = None


class ChatRename(Payload):
    title: str


class ChatMove(Payload):
    project_id: Identifier | None


class Upload(Payload):
    chat_id: Identifier
    name: str
    content: str


class AttachPDF(Payload):
    paper_id: str
    content: str


class SaveResearch(Payload):
    chat_id: Identifier
    job_id: str
    collection: str = "默认文库"
    folder_id: Identifier | None = None


class ExportLibrary(Payload):
    collection: str | None = None
    folder_id: Identifier | None = None
    unfiled: bool = False


class FolderName(Payload):
    name: str


class CreateFolder(FolderName):
    parent_id: Identifier | None = None


class FolderMembership(Payload):
    paper_ids: list[str] = Field(min_length=1, max_length=100)
    operation: Literal["add", "remove", "move"]
    source_id: Identifier | None = None


class LibraryUpdate(Payload):
    paper_id: str
    tags: list[str] | None = None
    reading_status: str | None = None
    notes: str | None = None
    collection: str | None = None


class TemplateSelection(Payload):
    template_id: str | None = None
    template_stage: str = "default"
    submission_id: str = ""


class WritePaper(TemplateSelection):
    idea_id: str
    provider: Provider = "auto"
    formats: list[Literal["latex", "docx"]] = Field(default_factory=lambda: ["latex", "docx"], min_length=1)
    diagram_engine: Literal["svg", "visio", "none"] = "svg"
    chat_id: str | None = None
    request: str = Field(default="", max_length=1600)


class FormatPaper(TemplateSelection):
    source_run: str
    request: str = Field(min_length=1, max_length=1600)
    provider: Provider = "auto"
    chat_id: str | None = None


class FigureSpec(Payload):
    spec: dict
    engine: str = "svg"


class FigureJob(Payload):
    spec: dict | None = None
    chat_id: str | None = None
    upload_ids: list[str] = Field(default_factory=list)
    resume: str | None = None
    patch: dict | None = None


class CancelJob(Payload):
    job_id: str


class ReproductionContinuation(Payload):
    study_dir: str
    chat_id: str | None = None


class StudySubmission(Payload):
    request: dict | None = None
    session: str | None = None
    instruction: str = ""
    material: list[str] = Field(default_factory=list)
    selected: str | None = None
    budget: dict | None = None
    scope: dict | None = None
    mode: str | None = None

    @model_validator(mode="after")
    def needs_request_or_session(self):
        if not self.session and self.request is None:
            raise ValueError("请选择研究会话或提交研究请求")
        return self


class ConversationStudy(StudySubmission):
    chat_id: Identifier | None = None
    request_id: Identifier | None = None
    bind_only: bool = False


class IdeaFields(Payload):
    title: str = ""
    research_question: str = ""
    motivation: str = ""
    hypothesis: str = ""
    proposed_method: str = ""
    expected_contribution: str = ""
    limitations: str = ""
    tags: list[str] = Field(default_factory=list)
    authors: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    evidence_paths: list[str] = Field(default_factory=list)
    status: str = "idea"
    language: str = "zh"
    allow_remote: bool = False


class CreateIdea(IdeaFields):
    title: str


class UpdateIdea(IdeaFields):
    idea_id: str


class MCPConfig(Payload):
    config: dict


class MCPServer(Payload):
    server: str


class MCPCall(MCPServer):
    tool: str
    arguments: dict


class MCPResource(MCPServer):
    uri: str


class MCPPrompt(MCPServer):
    name: str
    arguments: dict | None = None
