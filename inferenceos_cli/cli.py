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

    # 5. SQLite WAL
    db_url = cfg.database_url
    if "sqlite" in db_url:
        db_file = db_url.split("///", 1)[-1]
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
