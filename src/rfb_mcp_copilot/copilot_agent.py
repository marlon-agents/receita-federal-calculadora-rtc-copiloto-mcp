"""Copiloto Fiscal de IA Zero-Alucinação (PT-BR) — LC 214/2025 e NT 2026.005.

Suporta dois modos de inteligência, ambos 100% ancorados nas 10 ferramentas MCP determinísticas:
1. Function-Calling LLM (Google Gemini ou OpenAI) quando GEMINI_API_KEY ou OPENAI_API_KEY estiverem configuradas.
2. Roteador Determinístico PT-BR de Intenções e Entidades (funciona offline com ZERO chaves de API e serve como fallback seguro).
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from rfb_mcp_copilot.config import Settings, get_settings
from rfb_mcp_copilot.legal_kb import ALIQUOTAS_UF, CCLASSTRIB_CATALOG
from rfb_mcp_copilot.server import (
    SERVER_INSTRUCTIONS,
    create_mcp_server,
    execute_registered_tool,
    list_registered_tools_metadata,
)


class ToolCallTrace(BaseModel):
    """Registro auditável de cada ferramenta determinística executada pelo Copiloto."""

    tool: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)


class CopilotResponse(BaseModel):
    """Resposta estruturada e auditável do Copiloto Fiscal."""

    answer: str
    intent: str
    provider: Literal["gemini", "openai", "deterministic"]
    engine_mode: str = "sandbox"
    tool_calls: list[ToolCallTrace] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


# Mapa de nomes de estados e principais capitais para UF / IBGE
_STATE_NAME_TO_UF: dict[str, tuple[str, str]] = {
    "sao paulo": ("SP", "3550308"),
    "campinas": ("SP", "3509502"),
    "rio de janeiro": ("RJ", "3304557"),
    "minas gerais": ("MG", "3106200"),
    "belo horizonte": ("MG", "3106200"),
    "distrito federal": ("DF", "5300108"),
    "brasilia": ("DF", "5300108"),
    "parana": ("PR", "4106902"),
    "curitiba": ("PR", "4106902"),
    "rio grande do sul": ("RS", "4314902"),
    "porto alegre": ("RS", "4314902"),
    "santa catarina": ("SC", "4205407"),
    "florianopolis": ("SC", "4205407"),
    "bahia": ("BA", "2927408"),
    "salvador": ("BA", "2927408"),
    "pernambuco": ("PE", "2611606"),
    "recife": ("PE", "2611606"),
    "ceara": ("CE", "2304400"),
    "fortaleza": ("CE", "2304400"),
    "goias": ("GO", "5208707"),
    "goiania": ("GO", "5208707"),
    "amazonas": ("AM", "1302603"),
    "manaus": ("AM", "1302603"),
    "para": ("PA", "1501402"),
    "belem": ("PA", "1501402"),
    "espirito santo": ("ES", "3205309"),
    "vitoria": ("ES", "3205309"),
}

_UF_DEFAULT_CITY: dict[str, str] = {
    "SP": "3550308",
    "RJ": "3304557",
    "MG": "3106200",
    "DF": "5300108",
    "PR": "4106902",
    "RS": "4314902",
    "SC": "4205407",
    "BA": "2927408",
    "PE": "2611606",
    "CE": "2304400",
    "GO": "5208707",
    "AM": "1302603",
    "PA": "1501402",
    "ES": "3205309",
}

# Mapeamento semântico de termos de negócio para NCM/NBS/atividade
_KEYWORD_TO_ITEM: list[tuple[tuple[str, ...], dict[str, Any]]] = [
    (("arroz", "cesta basica"), {"ncm": "10063021", "cst": "200", "cclasstrib": "200003", "atividade": "01"}),
    (("feijao",), {"ncm": "07133319", "cst": "200", "cclasstrib": "200003", "atividade": "01"}),
    (("leite",), {"ncm": "04011010", "cst": "200", "cclasstrib": "200003", "atividade": "01"}),
    (("carne", "bovina", "picanha"), {"ncm": "02013000", "cst": "200", "cclasstrib": "200003", "atividade": "01"}),
    (("cerveja", "bebida alcoolica", "alcool"), {"ncm": "22030000", "cst": "000", "cclasstrib": "000001", "atividade": "02", "is_rate": 12.0}),
    (("refrigerante", "bebida acucarada"), {"ncm": "22021000", "cst": "000", "cclasstrib": "000001", "atividade": "02", "is_rate": 8.0}),
    (("cigarro", "tabaco"), {"ncm": "24022000", "cst": "000", "cclasstrib": "000001", "atividade": "02", "is_rate": 25.0}),
    (("automovel", "carro", "veiculo"), {"ncm": "87032310", "cst": "000", "cclasstrib": "000001", "atividade": "01", "is_rate": 5.0}),
    (("medicamento", "remedio", "farmacia"), {"ncm": "30049099", "cst": "200", "cclasstrib": "200001", "atividade": "01"}),
    (("fertilizante", "adubo", "insumo agro"), {"ncm": "31059090", "cst": "200", "cclasstrib": "200035", "atividade": "01"}),
    (("gasolina", "combustivel"), {"ncm": "27101259", "cst": "620", "cclasstrib": "620001", "atividade": "03"}),
    (("livro", "jornal", "periodico"), {"ncm": "49019900", "cst": "410", "cclasstrib": "410001", "atividade": "01"}),
    (("notebook", "computador", "eletronico"), {"ncm": "84713012", "cst": "000", "cclasstrib": "000001", "atividade": "01"}),
    (("educacao", "ensino", "faculdade", "escola", "curso"), {"nbs": "122011200", "cst": "200", "cclasstrib": "200028", "atividade": "06"}),
    (("saude", "clinica", "medico", "medicina", "hospital", "odonto"), {"nbs": "123011100", "cst": "200", "cclasstrib": "200028", "atividade": "10"}),
    (("saas", "software", "tecnologia", "desenvolvimento", " ti ", "sistemas"), {"nbs": "115021000", "cst": "000", "cclasstrib": "000001", "atividade": "11"}),
    (("consultoria",), {"nbs": "114011100", "cst": "000", "cclasstrib": "000001", "atividade": "11"}),
    (("advocacia", "advogado", "juridico"), {"nbs": "113011000", "cst": "200", "cclasstrib": "200038", "atividade": "09"}),
    (("contabilidade", "contador", "auditoria"), {"nbs": "113021000", "cst": "200", "cclasstrib": "200038", "atividade": "06"}),
    (("engenharia", "arquitetura"), {"nbs": "114031100", "cst": "200", "cclasstrib": "200038", "atividade": "11"}),
    (("restaurante", "bar ", "bares", "alimentacao"), {"nbs": "103021000", "cst": "220", "cclasstrib": "220001", "atividade": "01"}),
    (("hotel", "hotelaria", "hospedagem"), {"nbs": "103011000", "cst": "220", "cclasstrib": "220001", "atividade": "06"}),
    (("transporte", "frete"), {"nbs": "106011000", "cst": "000", "cclasstrib": "000001", "atividade": "07"}),
]


def _normalize_ascii(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _parse_br_number(raw: str, suffix: str | None = None) -> float:
    cleaned = raw.strip().replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    elif cleaned.count(".") >= 1:
        parts = cleaned.split(".")
        # Se todos os grupos após o primeiro tiverem 3 dígitos (ex.: 10.000 ou 1.200.000), é separador de milhar
        if all(len(p) == 3 for p in parts[1:]):
            cleaned = "".join(parts)
    val = float(cleaned)
    if suffix:
        s = _normalize_ascii(suffix)
        if s in ("mil", "k"):
            val *= 1_000.0
        elif s in ("milhao", "milhoes", "m", "mi"):
            val *= 1_000_000.0
    return val


def _extract_error_code(text: str) -> str | None:
    match = re.search(r"\b(REG|VSN)[-\s]?(\d{1,3})\b", text, flags=re.IGNORECASE)
    if not match:
        return None
    prefix = match.group(1).upper()
    num = int(match.group(2))
    return f"{prefix}-{num:03d}"


def _extract_year(text: str, default: int = 2027) -> int:
    match = re.search(r"\b(202[6-9]|203[0-5])\b", text)
    if match:
        return int(match.group(1))
    norm = _normalize_ascii(text)
    if "ano-teste" in norm or "ano teste" in norm:
        return 2026
    if "plena" in norm or "pleno" in norm:
        return 2033
    return default


def _extract_uf_city(text: str) -> tuple[str, str]:
    norm = _normalize_ascii(text)
    for name, (uf, ibge) in _STATE_NAME_TO_UF.items():
        if re.search(rf"\b{re.escape(name)}\b", norm):
            return uf, ibge

    # Padrões explícitos de UF: "em SP", "UF RJ", "para MG", "estado PR", "(SP)"
    explicit = re.search(
        r"(?:\b(?:em|no|na|para|uf|estado)\s+|\()([A-Z]{2})(?:\b|\))",
        text,
    )
    if explicit and explicit.group(1) in ALIQUOTAS_UF:
        uf = explicit.group(1)
        return uf, _UF_DEFAULT_CITY.get(uf, "3550308")

    # Fallback para siglas em maiúsculas inequívocas (evitando palavras comuns PT-BR como SE/PA/MA/TO/AL/GO/AM/PR)
    safe_ufs = {"SP", "RJ", "MG", "RS", "SC", "PR", "BA", "PE", "CE", "DF", "ES", "MS", "MT", "RN", "PB", "PI", "RO", "RR", "AC", "AP"}
    for token in re.findall(r"\b([A-Z]{2})\b", text):
        if token in safe_ufs:
            return token, _UF_DEFAULT_CITY.get(token, "3550308")

    return "SP", "3550308"


def _extract_cclasstrib(text: str) -> str | None:
    for m in re.findall(r"\b(\d{6})\b", text):
        if m in CCLASSTRIB_CATALOG:
            return m
    return None


def _extract_ncm_nbs(text: str) -> tuple[str | None, str | None]:
    # Tenta capturar NBS (9 dígitos) ou NCM (8 dígitos), inclusive formatados como 1006.30.21
    nbs_match = re.search(r"\bnbs[:\s#-]*(\d[\d.]{7,11}\d)\b", text, flags=re.IGNORECASE)
    ncm_match = re.search(r"\bncm[:\s#-]*(\d[\d.]{6,10}\d)\b", text, flags=re.IGNORECASE)
    ncm = re.sub(r"\D", "", ncm_match.group(1)) if ncm_match else None
    nbs = re.sub(r"\D", "", nbs_match.group(1)) if nbs_match else None
    if ncm and len(ncm) != 8:
        ncm = None
    if nbs and len(nbs) != 9:
        nbs = None
    if not nbs:
        raw9 = re.findall(r"\b(\d{9})\b", text)
        if raw9:
            nbs = raw9[0]
    if not ncm:
        raw8 = re.findall(r"\b(\d{8})\b", text)
        if raw8:
            ncm = raw8[0]
    return ncm, nbs


def _extract_named_value(text: str, names: list[str]) -> float | None:
    pattern = (
        r"\b(?:"
        + "|".join(re.escape(n) for n in names)
        + r")\b\s*(?:de|=|:)?\s*(?:r\$\s*)?(\d+(?:[.,]\d+)*)\s*(mil|k|milhao|milhoes|milhão|milhões|mi|m)?\b"
    )
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if match:
        return _parse_br_number(match.group(1), match.group(2))
    return None


def _extract_primary_money(text: str) -> float | None:
    # 1. Procura valores explicitamente com R$
    m_rs = re.search(
        r"r\$\s*(\d+(?:[.,]\d+)*)\s*(mil|k|milhao|milhoes|milhão|milhões|mi|m)?\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_rs:
        return _parse_br_number(m_rs.group(1), m_rs.group(2))

    # 2. Procura valores seguidos de "mil" / "milhões" / "reais"
    m_unit = re.search(
        r"\b(\d+(?:[.,]\d+)*)\s*(mil|k|milhao|milhoes|milhão|milhões|reais)\b",
        text,
        flags=re.IGNORECASE,
    )
    if m_unit:
        unit = m_unit.group(2)
        return _parse_br_number(m_unit.group(1), None if unit.lower() == "reais" else unit)

    # 3. Valores após palavras-chave de operação
    named = _extract_named_value(
        text,
        ["valor", "base", "operacao", "operação", "faturamento", "receita", "venda", "servico", "serviço", "vprod"],
    )
    if named is not None:
        return named
    return None


def _extract_fator_r(text: str) -> float | None:
    m = re.search(
        r"fator\s*r\s*(?:de|=|:)?\s*(\d+(?:[.,]\d+)?)\s*(%)?",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        val = _parse_br_number(m.group(1))
        return val / 100.0 if (m.group(2) == "%" or val > 1.0) else val
    return None


def _extract_insumos_pct(text: str) -> float | None:
    m = re.search(
        r"insumos?\s*(?:de|=|:|creditaveis|creditáveis)?\s*(\d+(?:[.,]\d+)?)\s*%",
        text,
        flags=re.IGNORECASE,
    )
    if m:
        return _parse_br_number(m.group(1))
    return None


def _extract_anexo(text: str) -> str | None:
    m = re.search(r"\banexo\s+(I|II|III|IV|V)\b", text, flags=re.IGNORECASE)
    return m.group(1).upper() if m else None


def _extract_xml_block(text: str) -> str | None:
    match = re.search(r"(<\?xml[\s\S]*?>\s*)?<([A-Za-z_][\w:-]*)[\s\S]*?</\2>", text)
    if match:
        return match.group(0).strip()
    return None


def _infer_business_item(text: str) -> dict[str, Any]:
    padded = f" {_normalize_ascii(text)} "
    for keywords, meta in _KEYWORD_TO_ITEM:
        if any(kw in padded for kw in keywords):
            return dict(meta)
    return {}


class FiscalCopilotAgent:
    """Agente Copiloto Fiscal Zero-Alucinação apoiado pelas 10 ferramentas MCP determinísticas."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.server = create_mcp_server(settings=self.settings)

    async def ask(
        self,
        message: str,
        *,
        context: dict[str, Any] | None = None,
        provider: Literal["auto", "deterministic", "gemini", "openai"] = "auto",
    ) -> CopilotResponse:
        """Processa uma pergunta fiscal em linguagem natural PT-BR executando ferramentas determinísticas."""
        chosen = provider
        if chosen == "auto":
            chosen = self.settings.active_llm_provider

        if chosen == "gemini" and self.settings.gemini_api_key:
            try:
                return await self._ask_gemini(message, context=context)
            except Exception:  # noqa: BLE001
                pass
        elif chosen == "openai" and self.settings.openai_api_key:
            try:
                return await self._ask_openai(message, context=context)
            except Exception:  # noqa: BLE001
                pass

        return await self._ask_deterministic(message, context=context)

    # =========================================================================
    # ROTEADOR DETERMINÍSTICO PT-BR (ZERO-ALUCINAÇÃO, ZERO API KEY)
    # =========================================================================

    async def _ask_deterministic(
        self,
        message: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> CopilotResponse:
        ctx = context or {}
        text = message.strip()
        norm = _normalize_ascii(text)

        error_code = _extract_error_code(text)
        xml_inline = _extract_xml_block(text)
        uf, ibge_city = _extract_uf_city(text)
        if ctx.get("uf"):
            uf = str(ctx["uf"]).upper()
        if ctx.get("municipio"):
            ibge_city = str(ctx["municipio"])

        # 1. Explicação de erro fiscal (REG-* / VSN-*)
        if error_code or any(k in norm for k in ("erro reg", "erro vsn", "codigo de erro", "rejeicao", "inconsistencia")):
            query_err = error_code or text
            args = {"codigo_ou_termo": query_err}
            res = await execute_registered_tool("explicar_erro_fiscal", args, server=self.server)
            trace = ToolCallTrace(tool="explicar_erro_fiscal", arguments=args, result=res)
            return self._format_error_response(res, [trace])

        # 2. Emissão de DANFSe PDF
        if "danfse" in norm or ("pdf" in norm and any(k in norm for k in ("nfse", "nfs-e", "nota de servico", "canhoto", "stc"))):
            stc = 0
            if "cancelad" in norm or "stc=1" in norm or "stc 1" in norm:
                stc = 1
            elif "substitu" in norm or "homolog" in norm or "stc=2" in norm or "stc 2" in norm:
                stc = 2
            canhoto = "canhoto" in norm
            args = {"xml_nfse": xml_inline, "stc": stc, "canhoto": canhoto}
            res = await execute_registered_tool("gerar_danfse_pdf", args, server=self.server)
            trace = ToolCallTrace(tool="gerar_danfse_pdf", arguments={**args, "xml_nfse": "<XML>" if xml_inline else None}, result={k: v for k, v in res.items() if k != "pdfBase64"})
            return self._format_danfse_response(res, [trace])

        # 3. Geração / Validação de XML Tributário
        if xml_inline or any(k in norm for k in ("validar xml", "gerar xml", "xml tributario", "xml ibscbs", "grupo ibscbs", "tag ibscbs")):
            if xml_inline and "gerar" not in norm:
                args = {"acao": "validar", "xml_conteudo": xml_inline}
            else:
                year = _extract_year(text, default=2027)
                amount = _extract_primary_money(text) or 1000.0
                inferred = _infer_business_item(text)
                cct = _extract_cclasstrib(text) or inferred.get("cclasstrib", "000001")
                cst = CCLASSTRIB_CATALOG.get(cct, {}).get("cst", inferred.get("cst", "000"))
                tipo = "nfse" if "nfse" in norm or "nfs-e" in norm else ("nfce" if "nfce" in norm else "nfe")
                subtipo = "nota" if "nota" in norm or "completo" in norm else "grupo"
                args = {
                    "acao": "gerar_e_validar",
                    "tipo": tipo,
                    "subtipo": subtipo,
                    "cst": cst,
                    "cclasstrib": cct,
                    "v_bc": amount,
                    "ano": year,
                    "uf": uf,
                }
                if inferred.get("is_rate"):
                    args["v_bc_is"] = amount
                    args["p_is"] = inferred["is_rate"]
            res = await execute_registered_tool("gerar_validar_xml_tributario", args, server=self.server)
            trace = ToolCallTrace(tool="gerar_validar_xml_tributario", arguments=args, result=res)
            return self._format_xml_response(res, [trace])

        # 4. Base de Cálculo Unificada (2026–2033)
        if any(
            k in norm
            for k in (
                "base unificada",
                "base de calculo unificada",
                "vprod",
                "vpis",
                "vcofins",
                "vicms",
                "deduzir pis",
                "deducao de pis",
                "icms na base",
                "pis e cofins na base",
            )
        ):
            year = _extract_year(text, default=2027)
            v_prod = _extract_named_value(text, ["vprod", "produto", "valor", "mercadoria"]) or _extract_primary_money(text) or 1000.0
            v_frete = _extract_named_value(text, ["vfrete", "frete"]) or 0.0
            v_seg = _extract_named_value(text, ["vseg", "seguro"]) or 0.0
            v_outro = _extract_named_value(text, ["voutro", "outras", "outro"]) or 0.0
            v_desc = _extract_named_value(text, ["vdesc", "desconto"]) or 0.0
            v_is = _extract_named_value(text, ["vis", "imposto seletivo", "seletivo"]) or 0.0
            v_pis = _extract_named_value(text, ["vpis", "pis"]) or 0.0
            v_cofins = _extract_named_value(text, ["vcofins", "cofins"]) or 0.0
            v_icms = _extract_named_value(text, ["vicms", "icms"]) or 0.0
            v_fcp = _extract_named_value(text, ["vfcp", "fcp"]) or 0.0
            v_iss = _extract_named_value(text, ["viss", "iss"]) or 0.0
            natureza: Literal["bem", "servico"] = "servico" if ("servico" in norm or v_iss > 0) else "bem"
            tp_doc = 91 if natureza == "servico" else (65 if "nfce" in norm or "65" in norm else 55)
            args = {
                "ano_fato_gerador": year,
                "tipo_documento": tp_doc,
                "natureza": natureza,
                "v_prod": v_prod,
                "v_frete": v_frete,
                "v_seg": v_seg,
                "v_outro": v_outro,
                "v_desc": v_desc,
                "v_is": v_is,
                "v_pis": v_pis,
                "v_cofins": v_cofins,
                "v_icms": v_icms,
                "v_fcp": v_fcp,
                "v_iss": v_iss,
            }
            res = await execute_registered_tool("calcular_base_unificada", args, server=self.server)
            trace = ToolCallTrace(tool="calcular_base_unificada", arguments=args, result=res)
            return self._format_base_unificada_response(res, [trace])

        # 5. Comparação de Regimes Tributários
        if any(
            k in norm
            for k in (
                "compar",
                "vale a pena",
                "melhor regime",
                "qual regime",
                "simples vs",
                "vs simples",
                "simples ou regime",
                "simples ou lucro",
                "regime geral ou simples",
                "planejamento tributario",
                "simples hibrido",
            )
        ):
            year = _extract_year(text, default=2027)
            inferred = _infer_business_item(text)
            ncm, nbs = _extract_ncm_nbs(text)
            ncm = ncm or inferred.get("ncm")
            nbs = nbs or inferred.get("nbs")
            rbt12 = _extract_named_value(text, ["rbt12", "anual", "ano"])
            amount = _extract_primary_money(text)
            if amount is None:
                amount = (rbt12 / 12.0) if rbt12 else 100_000.0
            if rbt12 is None:
                rbt12 = amount * 12.0 if amount <= 400_000.0 else amount
                if amount > 400_000.0 and "mes" not in norm and "mensal" not in norm:
                    amount = round(rbt12 / 12.0, 2)
            fator_r = _extract_fator_r(text)
            insumos = _extract_insumos_pct(text)
            perfil: Literal["B2B", "B2C", "misto"] = (
                "B2C" if "b2c" in norm or "consumidor final" in norm else ("misto" if "misto" in norm else "B2B")
            )
            args = {
                "valor_operacao": amount,
                "rbt12": rbt12,
                "atividade_simples": inferred.get("atividade", "11"),
                "ncm": ncm,
                "nbs": nbs,
                "fator_r": fator_r,
                "percentual_insumos_creditaveis": insumos if insumos is not None else 20.0,
                "perfil_clientes": perfil,
                "ano": year,
                "uf": uf,
                "municipio": ibge_city,
            }
            res = await execute_registered_tool("comparar_regimes_tributarios", args, server=self.server)
            trace = ToolCallTrace(tool="comparar_regimes_tributarios", arguments=args, result=res)
            return self._format_comparacao_response(res, [trace])

        # 6. Consulta Atividades / Anexos do Simples Nacional
        if any(
            k in norm
            for k in (
                "atividades do simples",
                "atividades simples",
                "tabela do simples",
                "anexos do simples",
                "faixas do simples",
                "quais atividades",
                "lista de anexos",
            )
        ):
            anexo = _extract_anexo(text)
            m_cod = re.search(r"atividade\s*(?:codigo|código)?\s*(\d{1,2})\b", norm)
            args = {
                "codigo": m_cod.group(1).zfill(2) if m_cod else None,
                "anexo": anexo,
                "incluir_faixas": True,
            }
            res = await execute_registered_tool("consultar_atividades_simples", args, server=self.server)
            trace = ToolCallTrace(tool="consultar_atividades_simples", arguments=args, result=res)
            return self._format_atividades_simples_response(res, [trace])

        # 7. Cálculo do Simples Nacional (Assistido ou Não-Assistido)
        if any(
            k in norm
            for k in (
                "simples nacional",
                "simples",
                "das",
                "fator r",
                "rbt12",
                "sublimite",
                "nao-assistido",
                "nao assistido",
                "anexo i",
                "anexo ii",
                "anexo iii",
                "anexo iv",
                "anexo v",
            )
        ):
            year = _extract_year(text, default=2027)
            inferred = _infer_business_item(text)
            rbt12 = _extract_named_value(text, ["rbt12", "faturamento anual", "receita anual"]) or 900_000.0
            amount = _extract_primary_money(text) or 50_000.0
            if amount == rbt12 and rbt12 >= 360_000.0:
                amount = round(rbt12 / 12.0, 2)
            fator_r = _extract_fator_r(text)
            anexo = _extract_anexo(text)
            modo: Literal["assistido", "nao-assistido"] = (
                "nao-assistido" if ("nao-assistido" in norm or "nao assistido" in norm or "tpdoc 91" in norm) else "assistido"
            )
            por_fora = any(k in norm for k in ("por fora", "hibrid", "regime regular de ibs"))
            args: dict[str, Any] = {
                "valor_operacao": amount,
                "rbt12": rbt12,
                "atividade": inferred.get("atividade", "11"),
                "anexo": anexo,
                "fator_r": fator_r,
                "ano": year,
                "uf": uf,
                "municipio": ibge_city,
                "modo": modo,
                "reg_ap_trib_sn": 2 if por_fora else 1,
                "reg_ap_ibs_cbs_sn": 2 if por_fora else 1,
            }
            if modo == "nao-assistido":
                anx_key = f"anexo{anexo or ('III' if (fator_r or 0.0) >= 0.28 else 'V')}"
                args["tp_doc"] = 91
                args["aliquotas_efetivas"] = {
                    "fatorR": fator_r if fator_r is not None else 0.30,
                    "impedimentoSublimite": rbt12 > 3_600_000.0,
                    anx_key: 11.50,
                }
            res = await execute_registered_tool("calcular_simples_nacional", args, server=self.server)
            trace = ToolCallTrace(tool="calcular_simples_nacional", arguments=args, result=res)
            return self._format_simples_response(res, [trace])

        # 8. Alíquotas de Referência e Cronograma de Transição
        has_money = _extract_primary_money(text) is not None
        if (
            any(k in norm for k in ("aliquota", "cronograma", "transicao", "2026 a 2033", "2026-2033", "taxa de cbs", "taxa de ibs"))
            and not has_money
        ):
            year = _extract_year(text, default=2026 if "transicao" in norm or "cronograma" in norm else 2027)
            incluir_crono = any(k in norm for k in ("cronograma", "transicao", "2026 a 2033", "2026-2033", "todos os anos"))
            args = {
                "uf": uf,
                "municipio": ibge_city,
                "ano": year,
                "incluir_cronograma": incluir_crono,
            }
            res = await execute_registered_tool("consultar_aliquotas_referencia", args, server=self.server)
            trace = ToolCallTrace(tool="consultar_aliquotas_referencia", arguments=args, result=res)
            return self._format_aliquotas_response(res, [trace])

        # 9. Consulta NCM / NBS (sem valor para cálculo)
        ncm, nbs = _extract_ncm_nbs(text)
        inferred = _infer_business_item(text)
        if not has_money and (
            ncm
            or nbs
            or any(k in norm for k in ("consultar ncm", "consultar nbs", "qual cst", "qual cclasstrib", "enquadramento", "cesta basica", "imposto seletivo sobre", "reducao para"))
        ):
            termo_busca = ncm or nbs or inferred.get("ncm") or inferred.get("nbs") or text
            args = {"codigo_ou_termo": termo_busca, "tipo": "ncm" if ncm else ("nbs" if nbs else "auto")}
            res = await execute_registered_tool("consultar_ncm_nbs", args, server=self.server)
            trace = ToolCallTrace(tool="consultar_ncm_nbs", arguments=args, result=res)
            return self._format_ncm_nbs_response(res, [trace])

        # 10. Cálculo do Regime Geral (CBS + IBS + IS)
        if has_money or any(k in norm for k in ("calcul", "simul", "cbs", "ibs", "imposto seletivo", "regime geral", "regime regular")):
            year = _extract_year(text, default=2027)
            amount = _extract_primary_money(text) or 10_000.0
            ncm_eff = ncm or inferred.get("ncm")
            nbs_eff = nbs or (None if ncm_eff else inferred.get("nbs"))
            cct = _extract_cclasstrib(text) or inferred.get("cclasstrib")
            cst = CCLASSTRIB_CATALOG[cct]["cst"] if (cct and cct in CCLASSTRIB_CATALOG) else inferred.get("cst")
            item: dict[str, Any] = {"numero": 1, "baseCalculo": amount}
            if ncm_eff:
                item["ncm"] = ncm_eff
            elif nbs_eff:
                item["nbs"] = nbs_eff
            else:
                item["ncm"] = "84713012"
            if cst:
                item["cst"] = cst
            if cct:
                item["cClassTrib"] = cct
            if inferred.get("is_rate") and year >= 2027:
                item["impostoSeletivo"] = {
                    "cstIS": "000",
                    "cClassTribIS": "000001",
                    "aliquotaAdValorem": inferred["is_rate"],
                }

            args = {
                "itens": [item],
                "uf": uf,
                "municipio": ibge_city,
                "ano": year,
            }
            res = await execute_registered_tool("calcular_regime_geral", args, server=self.server)
            trace = ToolCallTrace(tool="calcular_regime_geral", arguments=args, result=res)
            return self._format_regime_geral_response(res, [trace])

        # Fallback guiado (consulta alíquotas de referência 2026–2033 para manter resposta 100% determinística)
        args = {"uf": uf, "municipio": ibge_city, "ano": 2026, "incluir_cronograma": True}
        res = await execute_registered_tool("consultar_aliquotas_referencia", args, server=self.server)
        trace = ToolCallTrace(tool="consultar_aliquotas_referencia", arguments=args, result=res)
        al = res["aliquotas"]
        answer = (
            "Sou o **Copiloto Fiscal RFB RTC (Zero-Alucinação)** para a Reforma Tributária Brasileira (LC 214/2025 e NT 2026.005).\n\n"
            f"Referência atual ({al['uf']}, ano-teste {al['ano']}): CBS **{al['aliquota_cbs']:.2f}%** + "
            f"IBS UF **{al['aliquota_ibs_uf']:.2f}%** + IBS Mun **{al['aliquota_ibs_mun']:.2f}%** = **{al['aliquota_combinada']:.2f}%**.\n\n"
            "Exemplos de perguntas que posso resolver determinísticamente agora:\n"
            "- *\"Explique o erro REG-011\"* ou *\"Como corrigir VSN-035?\"*\n"
            "- *\"Calcule CBS, IBS e Imposto Seletivo em 2027 para cerveja NCM 22030000 no valor de R$ 10.000 em SP\"*\n"
            "- *\"Compare Regime Geral vs Simples Nacional para empresa de SaaS faturando R$ 100 mil/mês com Fator R de 30% em 2027\"*\n"
            "- *\"Calcule a base unificada em 2027 para vProd=1000, vPIS=16.50, vCOFINS=76, vICMS=180, vIS=120\"*\n"
            "- *\"Gere e valide o XML IBSCBS para serviço de educação R$ 5.000 em 2027\"*\n"
            "- *\"Gere o DANFSe PDF com canhoto\"*"
        )
        return CopilotResponse(
            answer=answer,
            intent="ajuda_geral",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=[trace],
            citations=[al["fundamento_legal"]],
            data=res,
        )

    # =========================================================================
    # BACKENDS LLM COM FUNCTION-CALLING REAL (GEMINI & OPENAI)
    # =========================================================================

    async def _ask_gemini(
        self,
        message: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> CopilotResponse:
        tools_meta = await list_registered_tools_metadata(self.server)
        declarations = [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": self._sanitize_schema_for_gemini(t["inputSchema"]),
            }
            for t in tools_meta
        ]
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        contents: list[dict[str, Any]] = [
            {
                "role": "user",
                "parts": [{"text": f"{message}\n\nContexto adicional: {json.dumps(context or {}, ensure_ascii=False)}"}],
            }
        ]
        traces: list[ToolCallTrace] = []
        engine_mode = "sandbox"

        async with httpx.AsyncClient(timeout=25.0) as client:
            for _ in range(4):
                resp = await client.post(
                    url,
                    params={"key": self.settings.gemini_api_key},
                    json={
                        "system_instruction": {"parts": [{"text": SERVER_INSTRUCTIONS}]},
                        "contents": contents,
                        "tools": [{"functionDeclarations": declarations}],
                    },
                )
                resp.raise_for_status()
                body = resp.json()
                parts = body["candidates"][0]["content"]["parts"]
                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    answer = "\n".join(p.get("text", "") for p in parts if "text" in p).strip()
                    return CopilotResponse(
                        answer=answer or "Consulta concluída.",
                        intent="llm_function_calling",
                        provider="gemini",
                        engine_mode=engine_mode,
                        tool_calls=traces,
                        citations=["LC 214/2025", "NT 2026.005"],
                        data=traces[-1].result if traces else {},
                    )
                contents.append({"role": "model", "parts": parts})
                fn_response_parts = []
                for fc in fn_calls:
                    t_name = fc["name"]
                    t_args = fc.get("args") or {}
                    t_res = await execute_registered_tool(t_name, t_args, server=self.server)
                    engine_mode = t_res.get("engine_mode", engine_mode)
                    traces.append(ToolCallTrace(tool=t_name, arguments=t_args, result=t_res))
                    fn_response_parts.append(
                        {"functionResponse": {"name": t_name, "response": t_res}}
                    )
                contents.append({"role": "user", "parts": fn_response_parts})

        return await self._ask_deterministic(message, context=context)

    async def _ask_openai(
        self,
        message: str,
        *,
        context: dict[str, Any] | None = None,
    ) -> CopilotResponse:
        tools_meta = await list_registered_tools_metadata(self.server)
        openai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["inputSchema"],
                },
            }
            for t in tools_meta
        ]
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SERVER_INSTRUCTIONS},
            {
                "role": "user",
                "content": f"{message}\n\nContexto adicional: {json.dumps(context or {}, ensure_ascii=False)}",
            },
        ]
        traces: list[ToolCallTrace] = []
        engine_mode = "sandbox"

        async with httpx.AsyncClient(timeout=25.0) as client:
            for _ in range(4):
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.openai_api_key}"},
                    json={
                        "model": self.settings.openai_model,
                        "messages": messages,
                        "tools": openai_tools,
                        "tool_choice": "auto",
                    },
                )
                resp.raise_for_status()
                choice = resp.json()["choices"][0]["message"]
                tool_calls = choice.get("tool_calls") or []
                if not tool_calls:
                    return CopilotResponse(
                        answer=(choice.get("content") or "").strip(),
                        intent="llm_function_calling",
                        provider="openai",
                        engine_mode=engine_mode,
                        tool_calls=traces,
                        citations=["LC 214/2025", "NT 2026.005"],
                        data=traces[-1].result if traces else {},
                    )
                messages.append(choice)
                for tc in tool_calls:
                    t_name = tc["function"]["name"]
                    t_args = json.loads(tc["function"].get("arguments") or "{}")
                    t_res = await execute_registered_tool(t_name, t_args, server=self.server)
                    engine_mode = t_res.get("engine_mode", engine_mode)
                    traces.append(ToolCallTrace(tool=t_name, arguments=t_args, result=t_res))
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": json.dumps(t_res, ensure_ascii=False),
                        }
                    )

        return await self._ask_deterministic(message, context=context)

    @staticmethod
    def _sanitize_schema_for_gemini(schema: dict[str, Any]) -> dict[str, Any]:
        """Remove campos JSON Schema que o endpoint Gemini não aceita (ex.: additionalProperties, default, anyOf)."""
        cleaned: dict[str, Any] = {"type": "object", "properties": {}}
        props = schema.get("properties") or {}
        for name, prop in props.items():
            p_type = prop.get("type")
            if not p_type and "anyOf" in prop:
                types = [x.get("type") for x in prop["anyOf"] if x.get("type") and x.get("type") != "null"]
                p_type = types[0] if types else "string"
            cleaned["properties"][name] = {
                "type": p_type or "string",
                "description": prop.get("description", name),
            }
        if schema.get("required"):
            cleaned["required"] = schema["required"]
        return cleaned

    # =========================================================================
    # FORMATADORES PT-BR COM NÚMEROS EXATOS E CITAÇÃO LEGAL
    # =========================================================================

    def _format_error_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        err = res.get("erro")
        if err:
            passos = "\n".join(f"  {i}. {p}" for i, p in enumerate(err["como_corrigir"], start=1))
            answer = (
                f"### Diagnóstico Fiscal — `{err['codigo']}` ({err['severidade']})\n\n"
                f"**Título:** {err['titulo']}\n"
                f"**Módulo:** {err['modulo']}\n\n"
                f"**O que significa:** {err['descricao']}\n\n"
                f"**Causa provável:** {err['causa_provavel']}\n"
                f"**Campos afetados:** `{', '.join(err['campos_afetados'])}`\n\n"
                f"**Como corrigir:**\n{passos}\n\n"
                f"**Exemplo corrigido:**\n```json\n{err['exemplo_correcao']}\n```\n\n"
                f"**Base legal:** {err['fundamento_legal']}"
            )
            citations = [err["fundamento_legal"]]
        elif res.get("relacionados"):
            linhas = "\n".join(f"- **`{e['codigo']}`**: {e['titulo']}" for e in res["relacionados"])
            answer = (
                "Encontrei os seguintes códigos de erro relacionados no catálogo oficial RFB RTC:\n\n"
                f"{linhas}\n\nInforme o código exato (ex.: `REG-011`, `VSN-031`, `VSN-035`) para ver a correção detalhada."
            )
            citations = ["NT 2026.005 — Catálogo Oficial REG-001..REG-020 e VSN-001..VSN-040"]
        else:
            answer = (
                "Código de erro não encontrado no catálogo oficial (`REG-001`..`REG-020` e `VSN-001`..`VSN-040`). "
                "Informe o código completo, por exemplo: `REG-011`, `VSN-031`, `VSN-035`, `VSN-036`, `VSN-039` ou `VSN-040`."
            )
            citations = ["NT 2026.005"]

        return CopilotResponse(
            answer=answer,
            intent="explicar_erro_fiscal",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=citations,
            data=res,
        )

    def _format_regime_geral_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        tot = res["total"]
        obj = res["objetos"][0] if res.get("objetos") else {}
        if obj.get("estadoItem") == "INCONSISTENCIA_ENTRADA":
            erros_txt = "\n".join(f"- **`{e['codigo']}`**: {e['mensagem']}" for e in obj.get("erros", []))
            answer = (
                f"### Operação Bloqueada — `INCONSISTENCIA_ENTRADA`\n\n"
                f"O motor determinístico RFB detectou inconsistência no item {obj.get('nObj')}:\n{erros_txt}\n\n"
                f"**Base legal:** {'; '.join(res.get('fundamentoLegal', []))}"
            )
        else:
            mem = "\n".join(f"- {m}" for m in obj.get("memoriaCalculo", []))
            answer = (
                f"### Cálculo Regime Geral — Ano {res['ano']} ({res['uf']}) [{res['engine_mode']}]\n\n"
                f"- **Fase de transição:** {res['faseTransicao']}\n"
                f"- **Item:** `{obj.get('ncm') or obj.get('nbs')}` | CST `{obj.get('cst')}` | cClassTrib `{obj.get('cClassTrib')}`\n"
                f"- **Base IBS/CBS (`vBC`):** R$ {tot['vBC']:,.2f}\n"
                f"- **Imposto Seletivo (`vIS`):** R$ {tot['vIS']:,.2f}\n"
                f"- **CBS (`vCBS`):** R$ {tot['vCBS']:,.2f}\n"
                f"- **IBS UF (`vIBSUF`):** R$ {tot['vIBSUF']:,.2f}\n"
                f"- **IBS Municipal (`vIBSMun`):** R$ {tot['vIBSMun']:,.2f}\n"
                f"- **Total de Tributos:** **R$ {tot['vTotalTributos']:,.2f}** (Alíquota efetiva: **{tot['aliquotaEfetivaTotalPct']:.2f}%**)\n\n"
                f"**Memória de cálculo:**\n{mem}\n\n"
                f"**Base legal:** {'; '.join(res.get('fundamentoLegal', []))}"
            )
        return CopilotResponse(
            answer=answer,
            intent="calcular_regime_geral",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=res.get("fundamentoLegal", []),
            data=res,
        )

    def _format_simples_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        enq = res["enquadramento"]
        das = res["tributosDAS"]
        fora = res["tributosForaDAS"]
        cred = res["creditoTransferivelB2B"]
        diags = res.get("diagnosticos", [])
        diags_txt = (
            "\n\n**Diagnósticos `VSN-*`:**\n"
            + "\n".join(f"- **`{d['codigo']}`** ({d['severidade']}): {d['mensagem']}" for d in diags)
            if diags
            else ""
        )
        fator_str = f"{enq['fatorR'] * 100:.2f}%" if enq.get("fatorR") is not None else "N/A"
        answer = (
            f"### Apuração Simples Nacional ({res['modo']}) — Ano {res['ano']} ({res['uf']})\n\n"
            f"- **Atividade:** `{res['atividade']['codigo']}` — {res['atividade']['descricao']}\n"
            f"- **Anexo efetivo:** **Anexo {enq['anexoEfetivo']}** (Faixa {enq['faixa']} | RBT12 R$ {enq['rbt12']:,.2f} | Fator R: {fator_str})\n"
            f"- **Alíquota efetiva DAS:** **{enq['aliquotaEfetivaDASPct']:.2f}%**\n"
            f"- **Total DAS:** R$ {das['totalDAS']:,.2f} (IRPJ/CSLL/CPP: R$ {das['irpjCsllCppOutros']:,.2f} | CBS: R$ {das['parcelaCBS']:,.2f} | IBS: R$ {das['parcelaIBS']:,.2f})\n"
            f"- **Tributos fora do DAS:** R$ {fora['totalForaDAS']:,.2f} (CBS: R$ {fora['vCBS']:,.2f} | IBS: R$ {fora['vIBS']:,.2f})\n"
            f"- **Total Geral de Tributos:** **R$ {res['resumo']['totalTributos']:,.2f}** (Carga efetiva: **{res['resumo']['cargaTributariaEfetivaPct']:.2f}%**)\n"
            f"- **Crédito transferível B2B:** R$ {cred['valor']:,.2f} ({cred['percentualOperacao']:.2f}%) — {cred['regra']}"
            f"{diags_txt}\n\n"
            f"**Base legal:** {'; '.join(res.get('fundamentoLegal', []))}"
        )
        return CopilotResponse(
            answer=answer,
            intent="calcular_simples_nacional",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=res.get("fundamentoLegal", []),
            data=res,
        )

    def _format_comparacao_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        linhas = [
            "| Cenário | Tributos Líquidos | Carga Efetiva | Crédito B2B Transferível | Elegível |",
            "|---|---:|---:|---:|:---:|",
        ]
        for c in res["cenarios"]:
            linhas.append(
                f"| {c['nome']} | R$ {c['tributosLiquidos']:,.2f} | {c['cargaLiquidaPct']:.2f}% | "
                f"R$ {c['creditoTransferivelB2B']:,.2f} | {'Sim' if c['elegivel'] else 'Não'} |"
            )
        tabela = "\n".join(linhas)
        answer = (
            f"### Comparativo de Regimes Tributários — {res['parametros']['ano']} ({res['parametros']['uf']})\n\n"
            f"{tabela}\n\n"
            f"**Recomendação técnica:** {res['recomendacaoTecnica']}\n\n"
            f"**Base legal:** {'; '.join(res.get('fundamentoLegal', []))}"
        )
        return CopilotResponse(
            answer=answer,
            intent="comparar_regimes_tributarios",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=res.get("fundamentoLegal", []),
            data=res,
        )

    def _format_base_unificada_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        avisos = (
            "\n\n**Avisos de Vigência:**\n" + "\n".join(f"- {a}" for a in res["avisos"])
            if res.get("avisos")
            else ""
        )
        mem = "\n".join(f"- {m}" for m in res.get("memoriaCalculo", []))
        answer = (
            f"### Base de Cálculo Unificada — Ano {res['anoFatoGerador']} ({res['faseTransicao']})\n\n"
            f"- **Base Regime Geral (`baseRG` — IBS/CBS):** **R$ {res['baseRG']:,.2f}**\n"
            f"- **Base Imposto Seletivo (`baseIS`):** **R$ {res['baseIS']:,.2f}**\n"
            f"- **Base Simples Nacional (`baseSN`):** **R$ {res['baseSN']:,.2f}**\n\n"
            f"**Memória de cálculo:**\n{mem}"
            f"{avisos}\n\n"
            f"**Base legal:** {'; '.join(res.get('fundamentoLegal', []))}"
        )
        return CopilotResponse(
            answer=answer,
            intent="calcular_base_unificada",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=res.get("fundamentoLegal", []),
            data=res,
        )

    def _format_ncm_nbs_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        if res["resultados"]:
            itens_txt = []
            cits = []
            for r in res["resultados"][:5]:
                is_str = f"Sim ({r['aliquota_is_ref']:.1f}% ref.)" if r["sujeito_is"] else "Não"
                itens_txt.append(
                    f"- **`{r['tipo']} {r['codigo']}`** — {r['descricao']}\n"
                    f"  - CST padrão: `{r['cst_padrao']}` | `cClassTrib`: `{r['cClassTrib_padrao']}` | Redução: **{r['reducao_pct']:.0f}%** | Imposto Seletivo: **{is_str}**\n"
                    f"  - Simples Nacional: Anexo **{r['anexo_simples_padrao']}** (Atividade `{r['atividade_simples_padrao']}` | Fator R: {'Sim' if r['sujeito_fator_r'] else 'Não'})\n"
                    f"  - Base legal: {r['fundamento_legal']}"
                )
                cits.append(r["fundamento_legal"])
            answer = f"### Enquadramento NCM/NBS — `{res['consulta']}`\n\n" + "\n".join(itens_txt)
        else:
            answer = f"Nenhum código específico encontrado para `{res['consulta']}`.\n\n{res['dica']}"
            cits = ["LC 214/2025, arts. 4º a 15"]
        return CopilotResponse(
            answer=answer,
            intent="consultar_ncm_nbs",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=cits,
            data=res,
        )

    def _format_aliquotas_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        al = res["aliquotas"]
        crono_txt = ""
        if res.get("cronogramaTransicao"):
            linhas = ["\n\n| Ano | Fase | CBS | IBS UF | IBS Mun | Total |", "|---:|---|---:|---:|---:|---:|"]
            for c in res["cronogramaTransicao"]:
                linhas.append(
                    f"| {c['ano']} | {c['fase']} | {c['aliquota_cbs_ref']:.2f}% | "
                    f"{c['aliquota_ibs_uf_ref']:.2f}% | {c['aliquota_ibs_mun_ref']:.2f}% | **{c['aliquota_combinada_ref']:.2f}%** |"
                )
            crono_txt = "\n".join(linhas)
        answer = (
            f"### Alíquotas de Referência — {al['ano']} ({al['uf_nome']} / {al['uf']})\n\n"
            f"- **Fase:** {al['fase_transicao']}\n"
            f"- **CBS:** **{al['aliquota_cbs']:.2f}%**\n"
            f"- **IBS Estadual (UF):** **{al['aliquota_ibs_uf']:.2f}%**\n"
            f"- **IBS Municipal:** **{al['aliquota_ibs_mun']:.2f}%**\n"
            f"- **Alíquota combinada IVA Dual:** **{al['aliquota_combinada']:.2f}%**\n"
            f"- **Imposto Seletivo vigente:** {'Sim' if al['imposto_seletivo_vigente'] else 'Não (inicia em 2027)'}"
            f"{crono_txt}\n\n"
            f"**Base legal:** {al['fundamento_legal']}"
        )
        return CopilotResponse(
            answer=answer,
            intent="consultar_aliquotas_referencia",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=[al["fundamento_legal"]],
            data=res,
        )

    def _format_atividades_simples_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        linhas = [
            f"- **`{a['codigo']}`** (Anexo **{a['anexo']}**{' / III c/ Fator R' if a['sujeito_fator_r'] else ''}): {a['descricao']}"
            for a in res["atividades"]
        ]
        answer = (
            f"### Catálogo de Atividades do Simples Nacional ({res['totalAtividades']} encontradas)\n\n"
            + "\n".join(linhas)
            + f"\n\n**Regra Fator R:** {res['regraFatorR']}\n"
            + f"**Sublimite Estadual/Municipal:** R$ {res['sublimiteEstadualMunicipal']:,.2f} | **Teto Global:** R$ {res['limiteGlobalSimples']:,.2f}"
        )
        return CopilotResponse(
            answer=answer,
            intent="consultar_atividades_simples",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=["LC 123/2006, art. 18 e Anexos I a V", "LC 214/2025, art. 41"],
            data=res,
        )

    def _format_xml_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        val = res.get("validacao") or {}
        status = "VÁLIDO (NT 2026.005)" if res.get("valido") else "INVÁLIDO"
        erros_txt = ""
        if val.get("erros"):
            erros_txt = "\n\n**Erros de validação encontrados:**\n" + "\n".join(
                f"- Linha {e['linha']}, Coluna {e['coluna']} [`{e['codigo']}`]: {e['mensagem']}"
                for e in val["erros"]
            )
        xml_preview = f"\n\n```xml\n{res['xml']}\n```" if res.get("xml") else ""
        answer = (
            f"### XML Tributário IBS/CBS — Status: **{status}**\n"
            f"**Ação:** `{res['acao']}` | **Tipo:** `{res['tipo']}` ({res['subtipo']})"
            f"{erros_txt}{xml_preview}\n\n"
            f"**Base legal:** {res['fundamentoLegal']}"
        )
        return CopilotResponse(
            answer=answer,
            intent="gerar_validar_xml_tributario",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=[res["fundamentoLegal"]],
            data=res,
        )

    def _format_danfse_response(self, res: dict[str, Any], traces: list[ToolCallTrace]) -> CopilotResponse:
        nf = res["resumoNfse"]
        answer = (
            f"### DANFSe PDF Gerado com Sucesso (`%PDF-` válido)\n\n"
            f"- **Número NFS-e:** `{nf['numero']}` | **Situação (`stc={res['stc']}`):** `{res['situacao']}` | **Canhoto:** {'Sim' if res['canhoto'] else 'Não'}\n"
            f"- **Prestador:** {nf['prestador_nome']} ({nf['prestador_cnpj']})\n"
            f"- **Tomador:** {nf['tomador_nome']} ({nf['tomador_cnpj']})\n"
            f"- **Serviço (NBS `{nf['c_nbs']}`):** R$ {nf['v_serv']} | CBS: R$ {nf['v_cbs']} | IBS UF: R$ {nf['v_ibs_uf']} | IBS Mun: R$ {nf['v_ibs_mun']}\n"
            f"- **Tamanho:** {res['tamanhoBytes']:,} bytes | **SHA-256:** `{res['sha256'][:16]}...`\n"
            f"- **Base64 disponível no campo `data.pdfBase64` da resposta.**"
        )
        return CopilotResponse(
            answer=answer,
            intent="gerar_danfse_pdf",
            provider="deterministic",
            engine_mode=res.get("engine_mode", "sandbox"),
            tool_calls=traces,
            citations=["Padrão Nacional NFS-e / calculadora-rtc-gerador-danfse", "LC 214/2025"],
            data=res,
        )
