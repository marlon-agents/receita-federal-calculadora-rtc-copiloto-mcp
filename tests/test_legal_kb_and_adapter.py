"""Testes unitários e de integração da Base Legal LC 214/2025 e do Adaptador Híbrido RFB."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from rfb_mcp_copilot.config import Settings
from rfb_mcp_copilot.legal_kb import (
    ATIVIDADES_SIMPLES,
    CCLASSTRIB_CATALOG,
    ERROR_CATALOG,
    TRANSICAO_LC214,
    lookup_error,
)
from rfb_mcp_copilot.rfb_adapter import RFBAdapter, RFBLiveConnectionError


def _sandbox_adapter() -> RFBAdapter:
    return RFBAdapter(settings=Settings(RFB_MODE="sandbox"))


def test_legal_kb_completeness() -> None:
    """Verifica cobertura total REG-001..REG-020, VSN-001..VSN-040, transição 2026–2033 e atividades 01..14."""
    for i in range(1, 21):
        code = f"REG-{i:03d}"
        assert code in ERROR_CATALOG, f"Código ausente: {code}"
    for i in range(1, 41):
        code = f"VSN-{i:03d}"
        assert code in ERROR_CATALOG, f"Código ausente: {code}"

    assert len(ERROR_CATALOG) == 60
    assert lookup_error("reg11")["codigo"] == "REG-011"
    assert lookup_error("VSN 35")["codigo"] == "VSN-035"
    assert lookup_error("vsn-40")["codigo"] == "VSN-040"

    assert [t["ano"] for t in TRANSICAO_LC214] == list(range(2026, 2034))
    assert len(ATIVIDADES_SIMPLES) == 14
    for required_cct in ("000001", "200003", "200028", "200035"):
        assert required_cct in CCLASSTRIB_CATALOG


@pytest.mark.asyncio
async def test_regime_geral_operacao_mista_rfb() -> None:
    """Valida operação mista oficial RFB: Cesta Básica -100%, Educação -60%, IS na base e erro REG-011."""
    adapter = _sandbox_adapter()
    result = await adapter.calcular_regime_geral(
        uf="SP",
        municipio="3550308",
        dh_fato_gerador="2027-06-15T10:00:00-03:00",
        itens=[
            # Item 1: Arroz Cesta Básica (-100% -> alíquota zero)
            {"numero": 1, "ncm": "10063021", "cst": "200", "cClassTrib": "200003", "baseCalculo": 1000.0},
            # Item 2: Educação (-60%)
            {"numero": 2, "nbs": "122011200", "cst": "200", "cClassTrib": "200028", "baseCalculo": 1000.0},
            # Item 3: Cerveja com Imposto Seletivo 12% -> base IBS/CBS = 1000 + 120 = 1120
            {
                "numero": 3,
                "ncm": "22030000",
                "cst": "000",
                "cClassTrib": "000001",
                "baseCalculo": 1000.0,
                "impostoSeletivo": {"cstIS": "000", "cClassTribIS": "000001", "aliquotaAdValorem": 12.0},
            },
            # Item 4: Carne bovina com cClassTrib 200035 incompatível -> REG-011
            {"numero": 4, "ncm": "02013000", "cst": "200", "cClassTrib": "200035", "baseCalculo": 1000.0},
        ],
    )

    assert result["engine_mode"] == "sandbox"
    assert result["total"]["itensValidos"] == 3
    assert result["total"]["itensComInconsistencia"] == 1

    obj1, obj2, obj3, obj4 = result["objetos"]

    # Item 1: Cesta Básica alíquota zero
    assert obj1["estadoItem"] == "CALCULADO"
    assert obj1["tribCalc"]["IBSCBS"]["gCBS"]["vCBS"] == 0.0
    assert obj1["tribCalc"]["IBSCBS"]["vIBSTot"] == 0.0

    # Item 2: Educação redução 60% em 2027 (CBS 8.8% * 0.4 = 3.52% -> R$ 35.20; IBS 0.05% * 0.4 = 0.02% -> R$ 0.20 cada)
    assert obj2["estadoItem"] == "CALCULADO"
    assert obj2["tribCalc"]["IBSCBS"]["gCBS"]["pAliqEfet"] == 3.52
    assert obj2["tribCalc"]["IBSCBS"]["gCBS"]["vCBS"] == 35.20
    assert obj2["tribCalc"]["IBSCBS"]["gIBSUF"]["vIBSUF"] == 0.20
    assert obj2["tribCalc"]["IBSCBS"]["gIBSMun"]["vIBSMun"] == 0.20

    # Item 3: Imposto Seletivo 12% sobre 1000 = 120 -> base IBS/CBS = 1120 -> CBS 8.8% = 98.56
    assert obj3["estadoItem"] == "CALCULADO"
    assert obj3["tribCalc"]["IS"]["vIS"] == 120.00
    assert obj3["tribCalc"]["IBSCBS"]["vBC"] == 1120.00
    assert obj3["tribCalc"]["IBSCBS"]["gCBS"]["vCBS"] == 98.56
    assert any("art. 12" in m for m in obj3["memoriaCalculo"])

    # Item 4: Inconsistência REG-011
    assert obj4["estadoItem"] == "INCONSISTENCIA_ENTRADA"
    assert any(e["codigo"] == "REG-011" for e in obj4["erros"])

    # Total consolidado apenas dos 3 itens válidos
    assert result["total"]["vIS"] == 120.00
    assert result["total"]["vCBS"] == 133.76


@pytest.mark.asyncio
async def test_simples_nacional_assistido_fator_r() -> None:
    """Valida transição automática entre Anexo III (Fator R >= 28%) e Anexo V (Fator R < 28%)."""
    adapter = _sandbox_adapter()
    anexo_iii = await adapter.calcular_simples_nacional(
        valor_operacao=50_000.0,
        rbt12=600_000.0,
        atividade="11",
        fator_r=0.30,
        ano=2027,
    )
    anexo_v = await adapter.calcular_simples_nacional(
        valor_operacao=50_000.0,
        rbt12=600_000.0,
        atividade="11",
        fator_r=0.20,
        ano=2027,
    )

    assert anexo_iii["enquadramento"]["anexoEfetivo"] == "III"
    assert anexo_v["enquadramento"]["anexoEfetivo"] == "V"
    assert anexo_iii["resumo"]["totalTributos"] < anexo_v["resumo"]["totalTributos"]
    # Faixa 3 Anexo III (RBT12 600k): (600000*0.135 - 17640)/600000 = 10.56%
    assert anexo_iii["enquadramento"]["aliquotaEfetivaDASPct"] == 10.56
    assert anexo_iii["tributosDAS"]["totalDAS"] == 5280.00


@pytest.mark.asyncio
async def test_simples_nacional_nao_assistido_e_diagnosticos_vsn() -> None:
    """Valida modo não-assistido (tpDoc=91) e disparo determinístico de VSN-031, VSN-035, VSN-036, VSN-039 e VSN-040."""
    adapter = _sandbox_adapter()

    # Caso válido não-assistido
    ok_res = await adapter.calcular_simples_nacional(
        valor_operacao=20_000.0,
        rbt12=1_000_000.0,
        atividade="11",
        modo="nao-assistido",
        tp_doc=91,
        op_simp_nac=3,
        reg_ap_trib_sn=1,
        reg_ap_ibs_cbs_sn=1,
        aliquotas_efetivas={"fatorR": 0.32, "impedimentoSublimite": False, "anexoIII": 12.40},
    )
    assert ok_res["resumo"]["statusValidacao"] == "VALIDO"
    assert ok_res["enquadramento"]["anexoEfetivo"] == "III"
    assert ok_res["tributosDAS"]["totalDAS"] == 2480.00

    # Caso com múltiplos erros (VSN-031, VSN-035, VSN-036, VSN-039, VSN-040)
    err_res = await adapter.calcular_simples_nacional(
        valor_operacao=30_000.0,
        rbt12=4_000_000.0,
        atividade="11",
        modo="nao-assistido",
        tp_doc=91,
        crt=1,  # Conflita com sublimite (> 3.6M) -> VSN-036
        op_simp_nac=3,
        reg_ap_trib_sn=1,
        reg_ap_ibs_cbs_sn=2,  # Conflito (1, 2) no não-assistido -> VSN-039
        aliquotas_efetivas={},  # Falta fatorR -> VSN-031 e falta anexo -> VSN-040
    )
    codes = {d["codigo"] for d in err_res["diagnosticos"]}
    assert "VSN-031" in codes
    assert "VSN-035" in codes
    assert "VSN-036" in codes
    assert "VSN-039" in codes
    assert "VSN-040" in codes
    assert err_res["resumo"]["statusValidacao"] == "COM_INCONSISTENCIAS"


@pytest.mark.asyncio
async def test_comparar_regimes_tributarios() -> None:
    """Valida comparação entre Regime Geral, Simples Integral e Simples Híbrido."""
    adapter = _sandbox_adapter()
    res = await adapter.comparar_regimes_tributarios(
        valor_operacao=100_000.0,
        rbt12=1_200_000.0,
        atividade_simples="11",
        fator_r=0.30,
        percentual_insumos_creditaveis=25.0,
        perfil_clientes="B2B",
        ano=2027,
        uf="SP",
    )
    assert len(res["cenarios"]) == 3
    codigos = {c["codigo"] for c in res["cenarios"]}
    assert codigos == {"regime_geral", "simples_das_integral", "simples_hibrido"}
    assert res["economiaAbsoluta"] >= 0
    assert res["melhorCenarioCodigo"] in codigos
    assert "LC 214/2025" in " ".join(res["fundamentoLegal"])


@pytest.mark.asyncio
async def test_base_unificada_vigencia_2026_2027_2033() -> None:
    """Valida vigência exata da Base Unificada em 2026, 2027 e 2033."""
    adapter = _sandbox_adapter()
    common = dict(
        tipo_documento=55,
        natureza="bem",
        v_prod=1000.0,
        v_frete=50.0,
        v_desc=50.0,  # vBruto = 1000.0
        v_is=120.0,
        v_pis=16.5,
        v_cofins=76.0,
        v_icms=180.0,
        v_fcp=20.0,
    )

    # 2026: deduz PIS (16.5) + COFINS (76) + ICMS (180) + FCP (20) = 292.5 -> baseIS = 707.5 -> baseRG = 827.5
    r2026 = await adapter.calcular_base_unificada(ano_fato_gerador=2026, **common)
    assert r2026["baseIS"] == 707.50
    assert r2026["baseRG"] == 827.50
    assert r2026["baseSN"] == 1000.00
    assert r2026["componentesIgnorados"] == {}

    # 2027: ignora PIS/COFINS com avisos; deduz ICMS (180) + FCP (20) = 200 -> baseIS = 800 -> baseRG = 920
    r2027 = await adapter.calcular_base_unificada(ano_fato_gerador=2027, **common)
    assert r2027["baseIS"] == 800.00
    assert r2027["baseRG"] == 920.00
    assert "vPIS" in r2027["componentesIgnorados"]
    assert "vCOFINS" in r2027["componentesIgnorados"]
    assert any("2027" in a for a in r2027["avisos"])

    # 2033: ignora PIS/COFINS/ICMS/FCP com avisos -> baseIS = 1000 -> baseRG = 1120
    r2033 = await adapter.calcular_base_unificada(ano_fato_gerador=2033, **common)
    assert r2033["baseIS"] == 1000.00
    assert r2033["baseRG"] == 1120.00
    assert "vICMS" in r2033["componentesIgnorados"]
    assert "vFCP" in r2033["componentesIgnorados"]
    assert any("2033" in a for a in r2033["avisos"])


@pytest.mark.asyncio
async def test_xml_generate_and_validate() -> None:
    """Valida geração e validação de XML <IBSCBS> e <IS> via lxml (casos válidos e inválidos)."""
    adapter = _sandbox_adapter()

    gen = await adapter.gerar_validar_xml_tributario(
        acao="gerar_e_validar",
        tipo="nfe",
        subtipo="nota",
        cst="000",
        cclasstrib="000001",
        v_bc=1000.0,
        v_bc_is=1000.0,
        p_is=12.0,
        ano=2027,
        uf="SP",
    )
    assert gen["valido"] is True
    assert "<IBSCBS>" in gen["xml"]
    assert "<IS>" in gen["xml"]
    assert "<vIS>120.00</vIS>" in gen["xml"]
    assert "<vBC>1120.00</vBC>" in gen["xml"]

    # XML sintaticamente quebrado deve reportar linha e coluna
    bad_syntax = await adapter.gerar_validar_xml_tributario(
        acao="validar",
        xml_conteudo="<IBSCBS>\n  <CST>000</CST>\n  <cClassTrib>000001\n</IBSCBS>",
    )
    assert bad_syntax["valido"] is False
    assert bad_syntax["validacao"]["erros"][0]["codigo"] == "XML-SYNTAX"
    assert bad_syntax["validacao"]["erros"][0]["linha"] >= 1

    # XML com erro de cálculo matemático deve apontar REG-019
    bad_math = await adapter.gerar_validar_xml_tributario(
        acao="validar",
        xml_conteudo=(
            "<IBSCBS><CST>000</CST><cClassTrib>000001</cClassTrib>"
            "<gIBSCBS><vBC>1000.00</vBC>"
            "<gIBSUF><pIBSUF>0.05</pIBSUF><vIBSUF>0.50</vIBSUF></gIBSUF>"
            "<gIBSMun><pIBSMun>0.05</pIBSMun><vIBSMun>0.50</vIBSMun></gIBSMun>"
            "<gCBS><pCBS>8.80</pCBS><vCBS>999.99</vCBS></gCBS>"
            "</gIBSCBS></IBSCBS>"
        ),
    )
    assert bad_math["valido"] is False
    assert any(e["codigo"] == "REG-019" for e in bad_math["validacao"]["erros"])


@pytest.mark.asyncio
async def test_danfse_pdf_real_generation(tmp_path: Path) -> None:
    """Valida geração real de PDF DANFSe (%PDF-) com canhoto, marca d'água stc=1 e gravação em disco."""
    adapter = _sandbox_adapter()
    out_file = tmp_path / "danfse_teste.pdf"

    res = await adapter.gerar_danfse_pdf(
        xml_nfse=None,
        stc=1,
        canhoto=True,
        output_path=str(out_file),
    )
    assert res["headerValido"] is True
    assert res["situacao"] == "CANCELADA"
    assert res["canhoto"] is True
    assert res["tamanhoBytes"] > 1000

    pdf_bytes = base64.b64decode(res["pdfBase64"])
    assert pdf_bytes.startswith(b"%PDF-")
    assert out_file.exists()
    assert out_file.read_bytes() == pdf_bytes


@pytest.mark.asyncio
async def test_hybrid_mode_live_error_and_auto_fallback() -> None:
    """Valida que RFB_MODE=live falha explicitamente sem serviço e RFB_MODE=auto faz fallback para sandbox."""
    dead_url = "http://127.0.0.1:59991"

    live_adapter = RFBAdapter(
        settings=Settings(
            RFB_MODE="live",
            RFB_REGIME_REGULAR_URL=dead_url,
            RFB_TIMEOUT_SECONDS=0.5,
        )
    )
    with pytest.raises(RFBLiveConnectionError):
        await live_adapter.calcular_regime_geral(
            itens=[{"numero": 1, "ncm": "84713012", "baseCalculo": 100.0}],
            ano=2027,
        )

    auto_adapter = RFBAdapter(
        settings=Settings(
            RFB_MODE="auto",
            RFB_REGIME_REGULAR_URL=dead_url,
            RFB_TIMEOUT_SECONDS=0.5,
        )
    )
    fallback_res = await auto_adapter.calcular_regime_geral(
        itens=[{"numero": 1, "ncm": "84713012", "baseCalculo": 100.0}],
        ano=2027,
    )
    assert fallback_res["engine_mode"] == "sandbox"
    assert fallback_res["fallback_reason"] is not None
