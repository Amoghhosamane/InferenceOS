"""InferenceOS v0.1.0 CLI (`doctor`, `probe`, `up`)."""
import asyncio
import os
import platform
import sqlite3
import sys
from pathlib import Path
from typing import Optional
import typer
from rich.console import Console
from rich.table import Table

# Ensure services/api is importable when running from repo checkout without wheel install
_API_DIR = Path(__file__).resolve().parents[1] / "services" / "api"
if _API_DIR.is_dir() and str(_API_DIR) not in sys.path:
    sys.path.insert(0, str(_API_DIR))

from inferenceos_cli.probe_engine import probe_endpoint, render_yaml_snippet

app = typer.Typer(
    name="inferenceos",
    help="InferenceOS v0.1.0 — Hardware-aware local + cloud inference routing for AI agents.",
    no_args_is_help=True,
)
console = Console()


def _status_style(level: str) -> str:
    if level == "PASS":
        return "[bold green]PASS[/bold green]"
    if level == "WARN":
        return "[bold yellow]WARN[/bold yellow]"
    return "[bold red]FAIL[/bold red]"


@app.command()
def doctor(
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to inferenceos.yaml"),
    llama_url: Optional[str] = typer.Option(None, "--llama-url", help="Override llama-server /v1 URL"),
):
    """Run local hardware, power, llama-server, SQLite WAL, and env-key checks."""
    from app.services.local_agent import poll_llama_server, read_gpu_telemetry, read_power_telemetry
    from app.services.yaml_config import get_backend_env_status, load_yaml_config

    cfg = load_yaml_config(config)
    target_llama = llama_url or cfg.local.base_url

    table = Table(title="InferenceOS v0.1.0 — System Doctor", show_header=True)
    table.add_column("Check", style="bold")
    table.add_column("Status", width=8)
    table.add_column("Detail")

    # 1. Runtime
    table.add_row(
        "Python / OS",
        _status_style("PASS"),
        f"Python {platform.python_version()} · {platform.system()} {platform.release()}",
    )

    # 2. GPU / NVML
    gpu = read_gpu_telemetry()
    if gpu["available"]:
        level = "PASS" if gpu["source"] == "nvml" else "WARN"
        detail = (
            f"{gpu['name']} · Free {gpu['vram_free_mb']:.0f}/{gpu['vram_total_mb']:.0f} MB "
            f"· Temp {gpu['temperature_c']}°C · Util {gpu['utilization_pct']}% ({gpu['source']})"
        )
        if gpu["source"] != "nvml":
            detail += " — install nvidia-ml-py for direct NVML"
        table.add_row("GPU / VRAM", _status_style(level), detail)
    else:
        table.add_row(
            "GPU / VRAM",
            _status_style("WARN"),
            f"Unavailable ({gpu['error']}). Graceful fallback active.",
        )

    # 3. AC Power
    power = read_power_telemetry()
    if power["ac_power"] is True:
        batt_str = f" ({power['battery_percent']}%)" if power["battery_percent"] is not None else ""
        table.add_row("AC Power", _status_style("PASS"), f"Plugged in{batt_str} [{power['source']}]")
    elif power["ac_power"] is False:
        table.add_row(
            "AC Power",
            _status_style("WARN"),
            f"On battery ({power['battery_percent']}%) — local GPU routing paused by policy",
        )
    else:
        table.add_row("AC Power", _status_style("WARN"), "Unknown power state")

    # 4. llama-server
    llama = asyncio.run(poll_llama_server(target_llama))
    if llama["healthy"]:
        slots_str = (
            f"slots {llama['slots_free']}/{llama['slots_total']} free"
            if llama["slots_total"] is not None
            else "slots unknown"
        )
        models_str = ", ".join(llama["models"][:3]) if llama["models"] else "none listed"
        table.add_row("llama-server", _status_style("PASS"), f"{target_llama} · {slots_str} · models: {models_str}")
    else:
        table.add_row("llama-server", _status_style("WARN"), f"{target_llama} offline ({llama['error']})")

    # 5. SQLite WAL (shared resolve_db_path helper)
    from app.services.db import resolve_db_path
    db_url = cfg.database_url
    if "sqlite" in db_url:
        db_file = resolve_db_path(config)
        try:
            conn = sqlite3.connect(db_file)
            conn.execute("PRAGMA journal_mode=WAL;")
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            conn.close()
            lvl = "PASS" if str(mode).lower() == "wal" else "WARN"
            table.add_row("SQLite WAL", _status_style(lvl), f"{db_file} (journal_mode={mode})")
        except Exception as exc:
            table.add_row("SQLite WAL", _status_style("FAIL"), f"{db_file}: {exc}")
    else:
        table.add_row("Database", _status_style("PASS"), "Non-SQLite database configured")

    # 6. Optional Cloud Env Vars (names ONLY — never print values)
    env_status = get_backend_env_status(cfg)
    for env_name, present in env_status.items():
        table.add_row(
            f"Env: {env_name}",
            _status_style("PASS" if present else "WARN"),
            "configured (value hidden)" if present else "not set (optional cloud fallback disabled)",
        )

    console.print(table)


@app.command()
def probe(
    base_url: str = typer.Argument(..., help="Base URL of OpenAI-compatible or llama-server endpoint"),
    api_key_env: Optional[str] = typer.Option(None, "--api-key-env", help="Env var name containing Bearer token"),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="Explicit model ID to probe"),
    quick: bool = typer.Option(False, "--quick", help="Single pass only (skip cold/warm second pass)"),
    write_yaml: Optional[Path] = typer.Option(None, "--write-yaml", help="Write clean YAML config referencing env var name only"),
    timeout: float = typer.Option(15.0, "--timeout", help="HTTP timeout in seconds"),
):
    """Probe an endpoint for protocol, streaming, sequential/parallel tool calls, TTFT/TPOT, and rate limits."""
    result = asyncio.run(
        probe_endpoint(
            base_url=base_url,
            api_key_env=api_key_env,
            model=model,
            quick=quick,
            timeout_s=timeout,
        )
    )

    caps = result["capabilities"]
    lat = result["latency"]
    rl = result["rate_limits"]

    table = Table(title=f"InferenceOS Probe — {result['base_url']}", show_header=True)
    table.add_column("Property", style="bold")
    table.add_column("Result")

    table.add_row("Protocol", result["protocol"])
    table.add_row("Auth", _status_style("PASS") if result["auth_ok"] else _status_style("FAIL"))
    table.add_row("Probed Model", result["probed_model"])
    table.add_row("streaming", _status_style("PASS") if caps["streaming"] else _status_style("FAIL"))
    table.add_row(
        "tool_calling",
        f"{_status_style('PASS') if caps['tool_calling'] else _status_style('FAIL')} ({result['tool_details']['sequential']['detail']})",
    )
    table.add_row(
        "parallel_tool_calls",
        f"{_status_style('PASS') if caps['parallel_tool_calls'] else _status_style('FAIL')} ({result['tool_details']['parallel']['detail']})",
    )
    table.add_row("Cold TTFT / TPOT", f"{lat['cold_ttft_ms']} ms / {lat['cold_tpot_ms']} ms")
    if not quick:
        table.add_row("Warm TTFT / TPOT", f"{lat['warm_ttft_ms']} ms / {lat['warm_tpot_ms']} ms")
    table.add_row(
        "Rate Limits",
        f"req={rl['remaining_requests']}/{rl['limit_requests']} · tok={rl['remaining_tokens']}/{rl['limit_tokens']}",
    )
    table.add_row("Agent suitability", f"[bold]{result['agent_suitability']}[/bold]")

    console.print(table)
    if result["errors"]:
        console.print(f"[dim]Notes: {'; '.join(result['errors'])}[/dim]")

    snippet = render_yaml_snippet(result)
    if write_yaml:
        write_yaml.parent.mkdir(parents=True, exist_ok=True)
        write_yaml.write_text(snippet, encoding="utf-8")
        console.print(f"[green]Wrote YAML config snippet (no raw secrets) to {write_yaml}[/green]")
    else:
        console.print("\n[bold]Suggested YAML snippet (no secrets):[/bold]")
        console.print(snippet.rstrip())


@app.command()
def explain(
    trace_id: Optional[str] = typer.Argument(None, help="Trace ID to explain (defaults to most recent)"),
    gateway_url: Optional[str] = typer.Option(None, "--gateway", help="Gateway URL (default from config)"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to inferenceos.yaml"),
):
    """Explain latency and routing decisions for a trace using mutually exclusive stage timings."""
    import json as _json
    import httpx
    from app.services.db import migrate_traces_schema_sync, resolve_db_path
    from app.services.yaml_config import load_yaml_config
    from core.explainer import explain_trace

    cfg = load_yaml_config(config)
    base_url = (gateway_url or f"http://{cfg.host}:{cfg.port}").rstrip("/")
    api_key = (os.getenv("INFERENCEOS_API_KEY") or os.getenv("GATEWAY_API_KEY") or "").strip()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    result = None
    # 1. Try running gateway first
    try:
        with httpx.Client(timeout=2.0) as client:
            target_id = trace_id
            if not target_id:
                list_resp = client.get(f"{base_url}/api/v1/traces?limit=1", headers=headers)
                if list_resp.status_code == 200:
                    rows = (list_resp.json() or {}).get("traces") or []
                    if rows:
                        target_id = rows[0].get("trace_id")
            if target_id:
                exp_resp = client.get(f"{base_url}/api/v1/traces/{target_id}/explain", headers=headers)
                if exp_resp.status_code == 200:
                    result = exp_resp.json()
    except Exception:
        result = None

    # 2. Offline fallback directly to configured SQLite DB via shared resolve_db_path()
    if result is None:
        db_file = resolve_db_path(config)
        if not Path(db_file).is_file():
            console.print(f"[red]No trace DB found at {db_file}. Run inferenceos up first.[/red]")
            raise typer.Exit(code=1)
        migrate_traces_schema_sync(db_file)
        conn = sqlite3.connect(db_file)
        conn.row_factory = sqlite3.Row
        try:
            if trace_id:
                row = conn.execute("SELECT * FROM traces WHERE trace_id = ?", (trace_id,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM traces ORDER BY created_at DESC LIMIT 1").fetchone()
        finally:
            conn.close()
        if row is None:
            console.print("[yellow]No matching trace found.[/yellow]")
            raise typer.Exit(code=1)
        trace_dict = dict(row)
        try:
            trace_dict["rejections"] = _json.loads(trace_dict.get("rejections_json") or "[]")
        except Exception:
            trace_dict["rejections"] = []
        diagnosis = explain_trace(trace_dict)
        result = {
            "trace_id": trace_dict.get("trace_id"),
            "selected_backend": trace_dict.get("selected_backend"),
            "fallback_backend": trace_dict.get("fallback_backend"),
            "model_name": trace_dict.get("model_name") or trace_dict.get("selected_model"),
            "request_status": trace_dict.get("request_status") or trace_dict.get("status"),
            "cache_status": trace_dict.get("cache_status") or "unknown",
            "prompt_tokens": trace_dict.get("prompt_tokens"),
            "completion_tokens": trace_dict.get("completion_tokens"),
            **diagnosis,
        }

    stages = result["stages_ms"]
    cum_ttft = result["cumulative_metrics"].get("ttft_ms")
    ttft_str = f"{cum_ttft:.0f}ms" if cum_ttft is not None else "n/a"
    fallback_str = f" -> fallback={result['fallback_backend']}" if result.get("fallback_backend") else ""
    pt = result.get("prompt_tokens")
    ct = result.get("completion_tokens")
    tok_str = f"{pt if pt is not None else 'n/a'} prompt / {ct if ct is not None else 'n/a'} completion"

    console.print(
        f"[bold]Trace {str(result.get('trace_id', ''))[:12]}[/bold] · "
        f"{stages['request_total_ms']:.0f}ms total  (Cumulative TTFT: {ttft_str})"
    )
    console.print(
        f"Backend  : {result.get('selected_backend')}{fallback_str} · "
        f"model={result.get('model_name')} · status={result.get('request_status')} · cache={result.get('cache_status')}"
    )
    console.print(f"Tokens   : {tok_str}")
    console.print(
        f"Stages   : route {stages['route_ms']:.0f}ms | queue {stages['queue_wait_ms']:.0f}ms | "
        f"prefill {stages['prefill_ms']:.0f}ms | decode {stages['decode_ms']:.0f}ms"
    )
    console.print(f"Summary  : {result.get('summary')}")

    if result.get("observed_facts"):
        console.print(f"[dim]Facts    : {', '.join(result['observed_facts'])}[/dim]")

    bottlenecks = result.get("bottlenecks") or []
    if bottlenecks:
        console.print("\n[bold]Bottlenecks (evidence-based):[/bold]")
        for b in bottlenecks:
            conf = str(b.get("confidence", "low")).upper()
            color = "red" if conf == "HIGH" else ("yellow" if conf == "MEDIUM" else "cyan")
            console.print(f"  [{color}][{conf}][/{color}] {b.get('cause')}")
            console.print(f"         evidence: {', '.join(b.get('evidence') or [])}")
            console.print(f"         action  : {b.get('recommendation')}")
    else:
        console.print("\n[green]No bottlenecks detected (healthy fast path).[/green]")


@app.command()
def up(
    host: Optional[str] = typer.Option(None, "--host", help="Bind host (default from config or 127.0.0.1)"),
    port: Optional[int] = typer.Option(None, "--port", help="Bind port (default from config or 8787)"),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to inferenceos.yaml"),
    reload: bool = typer.Option(False, "--reload", help="Enable auto-reload for development"),
):
    """Start the local InferenceOS FastAPI gateway."""
    import uvicorn
    from app.services.yaml_config import load_yaml_config

    if config:
        os.environ["CONFIG_PATH"] = config
    cfg = load_yaml_config(config)
    bind_host = host or cfg.host
    bind_port = port or cfg.port
    console.print(
        f"[bold green]InferenceOS v0.1.0[/bold green] starting at "
        f"[cyan]http://{bind_host}:{bind_port}[/cyan] (OpenAI base: /v1)"
    )
    uvicorn.run("app.main:app", host=bind_host, port=bind_port, reload=reload)


if __name__ == "__main__":
    app()
