import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta

import httpx
import structlog
from anthropic import AsyncAnthropic
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from apps.api.actions import build_actions_router, work_order_approval_check
from apps.api.approvals import build_approvals_router
from apps.api.login import build_session_router
from apps.api.propose import Proposer, build_propose_router
from apps.api.ratelimit import SlidingWindowLimiter
from apps.api.runs import build_runs_router
from apps.api.session import SessionSigner
from apps.api.spa import SpaStaticFiles
from apps.api.voice import build_speech_router, build_voice_router
from apps.api.workorders import build_workorders_router
from packages.core.clock import utc_now
from packages.core.health import HealthCheck, build_checks
from packages.core.settings import Settings, get_settings
from packages.models.ollama import OllamaProposer
from packages.models.proposer import AnthropicProposer
from packages.observability.logging import configure_logging
from packages.observability.tracing import build_tracer_provider
from packages.orchestrator.planner import CREATE_TASK_VERIFIER
from packages.orchestrator.service import OrchestratorService
from packages.orchestrator.sql import SqlWorkOrderStore
from packages.policy.crypto import ArgumentCipher
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor, ToolHandler
from packages.policy.gate import ActionGate
from packages.policy.models import ApprovalStore
from packages.policy.seal import ActionSealer
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.runs.wiring import build_run_runtime
from packages.tools.fake_tasks import FAKE_TASKS_CREATE, FakeTasksCreateHandler, SqlFakeTaskAdapter
from packages.tools.notes import NOTES_CREATE, NotesCreateHandler
from packages.tools.obsidian import (
    OBSIDIAN_READ,
    OBSIDIAN_SEARCH,
    OBSIDIAN_WRITE,
    ObsidianReadHandler,
    ObsidianSearchHandler,
    ObsidianWriteHandler,
    vault_tools,
)
from packages.tools.registry import ToolRegistry
from packages.verification.create_task import CreateTaskVerifier
from packages.verification.registry import VerifierRegistry
from packages.voice.speak import ChatterboxSpeaker
from packages.voice.transcribe import WhisperTranscriber

DEFAULT_CHECK_TIMEOUT_SECONDS = 2.0
DEFAULT_PROPOSER_MODEL = "claude-sonnet-5-5"
OLLAMA_TIMEOUT_SECONDS = 120.0  # the first call loads the model into memory
RATE_WINDOW_SECONDS = 60.0
AUTH_FAILURE_LIMIT = 5  # bad tokens per client per window before a lockout
OWNER_REQUEST_LIMIT = 60  # /approvals and /actions requests per client per window
PROPOSE_REQUEST_LIMIT = 10  # /propose requests per client per window
RUN_REQUEST_LIMIT = 240  # GUI polling: /skills, /runs, /session, /status, /artifacts per window
SWEEP_INTERVAL_SECONDS = 300.0  # how stale an unused approval's ciphertext can get

Closer = Callable[[], Awaitable[None]]

log = structlog.get_logger(__name__)


async def _run_check(check: HealthCheck, limit_seconds: float) -> bool:
    try:
        await asyncio.wait_for(check.check(), timeout=limit_seconds)
    except Exception:  # boundary: detail goes to (redacted) logs, never to the response
        log.warning("health.check_failed", check=check.name, exc_info=True)
        return False
    return True


async def _close_check(check: HealthCheck) -> None:
    try:
        await check.aclose()
    except Exception:
        log.warning("health.check_close_failed", check=check.name, exc_info=True)


@dataclass(frozen=True)
class Limits:
    """One limiter of each kind, shared across the owner routers so budgets add up."""

    failures: SlidingWindowLimiter  # bad tokens, per client, across every owner route
    owner_requests: SlidingWindowLimiter  # /approvals and /actions together
    propose_requests: SlidingWindowLimiter  # /propose spends model time (or money)
    run_requests: SlidingWindowLimiter  # the GUI's run, session and artifact routes


def build_limits() -> Limits:
    def limiter(limit: int) -> SlidingWindowLimiter:
        return SlidingWindowLimiter(limit=limit, window_seconds=RATE_WINDOW_SECONDS)

    return Limits(
        failures=limiter(AUTH_FAILURE_LIMIT),
        owner_requests=limiter(OWNER_REQUEST_LIMIT),
        propose_requests=limiter(PROPOSE_REQUEST_LIMIT),
        run_requests=limiter(RUN_REQUEST_LIMIT),
    )


async def _sweep_expired(store: ApprovalStore, interval_seconds: float) -> None:
    """Persist `expired` on stale requests so their encrypted arguments are dropped on time."""
    while True:
        try:
            await store.expire_due(utc_now())
        except Exception as exc:  # boundary: one failed sweep must not end the loop
            log.warning("approvals.sweep_failed", error_type=type(exc).__name__)
        await asyncio.sleep(interval_seconds)


def _mount_owner_api(
    app: FastAPI, settings: Settings, limits: Limits, signer: SessionSigner | None
) -> tuple[AsyncEngine, ApprovalStore] | None:
    """Wire registry -> policy -> gate -> executor and serve the owner endpoints from Postgres.

    Without a database there is nothing to serve. Without ENCRYPTION_MASTER_KEY, calls that
    need approval are still parked but their arguments are not stored, so they cannot be run
    from the API after approval.
    """
    if settings.database_url is None:
        return None
    database = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    store, audit, sealer = SqlApprovalStore(database), SqlAuditLog(database), ActionSealer()
    key = settings.encryption_master_key
    vault = settings.obsidian_vault_path
    gate = ActionGate(
        engine=PolicyEngine(
            # fake.tasks.create is mounted here only, never in the proposer's registry.
            ToolRegistry([NOTES_CREATE, FAKE_TASKS_CREATE, *vault_tools(vault)]),
            internal_write_allowlist=[NOTES_CREATE.name],
        ),
        approvals=store,
        audit=audit,
        owner_id=settings.owner_id,
        cipher=ArgumentCipher(key.get_secret_value()) if key is not None else None,
        sealer=sealer,
    )
    tasks = SqlFakeTaskAdapter(database)  # FAKE, demo-only adapter
    handlers: dict[str, ToolHandler] = {
        NOTES_CREATE.name: NotesCreateHandler(database),
        FAKE_TASKS_CREATE.name: FakeTasksCreateHandler(tasks),
    }
    if vault is not None:
        handlers[OBSIDIAN_SEARCH.name] = ObsidianSearchHandler(vault)
        handlers[OBSIDIAN_READ.name] = ObsidianReadHandler(vault)
        handlers[OBSIDIAN_WRITE.name] = ObsidianWriteHandler(vault)
    executor = Executor(handlers=handlers, sealer=sealer, audit=audit, on_abort=gate.mark_failed)
    owner_id, owner_token = settings.owner_id, settings.owner_api_token
    app.include_router(
        build_approvals_router(
            gate=gate,
            store=store,
            owner_id=owner_id,
            owner_token=owner_token,
            failures=limits.failures,
            requests=limits.owner_requests,
            sessions=signer,
            allowed_hosts=settings.allowed_host_list,
        )
    )
    work_orders = SqlWorkOrderStore(database)
    app.include_router(
        build_actions_router(
            gate=gate,
            executor=executor,
            owner_id=owner_id,
            owner_token=owner_token,
            failures=limits.failures,
            requests=limits.owner_requests,
            sessions=signer,
            allowed_hosts=settings.allowed_host_list,
            is_work_order_approval=work_order_approval_check(work_orders, store),
        )
    )
    service = OrchestratorService(
        store=work_orders,
        gate=gate,
        executor=executor,
        approvals=store,
        verifiers=VerifierRegistry({CREATE_TASK_VERIFIER: CreateTaskVerifier(tasks)}),
        owner_id=owner_id,
    )
    app.include_router(
        build_workorders_router(
            service=service,
            owner_token=owner_token,
            failures=limits.failures,
            requests=limits.run_requests,  # the GUI polls these routes
            sessions=signer,
            allowed_hosts=settings.allowed_host_list,
        )
    )
    return database, store


def _mount_runs_api(
    app: FastAPI,
    settings: Settings,
    limits: Limits,
    database: AsyncEngine,
    signer: SessionSigner | None,
) -> Closer | None:
    """Serve the GUI's session and run routes. They start and watch runs; a worker executes them."""
    owner_token = settings.owner_api_token
    if owner_token is None or signer is None:
        return None
    runtime = build_run_runtime(settings, database)
    hosts = settings.allowed_host_list
    app.include_router(
        build_session_router(
            owner_token,
            signer,
            allowed_hosts=hosts,
            failures=limits.failures,
            requests=limits.run_requests,
        )
    )
    app.include_router(
        build_runs_router(
            service=runtime.service,
            store=runtime.store,
            registry=runtime.registry,
            artifact_root=settings.artifact_root,
            select_provider=runtime.select_provider,
            repo_roots=settings.repo_root_paths,
            owner_token=owner_token,
            sessions=signer,
            allowed_hosts=hosts,
            failures=limits.failures,
            requests=limits.run_requests,
        )
    )
    if settings.voice_stt_model:
        app.include_router(
            build_voice_router(
                transcriber=WhisperTranscriber(model=settings.voice_stt_model),
                owner_token=owner_token,
                sessions=signer,
                allowed_hosts=hosts,
                failures=limits.failures,
                requests=limits.run_requests,
            )
        )
    tts_url = settings.voice_tts_base_url
    if tts_url is not None:
        speech_client = httpx.AsyncClient(trust_env=False)  # loopback only: ignore proxy env
        app.include_router(
            build_speech_router(
                speaker=ChatterboxSpeaker(
                    base_url=tts_url, voice=settings.voice_tts_voice, client=speech_client
                ),
                owner_token=owner_token,
                sessions=signer,
                allowed_hosts=hosts,
                failures=limits.failures,
                requests=limits.run_requests,
            )
        )
        return _close_both(runtime.aclose, speech_client.aclose)
    return runtime.aclose


def _close_both(first: Closer, second: Closer) -> Closer:
    async def close() -> None:
        await first()
        await second()

    return close


def choose_proposer(settings: Settings, registry: ToolRegistry) -> tuple[Proposer, Closer] | None:
    """The local Ollama model if OLLAMA_MODEL is set (nothing leaves the machine), else hosted.

    An Ollama address that is not plain http to this machine counts as no Ollama at all.
    """
    if settings.ollama_model:
        ollama_url = settings.ollama_base_url_checked
        if ollama_url is None:
            log.warning("ollama.base_url_not_loopback")  # a reason code; never the URL itself
        else:
            local = httpx.AsyncClient(
                base_url=ollama_url, timeout=OLLAMA_TIMEOUT_SECONDS, trust_env=False
            )
            ollama = OllamaProposer(client=local, registry=registry, model=settings.ollama_model)
            return ollama, local.aclose
    if settings.anthropic_api_key is not None:
        hosted = AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=OLLAMA_TIMEOUT_SECONDS,
            max_retries=1,
        )
        model = settings.planner_model or DEFAULT_PROPOSER_MODEL
        anthropic_proposer = AnthropicProposer(
            messages=hosted.messages, registry=registry, model=model
        )
        return anthropic_proposer, hosted.close
    return None


def _mount_proposer(app: FastAPI, settings: Settings, limits: Limits) -> Closer | None:
    """Serve POST /propose. Needs a model backend and the owner token; otherwise it is absent.

    The router is given the registry only, never the gate or executor: it can propose, not act.
    """
    if settings.owner_api_token is None:
        return None
    registry = ToolRegistry([NOTES_CREATE, *vault_tools(settings.obsidian_vault_path)])
    chosen = choose_proposer(settings, registry)
    if chosen is None:
        return None
    proposer, close = chosen
    app.include_router(
        build_propose_router(
            proposer=proposer,
            registry=registry,
            owner_token=settings.owner_api_token,
            failures=limits.failures,
            requests=limits.propose_requests,
        )
    )
    return close


def create_app(
    settings: Settings | None = None,
    checks: Sequence[HealthCheck] | None = None,
    check_timeout: float = DEFAULT_CHECK_TIMEOUT_SECONDS,
) -> FastAPI:
    """App factory. Run with: uvicorn apps.api.main:create_app --factory --no-proxy-headers"""
    settings = settings or get_settings()
    configure_logging()
    active_checks = list(checks) if checks is not None else build_checks(settings)
    tracer_provider = build_tracer_provider(settings)
    databases: list[AsyncEngine] = []
    closers: list[Closer] = []
    sweeps: list[ApprovalStore] = []

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        sweepers = [asyncio.create_task(_sweep_expired(s, SWEEP_INTERVAL_SECONDS)) for s in sweeps]
        try:
            yield
        finally:
            for sweeper in sweepers:
                sweeper.cancel()
            for close in closers:
                await close()
            for check in active_checks:
                await _close_check(check)
            for database in databases:
                await database.dispose()
            if tracer_provider is not None:
                tracer_provider.shutdown()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    if tracer_provider is not None:
        trace.set_tracer_provider(tracer_provider)
        FastAPIInstrumentor.instrument_app(app)

    limits = build_limits()
    # One signer for every owner router, so a session works on approvals as well as runs.
    signer = (
        SessionSigner(
            settings.owner_api_token,
            ttl=timedelta(minutes=settings.session_ttl_minutes),
            clock=utc_now,
        )
        if settings.owner_api_token is not None
        else None
    )
    owner_api = _mount_owner_api(app, settings, limits, signer)
    if owner_api is not None:
        databases.append(owner_api[0])
        sweeps.append(owner_api[1])
        close_runs = _mount_runs_api(app, settings, limits, owner_api[0], signer)
        if close_runs is not None:
            closers.append(close_runs)
    close_proposer = _mount_proposer(app, settings, limits)
    if close_proposer is not None:
        closers.append(close_proposer)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "alive"}

    @app.get("/health/ready")
    async def ready() -> JSONResponse:
        outcomes = await asyncio.gather(*(_run_check(c, check_timeout) for c in active_checks))
        statuses = {
            c.name: "ok" if ok else "fail" for c, ok in zip(active_checks, outcomes, strict=True)
        }
        healthy = all(outcomes)
        return JSONResponse(
            status_code=200 if healthy else 503,
            content={"status": "ready" if healthy else "unavailable", "checks": statuses},
        )

    if (settings.web_dist / "index.html").is_file():
        # Last, so every API route above wins over a static file of the same name.
        app.mount("/", SpaStaticFiles(directory=settings.web_dist, html=True), name="gui")

    return app
