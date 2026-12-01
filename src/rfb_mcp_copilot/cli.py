"""CLI interativa (Typer + Rich) — RFB RTC MCP Copilot.

Comandos:
- rfb-copilot mcp-serve  : Inicia o servidor FastMCP (stdio, streamable-http ou sse)
- rfb-copilot ask "..."  : Pergunta em PT-BR ao Copiloto Fiscal Zero-Alucinação
- rfb-copilot tools      : Lista as 10 ferramentas MCP, 3 recursos e 2 prompts
- rfb-copilot serve-api  : Inicia o servidor FastAPI com chat HTML integrado
"""

from __future__ import annotations

import asyncio
import json
from typing import Literal, Optional

import typer
import uvicorn
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from rfb_mcp_copilot import __version__
from rfb_mcp_copilot.config import Settings, get_settings
from rfb_mcp_copilot.copilot_agent import FiscalCopilotAgent
from rfb_mcp_copilot.server import (
    create_mcp_server,
    list_registered_tools_metadata,
    run_mcp_server,
)

app = typer.Typer(
    name="rfb-copilot",
    help="RFB RTC MCP Copilot — Servidor MCP e Copiloto Fiscal Zero-Alucinação (LC 214/2025 & NT 2026.005).",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()


@app.command("mcp-serve")
def mcp_serve(
    transport: Literal["stdio", "streamable-http", "sse"] = typer.Option(
        "stdio",
        "--transport",
        "-t",
        help="Transporte MCP: stdio (padrão Antigravity/Claude/Cursor), streamable-http ou sse.",
    ),
    host: str = typer.Option("0.0.0.0", "--host", help="Host de escuta para streamable-http/sse."),
    port: int = typer.Option(8011, "--port", "-p", help="Porta HTTP para streamable-http/sse."),
) -> None:
    """Inicia o servidor oficial FastMCP do RFB RTC MCP Copilot."""
    if transport != "stdio":
        console.print(
            Panel(
                f"Servidor FastMCP iniciando em [bold green]{transport}[/bold green] "
                f"em [cyan]http://{host}:{port}[/cyan]",
                title=f"rfb-rtc-mcp-copilot v{__version__}",
            )
        )
    run_mcp_server(transport=transport, host=host, port=port)


@app.command("ask")
def ask(
    pergunta: str = typer.Argument(..., help="Pergunta fiscal em português (PT-BR)."),
    as_json: bool = typer.Option(False, "--json", help="Imprime a saída completa em JSON."),
    mode: Optional[Literal["auto", "live", "sandbox"]] = typer.Option(
        None,
        "--mode",
        "-m",
        help="Sobrescreve RFB_MODE (auto, live ou sandbox).",
    ),
    provider: Literal["auto", "deterministic", "gemini", "openai"] = typer.Option(
        "auto",
        "--provider",
        help="Provedor de raciocínio: auto, deterministic, gemini ou openai.",
    ),
) -> None:
    """Consulta o Copiloto Fiscal Zero-Alucinação em linguagem natural PT-BR."""
    base_cfg = get_settings()
    cfg = Settings(
        **{
            **base_cfg.model_dump(by_alias=True),
            **({"RFB_MODE": mode} if mode is not None else {}),
        }
    )
    agent = FiscalCopilotAgent(settings=cfg)
    result = asyncio.run(agent.ask(pergunta, provider=provider))

    if as_json:
        typer.echo(json.dumps(result.model_dump(), ensure_ascii=False, indent=2))
        return

    tools_used = ", ".join(tc.tool for tc in result.tool_calls) or "nenhuma"
    console.print(
        Panel(
            Markdown(result.answer),
            title=f"[bold green]RFB RTC Copiloto Fiscal[/bold green] ({result.intent})",
            subtitle=f"Provedor: {result.provider} | Motor: {result.engine_mode} | Tools: {tools_used}",
            border_style="cyan",
        )
    )


@app.command("tools")
def tools(
    as_json: bool = typer.Option(False, "--json", help="Exibe ferramentas, recursos e prompts em JSON."),
) -> None:
    """Lista todas as 10 ferramentas MCP, 3 recursos e 2 prompts registrados."""
    srv = create_mcp_server()

    async def _collect() -> tuple[list[dict], list, list]:
        t = await list_registered_tools_metadata(srv)
        r = await srv.list_resources()
        p = await srv.list_prompts()
        return t, r, p

    tool_list, resource_list, prompt_list = asyncio.run(_collect())

    if as_json:
        payload = {
            "tools": tool_list,
            "resources": [
                {"uri": str(r.uri), "name": r.name, "description": r.description}
                for r in resource_list
            ],
            "prompts": [
                {"name": p.name, "description": p.description}
                for p in prompt_list
            ],
        }
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    t_table = Table(title=f"Ferramentas MCP Determinísticas ({len(tool_list)})", show_lines=True)
    t_table.add_column("#", style="dim", width=3)
    t_table.add_column("Ferramenta", style="bold cyan", no_wrap=True)
    t_table.add_column("Descrição", style="white")
    for idx, item in enumerate(tool_list, start=1):
        first_line = (item["description"] or "").splitlines()[0]
        t_table.add_row(str(idx), item["name"], first_line)
    console.print(t_table)

    r_table = Table(title=f"Recursos MCP ({len(resource_list)})")
    r_table.add_column("URI", style="bold green", no_wrap=True)
    r_table.add_column("Nome", style="white")
    for res in resource_list:
        r_table.add_row(str(res.uri), res.name or "")
    console.print(r_table)

    p_table = Table(title=f"Prompts MCP ({len(prompt_list)})")
    p_table.add_column("Prompt", style="bold magenta", no_wrap=True)
    p_table.add_column("Descrição", style="white")
    for pr in prompt_list:
        p_table.add_row(pr.name, pr.description or "")
    console.print(p_table)


@app.command("serve-api")
def serve_api(
    host: str = typer.Option("0.0.0.0", "--host", help="Host de escuta do servidor FastAPI."),
    port: int = typer.Option(8010, "--port", "-p", help="Porta HTTP do servidor FastAPI."),
    reload: bool = typer.Option(False, "--reload", help="Ativa hot-reload para desenvolvimento."),
) -> None:
    """Inicia a API FastAPI e o Chat Web interativo em http://<host>:<port>."""
    console.print(
        Panel(
            f"API FastAPI + Chat HTML iniciando em [bold cyan]http://{host}:{port}[/bold cyan]\n"
            f"Documentação OpenAPI: [green]http://{host}:{port}/docs[/green]",
            title=f"rfb-rtc-mcp-copilot v{__version__}",
        )
    )
    uvicorn.run("rfb_mcp_copilot.api:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
