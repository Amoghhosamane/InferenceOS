import json
import os
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, AsyncGenerator, Dict, List, Optional
import yaml
from sqlalchemy import Column, Float, ForeignKey, Index, Integer, String, Text, desc, event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base, relationship
from app.config import settings

Base = declarative_base()

# Nullable columns added via idempotent transactional migration for Performance Autopilot.
TRACE_EXTENDED_COLUMNS: List[tuple[str, str]] = [
    ("fallback_backend", "TEXT"),
    ("model_name", "TEXT"),
    ("request_status", "TEXT"),
    ("local_skipped_reason", "TEXT"),
    ("cache_status", "TEXT"),
    ("prompt_tokens", "INTEGER"),
    ("completion_tokens", "INTEGER"),
    ("route_ms", "REAL"),
    ("queue_wait_ms", "REAL"),
    ("prefill_ms", "REAL"),
    ("decode_ms", "REAL"),
    ("request_total_ms", "REAL"),
    ("vram_required_mb", "REAL"),
    ("on_battery", "INTEGER"),
    ("slots_busy", "INTEGER"),
    ("slots_total", "INTEGER"),
    ("failover_attempts", "INTEGER"),
    ("affinity_hit", "INTEGER"),
]


def resolve_db_path(config_path: Optional[str] = None) -> str:
    """Resolve SQLite DB path: INFERENCEOS_DB_PATH -> inferenceos.yaml -> ./inferenceos.db."""
    env_path = os.getenv("INFERENCEOS_DB_PATH", "").strip()
    if env_path:
        return env_path

    cfg_file = Path(config_path or os.getenv("CONFIG_PATH") or settings.CONFIG_PATH)
    if cfg_file.is_file():
        try:
            with cfg_file.open("r", encoding="utf-8") as fh:
                raw = yaml.safe_load(fh) or {}
            if isinstance(raw, dict):
                storage = raw.get("storage")
                if isinstance(storage, dict) and storage.get("db_path"):
                    return str(storage["db_path"])
                db_url = str(raw.get("database_url") or "")
                if "sqlite" in db_url and "///" in db_url:
                    return db_url.split("///", 1)[-1]
        except Exception:
            pass

    if "sqlite" in settings.DATABASE_URL and "///" in settings.DATABASE_URL:
        return settings.DATABASE_URL.split("///", 1)[-1]
    return "./inferenceos.db"


class ConversationModel(Base):
    __tablename__ = "conversations"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    title = Column(String(255), nullable=False)
    created_at = Column(Float, nullable=False, default=time.time)
    updated_at = Column(Float, nullable=False, default=time.time)
    model = Column(String(128), nullable=False)

    messages = relationship("MessageModel", back_populates="conversation", cascade="all, delete-orphan")


class MessageModel(Base):
    __tablename__ = "messages"

    id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    conversation_id = Column(String(64), ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(32), nullable=False)
    content = Column(Text, nullable=False)
    model = Column(String(128), nullable=True)
    provider = Column(String(64), nullable=True)
    latency_ms = Column(Float, default=0.0)
    created_at = Column(Float, nullable=False, default=time.time)

    conversation = relationship("ConversationModel", back_populates="messages")


class TraceModel(Base):
    """Persistent SQLite WAL trace table (never stores raw prompts, responses, or API keys)."""
    __tablename__ = "traces"

    trace_id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(Float, nullable=False, default=time.time, index=True)
    requested_model = Column(String(128), nullable=False)
    selected_backend = Column(String(64), nullable=False)
    fallback_backend = Column(String(64), nullable=True)
    selected_model = Column(String(128), nullable=False)
    model_name = Column(String(128), nullable=True)
    decision_reason = Column(Text, nullable=False, default="")
    rejections_json = Column(Text, nullable=False, default="[]")
    request_status = Column(String(32), nullable=True)  # success | error | mid_stream_disconnect | blocked
    local_skipped_reason = Column(String(64), nullable=True)
    cache_status = Column(String(16), nullable=True)  # hit | miss | unknown
    prompt_tokens = Column(Integer, nullable=True)
    completion_tokens = Column(Integer, nullable=True)
    route_ms = Column(Float, nullable=True)
    queue_wait_ms = Column(Float, nullable=True)
    prefill_ms = Column(Float, nullable=True)
    decode_ms = Column(Float, nullable=True)
    request_total_ms = Column(Float, nullable=True)
    ttft_ms = Column(Float, nullable=True)
    tpot_ms = Column(Float, nullable=True)
    vram_free_mb = Column(Float, nullable=True)
    vram_required_mb = Column(Float, nullable=True)
    ac_power = Column(Integer, nullable=True)  # 1 = AC, 0 = battery, NULL = unknown
    on_battery = Column(Integer, nullable=True)  # 1 = battery, 0 = AC, NULL = unknown
    slots_busy = Column(Integer, nullable=True)
    slots_total = Column(Integer, nullable=True)
    failover_attempts = Column(Integer, nullable=True)
    affinity_hit = Column(Integer, nullable=True)
    fallback_count = Column(Integer, nullable=False, default=0)
    status = Column(String(32), nullable=False, default="ok")
    error_code = Column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_traces_backend_created", "selected_backend", "created_at"),
    )


def migrate_traces_schema_sync(db_path: str) -> List[str]:
    """Run an idempotent BEGIN IMMEDIATE SQLite migration adding any missing trace columns."""
    added: List[str] = []
    if not db_path or db_path == ":memory:":
        return added
    conn = sqlite3.connect(db_path, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("BEGIN IMMEDIATE;")
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='traces'"
        ).fetchone()
        if not exists:
            conn.execute("COMMIT;")
            return added
        existing_cols = {
            row[1] for row in conn.execute("PRAGMA table_info(traces);").fetchall()
        }
        for col_name, col_type in TRACE_EXTENDED_COLUMNS:
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE traces ADD COLUMN {col_name} {col_type};")
                added.append(col_name)
        conn.execute("COMMIT;")
    except Exception:
        try:
            conn.execute("ROLLBACK;")
        except Exception:
            pass
        raise
    finally:
        conn.close()
    return added


def _create_engine(database_url: str):
    sqlite_mode = "sqlite" in database_url
    eng = create_async_engine(
        database_url,
        echo=False,
        future=True,
        pool_pre_ping=not sqlite_mode,
        **({"pool_size": 10, "max_overflow": 20} if not sqlite_mode else {}),
    )
    if sqlite_mode:
        @event.listens_for(eng.sync_engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            try:
                # WAL + NORMAL + busy_timeout allow concurrent readers/writers without 'database is locked' errors.
                cursor.execute("PRAGMA journal_mode=WAL;")
                cursor.execute("PRAGMA synchronous=NORMAL;")
                cursor.execute("PRAGMA busy_timeout=5000;")
                cursor.execute("PRAGMA foreign_keys=ON;")
            finally:
                cursor.close()
    return eng


def _effective_database_url() -> str:
    env_db = os.getenv("INFERENCEOS_DB_PATH", "").strip()
    if env_db:
        return f"sqlite+aiosqlite:///{env_db}"
    return settings.DATABASE_URL


is_sqlite = "sqlite" in _effective_database_url()
engine = _create_engine(_effective_database_url())

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def init_db() -> None:
    """Create database tables, enforce SQLite WAL, and run idempotent traces migration."""
    async with engine.begin() as conn:
        if "sqlite" in str(conn.engine.url):
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            await conn.execute(text("PRAGMA synchronous=NORMAL;"))
            await conn.execute(text("PRAGMA busy_timeout=5000;"))
        await conn.run_sync(Base.metadata.create_all)
    if "sqlite" in str(engine.url):
        db_file = str(engine.url).split("///", 1)[-1]
        migrate_traces_schema_sync(db_file)


async def get_journal_mode() -> str:
    """Return active SQLite journal mode (or 'postgres' for PostgreSQL)."""
    if "sqlite" not in str(engine.url):
        return "postgres"
    async with engine.connect() as conn:
        res = await conn.execute(text("PRAGMA journal_mode;"))
        row = res.first()
        return str(row[0]).lower() if row and row[0] else "unknown"


def _row_to_trace_dict(r: TraceModel) -> Dict[str, Any]:
    try:
        rejections = json.loads(r.rejections_json or "[]")
    except json.JSONDecodeError:
        rejections = []
    ac_bool = None if r.ac_power is None else bool(r.ac_power)
    on_batt_bool = (
        (not ac_bool) if (r.on_battery is None and ac_bool is not None)
        else (None if r.on_battery is None else bool(r.on_battery))
    )
    return {
        "trace_id": r.trace_id,
        "created_at": r.created_at,
        "requested_model": r.requested_model,
        "selected_backend": r.selected_backend,
        "fallback_backend": r.fallback_backend,
        "selected_model": r.selected_model,
        "model_name": r.model_name or r.selected_model,
        "decision_reason": r.decision_reason,
        "rejections": rejections,
        "request_status": r.request_status or ("success" if str(r.status).lower() in ("ok", "200", "success") else str(r.status)),
        "local_skipped_reason": r.local_skipped_reason,
        "cache_status": r.cache_status or "unknown",
        "prompt_tokens": r.prompt_tokens,
        "completion_tokens": r.completion_tokens,
        "route_ms": r.route_ms,
        "queue_wait_ms": r.queue_wait_ms,
        "prefill_ms": r.prefill_ms,
        "decode_ms": r.decode_ms,
        "request_total_ms": r.request_total_ms,
        "ttft_ms": r.ttft_ms,
        "tpot_ms": r.tpot_ms,
        "vram_free_mb": r.vram_free_mb,
        "vram_required_mb": r.vram_required_mb,
        "ac_power": ac_bool,
        "on_battery": on_batt_bool,
        "slots_busy": r.slots_busy,
        "slots_total": r.slots_total,
        "failover_attempts": r.failover_attempts if r.failover_attempts is not None else r.fallback_count,
        "affinity_hit": None if r.affinity_hit is None else bool(r.affinity_hit),
        "fallback_count": r.fallback_count,
        "status": r.status,
        "error_code": r.error_code,
    }


async def record_trace(
    trace_id: str,
    requested_model: str,
    selected_backend: str,
    selected_model: str,
    decision_reason: str,
    rejections: Optional[List[Dict[str, Any]]] = None,
    vram_free_mb: Optional[float] = None,
    ac_power: Optional[bool] = None,
    ttft_ms: Optional[float] = None,
    tpot_ms: Optional[float] = None,
    fallback_count: int = 0,
    status: str = "ok",
    error_code: Optional[str] = None,
    created_at: Optional[float] = None,
    fallback_backend: Optional[str] = None,
    model_name: Optional[str] = None,
    request_status: Optional[str] = None,
    local_skipped_reason: Optional[str] = None,
    cache_status: str = "unknown",
    prompt_tokens: Optional[int] = None,
    completion_tokens: Optional[int] = None,
    route_ms: Optional[float] = None,
    queue_wait_ms: Optional[float] = None,
    prefill_ms: Optional[float] = None,
    decode_ms: Optional[float] = None,
    request_total_ms: Optional[float] = None,
    vram_required_mb: Optional[float] = None,
    on_battery: Optional[bool] = None,
    slots_busy: Optional[int] = None,
    slots_total: Optional[int] = None,
    failover_attempts: Optional[int] = None,
    affinity_hit: Optional[bool] = None,
) -> None:
    """Persist a single routing trace row in SQLite WAL (zero prompts, responses, or secrets)."""
    ac_int: Optional[int] = None if ac_power is None else (1 if ac_power else 0)
    batt_val = on_battery if on_battery is not None else (None if ac_power is None else (not ac_power))
    batt_int: Optional[int] = None if batt_val is None else (1 if batt_val else 0)
    aff_int: Optional[int] = None if affinity_hit is None else (1 if affinity_hit else 0)
    norm_status = request_status or (
        "success" if str(status).lower() in ("ok", "200", "success")
        else ("mid_stream_disconnect" if error_code == "mid_stream_disconnect" else "error")
    )
    async with AsyncSessionLocal() as session:
        row = TraceModel(
            trace_id=trace_id,
            created_at=created_at if created_at is not None else time.time(),
            requested_model=requested_model,
            selected_backend=selected_backend,
            fallback_backend=fallback_backend,
            selected_model=selected_model,
            model_name=model_name or selected_model,
            decision_reason=decision_reason,
            rejections_json=json.dumps(rejections or []),
            request_status=norm_status,
            local_skipped_reason=local_skipped_reason,
            cache_status=cache_status,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            route_ms=round(route_ms, 2) if route_ms is not None else None,
            queue_wait_ms=round(queue_wait_ms, 2) if queue_wait_ms is not None else None,
            prefill_ms=round(prefill_ms, 2) if prefill_ms is not None else None,
            decode_ms=round(decode_ms, 2) if decode_ms is not None else None,
            request_total_ms=round(request_total_ms, 2) if request_total_ms is not None else None,
            ttft_ms=round(ttft_ms, 2) if ttft_ms is not None else None,
            tpot_ms=round(tpot_ms, 2) if tpot_ms is not None else None,
            vram_free_mb=round(vram_free_mb, 2) if vram_free_mb is not None else None,
            vram_required_mb=round(vram_required_mb, 2) if vram_required_mb is not None else None,
            ac_power=ac_int,
            on_battery=batt_int,
            slots_busy=slots_busy,
            slots_total=slots_total,
            failover_attempts=failover_attempts if failover_attempts is not None else fallback_count,
            affinity_hit=aff_int,
            fallback_count=fallback_count,
            status=status,
            error_code=error_code,
        )
        session.add(row)
        await session.commit()


async def list_traces(limit: int = 50) -> List[Dict[str, Any]]:
    bounded = max(1, min(limit, 500))
    async with AsyncSessionLocal() as session:
        stmt = select(TraceModel).order_by(desc(TraceModel.created_at)).limit(bounded)
        result = await session.execute(stmt)
        return [_row_to_trace_dict(r) for r in result.scalars().all()]


async def get_trace(trace_id: str) -> Optional[Dict[str, Any]]:
    async with AsyncSessionLocal() as session:
        stmt = select(TraceModel).where(TraceModel.trace_id == trace_id)
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        return _row_to_trace_dict(row) if row else None


async def get_latest_trace() -> Optional[Dict[str, Any]]:
    async with AsyncSessionLocal() as session:
        stmt = select(TraceModel).order_by(desc(TraceModel.created_at)).limit(1)
        result = await session.execute(stmt)
        row = result.scalar_one_or_none()
        return _row_to_trace_dict(row) if row else None


async def compute_analytics_summary(hours: int = 24) -> Dict[str, Any]:
    """Aggregate real SQLite WAL traces over the trailing window using parameterized SQL."""
    bounded_hours = max(1, min(int(hours), 24 * 30))
    cutoff = time.time() - (bounded_hours * 3600.0)
    async with AsyncSessionLocal() as session:
        stmt = (
            select(TraceModel)
            .where(TraceModel.created_at >= cutoff)
            .order_by(desc(TraceModel.created_at))
        )
        result = await session.execute(stmt)
        rows = result.scalars().all()

    total = len(rows)
    if total == 0:
        return {
            "hours": bounded_hours,
            "total_requests": 0,
            "local_requests": 0,
            "cloud_requests": 0,
            "local_pct": 0.0,
            "failover_attempts": 0,
            "failover_survived": 0,
            "failover_survival_pct": 0.0,
            "median_ttft_ms": None,
            "total_errors": 0,
            "guard_rejections": {},
            "backend_latency": [],
            "error_breakdown": [],
        }

    def _pct(vals: List[float], p: float) -> Optional[float]:
        if not vals:
            return None
        s = sorted(vals)
        idx = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
        return round(float(s[idx]), 1)

    local_requests = 0
    failover_attempts = 0
    failover_survived = 0
    total_errors = 0
    all_ttfts: List[float] = []
    guard_rejections: Dict[str, int] = {}
    latency_buckets: Dict[tuple[str, str], Dict[str, Any]] = {}
    error_buckets: Dict[tuple[str, str], int] = {}

    for r in rows:
        backend_low = (r.selected_backend or "").lower()
        if backend_low.startswith("local"):
            local_requests += 1

        is_ok = (
            str(r.status).lower() in ("ok", "200", "success")
            or str(r.request_status or "").lower() == "success"
        )
        if not is_ok:
            total_errors += 1
            err_key = (r.selected_backend or "unknown", r.error_code or "unknown")
            error_buckets[err_key] = error_buckets.get(err_key, 0) + 1

        attempts = r.failover_attempts if r.failover_attempts is not None else (r.fallback_count or 0)
        if attempts > 0:
            failover_attempts += 1
            if is_ok:
                failover_survived += 1

        if r.ttft_ms is not None:
            all_ttfts.append(float(r.ttft_ms))

        try:
            rejs = json.loads(r.rejections_json or "[]")
            if isinstance(rejs, list):
                for rej in rejs:
                    if isinstance(rej, dict) and rej.get("code"):
                        code = str(rej["code"]).upper()
                        guard_rejections[code] = guard_rejections.get(code, 0) + 1
        except json.JSONDecodeError:
            pass

        b_key = (r.selected_backend or "unknown", r.selected_model or "unknown")
        bucket = latency_buckets.setdefault(b_key, {"count": 0, "ttfts": [], "tpots": []})
        bucket["count"] += 1
        if r.ttft_ms is not None:
            bucket["ttfts"].append(float(r.ttft_ms))
        if r.tpot_ms is not None:
            bucket["tpots"].append(float(r.tpot_ms))

    cloud_requests = max(0, total - local_requests)
    local_pct = round((local_requests / total) * 100.0, 1)
    failover_survival_pct = round((failover_survived / failover_attempts) * 100.0, 1) if failover_attempts > 0 else 0.0

    backend_latency = [
        {
            "selected_backend": bk,
            "selected_model": bm,
            "count": info["count"],
            "p50_ttft_ms": _pct(info["ttfts"], 50),
            "p95_ttft_ms": _pct(info["ttfts"], 95),
            "p50_tpot_ms": _pct(info["tpots"], 50),
        }
        for (bk, bm), info in sorted(latency_buckets.items(), key=lambda item: -item[1]["count"])
    ]
    error_breakdown = [
        {"selected_backend": bk, "error_code": code, "count": cnt}
        for (bk, code), cnt in sorted(error_buckets.items(), key=lambda item: -item[1])
    ]

    return {
        "hours": bounded_hours,
        "total_requests": total,
        "local_requests": local_requests,
        "cloud_requests": cloud_requests,
        "local_pct": local_pct,
        "failover_attempts": failover_attempts,
        "failover_survived": failover_survived,
        "failover_survival_pct": failover_survival_pct,
        "median_ttft_ms": _pct(all_ttfts, 50),
        "total_errors": total_errors,
        "guard_rejections": dict(sorted(guard_rejections.items(), key=lambda item: -item[1])),
        "backend_latency": backend_latency,
        "error_breakdown": error_breakdown,
    }


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
