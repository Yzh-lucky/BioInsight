import re
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel

from bioinsight.agent.context import ContextResolution, ContextResolver
from bioinsight.agent.intent import IntentParser, ParsedIntent
from bioinsight.agent.planner import ExecutionPlan, PlannedStep, Planner
from bioinsight.agent.state import EvidenceItem, RuntimeIssue, TaskRunResult
from bioinsight.config import Settings
from bioinsight.core.errors import BioInsightError, ErrorCode
from bioinsight.domain.enums import StepStatus, TaskStatus
from bioinsight.domain.models import (
    EvidenceRecord,
    GeneRecord,
    LiteratureArticle,
    PlanStep,
    SequenceArtifact,
    TaskState,
    ToolResult,
)
from bioinsight.llm.gateway import LLMGateway
from bioinsight.observability.logging import get_logger, log_context
from bioinsight.storage.repositories import SessionRepository, TaskRepository, ToolCallRepository
from bioinsight.tools.base import ToolContext
from bioinsight.tools.executor import ToolExecutor
from bioinsight.tools.registry import ToolRegistry

logger = get_logger(__name__)
# 规划器的占位符写法不统一：$step.field、$<step>.field、${step.field} 都要认
_OUTPUT_REFERENCE_PATTERN = re.compile(r"^([A-Za-z0-9_-]+)\.([A-Za-z0-9_.-]+)$")


def parse_output_reference(value: str) -> tuple[str, str] | None:
    """把一处占位符解析成 ``(step_id, field_path)``；不是占位符时返回 ``None``。

    规划器有时把提示词里的元变量括号一起写进字面量（``$<lookup>.gene_id``），
    也可能用整体包裹的写法（``${lookup.gene_id}``），两种都要还原成标准形式。
    """

    if not value.startswith("$") or len(value) < 2:
        return None
    body = value[1:]
    if len(body) >= 3 and body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    if body.startswith("<"):
        head, separator, tail = body.partition(">")
        if not separator:
            return None
        body = f"{head[1:]}{tail}"
    match = _OUTPUT_REFERENCE_PATTERN.fullmatch(body)
    if match is None:
        return None
    return match.group(1), match.group(2)


class _EmptyDependencyOutput(Exception):
    pass


class AgentRuntime:
    """Bounded state machine coordinating planning, tools, and multi-turn context."""

    def __init__(
        self,
        settings: Settings,
        *,
        gateway: LLMGateway,
        registry: ToolRegistry,
        task_repository: TaskRepository,
        tool_call_repository: ToolCallRepository,
        session_repository: SessionRepository | None = None,
        context_resolver: ContextResolver | None = None,
        retry_backoff_seconds: float = 0.1,
        trace_id_factory: Callable[[], str] = lambda: uuid4().hex,
    ) -> None:
        self.settings = settings
        self.gateway = gateway
        self.registry = registry
        self.task_repository = task_repository
        self.tool_call_repository = tool_call_repository
        self.session_repository = session_repository
        self.context_resolver = context_resolver or (
            ContextResolver(task_repository, session_repository)
            if session_repository is not None
            else None
        )
        self.intent_parser = IntentParser(gateway)
        self.planner = Planner(gateway, registry)
        self.executor = ToolExecutor(
            settings,
            registry=registry,
            tool_call_repository=tool_call_repository,
            retry_backoff_seconds=retry_backoff_seconds,
        )
        self._trace_id_factory = trace_id_factory

    async def aclose(self) -> None:
        """Release HTTP clients owned by the agent stack."""

        await self.registry.aclose()
        await self.gateway.aclose()

    async def run_turn(
        self,
        *,
        session_id: str,
        task_id: str,
        user_message: str,
        trace_id: str | None = None,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> TaskRunResult:
        resolved_trace_id = trace_id or self._trace_id_factory()
        with log_context(
            trace_id=resolved_trace_id,
            session_id=session_id,
            task_id=task_id,
        ):
            if self.session_repository is not None:
                self.session_repository.add_message(
                    session_id=session_id,
                    role="user",
                    content=user_message,
                    task_id=task_id,
                )

            task = self._empty_task(session_id, task_id, user_message)
            try:
                resolution = (
                    self.context_resolver.resolve(
                        session_id=session_id,
                        task_id=task_id,
                        user_message=user_message,
                    )
                    if self.context_resolver is not None
                    else ContextResolution(rewritten_message=user_message)
                )
                task = self._task_from_context(
                    session_id=session_id,
                    task_id=task_id,
                    user_message=user_message,
                    resolution=resolution,
                )
                self.task_repository.save(task)
                logger.info("agent_turn_started")

                if resolution.mode == "clarification":
                    return self._finish_clarification(
                        task,
                        resolution.clarification_needed
                        or "需要补充信息后才能继续执行。",
                        slot=resolution.clarification_slot,
                    )
                if resolution.mode == "reuse_evidence":
                    return self._finish_reuse(task, resolution)
                if resolution.mode == "more_literature":
                    if resolution.literature_query is None:
                        return self._finish_clarification(
                            task,
                            "上一轮没有可继续的文献检索，请先给出检索主题。",
                        )
                    task.steps = self._more_results_steps(
                        query=resolution.literature_query,
                        offset=resolution.literature_offset,
                        limit=resolution.literature_limit or 10,
                    )
                    self.task_repository.save(task)
                    return await self._execute_plan(task, resolved_trace_id, on_event)

                intent = await self.intent_parser.parse(
                    task_id=task_id,
                    user_message=resolution.rewritten_message,
                )
                if self.context_resolver is not None:
                    intent = self.context_resolver.merge_intent(intent, resolution)
                if intent.entities.pmid is not None:
                    task.selected_pmid = intent.entities.pmid
                if intent.clarification_needed is not None:
                    if self._clarification_is_redundant(intent, resolution):
                        intent = intent.model_copy(update={"clarification_needed": None})
                    else:
                        return self._finish_clarification(
                            task,
                            intent.clarification_needed,
                            slot=(
                                "gene_symbol"
                                if intent.entities.gene_symbol is None
                                and "基因" in intent.clarification_needed
                                else None
                            ),
                        )

                plan = self._pmid_details_plan(intent) or await self.planner.create_plan(
                    task_id=task_id,
                    intent=intent,
                )
                if plan.clarification_needed is not None:
                    return self._finish_clarification(task, plan.clarification_needed)

                task.steps = self._materialize_steps(plan)
                self.task_repository.save(task)
                return await self._execute_plan(task, resolved_trace_id, on_event)
            except BioInsightError as exc:
                issue = RuntimeIssue(
                    code=exc.code,
                    message=exc.message,
                    retryable=exc.retryable,
                    details=dict(exc.details),
                )
                return self._finish_failure(task, issue)
            except Exception:
                logger.exception("agent_turn_failed_unexpectedly")
                issue = RuntimeIssue(
                    code=ErrorCode.INTERNAL_ERROR,
                    message="本轮执行失败，已中止；请稍后重试，若持续失败请查看后端日志",
                )
                return self._finish_failure(task, issue)

    @staticmethod
    def _empty_task(session_id: str, task_id: str, user_message: str) -> TaskState:
        return TaskState(
            session_id=session_id,
            task_id=task_id,
            user_intent=user_message,
            status=TaskStatus.RUNNING,
        )

    def _task_from_context(
        self,
        *,
        session_id: str,
        task_id: str,
        user_message: str,
        resolution: ContextResolution,
    ) -> TaskState:
        previous = resolution.previous_state
        if previous is None:
            return self._empty_task(session_id, task_id, user_message)
        return TaskState(
            session_id=session_id,
            task_id=task_id,
            user_intent=user_message,
            active_gene=resolution.gene_symbol or previous.active_gene,
            species=resolution.species or previous.species,
            pmids=list(previous.pmids),
            selected_pmid=resolution.selected_pmid or previous.selected_pmid,
            sequence_accession=previous.sequence_accession,
            artifacts=list(previous.artifacts),
            evidence=list(previous.evidence),
            last_literature_query=previous.last_literature_query,
            literature_next_offset=previous.literature_next_offset,
            status=TaskStatus.RUNNING,
        )

    def _finish_reuse(
        self,
        task: TaskState,
        resolution: ContextResolution,
    ) -> TaskRunResult:
        evidence: list[EvidenceItem] = []
        artifacts: list[SequenceArtifact] = []
        if resolution.selected_article is not None:
            task.selected_pmid = resolution.selected_article.pmid
            record = resolution.reused_evidence[0]
            evidence.append(
                EvidenceItem(
                    step_id=record.step_id,
                    tool_name=record.tool_name,
                    source=record.source,
                    data=resolution.selected_article,
                )
            )
        if resolution.selected_sequence is not None:
            artifacts.append(resolution.selected_sequence)
            task.sequence_accession = resolution.selected_sequence.accession

        task.status = TaskStatus.COMPLETED
        task.pending_clarification = None
        self.task_repository.save(task)
        logger.info("agent_turn_reused_context")
        return TaskRunResult(
            task_id=task.task_id,
            status=task.status,
            evidence=evidence,
            artifacts=artifacts,
            steps_executed=0,
        )

    @staticmethod
    def _clarification_is_redundant(
        intent: ParsedIntent,
        resolution: ContextResolution,
    ) -> bool:
        """上下文或实体已经足够确定时，忽略模型另行提出的澄清。

        例：用户句子里已有 PMID 或基因，模型仍反问「要查哪一篇 / 哪个基因」，
        这类澄清会把一次本可执行的请求变成等待澄清。
        """

        if intent.entities.pmid is not None or resolution.selected_pmid is not None:
            return True
        if intent.entities.gene_symbol is not None or intent.entities.gene_id is not None:
            return True
        if resolution.gene_symbol is not None:
            return True
        return intent.user_intent == "literature_search" and bool(
            intent.entities.literature_query
        )

    @staticmethod
    def _is_empty_literature_search(step: PlanStep, result: ToolResult[Any]) -> bool:
        if step.tool_name != "search_literature":
            return False
        pmids = getattr(result.data, "pmids", None)
        return isinstance(pmids, list) and not pmids

    async def _broaden_query(self, task: TaskState, step: PlanStep) -> str | None:
        query = step.arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return None
        try:
            widened = await self.planner.broaden_query(
                task_id=task.task_id,
                query=query,
            )
        except Exception as exc:  # noqa: BLE001 - 放宽检索是尽力而为，失败不能影响本轮收尾
            logger.warning(
                "literature_query_broaden_failed",
                extra={"error_type": type(exc).__name__},
            )
            return None
        return widened if widened != query.strip() else None

    @staticmethod
    def _more_results_steps(*, query: str, offset: int, limit: int) -> list[PlanStep]:
        """「再来 N 篇」沿用原检索式，从上一页结束处往后取。"""

        return [
            PlanStep(
                step_id="search_more",
                description=f"Continue the saved literature search from offset {offset}.",
                tool_name="search_literature",
                arguments={
                    "query": query,
                    "retstart": offset,
                    "max_results": max(1, min(limit, 25)),
                },
            ),
            PlanStep(
                step_id="fetch_more",
                description="Load metadata and abstracts for the next batch of PMIDs.",
                tool_name="get_article_details",
                arguments={"pmids": "$search_more.pmids"},
                depends_on=["search_more"],
            ),
        ]

    @staticmethod
    def _pmid_details_plan(intent: ParsedIntent) -> ExecutionPlan | None:
        """PMID 已明确且只要这篇文献时，直接取详情，不再交给 planner 规划检索。

        否则规划器会把「PMID 41272918 的摘要」当成关键词丢给 PubMed 自由文本检索，
        取回一批无关文献。
        """

        if intent.entities.pmid is None or intent.user_intent != "literature_search":
            return None
        return ExecutionPlan(
            steps=[
                PlannedStep(
                    step_id="fetch_article",
                    tool_name="get_article_details",
                    args={"pmids": [intent.entities.pmid]},
                    purpose=f"Load the article identified by PMID {intent.entities.pmid}.",
                )
            ]
        )

    async def _execute_plan(
        self,
        task: TaskState,
        trace_id: str,
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
    ) -> TaskRunResult:
        evidence: list[EvidenceItem] = []
        step_outputs: dict[str, Any] = {}
        repair_attempted = False
        dependency_problem = self._validate_plan_dependencies(task.steps)
        if dependency_problem is not None:
            self._skip_pending_from(task, 0)
            issue = RuntimeIssue(
                code=ErrorCode.INVALID_MODEL_OUTPUT,
                message=dependency_problem,
            )
            return self._finish_failure(task, issue, evidence=evidence)

        for index, step in enumerate(task.steps):
            if task.step_count >= self.settings.agent_max_steps:
                self._skip_pending_from(task, index)
                issue = RuntimeIssue(
                    code=ErrorCode.MAX_STEPS_EXCEEDED,
                    message=(
                        "agent stopped after reaching the configured maximum of "
                        f"{self.settings.agent_max_steps} steps"
                    ),
                    step_id=step.step_id,
                )
                return self._finish_failure(task, issue, evidence=evidence)

            missing = self._incomplete_dependencies(task.steps, step)
            if missing:
                self._skip_pending_from(task, index)
                issue = RuntimeIssue(
                    code=ErrorCode.INVALID_MODEL_OUTPUT,
                    message=(
                        f"step {step.step_id} has incomplete dependency: "
                        f"{', '.join(missing)}"
                    ),
                    step_id=step.step_id,
                )
                return self._finish_failure(task, issue, evidence=evidence)

            try:
                resolved_arguments = self._resolve_arguments(step.arguments, step_outputs)
                empty_reference = self._first_empty_reference(step.arguments, step_outputs)
                if empty_reference is not None:
                    raise _EmptyDependencyOutput(empty_reference)
            except _EmptyDependencyOutput:
                self._skip_pending_from(task, index)
                issue = RuntimeIssue(
                    code=ErrorCode.NOT_FOUND,
                    message=(
                        "检索没有返回可用记录，本轮没有可展示的结果；"
                        "可改用更常见的英文关键词或补充主题后重试"
                    ),
                    step_id=step.step_id,
                )
                return self._finish_failure(task, issue, evidence=evidence)
            except ValueError as exc:
                step.status = StepStatus.FAILED
                self._skip_pending_from(task, index + 1)
                issue = RuntimeIssue(
                    code=ErrorCode.INVALID_MODEL_OUTPUT,
                    message=str(exc),
                    step_id=step.step_id,
                )
                return self._finish_failure(task, issue, evidence=evidence)

            step.status = StepStatus.RUNNING
            self.task_repository.save(task)
            await self._emit_event(
                on_event,
                {
                    "type": "step_started",
                    "step_id": step.step_id,
                    "tool_name": step.tool_name,
                    "description": step.description,
                },
            )
            result = await self.executor.execute(
                step.tool_name,
                resolved_arguments,
                ToolContext(
                    trace_id=trace_id,
                    session_id=task.session_id,
                    task_id=task.task_id,
                    step=task.step_count,
                ),
            )
            task.step_count += 1

            if (
                result.ok
                and not repair_attempted
                and self._is_empty_literature_search(step, result)
            ):
                # 检索为空时放宽一次检索式再试，避免关键词过窄直接空手而归
                repair_attempted = True
                repaired_query = await self._broaden_query(task, step)
                if repaired_query is not None:
                    step.arguments = {**step.arguments, "query": repaired_query}
                    self.task_repository.save(task)
                    result = await self.executor.execute(
                        step.tool_name,
                        self._resolve_arguments(step.arguments, step_outputs),
                        ToolContext(
                            trace_id=trace_id,
                            session_id=task.session_id,
                            task_id=task.task_id,
                            step=task.step_count,
                        ),
                    )
                    task.step_count += 1

            if not result.ok:
                step.status = StepStatus.FAILED
                self._skip_pending_from(task, index + 1)
                await self._emit_event(
                    on_event,
                    {
                        "type": "step_failed",
                        "step_id": step.step_id,
                        "tool_name": step.tool_name,
                        "error_code": (
                            result.error.code.value if result.error is not None else None
                        ),
                    },
                )
                issue = self._issue_from_tool_result(result, step.step_id)
                return self._finish_failure(task, issue, evidence=evidence)

            step.status = StepStatus.COMPLETED
            step_outputs[step.step_id] = result.data
            evidence.extend(self._capture_success(task, step, result))
            self.task_repository.save(task)
            await self._emit_event(
                on_event,
                {
                    "type": "step_completed",
                    "step_id": step.step_id,
                    "tool_name": step.tool_name,
                },
            )

        task.status = TaskStatus.COMPLETED
        self.task_repository.save(task)
        logger.info("agent_turn_completed", extra={"steps_executed": task.step_count})
        return TaskRunResult(
            task_id=task.task_id,
            status=task.status,
            evidence=evidence,
            artifacts=task.artifacts,
            steps_executed=task.step_count,
        )

    @staticmethod
    async def _emit_event(
        on_event: Callable[[dict[str, Any]], Awaitable[None]] | None,
        payload: dict[str, Any],
    ) -> None:
        if on_event is not None:
            await on_event(payload)

    @classmethod
    def _first_empty_reference(cls, value: Any, step_outputs: dict[str, Any]) -> str | None:
        if isinstance(value, dict):
            for item in value.values():
                result = cls._first_empty_reference(item, step_outputs)
                if result is not None:
                    return result
            return None
        if isinstance(value, list):
            for item in value:
                result = cls._first_empty_reference(item, step_outputs)
                if result is not None:
                    return result
            return None
        if not isinstance(value, str) or parse_output_reference(value) is None:
            return None
        resolved = cls._resolve_arguments(value, step_outputs)
        if resolved is None or resolved == "" or resolved == []:
            return value
        return None

    @classmethod
    def _resolve_arguments(cls, value: Any, step_outputs: dict[str, Any]) -> Any:
        if isinstance(value, dict):
            return {
                key: cls._resolve_arguments(item, step_outputs)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [cls._resolve_arguments(item, step_outputs) for item in value]
        if not isinstance(value, str):
            return value

        reference = parse_output_reference(value)
        if reference is None:
            if value.startswith("$") and len(value) > 1:
                # 以 $ 开头却不是合法占位符：宁可报模型输出异常，也别把字面量喂给工具
                raise ValueError(f"malformed output reference: {value}")
            return value
        step_id, field_path = reference
        if step_id not in step_outputs:
            raise ValueError(f"unresolved output reference: {value}")
        current = step_outputs[step_id]
        for part in field_path.split("."):
            if isinstance(current, BaseModel):
                current = current.model_dump(mode="python")
            if isinstance(current, dict):
                if part not in current:
                    raise ValueError(f"unresolved output reference: {value}")
                current = current[part]
                continue
            if isinstance(current, (list, tuple)) and part.isdigit():
                index = int(part)
                if index >= len(current):
                    raise ValueError(f"unresolved output reference: {value}")
                current = current[index]
                continue
            raise ValueError(f"unresolved output reference: {value}")
        return current

    def _capture_success(
        self,
        task: TaskState,
        step: PlanStep,
        result: ToolResult[Any],
    ) -> list[EvidenceItem]:
        data = result.data
        if data is None:
            return []

        artifacts = self._extract_artifacts(data)
        for artifact in artifacts:
            if artifact not in task.artifacts:
                task.artifacts.append(artifact)
            task.sequence_accession = artifact.accession
            task.species = artifact.species

        self._update_task_entities(task, data)
        if isinstance(data, SequenceArtifact):
            return []
        if isinstance(data, list) and data and all(
            isinstance(item, SequenceArtifact) for item in data
        ):
            return []
        task.evidence.append(
            EvidenceRecord(
                step_id=step.step_id,
                tool_name=step.tool_name,
                source=result.source,
                data=self._evidence_data(data),
                retrieved_at=result.retrieved_at,
                origin_task_id=task.task_id,
            )
        )
        self._remember_literature_cursor(task, step, data)
        return [
            EvidenceItem(
                step_id=step.step_id,
                tool_name=step.tool_name,
                source=result.source,
                data=data,
            )
        ]

    @staticmethod
    def _remember_literature_cursor(
        task: TaskState,
        step: PlanStep,
        data: Any,
    ) -> None:
        """记下检索式与下一页起点，供「再来 N 篇」复用。"""

        if step.tool_name != "search_literature":
            return
        query = step.arguments.get("query")
        if isinstance(query, str) and query.strip():
            task.last_literature_query = query.strip()
        pmids = getattr(data, "pmids", None)
        if not isinstance(pmids, list):
            return
        retstart = step.arguments.get("retstart", 0)
        offset = retstart if isinstance(retstart, int) and retstart >= 0 else 0
        task.literature_next_offset = offset + len(pmids)

    @staticmethod
    def _update_task_entities(task: TaskState, data: Any) -> None:
        records: list[Any]
        if isinstance(data, list):
            records = data
        else:
            records = [data]

        articles: list[LiteratureArticle] = []
        for record in records:
            if isinstance(record, GeneRecord):
                task.active_gene = record.official_symbol
                task.species = record.species
            elif isinstance(record, LiteratureArticle):
                articles.append(record)
                if record.pmid not in task.pmids:
                    task.pmids.append(record.pmid)
        if len(articles) == 1:
            task.selected_pmid = articles[0].pmid

        pmids = getattr(data, "pmids", None)
        if isinstance(pmids, list):
            for pmid in pmids:
                normalized = str(pmid)
                if normalized not in task.pmids:
                    task.pmids.append(normalized)
        elif isinstance(data, dict):
            raw_pmids = data.get("pmids")
            if isinstance(raw_pmids, list):
                for pmid in raw_pmids:
                    normalized = str(pmid)
                    if normalized not in task.pmids:
                        task.pmids.append(normalized)

    @staticmethod
    def _evidence_data(data: Any) -> Any:
        if isinstance(data, BaseModel):
            return data.model_dump(mode="json")
        if isinstance(data, list) and all(isinstance(item, BaseModel) for item in data):
            return [item.model_dump(mode="json") for item in data]
        return data

    @staticmethod
    def _extract_artifacts(data: Any) -> list[SequenceArtifact]:
        if isinstance(data, SequenceArtifact):
            return [data]
        if isinstance(data, list):
            return [
                item
                for item in data
                if isinstance(item, SequenceArtifact)
            ]
        return []

    @staticmethod
    def _materialize_steps(plan: ExecutionPlan) -> list[PlanStep]:
        return [
            PlanStep(
                step_id=step.step_id,
                tool_name=step.tool_name,
                arguments=step.args,
                description=step.purpose,
                depends_on=step.depends_on,
                status=StepStatus.PENDING,
            )
            for step in plan.steps
        ]

    @staticmethod
    def _validate_plan_dependencies(steps: list[PlanStep]) -> str | None:
        seen: set[str] = set()
        for step in steps:
            if step.step_id in seen:
                return f"duplicate plan step_id: {step.step_id}"
            for dependency in step.depends_on:
                if dependency not in seen:
                    return (
                        f"step {step.step_id} has unknown or incomplete dependency: "
                        f"{dependency}"
                    )
            seen.add(step.step_id)
        return None

    @staticmethod
    def _incomplete_dependencies(steps: list[PlanStep], current: PlanStep) -> list[str]:
        statuses = {step.step_id: step.status for step in steps}
        return [
            dependency
            for dependency in current.depends_on
            if statuses.get(dependency) is not StepStatus.COMPLETED
        ]

    @staticmethod
    def _skip_pending_from(task: TaskState, start_index: int) -> None:
        for step in task.steps[start_index:]:
            if step.status is not StepStatus.COMPLETED:
                step.status = StepStatus.SKIPPED

    def _finish_clarification(
        self,
        task: TaskState,
        question: str,
        *,
        slot: Literal["gene_symbol", "pmid"] | None = None,
    ) -> TaskRunResult:
        task.status = TaskStatus.WAITING_FOR_CLARIFICATION
        task.pending_clarification = question
        task.pending_slot = slot
        self.task_repository.save(task)
        if self.session_repository is not None:
            self.session_repository.add_message(
                session_id=task.session_id,
                role="assistant",
                content=question,
                task_id=task.task_id,
            )
        logger.info("agent_turn_waiting_for_clarification")
        return TaskRunResult(
            task_id=task.task_id,
            status=task.status,
            artifacts=task.artifacts,
            clarification_needed=question,
            steps_executed=task.step_count,
        )

    def _finish_failure(
        self,
        task: TaskState,
        issue: RuntimeIssue,
        *,
        evidence: list[EvidenceItem] | None = None,
    ) -> TaskRunResult:
        task.status = TaskStatus.FAILED
        self.task_repository.save(task)
        logger.info(
            "agent_turn_failed",
            extra={"error_code": issue.code.value},
        )
        return TaskRunResult(
            task_id=task.task_id,
            status=task.status,
            evidence=evidence or [],
            artifacts=task.artifacts,
            errors=[issue],
            steps_executed=task.step_count,
        )

    @staticmethod
    def _issue_from_tool_result(
        result: ToolResult[Any],
        step_id: str,
    ) -> RuntimeIssue:
        error = result.error
        if error is None:
            return RuntimeIssue(
                code=ErrorCode.INTERNAL_ERROR,
                message="tool returned a failed result without an error",
                step_id=step_id,
            )
        return RuntimeIssue(
            code=error.code,
            message=error.message,
            step_id=step_id,
            retryable=error.retryable,
            suggestions=error.suggestions,
        )
