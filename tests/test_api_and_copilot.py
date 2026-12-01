"""Testes da API FastAPI, do Roteador PT-BR do Copiloto Fiscal e da CLI Typer."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from rfb_mcp_copilot.api import create_app
from rfb_mcp_copilot.cli import app as cli_app
from rfb_mcp_copilot.config import Settings


def _client() -> TestClient:
    app = create_app(settings=Settings(RFB_MODE="sandbox"))
    return TestClient(app)


def test_api_health_and_html_chat_tester() -> None:
    client = _client()

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert body["rfb_mode"] == "sandbox"
    assert body["mcp"] == {"tools": 10, "resources": 3, "prompts": 2}

    home = client.get("/")
    assert home.status_code == 200
    assert "text/html" in home.headers["content-type"]
    assert "RFB RTC MCP Copilot" in home.text
    assert "/chat" in home.text


def test_api_list_and_call_tools_endpoint() -> None:
    client = _client()

    tools_resp = client.get("/tools")
    assert tools_resp.status_code == 200
    t_body = tools_resp.json()
    assert t_body["total_tools"] == 10
    assert len(t_body["resources"]) == 3
    assert len(t_body["prompts"]) == 2

    # Chamada direta de ferramenta válida
    call_resp = client.post("/tools/explicar_erro_fiscal", json={"codigo_ou_termo": "VSN-035"})
    assert call_resp.status_code == 200
    assert call_resp.headers["X-RFB-Engine-Mode"] == "sandbox"
    assert call_resp.json()["erro"]["codigo"] == "VSN-035"

    # Ferramenta inexistente -> 404
    missing = client.post("/tools/ferramenta_inexistente", json={})
    assert missing.status_code == 404


def test_copilot_chat_explicar_erros_reg_e_vsn() -> None:
    client = _client()

    r1 = client.post("/chat", json={"message": "Explique o erro REG-011"})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["intent"] == "explicar_erro_fiscal"
    assert d1["provider"] == "deterministic"
    assert d1["tool_calls"][0]["tool"] == "explicar_erro_fiscal"
    assert "REG-011" in d1["answer"]
    assert "02013000" in d1["answer"]

    r2 = client.post("/chat", json={"message": "Como corrigir o erro VSN-039 no modo não-assistido?"})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["intent"] == "explicar_erro_fiscal"
    assert "VSN-039" in d2["answer"]


def test_copilot_chat_regime_geral_cerveja_is() -> None:
    client = _client()
    resp = client.post(
        "/chat",
        json={
            "message": "Calcule CBS, IBS e Imposto Seletivo em 2027 para cerveja NCM 22030000 no valor de R$ 10.000 em SP"
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "calcular_regime_geral"
    assert body["tool_calls"][0]["tool"] == "calcular_regime_geral"
    tot = body["data"]["total"]
    # IS 12% sobre 10.000 = 1.200; Base IBS/CBS = 11.200; CBS 8,8% = 985,60
    assert tot["vIS"] == 1200.0
    assert tot["vBC"] == 11200.0
    assert tot["vCBS"] == 985.6


def test_copilot_chat_comparar_regimes_saas() -> None:
    client = _client()
    resp = client.post(
        "/chat",
        json={
            "message": "Compare Regime Geral vs Simples Nacional para empresa de SaaS faturando R$ 100 mil por mês com Fator R de 30% em 2027"
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["intent"] == "comparar_regimes_tributarios"
    assert body["tool_calls"][0]["tool"] == "comparar_regimes_tributarios"
    assert len(body["data"]["cenarios"]) == 3
    assert "Simples Nacional" in body["answer"]


def test_copilot_chat_base_unificada_xml_danfse_ncm_aliquotas_simples() -> None:
    client = _client()

    # Base Unificada
    r_base = client.post(
        "/chat",
        json={"message": "Calcule a base unificada em 2027 para vProd=1000, vPIS=16.50, vCOFINS=76, vICMS=180, vIS=120"},
    )
    assert r_base.status_code == 200
    assert r_base.json()["intent"] == "calcular_base_unificada"
    assert r_base.json()["data"]["baseRG"] == 940.0

    # XML Tributário
    r_xml = client.post(
        "/chat",
        json={"message": "Gere e valide o XML IBSCBS para serviço de educação R$ 5.000 em 2027"},
    )
    assert r_xml.status_code == 200
    assert r_xml.json()["intent"] == "gerar_validar_xml_tributario"
    assert r_xml.json()["data"]["valido"] is True
    assert "<cClassTrib>200028</cClassTrib>" in r_xml.json()["data"]["xml"]

    # DANFSe PDF
    r_pdf = client.post("/chat", json={"message": "Gere o DANFSe PDF com canhoto"})
    assert r_pdf.status_code == 200
    assert r_pdf.json()["intent"] == "gerar_danfse_pdf"
    assert r_pdf.json()["data"]["headerValido"] is True
    assert r_pdf.json()["data"]["canhoto"] is True

    # Consulta NCM/NBS
    r_ncm = client.post("/chat", json={"message": "Qual o enquadramento do NCM 10063021?"})
    assert r_ncm.status_code == 200
    assert r_ncm.json()["intent"] == "consultar_ncm_nbs"
    assert "200003" in r_ncm.json()["answer"]

    # Alíquotas e Cronograma
    r_aliq = client.post("/chat", json={"message": "Mostre o cronograma de transição e alíquotas em MG"})
    assert r_aliq.status_code == 200
    assert r_aliq.json()["intent"] == "consultar_aliquotas_referencia"
    assert r_aliq.json()["data"]["aliquotas"]["uf"] == "MG"

    # Atividades Simples
    r_ativ = client.post("/chat", json={"message": "Quais são as atividades do Simples Nacional do Anexo IV?"})
    assert r_ativ.status_code == 200
    assert r_ativ.json()["intent"] == "consultar_atividades_simples"
    assert r_ativ.json()["data"]["totalAtividades"] >= 2


def test_cli_commands_smoke() -> None:
    runner = CliRunner()

    res_tools = runner.invoke(cli_app, ["tools", "--json"])
    assert res_tools.exit_code == 0
    parsed = json.loads(res_tools.stdout)
    assert len(parsed["tools"]) == 10
    assert len(parsed["resources"]) == 3
    assert len(parsed["prompts"]) == 2

    res_ask = runner.invoke(cli_app, ["ask", "Explique o erro REG-011", "--mode", "sandbox", "--json"])
    assert res_ask.exit_code == 0
    ask_data = json.loads(res_ask.stdout)
    assert ask_data["intent"] == "explicar_erro_fiscal"
    assert ask_data["data"]["erro"]["codigo"] == "REG-011"
