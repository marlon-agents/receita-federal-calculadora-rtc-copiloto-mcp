# Guia de Contribuição — Calculadora RTC: Copiloto Fiscal e Servidor MCP

Agradecemos o interesse em contribuir para o **Copiloto Fiscal e Servidor MCP da Calculadora RTC da Receita Federal**!

## Princípios do Projeto

1. **Zero-Alucinação**: todo valor tributário (CBS, IBS UF/Municipal, Imposto Seletivo, Simples Nacional, Fator R, Base Unificada) deve ser calculado de forma determinística usando `Decimal` (`ROUND_HALF_UP`) com base na **LC 214/2025**, **LC 123/2006** e **NT 2026.005**.
2. **100% em Português do Brasil (PT-BR)**: documentação, mensagens de erro, CLI, interface web e exemplos devem permanecer em PT-BR claro e objetivo.
3. **Contratos Oficiais da Receita Federal**: preserve a compatibilidade com `calculadora-rtc-regime-regular`, `calculadora-rtc-simples-nacional`, `calculadora-rtc-gerador-danfse` e `RFB_GATEWAY_URL`.

## Como Configurar o Ambiente Local

```bash
git clone https://github.com/marlonferreira1800-hue/receita-federal-calculadora-rtc-copiloto-mcp.git
cd receita-federal-calculadora-rtc-copiloto-mcp

uv venv .venv
# Linux / macOS
uv pip install --python .venv/bin/python -e ".[dev]"
# Windows PowerShell
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

## Padrões de Qualidade antes do Pull Request

Execute a suíte de testes e o linter antes de abrir seu PR:

```bash
pytest -v
ruff check src tests
rfb-copilot tools
rfb-copilot ask "Explique o erro REG-011"
```

- Toda correção de regra tributária ou novo código `REG-*`/`VSN-*` deve incluir teste unitário correspondente em `tests/` e citação legal explícita (artigo/anexo da LC 214/2025 ou seção da NT 2026.005).
- Utilize commits convencionais (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Nunca inclua credenciais ou arquivos `.env` no commit.
