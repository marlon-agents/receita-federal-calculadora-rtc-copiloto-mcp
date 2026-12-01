"""Servidor FastMCP Oficial — RFB RTC MCP Copilot (LC 214/2025 & NT 2026.005).

Expõe pelo protocolo Model Context Protocol (stdio, streamable-http e sse):
- 10 Ferramentas Determinísticas (zero-alucinação)
- 3 Recursos Oficiais (rfb://lc214/transicao, rfb://erros/catalogo, rfb://cclasstrib/tabela)
- 2 Prompts Especializados (auditar_operacao_fiscal, planejamento_regime_tributario)
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Literal

try:
    from mcp.server.fastmcp import FastMCP
except ModuleNotFoundError:  # pragma: no cover - fallback defensivo para mcp>=2
    from mcp.server.mcpserver import MCPServer as FastMCP  # type: ignore[assignment]

from rfb_mcp_copilot.config import Settings, get_settings
from rfb_mcp_copilot.legal_kb import (
    CCLASSTRIB_CATALOG,
    CST_CATALOG,
    ERROR_CATALOG,
    TRANSICAO_LC214,
)
from rfb_mcp_copilot.rfb_adapter import RFBAdapter

SERVER_INSTRUCTIONS = (
    "Você é um Copiloto Fiscal Zero-Alucinação especialista na Reforma Tributária Brasileira "
    "(LC 214/2025 e NT 2026.005), conectado às calculadoras oficiais da Receita Federal. "
    "SEMPRE utilize as ferramentas determinísticas deste servidor para calcular tributos (CBS, IBS UF/Mun, IS, "
    "Simples Nacional, Fator R, Base Unificada), consultar NCM/NBS/alíquotas, explicar erros REG-*/VSN-*, "
    "gerar/validar XML e emitir DANFSe PDF. Nunca invente valores numéricos ou alíquotas."
)


def _normalize_regime_geral_items(
    itens: list[dict[str, Any]] | None,
    ncm: str | None,
    nbs: str | None,
    cst: str | None,
    cclasstrib: str | None,
    base_calculo: float | None,
    quantidade: float,
    unidade: str,
    imposto_seletivo: dict[str, Any] | None,
    aliquotas_nominais: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if itens is not None:
        return itens
    item: dict[str, Any] = {
        "numero": 1,
        "baseCalculo": base_calculo if base_calculo is not None else 1000.0,
        "quantidade": quantidade,
        "unidade": unidade,
    }
    if ncm:
        item["ncm"] = ncm
    if nbs:
        item["nbs"] = nbs
    if not ncm and not nbs:
        item["ncm"] = "84713012"
    if cst:
        item["cst"] = cst
    if cclasstrib:
        item["cClassTrib"] = cclasstrib
    if imposto_seletivo is not None:
        item["impostoSeletivo"] = imposto_seletivo
    if aliquotas_nominais is not None:
        item["aliquotasNominais"] = aliquotas_nominais
    return [item]


def create_mcp_server(
    settings: Settings | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
) -> FastMCP:
    """Cria e registra o servidor FastMCP completo com 10 tools, 3 resources e 2 prompts."""
    cfg = settings or get_settings()
    adapter = RFBAdapter(settings=cfg)

    server = FastMCP(
        name="rfb-rtc-mcp-copilot",
        instructions=SERVER_INSTRUCTIONS,
        host=host or cfg.mcp_host,
        port=port or cfg.mcp_port,
    )

    # -------------------------------------------------------------------------
    # 10 FERRAMENTAS DETERMINÍSTICAS
    # -------------------------------------------------------------------------

    @server.tool(name="calcular_regime_geral")
    async def calcular_regime_geral(
        itens: list[dict[str, Any]] | None = None,
        uf: str = "SP",
        municipio: str = "3550308",
        dh_fato_gerador: str | None = None,
        ano: int | None = None,
        ncm: str | None = None,
        nbs: str | None = None,
        cst: str | None = None,
        cclasstrib: str | None = None,
        base_calculo: float | None = None,
        quantidade: float = 1.0,
        unidade: str = "UN",
        imposto_seletivo: dict[str, Any] | None = None,
        aliquotas_nominais: dict[str, Any] | None = None,
        operacao_id: str = "op-rtc-001",
    ) -> dict[str, Any]:
        """Calcula CBS, IBS (UF e Municipal) e Imposto Seletivo no Regime Geral (LC 214/2025 e NT 2026.005).

        Aceita tanto lista completa `itens` no contrato oficial RFB quanto parâmetros diretos para item único
        (`ncm`/`nbs`, `cst`, `cclasstrib`, `base_calculo`, `imposto_seletivo`). Retorna `objetos` com `tribCalc`,
        `memoriaCalculo` detalhada, validações `REG-001`..`REG-020` (incluindo `REG-011`) e `total`.
        """
        resolved_items = _normalize_regime_geral_items(
            itens,
            ncm,
            nbs,
            cst,
            cclasstrib,
            base_calculo,
            quantidade,
            unidade,
            imposto_seletivo,
            aliquotas_nominais,
        )
        return await adapter.calcular_regime_geral(
            itens=resolved_items,
            uf=uf,
            municipio=municipio,
            dh_fato_gerador=dh_fato_gerador,
            ano=ano,
            operacao_id=operacao_id,
        )

    @server.tool(name="calcular_simples_nacional")
    async def calcular_simples_nacional(
        valor_operacao: float = 10_000.0,
        rbt12: float = 600_000.0,
        atividade: str = "11",
        anexo: str | None = None,
        folha_12m: float | None = None,
        fator_r: float | None = None,
        ano: int = 2027,
        uf: str = "SP",
        municipio: str = "3550308",
        modo: Literal["assistido", "nao-assistido"] = "assistido",
        tp_doc: int | None = None,
        crt: int | None = None,
        op_simp_nac: int = 3,
        reg_ap_trib_sn: int = 1,
        reg_ap_ibs_cbs_sn: int = 1,
        tp_ente_gov: int | None = None,
        impedimento_sublimite: bool | None = None,
        aliquotas_efetivas: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Calcula apuração do Simples Nacional (assistido e não-assistido), Fator R, sublimite e crédito B2B.

        Suporta Anexos I a V, transição automática pelo Fator R (>= 28% Anexo III, < 28% Anexo V),
        sublimite estadual/municipal (R$ 3,6 milhões), opção híbrida IBS/CBS por fora do DAS (LC 214/2025 art. 41)
        e diagnósticos oficiais `VSN-001`..`VSN-040`.
        """
        return await adapter.calcular_simples_nacional(
            valor_operacao=valor_operacao,
            rbt12=rbt12,
            atividade=atividade,
            anexo=anexo,
            folha_12m=folha_12m,
            fator_r=fator_r,
            ano=ano,
            uf=uf,
            municipio=municipio,
            modo=modo,
            tp_doc=tp_doc,
            crt=crt,
            op_simp_nac=op_simp_nac,
            reg_ap_trib_sn=reg_ap_trib_sn,
            reg_ap_ibs_cbs_sn=reg_ap_ibs_cbs_sn,
            tp_ente_gov=tp_ente_gov,
            impedimento_sublimite=impedimento_sublimite,
            aliquotas_efetivas=aliquotas_efetivas,
        )

    @server.tool(name="comparar_regimes_tributarios")
    async def comparar_regimes_tributarios(
        valor_operacao: float,
        rbt12: float = 1_200_000.0,
        atividade_simples: str = "11",
        ncm: str | None = None,
        nbs: str | None = None,
        cst: str | None = None,
        cclasstrib: str | None = None,
        folha_12m: float | None = None,
        fator_r: float | None = None,
        percentual_insumos_creditaveis: float = 20.0,
        perfil_clientes: Literal["B2B", "B2C", "misto"] = "B2B",
        ano: int = 2027,
        uf: str = "SP",
        municipio: str = "3550308",
    ) -> dict[str, Any]:
        """Compara lado a lado Regime Geral (IBS/CBS/IS), Simples DAS Integral e Simples Híbrido (art. 41 LC 214/2025).

        Considera créditos não-cumulativos sobre insumos, Fator R, sublimite, impacto de crédito transferível
        a clientes B2B e indica o cenário mais econômico com memória técnica.
        """
        return await adapter.comparar_regimes_tributarios(
            valor_operacao=valor_operacao,
            rbt12=rbt12,
            atividade_simples=atividade_simples,
            ncm=ncm,
            nbs=nbs,
            cst=cst,
            cclasstrib=cclasstrib,
            folha_12m=folha_12m,
            fator_r=fator_r,
            percentual_insumos_creditaveis=percentual_insumos_creditaveis,
            perfil_clientes=perfil_clientes,
            ano=ano,
            uf=uf,
            municipio=municipio,
        )

    @server.tool(name="calcular_base_unificada")
    async def calcular_base_unificada(
        ano_fato_gerador: int = 2026,
        tipo_documento: int = 55,
        natureza: Literal["bem", "servico"] = "bem",
        v_prod: float = 1000.0,
        v_frete: float = 0.0,
        v_seg: float = 0.0,
        v_outro: float = 0.0,
        v_desc: float = 0.0,
        v_is: float = 0.0,
        v_pis: float = 0.0,
        v_cofins: float = 0.0,
        v_icms: float = 0.0,
        v_fcp: float = 0.0,
        v_iss: float = 0.0,
    ) -> dict[str, Any]:
        """Calcula a Base de Cálculo Unificada (`baseRG`, `baseIS`, `baseSN`) com regras de vigência 2026–2033.

        Em 2026 deduz PIS/COFINS/ICMS/FCP/ISS; a partir de 2027 ignora PIS/COFINS (extintos) com avisos;
        a partir de 2033 ignora também ICMS/FCP/ISS. Sempre soma `vIS` na composição de `baseRG`.
        """
        return await adapter.calcular_base_unificada(
            ano_fato_gerador=ano_fato_gerador,
            tipo_documento=tipo_documento,
            natureza=natureza,
            v_prod=v_prod,
            v_frete=v_frete,
            v_seg=v_seg,
            v_outro=v_outro,
            v_desc=v_desc,
            v_is=v_is,
            v_pis=v_pis,
            v_cofins=v_cofins,
            v_icms=v_icms,
            v_fcp=v_fcp,
            v_iss=v_iss,
        )

    @server.tool(name="consultar_ncm_nbs")
    async def consultar_ncm_nbs(
        codigo_ou_termo: str,
        tipo: Literal["auto", "ncm", "nbs"] = "auto",
    ) -> dict[str, Any]:
        """Consulta enquadramento tributário LC 214/2025 (CST, cClassTrib, redução, IS e Simples) por NCM, NBS ou palavra-chave."""
        return adapter.consultar_ncm_nbs(codigo_ou_termo=codigo_ou_termo, tipo=tipo)

    @server.tool(name="consultar_aliquotas_referencia")
    async def consultar_aliquotas_referencia(
        uf: str = "SP",
        municipio: str | None = None,
        ano: int = 2026,
        incluir_cronograma: bool = False,
    ) -> dict[str, Any]:
        """Consulta alíquotas de referência vigentes de CBS, IBS UF e IBS Municipal para qualquer ano (2026–2033) e UF/município."""
        return adapter.consultar_aliquotas_referencia(
            uf=uf,
            municipio=municipio,
            ano=ano,
            incluir_cronograma=incluir_cronograma,
        )

    @server.tool(name="consultar_atividades_simples")
    async def consultar_atividades_simples(
        codigo: str | None = None,
        termo: str | None = None,
        anexo: str | None = None,
        incluir_faixas: bool = True,
    ) -> dict[str, Any]:
        """Consulta atividades oficiais do Simples Nacional (`01`..`14`) e tabelas de faixas dos Anexos I a V."""
        return adapter.consultar_atividades_simples(
            codigo=codigo,
            termo=termo,
            anexo=anexo,
            incluir_faixas=incluir_faixas,
        )

    @server.tool(name="explicar_erro_fiscal")
    async def explicar_erro_fiscal(codigo_ou_termo: str) -> dict[str, Any]:
        """Diagnostica e fornece remediação passo a passo para erros oficiais `REG-001`..`REG-020` e `VSN-001`..`VSN-040`."""
        return adapter.explicar_erro_fiscal(codigo_ou_termo=codigo_ou_termo)

    @server.tool(name="gerar_validar_xml_tributario")
    async def gerar_validar_xml_tributario(
        acao: Literal["gerar", "validar", "gerar_e_validar"] = "gerar_e_validar",
        xml_conteudo: str | None = None,
        tipo: Literal["nfe", "nfce", "nfse"] = "nfe",
        subtipo: Literal["grupo", "nota"] = "grupo",
        cst: str = "000",
        cclasstrib: str = "000001",
        v_bc: float = 1000.0,
        p_cbs: float | None = None,
        p_ibs_uf: float | None = None,
        p_ibs_mun: float | None = None,
        v_bc_is: float | None = None,
        p_is: float | None = None,
        ano: int = 2027,
        uf: str = "SP",
    ) -> dict[str, Any]:
        """Gera e/ou valida grupos XML `<IBSCBS>` e `<IS>` conforme NT 2026.005 via `lxml`, reportando linha e coluna de erros."""
        return await adapter.gerar_validar_xml_tributario(
            acao=acao,
            xml_conteudo=xml_conteudo,
            tipo=tipo,
            subtipo=subtipo,
            cst=cst,
            cclasstrib=cclasstrib,
            v_bc=v_bc,
            p_cbs=p_cbs,
            p_ibs_uf=p_ibs_uf,
            p_ibs_mun=p_ibs_mun,
            v_bc_is=v_bc_is,
            p_is=p_is,
            ano=ano,
            uf=uf,
        )

    @server.tool(name="gerar_danfse_pdf")
    async def gerar_danfse_pdf(
        xml_nfse: str | None = None,
        stc: int = 0,
        canhoto: bool = False,
        output_path: str | None = None,
    ) -> dict[str, Any]:
        """Gera DANFSe em PDF real (`%PDF-`) a partir de XML NFS-e (ou exemplo oficial), com controle de situação (`stc=0|1|2`) e `canhoto`."""
        return await adapter.gerar_danfse_pdf(
            xml_nfse=xml_nfse,
            stc=stc,
            canhoto=canhoto,
            output_path=output_path,
        )

    # -------------------------------------------------------------------------
    # 3 RECURSOS OFICIAIS (RESOURCES)
    # -------------------------------------------------------------------------

    @server.resource(
        "rfb://lc214/transicao",
        name="Cronograma de Transição LC 214/2025 (2026–2033)",
        description="Cronograma completo de alíquotas de referência CBS/IBS, vigência do IS e extinção de PIS/COFINS/ICMS/ISS.",
        mime_type="application/json",
    )
    def resource_transicao_lc214() -> str:
        payload = {
            "norma": "Lei Complementar nº 214/2025 e Emenda Constitucional nº 132/2023",
            "periodo": "2026–2033",
            "cronograma": TRANSICAO_LC214,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @server.resource(
        "rfb://erros/catalogo",
        name="Catálogo Oficial de Erros Fiscais RFB RTC (REG-001..REG-020 e VSN-001..VSN-040)",
        description="Guia estruturado de causa raiz, campos afetados, fundamento legal e remediação de todos os 60 códigos de erro.",
        mime_type="application/json",
    )
    def resource_erros_catalogo() -> str:
        payload = {
            "norma": "NT 2026.005 — Validadores Oficiais Regime Regular e Simples Nacional",
            "totalCodigos": len(ERROR_CATALOG),
            "erros": ERROR_CATALOG,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @server.resource(
        "rfb://cclasstrib/tabela",
        name="Tabela Oficial de CST e cClassTrib IBS/CBS (LC 214/2025)",
        description="Catálogo estruturado de CSTs e cClassTrib com percentuais de redução, elegibilidade e fundamento legal.",
        mime_type="application/json",
    )
    def resource_cclasstrib_tabela() -> str:
        payload = {
            "norma": "NT 2026.005 e LC 214/2025 (Anexos I a XV)",
            "totalCST": len(CST_CATALOG),
            "totalCClassTrib": len(CCLASSTRIB_CATALOG),
            "cst": CST_CATALOG,
            "cClassTrib": CCLASSTRIB_CATALOG,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    # -------------------------------------------------------------------------
    # 2 PROMPTS ESPECIALIZADOS
    # -------------------------------------------------------------------------

    @server.prompt(
        name="auditar_operacao_fiscal",
        description="Guia estruturado para auditar uma operação fiscal (NF-e/NFC-e/NFS-e) sob a LC 214/2025 e NT 2026.005 sem alucinações.",
    )
    def prompt_auditar_operacao_fiscal(
        descricao_operacao: str,
        uf: str = "SP",
        ano: int = 2027,
        xml_opcional: str = "",
    ) -> str:
        bloco_xml = (
            f"\nXML fornecido para validação obrigatória via `gerar_validar_xml_tributario`:\n```xml\n{xml_opcional}\n```\n"
            if xml_opcional.strip()
            else ""
        )
        return (
            f"Execute uma auditoria fiscal completa e determinística da operação abaixo para o ano {ano} na UF {uf}:\n\n"
            f"Operação: {descricao_operacao}\n{bloco_xml}\n"
            "Protocolo obrigatório (Zero-Alucinação):\n"
            "1. Identifique todos os códigos NCM/NBS envolvidos e consulte `consultar_ncm_nbs` para confirmar CST, cClassTrib e incidência de Imposto Seletivo.\n"
            "2. Consulte `consultar_aliquotas_referencia` para o ano e UF informados.\n"
            "3. Caso haja componentes de tributos legados (PIS/COFINS/ICMS/FCP/ISS), valide a composição via `calcular_base_unificada`.\n"
            "4. Execute `calcular_regime_geral` para obter os valores exatos de CBS, IBS UF, IBS Mun, IS e verificar inconsistências (`REG-001`..`REG-020`).\n"
            "5. Se qualquer erro `REG-*` ou `VSN-*` aparecer, acione `explicar_erro_fiscal` e apresente o payload corrigido.\n"
            "6. Se houver XML, valide-o com `gerar_validar_xml_tributario(acao='validar')`.\n"
            "Apresente ao final: (a) Diagnóstico de conformidade, (b) Memória de cálculo exata, (c) Riscos/erros encontrados e (d) Fundamentação legal na LC 214/2025 e NT 2026.005."
        )

    @server.prompt(
        name="planejamento_regime_tributario",
        description="Roteiro executivo para planejamento tributário comparando Regime Geral, Simples Nacional Integral e Simples Híbrido (LC 214/2025).",
    )
    def prompt_planejamento_regime_tributario(
        faturamento_anual_rbt12: float,
        atividade_descricao: str,
        uf: str = "SP",
        ano: int = 2027,
        perfil_clientes: str = "B2B",
    ) -> str:
        return (
            f"Conduza um estudo determinístico de planejamento tributário para {ano} ({uf}) com foco na Reforma Tributária (LC 214/2025):\n\n"
            f"- Faturamento anual (RBT12): R$ {faturamento_anual_rbt12:,.2f}\n"
            f"- Atividade principal: {atividade_descricao}\n"
            f"- Perfil predominante de clientes: {perfil_clientes}\n\n"
            "Passos obrigatórios usando as ferramentas deste servidor MCP:\n"
            "1. Consulte `consultar_atividades_simples` e `consultar_ncm_nbs` para classificar a atividade (`01`..`14`), verificar sujeição ao Fator R e eventuais reduções de alíquota (30%, 60%, 100%).\n"
            "2. Simule o faturamento mensal médio (`RBT12 / 12`) utilizando `comparar_regimes_tributarios` em dois cenários de Fator R (se aplicável: < 28% vs >= 28%) e considere o perfil de clientes.\n"
            "3. Verifique se há risco de sublimite estadual/municipal (> R$ 3,6 milhões -> regra `VSN-035`) ou limite global (> R$ 4,8 milhões -> `VSN-034`).\n"
            "4. Compare expressamente: (i) Regime Geral (não-cumulatividade plena), (ii) Simples Nacional no DAS e (iii) Simples Nacional Híbrido (IBS/CBS por fora do DAS, art. 41 da LC 214/2025).\n"
            "5. Entregue tabela comparativa em reais e percentual, análise de competitividade de crédito B2B e recomendação acionável fundamentada em lei."
        )

    # Anexa registro interno de funções para uso direto pela API FastAPI e pelo Copiloto
    server._rfb_adapter = adapter  # type: ignore[attr-defined]
    server._rfb_tool_functions = {  # type: ignore[attr-defined]
        "calcular_regime_geral": calcular_regime_geral,
        "calcular_simples_nacional": calcular_simples_nacional,
        "comparar_regimes_tributarios": comparar_regimes_tributarios,
        "calcular_base_unificada": calcular_base_unificada,
        "consultar_ncm_nbs": consultar_ncm_nbs,
        "consultar_aliquotas_referencia": consultar_aliquotas_referencia,
        "consultar_atividades_simples": consultar_atividades_simples,
        "explicar_erro_fiscal": explicar_erro_fiscal,
        "gerar_validar_xml_tributario": gerar_validar_xml_tributario,
        "gerar_danfse_pdf": gerar_danfse_pdf,
    }
    return server


mcp = create_mcp_server()


async def list_registered_tools_metadata(server: FastMCP | None = None) -> list[dict[str, Any]]:
    """Retorna metadados completos (nome, descrição e JSON Schema de entrada) das 10 ferramentas MCP."""
    srv = server or mcp
    tools = await srv.list_tools()
    return [
        {
            "name": tool.name,
            "description": (tool.description or "").strip(),
            "inputSchema": tool.inputSchema,
        }
        for tool in tools
    ]


async def execute_registered_tool(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    server: FastMCP | None = None,
) -> dict[str, Any]:
    """Executa uma ferramenta registrada diretamente (usado pela API HTTP e pelo Copiloto IA)."""
    srv = server or mcp
    tool_map: dict[str, Any] = getattr(srv, "_rfb_tool_functions", {})
    if tool_name not in tool_map:
        raise KeyError(f"Ferramenta desconhecida: '{tool_name}'. Disponíveis: {', '.join(tool_map.keys())}")
    fn = tool_map[tool_name]
    args = arguments or {}
    # Filtra apenas argumentos aceitos pela assinatura para robustez contra campos extras de LLM
    sig = inspect.signature(fn)
    filtered = {k: v for k, v in args.items() if k in sig.parameters}
    result = fn(**filtered)
    if inspect.isawaitable(result):
        result = await result
    return result


def run_mcp_server(
    transport: Literal["stdio", "streamable-http", "sse"] = "stdio",
    host: str = "0.0.0.0",
    port: int = 8011,
) -> None:
    """Inicia o servidor FastMCP no transporte especificado."""
    srv = create_mcp_server(host=host, port=port)
    srv.run(transport=transport)


if __name__ == "__main__":
    cfg = get_settings()
    run_mcp_server(transport=cfg.mcp_transport, host=cfg.mcp_host, port=cfg.mcp_port)
