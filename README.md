# Receita Federal — Calculadora RTC: Copiloto Fiscal de IA e Servidor MCP

[![Página Web (GitHub Pages)](https://img.shields.io/badge/P%C3%A1gina%20Web-GitHub%20Pages-10b981?style=for-the-badge)](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-copiloto-mcp/)
[![Compatível com Receita Federal](https://img.shields.io/badge/Receita%20Federal-LC%20214%2F2025%20%26%20NT%202026.005-0ea5e9?style=for-the-badge)](https://github.com/ReceitaFederal)
[![Testes Automatizados](https://img.shields.io/badge/Testes-20%2F20%20Aprovados-22c55e?style=for-the-badge)](.github/workflows/ci.yml)
[![Licença MIT](https://img.shields.io/badge/Licen%C3%A7a-MIT-f59e0b?style=for-the-badge)](LICENSE)

## Prévia

[![Prévia da landing page](docs/2-landing.png)](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-copiloto-mcp/)

> **Projeto open source independente (MIT), sem vínculo com a Receita Federal.** Usa as calculadoras abertas da Receita e não substitui consultoria tributária.

> **Página Web (GitHub Pages):** [https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-copiloto-mcp/](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-copiloto-mcp/)

**Servidor Model Context Protocol (MCP) e Copiloto Fiscal de IA Zero-Alucinação** para a **Reforma Tributária Brasileira (LC 214/2025 e NT 2026.005)** — abrangendo **CBS, IBS, Imposto Seletivo (IS), Simples Nacional, Base Unificada 2026–2033, XML NF-e/NFC-e/NFS-e e emissão de DANFSe PDF** — integrado aos contratos oficiais dos 3 repositórios abertos da **Calculadora RTC da Receita Federal do Brasil**:

1. [`ReceitaFederal/calculadora-rtc-regime-regular`](https://github.com/ReceitaFederal) (`http://localhost:8080/api/calculadora`) — CBS, IBS UF/Municipal, Imposto Seletivo, `memoriaCalculo` e XML `<IBSCBS>`/`<IS>`
2. [`ReceitaFederal/calculadora-rtc-simples-nacional`](https://github.com/ReceitaFederal) (`http://localhost:8082/api`) — Observabilidade (Assistido & Não-Assistido `tpDoc=91`), Fator R, Sublimite e diagnósticos `VSN-001`..`VSN-040`
3. [`ReceitaFederal/calculadora-rtc-gerador-danfse`](https://github.com/ReceitaFederal) (`http://localhost:8081`) — Emissão de DANFSe em PDF real (`%PDF-`) a partir de XML NFS-e

Suporta também roteamento opcional via **API Gateway Unificada** (`RFB_GATEWAY_URL`) e modo híbrido **`RFB_MODE=auto|live|sandbox`**: funciona **100% offline** em modo determinístico local ou conectado em tempo real às APIs oficiais da Receita Federal.

---

## Ecossistema Completo — Suíte Receita Federal (4 Repositórios)

| Projeto | Finalidade | Repositório GitHub | Página Web (GitHub Pages) |
|---|---|---|---|
| **API Gateway e SDK (Python/TS)** | Gateway FastAPI unificado, SDK Python/TypeScript e CLI para orquestrar as 3 APIs da Receita Federal | [`receita-federal-calculadora-rtc-api-sdk`](https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-api-sdk) | [Acessar Página Web](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-api-sdk/) |
| **Copiloto Fiscal e Servidor MCP** *(este repositório)* | Servidor FastMCP com 10 ferramentas determinísticas, 3 recursos, 2 prompts, Copiloto PT-BR Zero-Alucinação, API FastAPI e CLI | [`receita-federal-calculadora-rtc-copiloto-mcp`](https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-copiloto-mcp) | [Acessar Página Web](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-copiloto-mcp/) |
| **Auditor Fiscal em Lote (2026–2033)** | Auditoria em lote de XML NF-e/NFC-e/NFS-e, ZIP, CSV e Excel com simulador da transição 2026–2033 e relatórios PDF/XLSX | [`receita-federal-calculadora-rtc-auditor-lote`](https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-auditor-lote) | [Acessar Página Web](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-auditor-lote/) |
| **Simulador Web Full-Stack** | Interface React + FastAPI com 5 módulos visuais: Comparador de Regimes, Base Unificada, Dados Abertos, Estúdio XML e Emissor DANFSe PDF | [`receita-federal-calculadora-rtc-simulador-web`](https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-simulador-web) | [Acessar Página Web](https://marlonferreira1800-hue.github.io/receita-federal-calculadora-rtc-simulador-web/) |

Repositórios oficiais de origem: [**github.com/ReceitaFederal**](https://github.com/ReceitaFederal).

---

## Arquitetura

```mermaid
flowchart LR
    Clients["Clientes MCP<br/>(Antigravity, Claude Desktop, Cursor)"] -->|stdio / streamable-http / sse| MCP["Servidor FastMCP<br/>10 Ferramentas | 3 Recursos | 2 Prompts"]
    Web["Chat Web HTML / API REST<br/>(FastAPI :8010)"] --> Agent["Agente Copiloto Fiscal<br/>(Gemini / OpenAI / Roteador PT-BR)"]
    CLI["CLI Typer + Rich<br/>(rfb-copilot)"] --> Agent
    CLI --> MCP
    Agent --> MCP
    MCP --> Adapter["Adaptador Híbrido RFB<br/>(RFB_MODE=auto | live | sandbox)"]
    Adapter -->|live / auto| RFB["APIs Oficiais RFB ou RFB_GATEWAY_URL<br/>(:8080 / :8082 / :8081)"]
    Adapter -->|sandbox / fallback| KB["Motor Determinístico LC 214/2025<br/>+ Base Legal (REG-001..020 / VSN-001..040)"]
```

### Por que Zero-Alucinação?
Modelos de linguagem puros erram facilmente regras da Reforma Tributária (como a inclusão do `vIS` na base de IBS/CBS pelo art. 12 §1º IV da LC 214/2025, a extinção de PIS/COFINS na base unificada em 2027, o limiar de 28% do Fator R ou o impedimento de sublimite `VSN-035` acima de R$ 3,6 milhões).

Neste projeto, **nenhum cálculo ou diagnóstico é estimado pelo modelo de linguagem**:
- Todas as operações passam pelas **10 ferramentas determinísticas** com aritmética decimal exata (`ROUND_HALF_UP`).
- Sem nenhuma chave de API (`GEMINI_API_KEY` / `OPENAI_API_KEY`), o **Roteador Determinístico PT-BR** extrai códigos de erro (`REG-*`/`VSN-*`), NCM/NBS, valores em reais, UF/município, ano e Fator R, invoca a ferramenta real e devolve os valores exatos com citação legal.
- Quando `GEMINI_API_KEY` ou `OPENAI_API_KEY` está configurada, o agente usa **chamada de ferramentas nativa** sobre as mesmas 10 ferramentas MCP, com fallback automático para o roteador determinístico.

---

## Catálogo MCP Completo

### 10 Ferramentas Determinísticas

| # | Ferramenta | Descrição |
|---:|---|---|
| 1 | `calcular_regime_geral` | Calcula CBS, IBS UF, IBS Mun, Imposto Seletivo (com `vIS` na base IBS/CBS), reduções `cClassTrib` (`200003` -100%, `200028` -60%, `200038` -30%), `memoriaCalculo` e validações `REG-001`..`REG-020` (incl. `REG-011`). |
| 2 | `calcular_simples_nacional` | Calcula Simples Nacional nos modos **assistido** e **não-assistido** (`tpDoc=91`), Anexos I–V, Fator R (28%), sublimite R$ 3,6M (`VSN-035`), opção híbrida IBS/CBS por fora do DAS (art. 41 LC 214/2025) e diagnósticos `VSN-001`..`VSN-040`. |
| 3 | `comparar_regimes_tributarios` | Compara lado a lado **Regime Geral (não-cumulativo)**, **Simples DAS Integral** e **Simples Híbrido** considerando créditos de insumos, Fator R e competitividade de crédito transferível B2B. |
| 4 | `calcular_base_unificada` | Apura `baseRG`, `baseIS` e `baseSN` com vigência 2026–2033: 2026 deduz PIS/COFINS/ICMS/FCP/ISS; 2027–2032 ignora PIS/COFINS com avisos; 2033+ ignora ICMS/FCP/ISS. |
| 5 | `consultar_ncm_nbs` | Consulta enquadramento LC 214/2025 (CST, `cClassTrib`, redução %, IS, Anexo Simples e Fator R) por código NCM/NBS ou termo. |
| 6 | `consultar_aliquotas_referencia` | Consulta alíquotas de referência CBS, IBS UF (27 UFs) e IBS Municipal (IBGE) para qualquer ano de 2026 a 2033. |
| 7 | `consultar_atividades_simples` | Consulta catálogo oficial de atividades `01`..`14` e todas as 6 faixas de RBT12 dos Anexos I a V. |
| 8 | `explicar_erro_fiscal` | Diagnóstico e passo a passo de remediação para todos os 60 códigos oficiais: `REG-001`..`REG-020` e `VSN-001`..`VSN-040`. |
| 9 | `gerar_validar_xml_tributario` | Gera e valida grupos XML `<IBSCBS>` e `<IS>` (ou notas completas NF-e/NFC-e/NFS-e) via `lxml`, apontando linha/coluna de erros sintáticos e incoerências fiscais. |
| 10 | `gerar_danfse_pdf` | Gera DANFSe em PDF real (`%PDF-`) via `fpdf2` a partir de XML NFS-e, com suporte a situação (`stc=0|1|2`, marca d'água) e `canhoto` destacável. |

### 3 Recursos Oficiais

| URI | Conteúdo |
|---|---|
| `rfb://lc214/transicao` | Cronograma completo de transição LC 214/2025 (2026–2033) em JSON |
| `rfb://erros/catalogo` | Catálogo integral de 60 erros oficiais (`REG-001`..`REG-020` e `VSN-001`..`VSN-040`) |
| `rfb://cclasstrib/tabela` | Tabela oficial de CSTs e `cClassTrib` IBS/CBS com percentuais de redução |

### 2 Roteiros Especializados (Prompts MCP)

| Roteiro | Objetivo |
|---|---|
| `auditar_operacao_fiscal` | Protocolo passo a passo de auditoria fiscal (NCM/NBS -> Base Unificada -> Regime Geral -> Erros -> XML) |
| `planejamento_regime_tributario` | Roteiro executivo comparando Regime Geral, Simples Integral e Simples Híbrido (art. 41 LC 214/2025) |

---

## Instalação Rápida (`uv`)

Requisitos: Python 3.10+ e [`uv`](https://docs.astral.sh/uv/).

```bash
# 1. Clonar e instalar em modo editável com dependências de desenvolvimento
git clone https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-copiloto-mcp.git
cd receita-federal-calculadora-rtc-copiloto-mcp

uv venv .venv
uv pip install --python .venv/Scripts/python.exe -e ".[dev]"   # Windows PowerShell
# ou no Linux/macOS:
# uv pip install --python .venv/bin/python -e ".[dev]"

# 2. Copiar variáveis de ambiente (opcional — funciona de imediato em RFB_MODE=auto)
cp .env.example .env

# 3. Executar suíte completa de testes (20 testes) e linter
.venv/Scripts/pytest -v
.venv/Scripts/ruff check src tests
```

---

## Uso pela CLI (`rfb-copilot`)

```bash
# Listar as 10 ferramentas MCP, 3 recursos e 2 roteiros
rfb-copilot tools

# Perguntar ao Copiloto Fiscal Zero-Alucinação em português (sem precisar de chave de API)
rfb-copilot ask "Explique o erro REG-011"
rfb-copilot ask "Como corrigir o erro VSN-035?"
rfb-copilot ask "Calcule CBS, IBS e Imposto Seletivo em 2027 para cerveja NCM 22030000 no valor de R$ 10.000 em SP"
rfb-copilot ask "Compare Regime Geral vs Simples Nacional para empresa de SaaS faturando R$ 100 mil/mês com Fator R de 30% em 2027"
rfb-copilot ask "Calcule a base unificada em 2027 para vProd=1000, vPIS=16.50, vCOFINS=76, vICMS=180, vIS=120" --json

# Iniciar servidor MCP (stdio para clientes locais ou streamable-http / sse)
rfb-copilot mcp-serve --transport stdio
rfb-copilot mcp-serve --transport streamable-http --port 8011

# Iniciar API FastAPI + Interface Chat Web interativa (http://localhost:8010)
rfb-copilot serve-api --port 8010
```

---

## Integração com Clientes MCP

Arquivos prontos para copiar em [`examples/`](examples/):

- **Google Antigravity**: [`examples/mcp_config.antigravity.json`](examples/mcp_config.antigravity.json)
- **Claude Desktop**: [`examples/mcp_config.claude_desktop.json`](examples/mcp_config.claude_desktop.json)
- **Cursor IDE**: [`examples/mcp_config.cursor.json`](examples/mcp_config.cursor.json)

Exemplo para **Antigravity / Claude Desktop / Cursor** (`stdio`):

```json
{
  "mcpServers": {
    "rfb-rtc-mcp-copilot": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/caminho/para/receita-federal-calculadora-rtc-copiloto-mcp",
        "rfb-copilot",
        "mcp-serve",
        "--transport",
        "stdio"
      ],
      "env": {
        "RFB_MODE": "auto"
      }
    }
  }
}
```

---

## API FastAPI e Interface Web Integrada

Ao executar `rfb-copilot serve-api --port 8010`, ficam disponíveis:

| Método | Rota | Função |
|---|---|---|
| `GET` | `/` | Interface Chat Web HTML interativa em PT-BR com presets rápidos e inspetor JSON/MCP |
| `GET` | `/health` | Status do serviço, `rfb_mode`, provedor de IA ativo e contagens MCP |
| `GET` | `/tools` | Catálogo completo das 10 ferramentas, 3 recursos e 2 roteiros |
| `POST` | `/chat` | Chat em linguagem natural PT-BR (`{"message": "..."}`) com rastreio de ferramentas executadas |
| `POST` | `/tools/{tool_name}` | Execução direta de qualquer uma das 10 ferramentas MCP via JSON |
| `GET` | `/docs` | Documentação interativa OpenAPI / Swagger |

Exemplo de chamada REST:

```bash
curl -X POST http://localhost:8010/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "Explique o erro REG-011"}'
```

---

## Docker e Docker Compose

### Apenas o Copiloto MCP (modo híbrido/sandbox imediato)

```bash
docker compose up -d --build
# API + Chat Web: http://localhost:8010
# Servidor MCP Streamable HTTP: http://localhost:8011/mcp
```

### Com os 3 Serviços Oficiais da Receita Federal (`--profile rfb-official`)

```bash
docker compose --profile rfb-official up -d --build
```

---

## Variáveis de Ambiente

| Variável | Padrão | Descrição |
|---|---|---|
| `RFB_MODE` | `auto` | `auto` (tenta live e faz fallback para sandbox), `live` ou `sandbox` |
| `RFB_REGIME_REGULAR_URL` | `http://localhost:8080/api/calculadora` | URL da calculadora RFB Regime Regular |
| `RFB_SIMPLES_NACIONAL_URL` | `http://localhost:8082/api` | URL da calculadora RFB Simples Nacional |
| `RFB_DANFSE_URL` | `http://localhost:8081` | URL do gerador oficial RFB DANFSe |
| `RFB_GATEWAY_URL` | *(vazio)* | URL opcional da API Gateway Unificada (`receita-federal-calculadora-rtc-api-sdk`) |
| `GEMINI_API_KEY` | *(vazio)* | Opcional — ativa chamada de ferramentas via Google Gemini |
| `OPENAI_API_KEY` | *(vazio)* | Opcional — ativa chamada de ferramentas via OpenAI |

---

## Fundamentação Legal e Palavras-chave Oficiais

- **Emenda Constitucional nº 132/2023** (Reforma Tributária sobre o Consumo — IBS, CBS e Imposto Seletivo)
- **Lei Complementar nº 214/2025** (Instituição do IBS, da CBS e do IS; Cesta Básica Nacional art. 125; Serviços de Educação/Saúde arts. 129–131; Simples Híbrido art. 41; Transição 2026–2033 arts. 343–356; Imposto Seletivo art. 409)
- **Lei Complementar nº 123/2006** (Estatuto do Simples Nacional — Anexos I a V, Fator R e Sublimites)
- **Nota Técnica 2026.005 (RFB/RTC)** (Contratos de API, Leiaute XML `<IBSCBS>`/`<IS>`, Base Unificada e Regras `REG-001`..`REG-020` / `VSN-001`..`VSN-040`)

**Palavras-chave & Compatibilidade Oficial:** Receita Federal, Calculadora RTC, `calculadora-rtc-regime-regular`, `calculadora-rtc-simples-nacional`, `calculadora-rtc-gerador-danfse`, Reforma Tributária Brasileira, LC 214/2025, NT 2026.005, CBS, IBS, Imposto Seletivo (IS), Simples Nacional, Fator R, Base de Cálculo Unificada 2026–2033, NF-e, NFC-e, NFS-e, DANFSe PDF, Servidor MCP, Copiloto Fiscal Zero-Alucinação, FastAPI, Python.

---

## Comunidade e Licença

- Guia de Contribuição: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- Política de Segurança: [`SECURITY.md`](SECURITY.md)
- Citação Acadêmica/Técnica: [`CITATION.cff`](CITATION.cff)
- Licença: distribuído sob a licença **MIT** ([`LICENSE`](LICENSE)).
