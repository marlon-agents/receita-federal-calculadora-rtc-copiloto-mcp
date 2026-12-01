"""API HTTP FastAPI + Interface Web Interativa — RFB RTC MCP Copilot.

Endpoints:
- GET  /                   : Chat & Testador HTML interativo (zero dependências externas)
- GET  /health             : Saúde do serviço, modo RFB, provedor LLM ativo e contagens MCP
- GET  /tools              : Metadados das 10 ferramentas MCP, 3 recursos e 2 prompts
- POST /chat               : Copiloto Fiscal PT-BR Zero-Alucinação com rastreio de tool calls
- POST /tools/{tool_name}  : Execução direta de qualquer uma das 10 ferramentas MCP
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from rfb_mcp_copilot import __version__
from rfb_mcp_copilot.config import Settings, get_settings
from rfb_mcp_copilot.copilot_agent import CopilotResponse, FiscalCopilotAgent
from rfb_mcp_copilot.server import (
    create_mcp_server,
    execute_registered_tool,
    list_registered_tools_metadata,
)


class ChatRequest(BaseModel):
    """Requisição de chat em linguagem natural ao Copiloto Fiscal."""

    message: str = Field(..., min_length=1, description="Pergunta fiscal em português.")
    context: dict[str, Any] = Field(
        default_factory=dict,
        description="Contexto opcional (ex.: {'uf': 'SP', 'municipio': '3550308'}).",
    )
    provider: Literal["auto", "deterministic", "gemini", "openai"] = Field(
        default="auto",
        description="Provedor desejado: auto, deterministic, gemini ou openai.",
    )


_TESTER_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>RFB RTC MCP Copilot — Copiloto Fiscal Zero-Alucinação</title>
  <style>
    :root {
      --bg: #0b1120;
      --panel: #111827;
      --panel-2: #1e293b;
      --border: #273549;
      --text: #e2e8f0;
      --muted: #94a3b8;
      --accent: #10b981;
      --accent-2: #38bdf8;
      --warn: #f59e0b;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      flex-direction: column;
    }
    header {
      background: var(--panel);
      border-bottom: 1px solid var(--border);
      padding: 16px 24px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
    }
    .brand { display: flex; flex-direction: column; gap: 2px; }
    .brand h1 { margin: 0; font-size: 18px; letter-spacing: -0.01em; }
    .brand span { font-size: 12px; color: var(--muted); }
    .badges { display: flex; gap: 8px; align-items: center; }
    .badge {
      font-size: 12px;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(16, 185, 129, 0.14);
      color: var(--accent);
      border: 1px solid rgba(16, 185, 129, 0.35);
      font-weight: 600;
    }
    .badge.blue {
      background: rgba(56, 189, 248, 0.14);
      color: var(--accent-2);
      border-color: rgba(56, 189, 248, 0.35);
    }
    main {
      flex: 1;
      display: grid;
      grid-template-columns: 1.5fr 1fr;
      gap: 16px;
      padding: 16px 24px;
      max-width: 1440px;
      width: 100%;
      margin: 0 auto;
    }
    @media (max-width: 960px) { main { grid-template-columns: 1fr; } }
    .card {
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }
    .card-header {
      padding: 12px 16px;
      border-bottom: 1px solid var(--border);
      font-weight: 600;
      font-size: 14px;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }
    .chips {
      padding: 10px 16px;
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      border-bottom: 1px solid var(--border);
      background: rgba(30, 41, 59, 0.35);
    }
    .chip {
      background: var(--panel-2);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 5px 12px;
      font-size: 12px;
      cursor: pointer;
      transition: border-color 0.15s;
    }
    .chip:hover { border-color: var(--accent); color: #fff; }
    #messages {
      flex: 1;
      padding: 16px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 14px;
      min-height: 400px;
      max-height: 62vh;
    }
    .msg {
      padding: 12px 14px;
      border-radius: 10px;
      font-size: 14px;
      line-height: 1.55;
      white-space: pre-wrap;
      word-break: break-word;
    }
    .msg.user {
      align-self: flex-end;
      background: #1d4ed8;
      color: #fff;
      max-width: 82%;
    }
    .msg.bot {
      align-self: flex-start;
      background: var(--panel-2);
      border: 1px solid var(--border);
      max-width: 96%;
    }
    .meta {
      margin-top: 8px;
      font-size: 11px;
      color: var(--muted);
      border-top: 1px solid var(--border);
      padding-top: 6px;
    }
    form {
      display: flex;
      gap: 8px;
      padding: 12px 16px;
      border-top: 1px solid var(--border);
      background: var(--panel);
    }
    input[type="text"] {
      flex: 1;
      background: var(--bg);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 10px 12px;
      font-size: 14px;
      outline: none;
    }
    input[type="text"]:focus { border-color: var(--accent-2); }
    button.send {
      background: var(--accent);
      color: #052e16;
      border: none;
      border-radius: 8px;
      padding: 10px 18px;
      font-weight: 700;
      cursor: pointer;
    }
    button.send:disabled { opacity: 0.5; cursor: wait; }
    pre {
      margin: 0;
      padding: 14px;
      font-size: 12px;
      line-height: 1.45;
      overflow: auto;
      max-height: 68vh;
      color: #cbd5e1;
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }
    .tool-list {
      padding: 10px 16px;
      border-bottom: 1px solid var(--border);
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }
    .tool-pill {
      font-size: 11px;
      padding: 3px 8px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.12);
      color: var(--accent-2);
      font-family: ui-monospace, monospace;
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <h1>RFB RTC MCP Copilot — Copiloto Fiscal Zero-Alucinação</h1>
      <span>LC 214/2025 &amp; NT 2026.005 | 10 Ferramentas MCP Determinísticas</span>
    </div>
    <div class="badges">
      <span class="badge" id="engineBadge">Motor: carregando...</span>
      <span class="badge blue" id="providerBadge">IA: carregando...</span>
    </div>
  </header>

  <main>
    <section class="card">
      <div class="card-header">
        <span>Chat Fiscal Interativo (PT-BR)</span>
        <span style="font-size:12px;color:var(--muted)">100% ancorado em ferramentas MCP</span>
      </div>
      <div class="chips">
        <button class="chip" onclick="sendPreset('Explique o erro REG-011')">Erro REG-011</button>
        <button class="chip" onclick="sendPreset('Como corrigir o erro VSN-035 de sublimite?')">Erro VSN-035</button>
        <button class="chip" onclick="sendPreset('Calcule CBS, IBS e Imposto Seletivo em 2027 para cerveja NCM 22030000 no valor de R$ 10.000 em SP')">Cerveja + IS 2027</button>
        <button class="chip" onclick="sendPreset('Compare Regime Geral vs Simples Nacional para empresa de SaaS faturando R$ 100 mil por mês com Fator R de 30% em 2027')">Comparar SaaS</button>
        <button class="chip" onclick="sendPreset('Calcule a base unificada em 2027 para vProd=1000, vPIS=16.50, vCOFINS=76, vICMS=180, vIS=120')">Base Unificada 2027</button>
        <button class="chip" onclick="sendPreset('Gere e valide o XML IBSCBS para serviço de educação R$ 5.000 em 2027')">XML Educação</button>
        <button class="chip" onclick="sendPreset('Gere o DANFSe PDF com canhoto')">DANFSe PDF</button>
      </div>
      <div id="messages">
        <div class="msg bot">Olá! Sou o Copiloto Fiscal RFB RTC. Toda resposta executa ferramentas determinísticas da LC 214/2025 e NT 2026.005. Escolha um exemplo acima ou faça sua pergunta.</div>
      </div>
      <form id="chatForm">
        <input id="promptInput" type="text" placeholder="Ex.: Calcule IBS/CBS 2027 para serviço de saúde R$ 20.000 em MG..." autocomplete="off" />
        <button class="send" id="sendBtn" type="submit">Enviar</button>
      </form>
    </section>

    <section class="card">
      <div class="card-header">
        <span>Auditoria MCP (Tool Calls &amp; JSON)</span>
        <a href="/docs" target="_blank" style="color:var(--accent-2);font-size:12px;text-decoration:none">OpenAPI /docs</a>
      </div>
      <div class="tool-list" id="toolPills"></div>
      <pre id="jsonInspector">Aguardando primeira chamada MCP...</pre>
    </section>
  </main>

  <script>
    async function loadHealthAndTools() {
      try {
        const [h, t] = await Promise.all([
          fetch('/health').then(r => r.json()),
          fetch('/tools').then(r => r.json())
        ]);
        document.getElementById('engineBadge').textContent = 'RFB_MODE: ' + h.rfb_mode;
        document.getElementById('providerBadge').textContent = 'Provedor: ' + h.active_llm_provider;
        const container = document.getElementById('toolPills');
        container.innerHTML = '';
        (t.tools || []).forEach(tool => {
          const span = document.createElement('span');
          span.className = 'tool-pill';
          span.textContent = tool.name;
          container.appendChild(span);
        });
      } catch (err) {
        document.getElementById('engineBadge').textContent = 'Erro ao conectar';
      }
    }

    function appendMessage(text, role, meta) {
      const box = document.getElementById('messages');
      const div = document.createElement('div');
      div.className = 'msg ' + role;
      div.textContent = text;
      if (meta) {
        const m = document.createElement('div');
        m.className = 'meta';
        m.textContent = meta;
        div.appendChild(m);
      }
      box.appendChild(div);
      box.scrollTop = box.scrollHeight;
    }

    async function sendMessage(text) {
      if (!text.trim()) return;
      const btn = document.getElementById('sendBtn');
      const input = document.getElementById('promptInput');
      appendMessage(text, 'user');
      input.value = '';
      btn.disabled = true;
      try {
        const res = await fetch('/chat', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: text })
        });
        const data = await res.json();
        const toolsUsed = (data.tool_calls || []).map(c => c.tool).join(', ') || 'nenhuma';
        appendMessage(
          data.answer || JSON.stringify(data),
          'bot',
          `Intent: ${data.intent} | Provedor: ${data.provider} | Motor: ${data.engine_mode} | Tools: ${toolsUsed}`
        );
        const clone = Object.assign({}, data);
        if (clone.data && clone.data.pdfBase64) {
          clone.data = Object.assign({}, clone.data, { pdfBase64: `[BASE64 ${clone.data.pdfBase64.length} chars]` });
        }
        document.getElementById('jsonInspector').textContent = JSON.stringify(clone, null, 2);
      } catch (err) {
        appendMessage('Erro ao chamar /chat: ' + err, 'bot');
      } finally {
        btn.disabled = false;
        input.focus();
      }
    }

    function sendPreset(text) { sendMessage(text); }

    document.getElementById('chatForm').addEventListener('submit', function(e) {
      e.preventDefault();
      sendMessage(document.getElementById('promptInput').value);
    });

    loadHealthAndTools();
  </script>
</body>
</html>
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Cria a aplicação FastAPI do RFB RTC MCP Copilot."""
    cfg = settings or get_settings()
    mcp_server = create_mcp_server(settings=cfg)
    agent = FiscalCopilotAgent(settings=cfg)
    agent.server = mcp_server

    app = FastAPI(
        title="RFB RTC MCP Copilot API",
        version=__version__,
        description=(
            "API HTTP e Copiloto Fiscal de IA Zero-Alucinação para a Reforma Tributária Brasileira "
            "(LC 214/2025 e NT 2026.005), apoiada por 10 ferramentas MCP determinísticas."
        ),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/", response_class=HTMLResponse, tags=["UI"])
    async def web_chat_tester() -> HTMLResponse:
        """Interface web interativa integrada para testar o Copiloto e inspecionar chamadas MCP."""
        return HTMLResponse(content=_TESTER_HTML)

    @app.get("/health", tags=["Sistema"])
    async def health() -> dict[str, Any]:
        """Retorna status operacional, modo do motor RFB e contagens de recursos MCP."""
        tools = await mcp_server.list_tools()
        resources = await mcp_server.list_resources()
        prompts = await mcp_server.list_prompts()
        return {
            "status": "ok",
            "service": "rfb-rtc-mcp-copilot",
            "version": __version__,
            "rfb_mode": cfg.rfb_mode,
            "active_llm_provider": cfg.active_llm_provider,
            "mcp": {
                "tools": len(tools),
                "resources": len(resources),
                "prompts": len(prompts),
            },
            "upstreams": {
                "regime_regular": cfg.rfb_regime_regular_url,
                "simples_nacional": cfg.rfb_simples_nacional_url,
                "danfse": cfg.rfb_danfse_url,
                "gateway": cfg.rfb_gateway_url,
            },
        }

    @app.get("/tools", tags=["MCP"])
    async def list_tools() -> dict[str, Any]:
        """Lista todas as 10 ferramentas MCP registradas, além dos 3 recursos e 2 prompts."""
        tools = await list_registered_tools_metadata(mcp_server)
        resources = await mcp_server.list_resources()
        prompts = await mcp_server.list_prompts()
        return {
            "total_tools": len(tools),
            "tools": tools,
            "resources": [
                {
                    "uri": str(r.uri),
                    "name": r.name,
                    "description": r.description,
                    "mimeType": r.mimeType,
                }
                for r in resources
            ],
            "prompts": [
                {
                    "name": p.name,
                    "description": p.description,
                    "arguments": [a.model_dump() for a in (p.arguments or [])],
                }
                for p in prompts
            ],
        }

    @app.post("/chat", response_model=CopilotResponse, tags=["Copiloto"])
    async def chat(request: ChatRequest, response: Response) -> CopilotResponse:
        """Envia pergunta em português ao Copiloto Fiscal Zero-Alucinação."""
        result = await agent.ask(
            request.message,
            context=request.context,
            provider=request.provider,
        )
        response.headers["X-RFB-Engine-Mode"] = result.engine_mode
        return result

    @app.post("/tools/{tool_name}", tags=["MCP"])
    async def call_tool_http(
        tool_name: str,
        payload: dict[str, Any] | None = None,
        response: Response = None,  # type: ignore[assignment]
    ) -> dict[str, Any]:
        """Executa diretamente uma das 10 ferramentas MCP passando os argumentos em JSON."""
        try:
            result = await execute_registered_tool(tool_name, payload or {}, server=mcp_server)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        if response is not None and isinstance(result, dict):
            response.headers["X-RFB-Engine-Mode"] = str(result.get("engine_mode", "sandbox"))
        return result

    return app


app = create_app()
