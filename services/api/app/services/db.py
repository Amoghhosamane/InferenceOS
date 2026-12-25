import json
import time
import uuid
from typing import Any, AsyncGenerator, Dict, List, Optional
from sqlalchemy import Column, Float, Index, Integer, String, Text, desc, event, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import declarative_base, relationship
from sqlalchemy import ForeignKey
from app.config import settings

Base = declarative_base()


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
    """Persistent v0.1.0 request trace table stored in SQLite WAL by default."""
    __tablename__ = "traces"

    trace_id = Column(String(64), primary_key=True, default=lambda: str(uuid.uuid4()))
    created_at = Column(Float, nullable=False, default=time.time, index=True)
    requested_model = Column(String(128), nullable=False)
    selected_backend = Column(String(64), nullable=False)
    selected_model = Column(String(128), nullable=False)
    decision_reason = Column(Text, nullable=False, default="")
    rejections_json = Column(Text, nullable=False, default="[]")
    vram_free_mb = Column(Float, nullable=True)
    ac_power = Column(Integer, nullable=True)  # 1 = AC, 0 = battery, NULL = unknown
    ttft_ms = Column(Float, nullable=True)
    tpot_ms = Column(Float, nullable=True)
    fallback_count = Column(Integer, nullable=False, default=0)
    status = Column(String(32), nullable=False, default="ok")
    error_code = Column(String(64), nullable=True)

    __table_args__ = (
        Index("ix_traces_backend_created", "selected_backend", "created_at"),
    )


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


is_sqlite = "sqlite" in settings.DATABASE_URL
engine = _create_engine(settings.DATABASE_URL)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


async def init_db() -> None:
    """Create database tables and enforce SQLite WAL journal mode on startup."""
    async with engine.begin() as conn:
        if "sqlite" in str(conn.engine.url):
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            await conn.execute(text("PRAGMA synchronous=NORMAL;"))
            await conn.execute(text("PRAGMA busy_timeout=5000;"))
        await conn.run_sync(Base.metadata.create_all)


async def get_journal_mode() -> str:
    """Return active SQLite journal mode (or 'n/a' for PostgreSQL)."""
    if "sqlite" not in str(engine.url):
        return "postgres"
    async with engine.connect() as conn:
        res = await conn.execute(text("PRAGMA journal_mode;"))
        row = res.first()
        return str(row[0]).lower() if row and row[0] else "unknown"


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
) -> None:
    """Persist a single routing trace row in SQLite WAL / configured DB."""
    # Store 1/0/NULL for AC power so dashboards distinguish plugged-in, battery, and unknown hosts.
    ac_int: Optional[int] = None if ac_power is None else (1 if ac_power else 0)
    rejections_str = json.dumps(rejections or [])
    async with AsyncSessionLocal() as session:
        row = TraceModel(
            trace_id=trace_id,
            created_at=created_at if created_at is not None else time.time(),
            requested_model=requested_model,
            selected_backend=selected_backend,
            selected_model=selected_model,
            decision_reason=decision_reason,
            rejections_json=rejections_str,
            vram_free_mb=round(vram_free_mb, 2) if vram_free_mb is not None else None,
            ac_power=ac_int,
            ttft_ms=round(ttft_ms, 2) if ttft_ms is not None else None,
            tpot_ms=round(tpot_ms, 2) if tpot_ms is not None else None,
            fallback_count=fallback_count,
            status=status,
            error_code=error_code,
        )
        session.add(row)
        await session.commit()


async def list_traces(limit: int = 50) -> List[Dict[str, Any]]:
    """Return the most recent request traces ordered newest-first."""
    bounded = max(1, min(limit, 500))
    async with AsyncSessionLocal() as session:
        stmt = select(TraceModel).order_by(desc(TraceModel.created_at)).limit(bounded)
        result = await session.execute(stmt)
        rows = result.scalars().all()
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                rejections = json.loads(r.rejections_json or "[]")
            except json.JSONDecodeError:
                rejections = []
            out.append({
                "trace_id": r.trace_id,
                "created_at": r.created_at,
                "requested_model": r.requested_model,
                "selected_backend": r.selected_backend,
                "selected_model": r.selected_model,
                "decision_reason": r.decision_reason,
                "rejections": rejections,
                "vram_free_mb": r.vram_free_mb,
                "ac_power": None if r.ac_power is None else bool(r.ac_power),
                "ttft_ms": r.ttft_ms,
                "tpot_ms": r.tpot_ms,
                "fallback_count": r.fallback_count,
                "status": r.status,
                "error_code": r.error_code,
            })
        return out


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

        is_ok = str(r.status).lower() in ("ok", "200")
        if not is_ok:
            total_errors += 1
            err_key = (r.selected_backend or "unknown", r.error_code or "unknown")
            error_buckets[err_key] = error_buckets.get(err_key, 0) + 1

        if (r.fallback_count or 0) > 0:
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
    """Dependency for obtaining transactional SQLAlchemy async sessions."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
