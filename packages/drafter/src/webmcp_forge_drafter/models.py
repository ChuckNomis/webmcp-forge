"""Pydantic mirror of scan-result.schema.json (draft manifest v2)."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_serializer, model_validator
from pydantic.json_schema import SkipJsonSchema

# Same pattern as manifest.schema.json (navigate_to and available_on items); pydantic's regex
# engine has no look-ahead.
_NAVIGATE_TO = re.compile(r"^/(?![/\\])\S*$")


SiteKind = Literal["shop", "booking", "content"]  # webmcp_forge_schema.checklist.SITE_KINDS
# #497: code writes it (fallbacks.py), so the model's schema never shows it.
Fallbacks = SkipJsonSchema[dict[str, list[str]] | None]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Limits(_Model):
    max_pages: int = Field(ge=1)
    max_depth: int = Field(ge=0)
    max_actions_per_page: int = Field(ge=0)
    allow_mutations: bool


class TokenUsage(_Model):
    """`input_tokens` already includes cached tokens; the cache fields say how many of those they were."""

    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens: int | None = Field(default=None, ge=0)


class CodeStamp(_Model):
    """Which checkout made a draft (webmcp_forge_schema.code_stamp, #341)."""

    commit: str | None
    dirty: bool | None

    @model_serializer
    def _both_keys(self) -> dict[str, Any]:
        return {"commit": self.commit, "dirty": self.dirty}   # nulls mean "not a checkout"; exclude_none must keep them


class ScanInfo(_Model):
    site_id: str = Field(min_length=1)
    target_url: str = Field(min_length=1)
    started_at: str
    finished_at: str
    scanner_version: str
    limits: Limits
    model: str = Field(min_length=1)
    main_jobs: list[str] | None = None  # written by code (agent._with_scan)
    token_usage: TokenUsage
    code: CodeStamp | None = None  # written by code (agent._with_scan, #341)


class Csrf(_Model):
    """Where the loader reads the CSRF token at call time (a csrf_sources entry) and how it sends it."""

    # C3. `from` is a Python keyword: the field is `from_` with the alias `from`, read and written
    # as `from` in JSON (serialize_by_alias also covers a plain model_dump in agent._with_scan).
    model_config = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True,
                              serialize_by_alias=True)

    from_: Literal["cookie", "meta", "input"] = Field(alias="from")
    name: str = Field(min_length=1)
    send_as: Literal["header", "field"]
    key: str = Field(min_length=1)


_ALIASED = ConfigDict(extra="forbid", validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)
_HEADER_NAME = r"^[A-Za-z0-9!#$&'*+.^_`|~-]+$"
_JSON_PATH = r"^[^.\s]+(\.[^.\s]+)*$"
_SAME_ORIGIN_PATH = re.compile(r"^/(?![/\\])\S*$")


class AuthRead(_Model):
    """Where in a pass request's answer the value is: a dotted JSON path, or a response header."""

    model_config = _ALIASED

    json_path: str | None = Field(default=None, alias="json", max_length=128, pattern=_JSON_PATH)
    header: str | None = Field(default=None, max_length=64, pattern=_HEADER_NAME)

    @model_validator(mode="after")
    def _exactly_one(self) -> AuthRead:
        if (self.json_path is None) == (self.header is None):
            raise ValueError("read needs exactly one of json and header")
        return self


class AuthRequestSource(_Model):
    """A secret read from the answer of a same-origin request (cookies are sent)."""

    model_config = _ALIASED

    from_: Literal["request"] = Field(alias="from")
    method: Literal["GET", "POST"]
    path: str = Field(min_length=1)
    body: Any = None
    encoding: Literal["json", "form"] | None = None
    csrf: Csrf | None = None
    read: AuthRead

    @field_validator("path")
    @classmethod
    def _same_origin_path(cls, value: str) -> str:
        if not _SAME_ORIGIN_PATH.fullmatch(value):
            raise ValueError("a pass request path must be a same-origin path starting with one '/'")
        return value


class AuthPageSource(_Model):
    """A secret read from the page: a cookie, a meta tag or a storage key (by name)."""

    model_config = _ALIASED

    from_: Literal["cookie", "meta", "local_storage", "session_storage"] = Field(alias="from")
    name: str = Field(min_length=1, max_length=256)
    json_path: str | None = Field(default=None, alias="json", max_length=128, pattern=_JSON_PATH)


AuthSource = AuthRequestSource | AuthPageSource


class AuthSend(_Model):
    header: str = Field(max_length=64, pattern=_HEADER_NAME)
    prefix: str | None = Field(default=None, max_length=32, pattern=r"^[ -~]*$")


class AuthExtraHeader(_Model):
    name: str = Field(max_length=64, pattern=_HEADER_NAME)
    value: AuthSource
    on_methods: list[Literal["GET", "POST", "PUT", "PATCH", "DELETE"]] | None = Field(default=None, min_length=1)


class Auth(_Model):
    """How the loader gets and shows the login pass for tools with `request.auth` (loader slice 5)."""

    token: AuthSource
    send: AuthSend
    renew_on: list[Annotated[int, Field(ge=400, le=599)]] | None = Field(default=None, min_length=1, max_length=8)
    send_to: list[Annotated[str, Field(pattern=r"^https?://[^/?#\s]+$")]] | None = Field(default=None, max_length=8)
    extra_headers: list[AuthExtraHeader] | None = Field(default=None, max_length=8)


class ApiRequest(_Model):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(min_length=1)
    query: dict[str, Any] | None = None
    body: Any = None
    # C3: absent means json; form sends the body as application/x-www-form-urlencoded.
    encoding: Literal["json", "form"] | None = None
    csrf: Csrf | None = None
    # Slice 5: the tool needs the login pass described by the manifest's `auth` block.
    auth: bool | None = None


class OutputFields(_Model):
    """#4: the fields of the answer that a read tool returns: new name -> path from the item."""

    model_config = _ALIASED

    from_: str | None = Field(default=None, alias="from", max_length=128, pattern=_JSON_PATH)
    fields: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)],
                 Annotated[str, Field(max_length=128, pattern=_JSON_PATH)]] = Field(min_length=1, max_length=40)


class ApiCallAction(_Model):
    type: Literal["api_call"]
    request: ApiRequest
    navigate_to: str | None = None
    output: OutputFields | None = None

    @field_validator("navigate_to")
    @classmethod
    def _same_origin_path(cls, value: str | None) -> str | None:
        if value is not None and not _NAVIGATE_TO.fullmatch(value):
            raise ValueError("navigate_to must be a same-origin path starting with one '/'")
        return value


class DeclarativeFormAction(_Model):
    type: Literal["declarative_form"]
    form_selector: str = Field(min_length=1)
    fields: dict[str, Annotated[str, Field(min_length=1)]]
    fallback_selectors: Fallbacks = None


class DomStep(_Model):
    op: Literal["navigate", "fill", "select", "click", "open", "wait_for", "extract"]
    selector: str | None = None
    value: str | None = None
    url: str | None = None
    # #735: only on an extract step; data-* or href, 1 to 5 (manifest.schema.json has the full rule)
    attributes: list[str] | None = None

    @model_validator(mode="after")
    def _fields_of_op(self) -> DomStep:
        """Same rule as manifest.schema.json: each op needs its own fields."""
        if self.attributes is not None and self.op != "extract":
            raise ValueError("only an extract step reads attributes")
        needs = {"navigate": ("url",), "fill": ("selector", "value"), "select": ("selector", "value"),
                 "click": ("selector",), "open": ("selector",), "wait_for": ("selector",), "extract": ("selector",)}[self.op]
        missing = [f for f in needs if getattr(self, f) is None]
        if missing:
            raise ValueError(f"a {self.op} step needs {' and '.join(missing)}")
        return self


class DomSimulationAction(_Model):
    type: Literal["dom_simulation"]
    steps: list[DomStep] = Field(min_length=1)
    fallback_selectors: Fallbacks = None


class BridgeCallAction(_Model):
    type: Literal["bridge_call"]
    method: str = Field(pattern=r"^[A-Za-z_]\w*$")
    args: dict[str, Any]


Action = Annotated[
    ApiCallAction | DeclarativeFormAction | DomSimulationAction | BridgeCallAction,
    Field(discriminator="type"),
]


_LINE_BREAK = re.compile("[\n\r\u2028\u2029]")   # as manifest.schema.json: anywhere, not only at the end


class Approval(_Model):
    """#105: the plain words of the loader's "Allow?" box (manifest.schema.json, tool.approval)."""
    # one line that is not blank; ASCII names, as the loader's {{placeholders}} (#105 review)
    summary: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"\S")
    terms: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_]+$", max_length=64)]] | None = Field(
        default=None, min_length=1, max_length=6)

    @model_validator(mode="after")
    def _something(self) -> Approval:
        if self.summary is not None and _LINE_BREAK.search(self.summary):
            raise ValueError("approval.summary must be one line")
        if self.summary is None and self.terms is None:
            raise ValueError("approval needs a summary or terms")
        if self.terms is not None and len(set(self.terms)) != len(self.terms):
            raise ValueError("approval.terms names an input twice")
        return self


class Tool(_Model):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)
    description: str = Field(min_length=1, max_length=499)
    input_schema: dict[str, Any]
    annotations: dict[str, Any]
    consequential: bool
    action: Action
    requires_end_user_approval: bool | None = None
    approval: Approval | None = None
    # C1: route templates (`/product/{id}`) of the pages the tool belongs to; None means every page.
    available_on: list[str] | None = None

    @model_validator(mode="after")
    def _available_on_routes(self) -> Tool:
        """Same rules as manifest.schema.json: non-empty, unique, each a same-origin path."""
        routes = self.available_on
        if routes is None:
            return self
        if not routes:
            raise ValueError(f"{self.name}: available_on must not be empty")
        for route in routes:
            if not _NAVIGATE_TO.fullmatch(route):
                raise ValueError(
                    f"{self.name}: available_on {route!r} must be a same-origin path starting with one '/'")
        if len(set(routes)) != len(routes):
            raise ValueError(f"{self.name}: available_on has a route twice")
        return self


class Manifest(_Model):
    schema_version: Literal["2"] = "2"
    site_id: str = Field(min_length=1)
    origins: list[str]
    endpoint_allowlist: list[str] = Field(default_factory=list)  # written by code (agent.fix_answer_allowlist)
    tools: list[Tool]
    auth: Auth | None = None


class Evidence(_Model):
    page_ids: list[str]
    form_ids: list[str]
    action_ids: list[str]
    request_ids: list[str]
    # The explorer's flows and steps (site maps with `flows`); left out when empty or unused.
    flow_ids: list[str] | None = None
    step_ids: list[str] | None = None
    tier_reason: str = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


class Skipped(_Model):
    target: str
    reason: str


class JobCover(_Model):
    """One main job of the site record: the tool that does it, or why none does."""

    job: str = Field(min_length=1)
    tool: str | None = Field(default=None, pattern=r"\S")
    skip: str | None = Field(default=None, pattern=r"\S")

    @model_validator(mode="after")
    def _one_of(self) -> "JobCover":
        if (self.tool is None) == (self.skip is None):
            raise ValueError("give exactly one of tool and skip")
        return self


RequestId = Annotated[str, Field(pattern=r"^r\d+$")]  # an id only, so a value can never be written here
FormId = Annotated[str, Field(pattern=r"^f\d+$")]


class RescanUrl(_Model):
    url: str = Field(min_length=1)


class RescanForm(_Model):
    form_id: FormId


class EvidenceForm(_Model):
    form_id: FormId


class EvidenceRequest(_Model):
    request_id: RequestId


class EvidencePage(_Model):
    page: str = Field(min_length=1)


class EvidenceSkip(_Model):
    not_explored: int = Field(ge=0)


class RescanAsk(_Model):
    """#56: what the model writes for one gap (code adds the id, webmcp_forge_schema.rescan checks the rest)."""

    kind: Literal["page", "form", "probe_limits", "retry_rejected", "explore"]
    target: RescanUrl | RescanForm
    reason: str = Field(pattern=r"\S")
    evidence: list[EvidenceForm | EvidenceRequest | EvidencePage | EvidenceSkip] = Field(min_length=1)


class RescanRequest(RescanAsk):
    id: str = Field(pattern=r"^r[1-9][0-9]*$")


class AuthEvidence(_Model):
    """Why one header of the manifest's `auth` block is believed (names and request ids only)."""

    header: str = Field(pattern=r"^[a-z0-9!#$&'*+.^_`|~-]+$")
    source_request_ids: list[RequestId]
    protected_request_ids: list[RequestId] = Field(min_length=1)
    confidence: float = Field(ge=0, le=1)


class DraftResult(_Model):
    """What the model writes: every ScanResult field except `scan`, which code fills in (agent._with_scan)."""

    kind: Literal["webmcp-forge.scan_result"] = "webmcp-forge.scan_result"
    schema_version: Literal["2"] = "2"
    status: Literal["draft"] = "draft"
    manifest: Manifest
    evidence: dict[str, Evidence]
    auth_evidence: list[AuthEvidence] | None = None
    review_notes: list[str]
    skipped: list[Skipped]
    job_coverage: list[JobCover] | None = None  # only when the site record has main_jobs
    site_kinds: list[SiteKind] | None = None  # #428: the model's guess; code puts the owner's in its place
    rescan_requests: list[RescanAsk] | None = None  # #56: only when a gap blocks a tool


class SiteSummary(_Model):
    """Unit flow, step 1: what the site is for, in a few lines, handed to every unit call."""

    summary: str = Field(min_length=1, max_length=3000)
    site_kinds: list[SiteKind] = []  # #428: picks the default job checklist (job_checklist.py)


class UnitResult(_Model):
    """Unit flow, step 3: what the model writes for ONE unit (code adds the manifest's site fields)."""

    tools: list[Tool] = []
    evidence: dict[str, Evidence] = {}
    review_notes: list[str] = []
    skipped: list[Skipped] = []
    rescan_requests: list[RescanAsk] = []  # #56: only when a gap blocks a tool


class MergeDrop(_Model):
    tool: str
    reason: str = Field(min_length=1)
    # For a duplicate: the tool that stays and now does this job. Code joins the dropped tool's
    # flows, steps, pages and routes into it (unit_flow._join).
    kept: str | None = None


class MergeRename(_Model):
    tool: str
    new_name: str = Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)


class MergeEdits(_Model):
    """Unit flow, step 4: edits to the joined tools (code applies them), never the tools again."""

    drop: list[MergeDrop] = []
    rename: list[MergeRename] = []
    review_notes: list[str] = []
    job_coverage: list[JobCover] | None = None  # only when the site record has main_jobs


class ToolCheck(_Model):
    status: Literal["passed", "failed", "not checked"]
    reason: str


class ScanResult(_Model):
    kind: Literal["webmcp-forge.scan_result"] = "webmcp-forge.scan_result"
    schema_version: Literal["2"] = "2"
    status: Literal["draft"] = "draft"
    scan: ScanInfo
    manifest: Manifest
    evidence: dict[str, Evidence]
    auth_evidence: list[AuthEvidence] | None = None
    review_notes: list[str]
    skipped: list[Skipped]
    job_coverage: list[JobCover] | None = None
    site_kinds: list[SiteKind] | None = None  # #428
    # #56: numbered by code (r1, r2, ...); the hash is written by the CLI from the site-map file.
    rescan_requests: list[RescanRequest] | None = None
    rescan_site_map_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    # Written by code (never by the model): validator errors left after the repair round.
    validation_errors: list[str] | None = None
    # Written by webmcp-forge-replay (#374), never by the model: tool name -> the check's status and reason.
    checks: dict[str, ToolCheck] | None = None
    checks_manifest_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")   # #485: the manifest checked

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True, by_alias=True)
