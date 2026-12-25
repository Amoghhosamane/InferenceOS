"""Local Node Agent: NVML/VRAM telemetry, AC/battery power, llama-server polling, and VRAM leases."""
import asyncio
import logging
import subprocess
import threading
import time
from typing import Any, Dict, List, Optional
import httpx

try:
    import psutil
except ImportError:
    psutil = None

try:
    import pynvml  # provided by nvidia-ml-py
except ImportError:
    pynvml = None

logger = logging.getLogger("inferenceos.local_agent")


class VRAMLeaseManager:
    """In-flight VRAM reservation lease manager to prevent concurrent over-allocation."""

    def __init__(self, default_ttl_s: float = 120.0):
        self._lock = threading.Lock()
        self._leases: Dict[str, tuple[float, float]] = {}  # lease_id -> (mb, expires_at)
        self._default_ttl_s = default_ttl_s

    def _prune_locked(self, now: float) -> None:
        expired = [lid for lid, (_, exp) in self._leases.items() if exp <= now]
        for lid in expired:
            self._leases.pop(lid, None)

    def reserved_mb(self) -> float:
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            return sum(mb for mb, _ in self._leases.values())

    def active_count(self) -> int:
        now = time.monotonic()
        with self._lock:
            self._prune_locked(now)
            return len(self._leases)

    def try_acquire(
        self,
        lease_id: str,
        required_mb: float,
        total_free_mb: float,
        ttl_s: Optional[float] = None,
    ) -> bool:
        """Atomically reserve required_mb if (total_free_mb - reserved_mb) >= required_mb."""
        now = time.monotonic()
        expires = now + (ttl_s if ttl_s is not None else self._default_ttl_s)
        # Hold a mutex across prune+check+insert so concurrent async tasks cannot pass the VRAM gate together.
        with self._lock:
            self._prune_locked(now)
            current_reserved = sum(mb for mb, _ in self._leases.values())
            if required_mb > max(0.0, total_free_mb - current_reserved):
                return False
            self._leases[lease_id] = (float(required_mb), expires)
            return True

    def release(self, lease_id: str) -> None:
        with self._lock:
            self._leases.pop(lease_id, None)


def read_gpu_telemetry() -> Dict[str, Any]:
    """Read NVIDIA GPU metrics via nvidia-ml-py (nvml.dll), degrading gracefully if unavailable."""
    if pynvml is not None:
        try:
            pynvml.nvmlInit()
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            name_raw = pynvml.nvmlDeviceGetName(handle)
            name = name_raw.decode("utf-8", "ignore") if isinstance(name_raw, bytes) else str(name_raw)
            try:
                temp_c = int(pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU))
            except Exception:
                temp_c = None
            try:
                util = pynvml.nvmlDeviceGetUtilizationRates(handle)
                util_pct = int(util.gpu)
            except Exception:
                util_pct = None
            return {
                "available": True,
                "source": "nvml",
                "name": name,
                "vram_free_mb": round(mem.free / (1024 * 1024), 1),
                "vram_total_mb": round(mem.total / (1024 * 1024), 1),
                "vram_used_mb": round(mem.used / (1024 * 1024), 1),
                "temperature_c": temp_c,
                "utilization_pct": util_pct,
                "error": None,
            }
        except Exception as exc:
            logger.debug("NVML telemetry failed: %s", exc)
            nvml_err = str(exc)
        finally:
            try:
                pynvml.nvmlShutdown()
            except Exception:
                pass
    else:
        nvml_err = "nvidia-ml-py not installed"

    # Fall back to read-only nvidia-smi when pynvml isn't installed so GPU hosts still report real VRAM.
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.free,memory.total,memory.used,temperature.gpu,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first_line = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 6:
                return {
                    "available": True,
                    "source": "nvidia-smi",
                    "name": parts[0],
                    "vram_free_mb": float(parts[1]),
                    "vram_total_mb": float(parts[2]),
                    "vram_used_mb": float(parts[3]),
                    "temperature_c": int(float(parts[4])) if parts[4] not in ("[N/A]", "") else None,
                    "utilization_pct": int(float(parts[5])) if parts[5] not in ("[N/A]", "") else None,
                    "error": nvml_err,
                }
    except Exception:
        pass

    return {
        "available": False,
        "source": "unavailable",
        "name": None,
        "vram_free_mb": None,
        "vram_total_mb": None,
        "vram_used_mb": None,
        "temperature_c": None,
        "utilization_pct": None,
        "error": nvml_err,
    }


def read_power_telemetry() -> Dict[str, Any]:
    """Read AC/battery power state via psutil; returns ac_power=None on desktops/unknown."""
    if psutil is None:
        return {"ac_power": None, "battery_percent": None, "source": "unavailable"}
    try:
        batt = psutil.sensors_battery()
        if batt is None:
            return {"ac_power": True, "battery_percent": None, "source": "desktop_assumed_ac"}
        return {
            "ac_power": bool(batt.power_plugged),
            "battery_percent": round(float(batt.percent), 1) if batt.percent is not None else None,
            "source": "psutil",
        }
    except Exception:
        return {"ac_power": None, "battery_percent": None, "source": "unavailable"}


def _root_from_openai_base(base_url: str) -> str:
    clean = base_url.rstrip("/")
    if clean.endswith("/v1"):
        return clean[:-3]
    return clean


async def poll_llama_server(base_url: str, timeout_s: float = 1.5) -> Dict[str, Any]:
    """Probe llama.cpp server /health, /v1/models, and /slots."""
    if not base_url:
        return {
            "healthy": False,
            "models": [],
            "slots_total": None,
            "slots_free": None,
            "error": "local base_url not configured",
        }
    root = _root_from_openai_base(base_url)
    api_base = base_url.rstrip("/")
    result: Dict[str, Any] = {
        "healthy": False,
        "models": [],
        "slots_total": None,
        "slots_free": None,
        "error": None,
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_s) as client:
            # 1. /health
            try:
                h_resp = await client.get(f"{root}/health")
                if h_resp.status_code == 200:
                    body = h_resp.json() if "json" in h_resp.headers.get("content-type", "") else {}
                    status_str = str(body.get("status", "ok")).lower() if isinstance(body, dict) else "ok"
                    result["healthy"] = status_str in ("ok", "healthy", "ready", "no slot available")
                    if status_str == "no slot available":
                        result["slots_free"] = 0
                else:
                    result["error"] = f"/health returned HTTP {h_resp.status_code}"
                    return result
            except Exception as exc:
                result["error"] = f"llama-server unreachable: {exc.__class__.__name__}"
                return result

            # 2. /v1/models
            try:
                m_resp = await client.get(f"{api_base}/models")
                if m_resp.status_code == 200:
                    payload = m_resp.json()
                    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                        result["models"] = [str(m.get("id")) for m in payload["data"] if isinstance(m, dict) and m.get("id")]
            except Exception:
                pass

            # 3. /slots (llama.cpp specific; optional on generic OpenAI servers)
            try:
                s_resp = await client.get(f"{root}/slots")
                if s_resp.status_code == 200:
                    slots = s_resp.json()
                    if isinstance(slots, list) and slots:
                        total = len(slots)
                        free = sum(
                            1
                            for s in slots
                            if isinstance(s, dict)
                            and not s.get("is_processing", s.get("state", 0) != 0)
                        )
                        result["slots_total"] = total
                        result["slots_free"] = free
            except Exception:
                pass
    except Exception as exc:
        result["error"] = str(exc)
    return result


class LocalNodeAgent:
    """Background hardware + llama-server telemetry poller with stale detection and VRAM leases."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:9931/v1",
        sample_interval_ms: int = 2000,
        stale_after_ms: int = 10000,
        min_nvidia_smi_interval_s: float = 3.0,
    ):
        self.base_url = base_url
        self.sample_interval_ms = max(250, sample_interval_ms)
        self.stale_after_ms = max(1000, stale_after_ms)
        self.min_nvidia_smi_interval_s = max(2.0, min_nvidia_smi_interval_s)
        self._last_gpu_poll_mono: float = 0.0
        self.leases = VRAMLeaseManager()
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        # Lightweight initial snapshot — never spawn nvidia-smi.exe at import time
        self._snapshot: Dict[str, Any] = {
            "updated_at": 0.0,
            "gpu": {
                "available": False,
                "source": "pending",
                "name": None,
                "vram_free_mb": None,
                "vram_total_mb": None,
                "vram_used_mb": None,
                "temperature_c": None,
                "utilization_pct": None,
                "error": "not polled yet",
            },
            "ac_power": None,
            "power": {"ac_power": None, "battery_percent": None, "source": "pending"},
            "llama_server": {
                "healthy": False,
                "models": [],
                "slots_total": None,
                "slots_free": None,
                "error": "not polled yet",
            },
        }

    def configure(self, base_url: str, sample_interval_ms: int, stale_after_ms: int) -> None:
        self.base_url = base_url
        self.sample_interval_ms = max(250, sample_interval_ms)
        self.stale_after_ms = max(1000, stale_after_ms)

    async def poll_once(self) -> Dict[str, Any]:
        now_mono = time.monotonic()
        prev_gpu = self._snapshot.get("gpu") or {}
        # Throttle nvidia-smi.exe subprocess fallback to avoid Windows CPU/latency spikes
        using_smi_fallback = prev_gpu.get("source") in ("nvidia-smi", "unavailable")
        if using_smi_fallback and (now_mono - self._last_gpu_poll_mono) < self.min_nvidia_smi_interval_s:
            gpu = prev_gpu
        else:
            gpu = await asyncio.to_thread(read_gpu_telemetry)
            self._last_gpu_poll_mono = now_mono
        power = await asyncio.to_thread(read_power_telemetry)
        llama = await poll_llama_server(self.base_url)
        self._snapshot = {
            "updated_at": time.time(),
            "gpu": gpu,
            "ac_power": power["ac_power"],
            "power": power,
            "llama_server": llama,
        }
        return self.get_snapshot()

    def get_snapshot(self) -> Dict[str, Any]:
        snap = dict(self._snapshot)
        updated_at = float(snap.get("updated_at") or 0.0)
        age_ms = (time.time() - updated_at) * 1000.0 if updated_at > 0 else float("inf")
        snap["age_ms"] = round(age_ms, 1) if updated_at > 0 else None
        # Mark old snapshots stale so the router fails over instead of trusting outdated VRAM readings.
        snap["stale"] = updated_at > 0 and age_ms > self.stale_after_ms
        snap["reserved_vram_mb"] = round(self.leases.reserved_mb(), 1)
        snap["active_leases"] = self.leases.active_count()
        return snap

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.poll_once()
            except Exception as exc:
                logger.debug("Local node poll failed: %s", exc)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.sample_interval_ms / 1000.0,
                )
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


local_node_agent = LocalNodeAgent()
