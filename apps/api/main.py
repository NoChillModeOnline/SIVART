import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from datetime import timedelta
from typing import Protocol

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
from apps.api.auth import Limits, OwnerAccess
from apps.api.calendar_routes import build_calendar_router
from apps.api.calendar_runtime import CalendarFactories, CalendarRuntime
from apps.api.login import build_session_router
from apps.api.proposals import build_proposals_router
from apps.api.propose import Proposer, build_propose_router
from apps.api.runs import build_runs_router
from apps.api.spa import SpaStaticFiles
from apps.api.toolset import ToolDeps, build_handlers, gate_registry, proposer_registry
from apps.api.voice import build_speech_router, build_voice_router
from apps.api.workorders import build_workorders_router
from packages.calendar.fetch import CALENDAR_FETCH_MONTH
from packages.calendar.refresh import AutoRefresher
from packages.calendar.service import MonthService
from packages.calendar.sql import SqlCalendarStore
from packages.core.advisory_lock import acquire_advisory_lock
from packages.core.clock import utc_now
from packages.core.health import HealthCheck, build_checks
from packages.core.settings import Settings, get_settings
from packages.models.ollama import OllamaProposer, build_ollama_client
from packages.models.proposer import AnthropicProposer
from packages.observability.logging import configure_logging
from packages.observability.tracing import build_tracer_provider
from packages.orchestrator.planner import CREATE_NOTE_VERIFIER, CREATE_TASK_VERIFIER
from packages.orchestrator.service import DEFAULT_ADAPTER_NAMES, OrchestratorService
from packages.orchestrator.sql import SqlWorkOrderStore
from packages.policy.crypto import ArgumentCipher
from packages.policy.engine import PolicyEngine
from packages.policy.executor import Executor
from packages.policy.gate import ActionGate
from packages.policy.models import ApprovalStore
from packages.policy.seal import ActionSealer
from packages.policy.sql import SqlApprovalStore, SqlAuditLog
from packages.runs.sql import SqlProposalStore
from packages.runs.wiring import build_run_runtime
from packages.tools.fake_tasks import SqlFakeTaskAdapter
from packages.tools.notes import NOTES_CREATE
from packages.tools.obsidian import OBSIDIAN_WRITE
from packages.tools.registry import ToolRegistry
from packages.verification.create_note import CreateNoteVerifier, VaultNoteReader
from packages.verification.create_task import CreateTaskVerifier
from packages.verification.registry import Verifier, VerifierRegistry
from packages.voice.speak import ChatterboxSpeaker
from packages.voice.transcribe import WhisperTranscriber

DEFAULT_CHECK_TIMEOUT_SECONDS = 2.0
DEFAULT_PROPOSER_MODEL = "claude-sonnet-5-5"
ANTHROPIC_TIMEOUT_SECONDS = 120.0
RATE_WINDOW_SECONDS = 60.0
AUTH_FAILURE_LIMIT = 5  # bad tokens per client per window before a lockout
OWNER_REQUEST_LIMIT = 60  # /approvals and /actions requests per client per window
PROPOSE_REQUEST_LIMIT = 10  # /propose requests per client per window
RUN_REQUEST_LIMIT = 240  # GUI polling: /skills, /runs, /session, /status, /artifacts per window
SWEEP_INTERVAL_SECONDS = 300.0  # how stale an unused approval's ciphertext can get
WORK_ORDER_SWEEP_LIMIT = 100  # orders per in-flight status per pass

Closer = Callable[[], Awaitable[None]]
# Work that starts when the app does and returns the function that stops it (see `lifespan`).
Starter = Callable[[], Awaitable[Closer]]

# The advisory lock one API process holds per database (see `_api_lock_start`).
API_LOCK_NAME = "sivart-api"

log = structlog.get_logger(__name__)


class ApiAlreadyRunningError(RuntimeError):
    """Another API process holds this database's lock. The message is a reason code only."""


class ApiLockUnavailableError(RuntimeError):
    """The lock could not be taken (database unreachable). The message is a reason code only."""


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


async def _sweep_expired(store: ApprovalStore, interval_seconds: float) -> None:
    """Persist `expired` on stale requests so their encrypted arguments are dropped on time."""
    while True:
        try:
            await store.expire_due(utc_now())
        except Exception as exc:  # boundary: one failed sweep must not end the loop
            log.warning("approvals.sweep_failed", error_type=type(exc).__name__)
        await asyncio.sleep(interval_seconds)


class _Sweepable(Protocol):
    async def sweep_stuck(self, limit: int) -> int: ...


async def _sweep_work_orders(service: _Sweepable, interval_seconds: float) -> None:
    """Reconcile work orders a crash stranded mid-flight (read-back only, never resends)."""
    while True:
        try:
            settled = await service.sweep_stuck(WORK_ORDER_SWEEP_LIMIT)
            if settled:
                log.info("workorder.swept", settled=settled)
        except Exception as exc:  # boundary: one failed sweep must not end the loop
            log.warning("workorder.sweep_failed", error_type=type(exc).__name__)
        await asyncio.sleep(interval_seconds)


def _api_lock_start(database: AsyncEngine) -> Starter:
    """Refuse to start beside another API process on the same database.

    Single-use tracking of authorized actions lives in each process's memory, so two API
    processes could each run a handler for one approval. The lock is taken before anything else
    starts and held until the app stops.
    """

    async def start() -> Closer:
        try:
            release = await acquire_advisory_lock(database, API_LOCK_NAME)
        except Exception as exc:  # boundary: fail closed, and never carry the connection error
            log.error("api.lock_unavailable", error_type=type(exc).__name__)
            raise ApiLockUnavailableError("api_lock_unavailable") from None
        if release is None:
            log.error("api.already_running")
            raise ApiAlreadyRunningError("api_already_running")
        return release

    return start


def _sweeper_start(service: _Sweepable) -> Starter:
    async def start() -> Closer:
        task = asyncio.create_task(_sweep_work_orders(service, SWEEP_INTERVAL_SECONDS))

        async def stop() -> None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        return stop

    return start


def _mount_owner_api(
    app: FastAPI,
    settings: Settings,
    access: OwnerAccess,
    *,
    starters: list[Starter],
    closers: list[Closer],
    calendar_factories: CalendarFactories | None,
) -> tuple[AsyncEngine, ApprovalStore] | None:
    """Wire registry -> policy -> gate -> executor and serve the owner endpoints from Postgres.

    Without a database there is nothing to serve. Without ENCRYPTION_MASTER_KEY, calls that
    need approval are still parked but their arguments are not stored, so they cannot be run
    from the API after approval.
    """
    if settings.database_url is None:
        return None
    database = create_async_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    starters.insert(0, _api_lock_start(database))  # first: nothing else starts beside another API
    store, audit, sealer = SqlApprovalStore(database), SqlAuditLog(database), ActionSealer()
    key = settings.encryption_master_key
    cipher = ArgumentCipher(key.get_secret_value()) if key is not None else None
    vault = settings.obsidian_vault_path
    registry = gate_registry(vault)
    gate = ActionGate(
        engine=PolicyEngine(
            # fake.tasks.create is mounted here only, never in the proposer's registry.
            registry,
            internal_write_allowlist=[NOTES_CREATE.name],
            # An external read runs without approval only if named here, and is mounted here only.
            external_read_allowlist=[CALENDAR_FETCH_MONTH.name],
        ),
        approvals=store,
        audit=audit,
        owner_id=settings.owner_id,
        cipher=cipher,
        sealer=sealer,
    )
    tasks = SqlFakeTaskAdapter(database)  # FAKE, demo-only adapter
    calendars = SqlCalendarStore(database)
    # Built even when no provider is configured, so the routes can say what is missing. It
    # touches the network and the disk only when used; an unconfigured provider's connections
    # are refused, never served sample data.
    calendar = CalendarRuntime(
        settings=settings,
        store=calendars,
        clock=utc_now,
        factories=calendar_factories or CalendarFactories(),
    )
    starters.append(calendar.start)

    handlers = build_handlers(
        ToolDeps(
            database=database,
            tasks=tasks,
            vault=vault,
            calendars=calendars,
            calendar_providers=calendar.resolve,
        )
    )
    executor = Executor(handlers=handlers, sealer=sealer, audit=audit, on_abort=gate.mark_failed)
    owner_id = settings.owner_id
    if settings.calendar_auto_refresh_minutes > 0:
        refresher = AutoRefresher(
            store=calendars,
            gate=gate,
            executor=executor,
            owner_id=owner_id,
            interval_seconds=settings.calendar_auto_refresh_minutes * 60,
        )
        starters.append(refresher.start())
    app.include_router(
        build_approvals_router(access=access, gate=gate, store=store, owner_id=owner_id)
    )
    # Tool calls skill runs proposed: the only place one meets the gate (ADR 0009).
    app.include_router(
        build_proposals_router(
            access=access,
            store=SqlProposalStore(database),
            gate=gate,
            registry=registry,
            cipher=cipher,
            owner_id=owner_id,
        )
    )
    work_orders = SqlWorkOrderStore(database)
    app.include_router(
        build_actions_router(
            access=access,
            gate=gate,
            executor=executor,
            owner_id=owner_id,
            is_work_order_approval=work_order_approval_check(work_orders, store),
        )
    )
    verifiers: dict[str, Verifier] = {CREATE_TASK_VERIFIER: CreateTaskVerifier(tasks)}
    if vault is not None:  # without a vault the planner blocks note signals, so none exist
        verifiers[CREATE_NOTE_VERIFIER] = CreateNoteVerifier(VaultNoteReader(vault))
    service = OrchestratorService(
        store=work_orders,
        gate=gate,
        executor=executor,
        approvals=store,
        verifiers=VerifierRegistry(verifiers),
        owner_id=owner_id,
        adapter_names={**DEFAULT_ADAPTER_NAMES, OBSIDIAN_WRITE.name: "obsidian"},
        notes_enabled=vault is not None,
    )
    starters.append(_sweeper_start(service))
    app.include_router(build_workorders_router(access=access, service=service))
    app.include_router(
        build_calendar_router(
            access=access,
            store=calendars,
            runtime=calendar,
            months=MonthService(store=calendars, gate=gate, executor=executor, owner_id=owner_id),
            clock=utc_now,
            demo_enabled=settings.demo_calendar_enabled,
        )
    )
    return database, store


def _mount_runs_api(
    app: FastAPI, settings: Settings, access: OwnerAccess, database: AsyncEngine
) -> Closer | None:
    """Serve the GUI's session and run routes. They start and watch runs; a worker executes them."""
    if settings.owner_api_token is None:
        return None
    runtime = build_run_runtime(settings, database)
    app.include_router(build_session_router(access))
    app.include_router(
        build_runs_router(
            access=access,
            service=runtime.service,
            store=runtime.store,
            registry=runtime.registry,
            artifact_root=settings.artifact_root,
            select_provider=runtime.select_provider,
            repo_roots=settings.repo_root_paths,
            catalog=runtime.catalog,
            pinned=bool(settings.ollama_model),
        )
    )
    if settings.voice_stt_model:
        app.include_router(
            build_voice_router(
                access=access, transcriber=WhisperTranscriber(model=settings.voice_stt_model)
            )
        )
    tts_url = settings.voice_tts_base_url
    if tts_url is not None:
        speech_client = httpx.AsyncClient(trust_env=False)  # loopback only: ignore proxy env
        app.include_router(
            build_speech_router(
                access=access,
                speaker=ChatterboxSpeaker(
                    base_url=tts_url, voice=settings.voice_tts_voice, client=speech_client
                ),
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
            local = build_ollama_client(ollama_url)
            ollama = OllamaProposer(client=local, registry=registry, model=settings.ollama_model)
            return ollama, local.aclose
    if settings.anthropic_api_key is not None:
        hosted = AsyncAnthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=ANTHROPIC_TIMEOUT_SECONDS,
            max_retries=1,
        )
        model = settings.planner_model or DEFAULT_PROPOSER_MODEL
        anthropic_proposer = AnthropicProposer(
            messages=hosted.messages, registry=registry, model=model
        )
        return anthropic_proposer, hosted.close
    return None


def _mount_proposer(app: FastAPI, settings: Settings, access: OwnerAccess) -> Closer | None:
    """Serve POST /propose. Needs a model backend and the owner token; otherwise it is absent.

    The router is given the registry only, never the gate or executor: it can propose, not act.
    """
    if settings.owner_api_token is None:
        return None
    registry = proposer_registry(settings.obsidian_vault_path)
    chosen = choose_proposer(settings, registry)
    if chosen is None:
        return None
    proposer, close = chosen
    app.include_router(build_propose_router(access=access, proposer=proposer, registry=registry))
    return close


def create_app(
    settings: Settings | None = None,
    checks: Sequence[HealthCheck] | None = None,
    check_timeout: float = DEFAULT_CHECK_TIMEOUT_SECONDS,
    *,
    calendar_factories: CalendarFactories | None = None,
) -> FastAPI:
    """App factory. Run with: uvicorn apps.api.main:create_app --factory --no-proxy-headers"""
    settings = settings or get_settings()
    configure_logging()
    active_checks = list(checks) if checks is not None else build_checks(settings)
    tracer_provider = build_tracer_provider(settings)
    databases: list[AsyncEngine] = []
    closers: list[Closer] = []
    starters: list[Starter] = []
    sweeps: list[ApprovalStore] = []

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        sweepers = [asyncio.create_task(_sweep_expired(s, SWEEP_INTERVAL_SECONDS)) for s in sweeps]
        stoppers: list[Closer] = []
        try:
            for start in starters:
                stoppers.append(await start())
            yield
        finally:
            for sweeper in sweepers:
                sweeper.cancel()
            # What started last stops first, and everything that serves requests stops before the
            # clients and databases it uses are closed.
            for stop in reversed(stoppers):
                await stop()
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

    # One object for every owner router: shared lockout, one budget per kind, one session signer.
    access = OwnerAccess(
        token=settings.owner_api_token,
        session_ttl=timedelta(minutes=settings.session_ttl_minutes),
        allowed_hosts=settings.allowed_host_list,
        clock=utc_now,
        limits=Limits.standard(),
    )
    owner_api = _mount_owner_api(
        app,
        settings,
        access,
        starters=starters,
        closers=closers,
        calendar_factories=calendar_factories,
    )
    if owner_api is not None:
        databases.append(owner_api[0])
        sweeps.append(owner_api[1])
        close_runs = _mount_runs_api(app, settings, access, owner_api[0])
        if close_runs is not None:
            closers.append(close_runs)
    close_proposer = _mount_proposer(app, settings, access)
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
