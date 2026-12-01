"""Testes do Servidor Oficial FastMCP — 10 Tools, 3 Resources e 2 Prompts."""

from __future__ import annotations

import json
from typing import Any

import pytest

from rfb_mcp_copilot.config import Settings
from rfb_mcp_copilot.server import create_mcp_server

EXPECTED_TOOLS = {
    "calcular_regime_geral",
    "calcular_simples_nacional",
    "comparar_regimes_tributarios",
    "calcular_base_unificada",
    "consultar_ncm_nbs",
    "consultar_aliquotas_referencia",
    "consultar_atividades_simples",
    "explicar_erro_fiscal",
    "gerar_validar_xml_tributario",
    "gerar_danfse_pdf",
}

EXPECTED_RESOURCES = {
    "rfb://lc214/transicao",
    "rfb://erros/catalogo",
    "rfb://cclasstrib/tabela",
}

EXPECTED_PROMPTS = {
    "auditar_operacao_fiscal",
    "planejamento_regime_tributario",
}


def _extract_tool_json(call_result: Any) -> dict[str, Any]:
    """Extrai o payload JSON retornado por FastMCP.call_tool() (suporta tupla ou lista de TextContent)."""
    if isinstance(call_result, tuple):
        content_blocks, structured = call_result
        if isinstance(structured, dict):
            return structured
        content_list = content_blocks
    else:
        content_list = call_result
    first = content_list[0]
    text = getattr(first, "text", str(first))
    return json.loads(text)


@pytest.mark.asyncio
async def test_mcp_registers_exact_10_tools() -> None:
    srv = create_mcp_server(settings=Settings(RFB_MODE="sandbox"))
    tools = await srv.list_tools()
    names = {t.name for t in tools}
    assert len(tools) == 10
    assert names == EXPECTED_TOOLS


@pytest.mark.asyncio
async def test_mcp_calls_all_10_tools_deterministically() -> None:
    srv = create_mcp_server(settings=Settings(RFB_MODE="sandbox"))

    # 1. calcular_regime_geral
    r1 = _extract_tool_json(
        await srv.call_tool(
            "calcular_regime_geral",
            {"ncm": "10063021", "cst": "200", "cclasstrib": "200003", "base_calculo": 500.0, "ano": 2027},
        )
    )
    assert r1["total"]["vTotalTributos"] == 0.0

    # 2. calcular_simples_nacional
    r2 = _extract_tool_json(
        await srv.call_tool(
            "calcular_simples_nacional",
            {"valor_operacao": 10_000.0, "rbt12": 500_000.0, "atividade": "11", "fator_r": 0.30},
        )
    )
    assert r2["enquadramento"]["anexoEfetivo"] == "III"

    # 3. comparar_regimes_tributarios
    r3 = _extract_tool_json(
        await srv.call_tool(
            "comparar_regimes_tributarios",
            {"valor_operacao": 50_000.0, "rbt12": 600_000.0, "atividade_simples": "11", "fator_r": 0.30},
        )
    )
    assert len(r3["cenarios"]) == 3

    # 4. calcular_base_unificada
    r4 = _extract_tool_json(
        await srv.call_tool(
            "calcular_base_unificada",
            {"ano_fato_gerador": 2027, "v_prod": 1000.0, "v_pis": 16.5, "v_icms": 180.0, "v_is": 100.0},
        )
    )
    assert r4["baseIS"] == 820.0
    assert r4["baseRG"] == 920.0

    # 5. consultar_ncm_nbs
    r5 = _extract_tool_json(await srv.call_tool("consultar_ncm_nbs", {"codigo_ou_termo": "122011200"}))
    assert r5["totalEncontrados"] == 1
    assert r5["resultados"][0]["cClassTrib_padrao"] == "200028"

    # 6. consultar_aliquotas_referencia
    r6 = _extract_tool_json(
        await srv.call_tool("consultar_aliquotas_referencia", {"uf": "RJ", "ano": 2033, "incluir_cronograma": True})
    )
    assert r6["aliquotas"]["uf"] == "RJ"
    assert r6["aliquotas"]["aliquota_cbs"] == 8.8
    assert len(r6["cronogramaTransicao"]) == 8

    # 7. consultar_atividades_simples
    r7 = _extract_tool_json(await srv.call_tool("consultar_atividades_simples", {"codigo": "11"}))
    assert r7["totalAtividades"] == 1
    assert r7["atividades"][0]["sujeito_fator_r"] is True

    # 8. explicar_erro_fiscal
    r8 = _extract_tool_json(await srv.call_tool("explicar_erro_fiscal", {"codigo_ou_termo": "REG-011"}))
    assert r8["encontrado"] is True
    assert r8["erro"]["codigo"] == "REG-011"

    # 9. gerar_validar_xml_tributario
    r9 = _extract_tool_json(
        await srv.call_tool(
            "gerar_validar_xml_tributario",
            {"acao": "gerar_e_validar", "cst": "200", "cclasstrib": "200028", "v_bc": 2000.0, "ano": 2027},
        )
    )
    assert r9["valido"] is True
    assert "<cClassTrib>200028</cClassTrib>" in r9["xml"]

    # 10. gerar_danfse_pdf
    r10 = _extract_tool_json(await srv.call_tool("gerar_danfse_pdf", {"stc": 0, "canhoto": True}))
    assert r10["headerValido"] is True
    assert r10["tamanhoBytes"] > 1000


@pytest.mark.asyncio
async def test_mcp_lists_and_reads_all_3_resources() -> None:
    srv = create_mcp_server(settings=Settings(RFB_MODE="sandbox"))
    resources = await srv.list_resources()
    uris = {str(r.uri) for r in resources}
    assert len(resources) == 3
    assert uris == EXPECTED_RESOURCES

    for uri in EXPECTED_RESOURCES:
        contents = await srv.read_resource(uri)
        assert len(contents) >= 1
        raw_content = getattr(contents[0], "content", str(contents[0]))
        parsed = json.loads(raw_content)
        assert isinstance(parsed, dict)

    # Valida conteúdo específico de rfb://erros/catalogo
    erros_raw = await srv.read_resource("rfb://erros/catalogo")
    erros_json = json.loads(getattr(erros_raw[0], "content", str(erros_raw[0])))
    assert erros_json["totalCodigos"] == 60
    assert "REG-011" in erros_json["erros"]
    assert "VSN-035" in erros_json["erros"]


@pytest.mark.asyncio
async def test_mcp_lists_and_renders_both_prompts() -> None:
    srv = create_mcp_server(settings=Settings(RFB_MODE="sandbox"))
    prompts = await srv.list_prompts()
    names = {p.name for p in prompts}
    assert len(prompts) == 2
    assert names == EXPECTED_PROMPTS

    p1 = await srv.get_prompt(
        "auditar_operacao_fiscal",
        {"descricao_operacao": "Venda de cerveja NCM 22030000 R$ 10.000", "uf": "SP", "ano": "2027"},
    )
    text1 = p1.messages[0].content.text
    assert "calcular_regime_geral" in text1
    assert "LC 214/2025" in text1

    p2 = await srv.get_prompt(
        "planejamento_regime_tributario",
        {"faturamento_anual_rbt12": "1500000", "atividade_descricao": "SaaS B2B", "uf": "SP", "ano": "2027"},
    )
    text2 = p2.messages[0].content.text
    assert "comparar_regimes_tributarios" in text2
    assert "VSN-035" in text2
