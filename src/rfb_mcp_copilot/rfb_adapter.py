"""Adaptador Híbrido RFB RTC (auto | live | sandbox) — LC 214/2025 e NT 2026.005.

Implementa os contratos oficiais das 3 calculadoras da Receita Federal:
1. calculadora-rtc-regime-regular (CBS, IBS UF/Mun, Imposto Seletivo, memoriaCalculo, XML)
2. calculadora-rtc-simples-nacional (Observabilidade Assistido & Não-Assistido, Fator R, Sublimite, VSN-*)
3. calculadora-rtc-gerador-danfse (Geração real de PDF DANFSe a partir de XML NFS-e)
além de suporte opcional a RFB_GATEWAY_URL.
"""

from __future__ import annotations

import base64
import hashlib
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
from fpdf import FPDF
from lxml import etree

from rfb_mcp_copilot.config import Settings, get_settings
from rfb_mcp_copilot.legal_kb import (
    ALIQUOTAS_MUNICIPIOS,
    ALIQUOTAS_UF,
    ANEXOS_SIMPLES,
    ATIVIDADES_SIMPLES,
    CCLASSTRIB_CATALOG,
    CST_CATALOG,
    ERROR_CATALOG,
    NBS_CATALOG,
    NCM_CATALOG,
    TRANSICAO_LC214,
    get_aliquotas_para_ano,
    get_transicao_ano,
    lookup_error,
    resolve_municipio,
)

SAMPLE_NFSE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse" versao="1.00">
  <infNFSe Id="NFS35503082027000000001">
    <nNFSe>202700000042</nNFSe>
    <serie>1</serie>
    <dhEmi>2027-03-15T14:25:00-03:00</dhEmi>
    <dCompet>2027-03-01</dCompet>
    <xLocEmi>Sao Paulo - SP</xLocEmi>
    <xLocPrestacao>Sao Paulo - SP</xLocPrestacao>
    <emit>
      <CNPJ>12345678000195</CNPJ>
      <xNome>TECH FISCAL SOLUCOES EM SOFTWARE LTDA</xNome>
      <IM>45678901</IM>
      <enderNac>
        <xLgr>Av. Paulista, 1500 - Bela Vista</xLgr>
        <xMun>Sao Paulo</xMun>
        <UF>SP</UF>
      </enderNac>
    </emit>
    <toma>
      <CNPJ>98765432000188</CNPJ>
      <xNome>INDUSTRIA BRASIL EXEMPLO S.A.</xNome>
      <enderNac>
        <xLgr>Rua Funchal, 400 - Vila Olimpia</xLgr>
        <xMun>Sao Paulo</xMun>
        <UF>SP</UF>
      </enderNac>
    </toma>
    <serv>
      <cNBS>115021000</cNBS>
      <xDescServ>Licenciamento de plataforma SaaS de conformidade fiscal e integracao RTC LC 214/2025 - Competencia 03/2027.</xDescServ>
    </serv>
    <valores>
      <vServ>25000.00</vServ>
      <vDesc>0.00</vDesc>
      <vBC>25000.00</vBC>
      <pISS>2.00</pISS>
      <vISS>500.00</vISS>
      <vLiq>25000.00</vLiq>
    </valores>
    <IBSCBS>
      <CST>000</CST>
      <cClassTrib>000001</cClassTrib>
      <gIBSCBS>
        <vBC>24500.00</vBC>
        <gIBSUF>
          <pIBSUF>0.05</pIBSUF>
          <vIBSUF>12.25</vIBSUF>
        </gIBSUF>
        <gIBSMun>
          <pIBSMun>0.05</pIBSMun>
          <vIBSMun>12.25</vIBSMun>
        </gIBSMun>
        <gCBS>
          <pCBS>8.80</pCBS>
          <vCBS>2156.00</vCBS>
        </gCBS>
      </gIBSCBS>
    </IBSCBS>
  </infNFSe>
</NFSe>
""".strip()


class RFBLiveConnectionError(RuntimeError):
    """Erro disparado quando RFB_MODE=live e o serviço oficial está indisponível."""


def _round2(value: float | Decimal) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _round4(value: float | Decimal) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP))


def _digits_only(value: str | int | None) -> str:
    if value is None:
        return ""
    return re.sub(r"\D", "", str(value))


def _safe_pdf_text(text: str) -> str:
    """Garante compatibilidade com fontes padrão Latin-1 (Helvetica) do fpdf2."""
    replacements = {
        "\u2013": "-",
        "\u2014": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u00a0": " ",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _extract_year(dh_fato_gerador: str | None, ano: int | None) -> int:
    if ano is not None:
        return int(ano)
    if dh_fato_gerador:
        match = re.match(r"^(\d{4})", str(dh_fato_gerador).strip())
        if match:
            return int(match.group(1))
    return 2026


class RFBAdapter:
    """Motor híbrido assíncrono para os contratos oficiais RFB RTC."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    def _build_live_url(self, service: Literal["regime_geral", "simples", "danfse"], path: str) -> str:
        if self.settings.rfb_gateway_url:
            gateway_map = {
                ("regime_geral", "/regime-geral"): "/v1/regime-geral/calcular",
                ("regime_geral", "/base-unificada"): "/v1/base-calculo/unificada",
                ("regime_geral", "/xml/generate"): "/v1/xml/generate",
                ("regime_geral", "/xml/validate"): "/v1/xml/validate",
                ("simples", "/observabilidade/simples-nacional"): "/v1/simples-nacional/observabilidade",
                ("simples", "/nao-assistido"): "/v1/simples-nacional/nao-assistido",
                ("danfse", "/danfse/pdf"): "/v1/danfse/pdf",
            }
            mapped = gateway_map.get((service, path), path)
            return f"{self.settings.rfb_gateway_url}{mapped}"

        base = {
            "regime_geral": self.settings.rfb_regime_regular_url,
            "simples": self.settings.rfb_simples_nacional_url,
            "danfse": self.settings.rfb_danfse_url,
        }[service]
        return f"{base}{path}"

    async def _try_live_request(
        self,
        service: Literal["regime_geral", "simples", "danfse"],
        path: str,
        *,
        json_payload: dict[str, Any] | None = None,
        raw_content: bytes | None = None,
        content_type: str = "application/json",
        params: dict[str, Any] | None = None,
        expect_bytes: bool = False,
    ) -> tuple[bool, Any, str | None]:
        mode = self.settings.rfb_mode
        if mode == "sandbox":
            return False, None, "RFB_MODE=sandbox"

        url = self._build_live_url(service, path)
        timeout = httpx.Timeout(
            connect=min(1.2, self.settings.rfb_timeout_seconds),
            read=self.settings.rfb_timeout_seconds,
            write=self.settings.rfb_timeout_seconds,
            pool=self.settings.rfb_timeout_seconds,
        )
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                if raw_content is not None:
                    resp = await client.post(
                        url,
                        content=raw_content,
                        params=params,
                        headers={"Content-Type": content_type},
                    )
                else:
                    resp = await client.post(
                        url,
                        json=json_payload,
                        params=params,
                        headers={"Content-Type": content_type},
                    )
            if resp.status_code == 200:
                if expect_bytes:
                    return True, resp.content, None
                return True, resp.json(), None
            reason = f"HTTP {resp.status_code} de {url}"
        except Exception as exc:  # noqa: BLE001
            reason = f"Serviço live indisponível ({url}): {exc.__class__.__name__}"

        if mode == "live":
            raise RFBLiveConnectionError(
                f"Falha em modo RFB_MODE=live ao chamar {url}: {reason}"
            )
        return False, None, reason

    # =========================================================================
    # 1. REGIME GERAL (CBS + IBS UF/MUN + IMPOSTO SELETIVO + MEMÓRIA DE CÁLCULO)
    # =========================================================================

    async def calcular_regime_geral(
        self,
        itens: list[dict[str, Any]],
        uf: str = "SP",
        municipio: str | int = "3550308",
        dh_fato_gerador: str | None = None,
        ano: int | None = None,
        operacao_id: str = "op-rtc-001",
        versao: str = "1.0.0",
    ) -> dict[str, Any]:
        """Calcula CBS, IBS (UF/Mun) e Imposto Seletivo no contrato oficial RFB Regime Regular."""
        year = _extract_year(dh_fato_gerador, ano)
        dh_str = dh_fato_gerador or f"{year}-06-15T12:00:00-03:00"
        uf_norm = (uf or "SP").strip().upper()
        mun_str = str(municipio)

        live_payload = {
            "id": operacao_id,
            "versao": versao,
            "dhFatoGerador": dh_str,
            "uf": uf_norm,
            "municipio": int(mun_str) if mun_str.isdigit() else mun_str,
            "itens": itens,
        }
        ok, live_data, fallback_reason = await self._try_live_request(
            "regime_geral", "/regime-geral", json_payload=live_payload
        )
        if ok and isinstance(live_data, dict):
            live_data.setdefault("engine_mode", "live")
            live_data.setdefault("ano", year)
            return live_data

        # --- Motor Determinístico Sandbox LC 214/2025 & NT 2026.005 ---
        erros_gerais: list[dict[str, Any]] = []
        if uf_norm not in ALIQUOTAS_UF:
            erros_gerais.append(self._err_obj("REG-005", f"UF '{uf_norm}' não existe na tabela IBGE."))
        if year < 2026:
            erros_gerais.append(
                self._err_obj("REG-003", f"Ano {year} anterior à vigência da LC 214/2025 (2026).")
            )
        if not itens:
            erros_gerais.append(self._err_obj("REG-006", "A lista de itens não pode estar vazia."))

        mun_digits = _digits_only(mun_str)
        if mun_digits and len(mun_digits) == 7 and uf_norm in ALIQUOTAS_UF:
            expected_prefix = ALIQUOTAS_UF[uf_norm]["codigo_ibge"]
            if not mun_digits.startswith(expected_prefix):
                erros_gerais.append(
                    self._err_obj(
                        "REG-004",
                        f"Município IBGE '{mun_digits}' não pertence à UF '{uf_norm}' (prefixo esperado '{expected_prefix}').",
                    )
                )

        aliquotas_ref = get_aliquotas_para_ano(ano=year, uf=uf_norm, municipio=mun_str)
        trans = get_transicao_ano(year)

        objetos: list[dict[str, Any]] = []
        numeros_vistos: set[int] = set()

        tot_vbc = Decimal("0.00")
        tot_vbc_is = Decimal("0.00")
        tot_vis = Decimal("0.00")
        tot_vcbs = Decimal("0.00")
        tot_vibs_uf = Decimal("0.00")
        tot_vibs_mun = Decimal("0.00")
        itens_validos = 0
        itens_inconsistentes = 0

        for idx, raw_item in enumerate(itens, start=1):
            numero = int(raw_item.get("numero", idx))
            ncm = _digits_only(raw_item.get("ncm"))
            nbs = _digits_only(raw_item.get("nbs"))
            cst = str(raw_item.get("cst") or "").strip().zfill(3) if raw_item.get("cst") is not None else ""
            cclasstrib = str(raw_item.get("cClassTrib") or "").strip()
            base_calculo = float(raw_item.get("baseCalculo", raw_item.get("valor", 0.0)))
            quantidade = float(raw_item.get("quantidade", 1.0))
            unidade = str(raw_item.get("unidade") or "UN").strip().upper()
            imposto_seletivo = raw_item.get("impostoSeletivo")
            aliq_override = raw_item.get("aliquotasNominais") or {}

            item_erros: list[dict[str, Any]] = []
            avisos_item: list[str] = []
            memoria: list[str] = []

            if numero in numeros_vistos:
                item_erros.append(self._err_obj("REG-006", f"Número de item duplicado: {numero}."))
            numeros_vistos.add(numero)

            if ncm and nbs:
                item_erros.append(
                    self._err_obj("REG-008", f"Item {numero} informou NCM ('{ncm}') e NBS ('{nbs}') simultaneamente.")
                )
            elif not ncm and not nbs:
                item_erros.append(
                    self._err_obj("REG-007", f"Item {numero} não informou NCM (8 dígitos) nem NBS (9 dígitos).")
                )
            else:
                if ncm and len(ncm) != 8:
                    item_erros.append(
                        self._err_obj("REG-007", f"NCM '{ncm}' inválido (deve conter exatamente 8 dígitos).")
                    )
                if nbs and len(nbs) != 9:
                    item_erros.append(
                        self._err_obj("REG-007", f"NBS '{nbs}' inválido (deve conter exatamente 9 dígitos).")
                    )

            # Inferir CST/cClassTrib padrão quando omitidos (facilita chamadas conversacionais)
            catalog_entry = NCM_CATALOG.get(ncm) if ncm else NBS_CATALOG.get(nbs)
            if not cst and not cclasstrib:
                if catalog_entry:
                    cst = catalog_entry["cst_padrao"]
                    cclasstrib = catalog_entry["cClassTrib_padrao"]
                else:
                    cst = "000"
                    cclasstrib = "000001"
            elif not cclasstrib and cst in CST_CATALOG:
                cclasstrib = f"{cst}001"
            elif not cst and cclasstrib in CCLASSTRIB_CATALOG:
                cst = CCLASSTRIB_CATALOG[cclasstrib]["cst"]

            if cst not in CST_CATALOG:
                item_erros.append(
                    self._err_obj("REG-009", f"CST '{cst}' inexistente na tabela oficial NT 2026.005.")
                )

            cct_info = CCLASSTRIB_CATALOG.get(cclasstrib)
            if cct_info is None:
                item_erros.append(
                    self._err_obj("REG-010", f"cClassTrib '{cclasstrib}' inexistente na tabela oficial.")
                )
            elif cst in CST_CATALOG and cct_info["cst"] != cst:
                item_erros.append(
                    self._err_obj(
                        "REG-010",
                        f"cClassTrib '{cclasstrib}' exige CST '{cct_info['cst']}', mas foi informado CST '{cst}'.",
                    )
                )

            # Validação REG-011 (compatibilidade NCM/NBS <-> cClassTrib)
            if cct_info is not None and not any(e["codigo"] in ("REG-007", "REG-008") for e in item_erros):
                incompativel = False
                motivo_reg011 = ""
                if ncm:
                    if ncm in cct_info.get("ncm_incompativeis", []):
                        incompativel = True
                        motivo_reg011 = (
                            f"NCM {ncm} é expressamente incompatível com cClassTrib {cclasstrib} "
                            f"({cct_info['titulo']})."
                        )
                    elif cct_info.get("ncm_permitidos") is not None and len(cct_info["ncm_permitidos"]) == 0:
                        incompativel = True
                        motivo_reg011 = (
                            f"cClassTrib {cclasstrib} ({cct_info['titulo']}) aplica-se exclusivamente a serviços (NBS), "
                            f"sendo incompatível com NCM {ncm}."
                        )
                    elif (
                        cct_info.get("ncm_permitidos") is not None
                        and catalog_entry is not None
                        and cclasstrib not in catalog_entry.get("cClassTrib_permitidos", [])
                    ):
                        incompativel = True
                        motivo_reg011 = (
                            f"NCM {ncm} ({catalog_entry['descricao']}) não é elegível ao cClassTrib {cclasstrib}. "
                            f"Utilize cClassTrib {catalog_entry['cClassTrib_padrao']} (CST {catalog_entry['cst_padrao']})."
                        )
                elif nbs:
                    if cct_info.get("nbs_permitidos") is not None and len(cct_info["nbs_permitidos"]) == 0:
                        incompativel = True
                        motivo_reg011 = (
                            f"cClassTrib {cclasstrib} ({cct_info['titulo']}) aplica-se exclusivamente a mercadorias (NCM), "
                            f"sendo incompatível com NBS {nbs}."
                        )
                    elif (
                        cct_info.get("nbs_permitidos") is not None
                        and catalog_entry is not None
                        and cclasstrib not in catalog_entry.get("cClassTrib_permitidos", [])
                    ):
                        incompativel = True
                        motivo_reg011 = (
                            f"NBS {nbs} ({catalog_entry['descricao']}) não é elegível ao cClassTrib {cclasstrib}. "
                            f"Utilize cClassTrib {catalog_entry['cClassTrib_padrao']} (CST {catalog_entry['cst_padrao']})."
                        )

                if incompativel:
                    item_erros.append(self._err_obj("REG-011", motivo_reg011))

            if base_calculo < 0:
                item_erros.append(
                    self._err_obj("REG-012", f"Base de cálculo negativa ({base_calculo}) não permitida.")
                )

            # Validar IS indevido em produto de cesta básica / não sujeito
            if isinstance(imposto_seletivo, dict) and cct_info and not cct_info.get("permite_is", False):
                item_erros.append(
                    self._err_obj(
                        "REG-015",
                        f"Imposto Seletivo não pode incidir sobre item com cClassTrib {cclasstrib} ({cct_info['titulo']}).",
                    )
                )

            if item_erros:
                itens_inconsistentes += 1
                objetos.append(
                    {
                        "nObj": numero,
                        "ncm": ncm or None,
                        "nbs": nbs or None,
                        "cst": cst,
                        "cClassTrib": cclasstrib,
                        "estadoItem": "INCONSISTENCIA_ENTRADA",
                        "tribCalc": None,
                        "memoriaCalculo": [
                            f"Item {numero} rejeitado por inconsistência de entrada ({', '.join(e['codigo'] for e in item_erros)})."
                        ],
                        "avisos": avisos_item,
                        "erros": item_erros,
                    }
                )
                continue

            # Cálculo determinístico do item válido
            itens_validos += 1
            red_cbs = float(cct_info["reducao_cbs_pct"]) if cct_info else 0.0
            red_ibs = float(cct_info["reducao_ibs_pct"]) if cct_info else 0.0

            aliq_cbs_nom = float(aliq_override.get("cbs", aliquotas_ref["aliquota_cbs"]))
            aliq_ibs_uf_nom = float(aliq_override.get("ibsUf", aliquotas_ref["aliquota_ibs_uf"]))
            aliq_ibs_mun_nom = float(aliq_override.get("ibsMun", aliquotas_ref["aliquota_ibs_mun"]))

            # Imposto Seletivo (IS)
            v_bc_is = 0.0
            p_is_ad_valorem = 0.0
            p_is_especifica = 0.0
            v_is = 0.0
            is_calculado: dict[str, Any] | None = None

            deve_calcular_is = False
            if isinstance(imposto_seletivo, dict):
                deve_calcular_is = True
                v_bc_is = float(imposto_seletivo.get("baseCalculo", base_calculo))
                p_is_ad_valorem = float(
                    imposto_seletivo.get(
                        "aliquotaAdValorem",
                        catalog_entry["aliquota_is_ref"] if (catalog_entry and catalog_entry["sujeito_is"]) else 0.0,
                    )
                )
                p_is_especifica = float(imposto_seletivo.get("aliquotaEspecifica", 0.0))
                if year < 2027:
                    avisos_item.append(
                        "Imposto Seletivo (IS) entra em vigência legal em 2027 (LC 214/2025, art. 409); "
                        "calculado nesta simulação conforme parâmetro explícito informado."
                    )
            elif (
                imposto_seletivo is not False
                and year >= 2027
                and catalog_entry is not None
                and catalog_entry.get("sujeito_is")
                and cst == "000"
            ):
                deve_calcular_is = True
                v_bc_is = base_calculo
                p_is_ad_valorem = float(catalog_entry["aliquota_is_ref"])
                avisos_item.append(
                    f"Alíquota de referência do Imposto Seletivo ({p_is_ad_valorem:.2f}%) aplicada automaticamente para NCM {ncm} em {year}."
                )

            if deve_calcular_is:
                v_is_ad_val = _round2(Decimal(str(v_bc_is)) * Decimal(str(p_is_ad_valorem)) / Decimal("100"))
                v_is_esp = _round2(Decimal(str(quantidade)) * Decimal(str(p_is_especifica)))
                v_is = _round2(Decimal(str(v_is_ad_val)) + Decimal(str(v_is_esp)))
                is_calculado = {
                    "cstIS": (imposto_seletivo or {}).get("cstIS", "000") if isinstance(imposto_seletivo, dict) else "000",
                    "cClassTribIS": (imposto_seletivo or {}).get("cClassTribIS", "000001") if isinstance(imposto_seletivo, dict) else "000001",
                    "vBCIS": _round2(v_bc_is),
                    "pIS": _round4(p_is_ad_valorem),
                    "pISEspec": _round4(p_is_especifica),
                    "qTrib": quantidade,
                    "uTrib": unidade,
                    "vIS": v_is,
                }
                memoria.append(
                    f"1. Imposto Seletivo (IS): vBCIS R$ {v_bc_is:.2f} x {p_is_ad_valorem:.2f}% "
                    f"+ ({quantidade} {unidade} x R$ {p_is_especifica:.2f}) = R$ {v_is:.2f} (LC 214/2025, art. 409)."
                )

            # Base IBS/CBS inclui vIS conforme LC 214/2025, art. 12, §1º, IV
            base_ibs_cbs = _round2(Decimal(str(base_calculo)) + Decimal(str(v_is)))
            if v_is > 0:
                memoria.append(
                    f"2. Composição da Base IBS/CBS: R$ {base_calculo:.2f} + vIS R$ {v_is:.2f} = R$ {base_ibs_cbs:.2f} "
                    "(LC 214/2025, art. 12, §1º, IV)."
                )
            else:
                memoria.append(f"1. Base de cálculo IBS/CBS: R$ {base_ibs_cbs:.2f}.")

            if cst in ("400", "410", "550"):
                aliq_cbs_efet = 0.0
                aliq_ibs_uf_efet = 0.0
                aliq_ibs_mun_efet = 0.0
            else:
                aliq_cbs_efet = _round4(aliq_cbs_nom * (1.0 - red_cbs / 100.0))
                aliq_ibs_uf_efet = _round4(aliq_ibs_uf_nom * (1.0 - red_ibs / 100.0))
                aliq_ibs_mun_efet = _round4(aliq_ibs_mun_nom * (1.0 - red_ibs / 100.0))

            v_cbs = _round2(Decimal(str(base_ibs_cbs)) * Decimal(str(aliq_cbs_efet)) / Decimal("100"))
            v_ibs_uf = _round2(Decimal(str(base_ibs_cbs)) * Decimal(str(aliq_ibs_uf_efet)) / Decimal("100"))
            v_ibs_mun = _round2(Decimal(str(base_ibs_cbs)) * Decimal(str(aliq_ibs_mun_efet)) / Decimal("100"))
            v_ibs_total = _round2(Decimal(str(v_ibs_uf)) + Decimal(str(v_ibs_mun)))
            v_total_item = _round2(Decimal(str(v_cbs)) + Decimal(str(v_ibs_total)) + Decimal(str(v_is)))

            memoria.append(
                f"Enquadramento: CST {cst} / cClassTrib {cclasstrib} ({cct_info['titulo'] if cct_info else 'Padrão'}) — "
                f"Redução CBS {red_cbs:.0f}% / IBS {red_ibs:.0f}%."
            )
            memoria.append(
                f"CBS: R$ {base_ibs_cbs:.2f} x {aliq_cbs_efet:.4f}% (nom. {aliq_cbs_nom:.2f}%) = R$ {v_cbs:.2f}."
            )
            memoria.append(
                f"IBS UF ({uf_norm}): R$ {base_ibs_cbs:.2f} x {aliq_ibs_uf_efet:.4f}% (nom. {aliq_ibs_uf_nom:.2f}%) = R$ {v_ibs_uf:.2f}."
            )
            memoria.append(
                f"IBS Municipal: R$ {base_ibs_cbs:.2f} x {aliq_ibs_mun_efet:.4f}% (nom. {aliq_ibs_mun_nom:.2f}%) = R$ {v_ibs_mun:.2f}."
            )
            memoria.append(
                f"Total do item {numero}: CBS R$ {v_cbs:.2f} + IBS R$ {v_ibs_total:.2f} + IS R$ {v_is:.2f} = R$ {v_total_item:.2f}."
            )

            tot_vbc += Decimal(str(base_ibs_cbs))
            tot_vbc_is += Decimal(str(v_bc_is))
            tot_vis += Decimal(str(v_is))
            tot_vcbs += Decimal(str(v_cbs))
            tot_vibs_uf += Decimal(str(v_ibs_uf))
            tot_vibs_mun += Decimal(str(v_ibs_mun))

            objetos.append(
                {
                    "nObj": numero,
                    "ncm": ncm or None,
                    "nbs": nbs or None,
                    "descricaoCatalogo": catalog_entry["descricao"] if catalog_entry else None,
                    "cst": cst,
                    "cClassTrib": cclasstrib,
                    "estadoItem": "CALCULADO",
                    "tribCalc": {
                        "IBSCBS": {
                            "CST": cst,
                            "cClassTrib": cclasstrib,
                            "vBC": base_ibs_cbs,
                            "gCBS": {
                                "pCBS": aliq_cbs_nom,
                                "pRedAliq": red_cbs,
                                "pAliqEfet": aliq_cbs_efet,
                                "vCBS": v_cbs,
                            },
                            "gIBSUF": {
                                "pIBSUF": aliq_ibs_uf_nom,
                                "pRedAliq": red_ibs,
                                "pAliqEfet": aliq_ibs_uf_efet,
                                "vIBSUF": v_ibs_uf,
                            },
                            "gIBSMun": {
                                "pIBSMun": aliq_ibs_mun_nom,
                                "pRedAliq": red_ibs,
                                "pAliqEfet": aliq_ibs_mun_efet,
                                "vIBSMun": v_ibs_mun,
                            },
                            "vIBSTot": v_ibs_total,
                        },
                        "IS": is_calculado,
                    },
                    "vTotalItemTributos": v_total_item,
                    "memoriaCalculo": memoria,
                    "avisos": avisos_item,
                    "erros": [],
                }
            )

        tot_vibs = tot_vibs_uf + tot_vibs_mun
        tot_tributos = tot_vcbs + tot_vibs + tot_vis
        base_operacao_bruta = sum(
            Decimal(str(it.get("baseCalculo", it.get("valor", 0.0))))
            for it, obj in zip(itens, objetos)
            if obj["estadoItem"] == "CALCULADO"
        )
        aliq_efetiva_global = (
            _round2(tot_tributos / base_operacao_bruta * Decimal("100"))
            if base_operacao_bruta > 0
            else 0.0
        )

        return {
            "engine_mode": "sandbox",
            "fallback_reason": fallback_reason,
            "id": operacao_id,
            "versao": versao,
            "dhFatoGerador": dh_str,
            "ano": year,
            "faseTransicao": trans["fase"],
            "uf": uf_norm,
            "municipio": mun_str,
            "aliquotasReferencia": aliquotas_ref,
            "objetos": objetos,
            "total": {
                "vBCOperacao": _round2(base_operacao_bruta),
                "vBC": _round2(tot_vbc),
                "vBCIS": _round2(tot_vbc_is),
                "vIS": _round2(tot_vis),
                "vCBS": _round2(tot_vcbs),
                "vIBSUF": _round2(tot_vibs_uf),
                "vIBSMun": _round2(tot_vibs_mun),
                "vIBS": _round2(tot_vibs),
                "vTotalTributos": _round2(tot_tributos),
                "aliquotaEfetivaTotalPct": aliq_efetiva_global,
                "itensValidos": itens_validos,
                "itensComInconsistencia": itens_inconsistentes,
            },
            "errosGerais": erros_gerais,
            "fundamentoLegal": [
                trans["fundamento_legal"],
                "LC 214/2025, arts. 4º a 15, 125 a 148 e 409",
                "NT 2026.005 — Calculadora Oficial RFB Regime Regular",
            ],
        }

    # =========================================================================
    # 2. SIMPLES NACIONAL (ASSISTIDO & NÃO-ASSISTIDO, FATOR R, SUBLIMITE, VSN-*)
    # =========================================================================

    async def calcular_simples_nacional(
        self,
        valor_operacao: float = 10_000.0,
        rbt12: float = 600_000.0,
        atividade: str = "11",
        anexo: str | None = None,
        folha_12m: float | None = None,
        fator_r: float | None = None,
        ano: int = 2027,
        uf: str = "SP",
        municipio: str | int = "3550308",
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
        """Calcula Simples Nacional (assistido e não-assistido), Fator R, sublimite e diagnósticos VSN-*."""
        ativ_code = str(atividade).strip().zfill(2)
        ativ_info = ATIVIDADES_SIMPLES.get(ativ_code)
        default_tp_doc = 91 if (ativ_info and ativ_info["natureza"] == "servico") else 55
        tp_doc_eff = tp_doc if tp_doc is not None else default_tp_doc

        path = "/nao-assistido" if modo == "nao-assistido" else "/observabilidade/simples-nacional"
        live_payload: dict[str, Any] = {
            "id": "sn-rtc-001",
            "versao": "1.0.0",
            "data": f"{ano}-06-15",
            "tpDoc": tp_doc_eff,
            "CRT": crt if crt is not None else (2 if rbt12 > 3_600_000 else 1),
            "opSimpNac": op_simp_nac,
            "regApTribSN": reg_ap_trib_sn,
            "regApIBSCBSSN": reg_ap_ibs_cbs_sn,
            "tpRegimeIBSCBS": reg_ap_ibs_cbs_sn,
            "tpEnteGov": tp_ente_gov,
            "rbt12": rbt12,
            "itens": [{"numero": 1, "atividade": ativ_code, "valor": valor_operacao}],
        }
        if aliquotas_efetivas is not None:
            live_payload["aliquotasEfetivas"] = aliquotas_efetivas

        ok, live_data, fallback_reason = await self._try_live_request(
            "simples", path, json_payload=live_payload
        )
        if ok and isinstance(live_data, dict):
            live_data.setdefault("engine_mode", "live")
            return live_data

        # --- Motor Determinístico Sandbox Simples Nacional (LC 123/2006 + LC 214/2025) ---
        diagnosticos: list[dict[str, Any]] = []
        memoria: list[str] = []

        if ativ_info is None:
            diagnosticos.append(
                self._err_obj("VSN-012", f"Atividade '{ativ_code}' não consta na tabela 01..14.")
            )
            ativ_info = ATIVIDADES_SIMPLES["11"]

        if tp_doc_eff not in (55, 57, 62, 65, 91):
            diagnosticos.append(self._err_obj("VSN-004", f"tpDoc '{tp_doc_eff}' não suportado."))
        elif tp_doc_eff not in ativ_info["tp_doc_compativeis"]:
            diagnosticos.append(
                self._err_obj(
                    "VSN-038",
                    f"Atividade '{ativ_code}' ({ativ_info['natureza']}) incompatível com tpDoc={tp_doc_eff} "
                    f"(compatíveis: {ativ_info['tp_doc_compativeis']}).",
                )
            )

        if rbt12 < 0:
            diagnosticos.append(self._err_obj("VSN-013", f"RBT12 negativo ({rbt12})."))
        if valor_operacao <= 0:
            diagnosticos.append(self._err_obj("VSN-014", f"Valor da operação deve ser > 0 (informado {valor_operacao})."))

        # Normalizar Fator R
        fator_r_calc: float | None = None
        if aliquotas_efetivas and "fatorR" in aliquotas_efetivas and aliquotas_efetivas["fatorR"] is not None:
            fator_r_raw = float(aliquotas_efetivas["fatorR"])
            fator_r_calc = fator_r_raw / 100.0 if fator_r_raw > 1.0 else fator_r_raw
        elif fator_r is not None:
            fator_r_calc = fator_r / 100.0 if fator_r > 1.0 else fator_r
        elif folha_12m is not None and rbt12 > 0:
            fator_r_calc = folha_12m / rbt12

        if folha_12m is not None and folha_12m < 0:
            diagnosticos.append(self._err_obj("VSN-019", "Folha 12 meses negativa."))

        if fator_r_calc is not None and (fator_r_calc < 0.0 or fator_r_calc > 1.0):
            diagnosticos.append(
                self._err_obj("VSN-031", f"Fator R fora do intervalo válido [0, 1]: {fator_r_calc}.")
            )

        # Determinar Anexo e avaliar Fator R (limite 28% = 0.28)
        anexo_informado = anexo.strip().upper() if anexo else None
        if anexo_informado and anexo_informado not in ANEXOS_SIMPLES:
            diagnosticos.append(self._err_obj("VSN-015", f"Anexo '{anexo_informado}' inválido (use I..V)."))
            anexo_informado = None

        anexo_efetivo = anexo_informado or ativ_info["anexo"]
        if ativ_info.get("sujeito_fator_r"):
            if fator_r_calc is None:
                if modo == "nao-assistido":
                    diagnosticos.append(
                        self._err_obj(
                            "VSN-031",
                            f"Atividade '{ativ_code}' exige informação de fatorR no modo não-assistido (limite 28%).",
                        )
                    )
                fator_r_eff = 0.0
            else:
                fator_r_eff = fator_r_calc

            if anexo_informado is None:
                anexo_efetivo = "III" if fator_r_eff >= 0.28 else "V"
            else:
                if anexo_informado == "III" and fator_r_calc is not None and fator_r_calc < 0.28:
                    diagnosticos.append(
                        self._err_obj(
                            "VSN-032",
                            f"Anexo III informado com Fator R = {fator_r_calc * 100:.2f}% (< 28%). Exigido Anexo V.",
                        )
                    )
                elif anexo_informado == "V" and fator_r_calc is not None and fator_r_calc >= 0.28:
                    diagnosticos.append(
                        self._err_obj(
                            "VSN-033",
                            f"Anexo V informado com Fator R = {fator_r_calc * 100:.2f}% (>= 28%). Elegível ao Anexo III (economia tributária).",
                        )
                    )
            memoria.append(
                f"Fator R avaliado: {fator_r_eff * 100:.2f}% (limiar legal 28,00%, LC 123/2006 art. 18 §5º-J) -> Anexo {anexo_efetivo}."
            )
        else:
            fator_r_eff = fator_r_calc
            if anexo_informado and anexo_informado != ativ_info["anexo"]:
                diagnosticos.append(
                    self._err_obj(
                        "VSN-016",
                        f"Atividade '{ativ_code}' pertence ao Anexo {ativ_info['anexo']}, mas foi informado Anexo {anexo_informado}.",
                    )
                )

        # Limite global R$ 4.8M e Sublimite R$ 3.6M
        excesso_limite_global = rbt12 > 4_800_000.0
        if excesso_limite_global:
            diagnosticos.append(
                self._err_obj(
                    "VSN-034",
                    f"RBT12 de R$ {rbt12:,.2f} excede o teto global do Simples Nacional (R$ 4.800.000,00).",
                )
            )

        sublimite_por_rbt12 = rbt12 > 3_600_000.0
        sublimite_payload = (
            bool(aliquotas_efetivas.get("impedimentoSublimite"))
            if (aliquotas_efetivas and "impedimentoSublimite" in aliquotas_efetivas)
            else impedimento_sublimite
        )
        impedimento_eff = bool(sublimite_payload) if sublimite_payload is not None else sublimite_por_rbt12
        if sublimite_por_rbt12 and not impedimento_eff:
            impedimento_eff = True

        crt_eff = crt if crt is not None else (2 if impedimento_eff else (4 if op_simp_nac == 2 else 1))
        if crt_eff not in (1, 2, 4):
            diagnosticos.append(
                self._err_obj("VSN-005", f"CRT={crt_eff} inválido para optante do Simples Nacional (use 1, 2 ou 4).")
            )

        if impedimento_eff:
            diagnosticos.append(
                self._err_obj(
                    "VSN-035",
                    f"Impedimento de sublimite ativo (RBT12 R$ {rbt12:,.2f} > R$ 3.600.000,00 ou flag ativa): "
                    "IBS estadual/municipal e ICMS/ISS devem ser recolhidos fora do DAS.",
                )
            )
            if crt is not None and crt == 1:
                diagnosticos.append(
                    self._err_obj(
                        "VSN-036",
                        "Conflito CRT=1 com impedimento de sublimite ativo. Deve-se informar CRT=2.",
                    )
                )
        elif crt is not None and crt == 2:
            diagnosticos.append(
                self._err_obj(
                    "VSN-036",
                    "CRT=2 (excesso de sublimite) informado sem impedimentoSublimite=true / RBT12 > R$ 3,6M.",
                )
            )

        # Validações de regime (MEI / não-assistido)
        if op_simp_nac not in (1, 2, 3):
            diagnosticos.append(self._err_obj("VSN-008", f"opSimpNac={op_simp_nac} inválido (use 1, 2 ou 3)."))
        if reg_ap_trib_sn not in (1, 2, 3):
            diagnosticos.append(self._err_obj("VSN-009", f"regApTribSN={reg_ap_trib_sn} inválido (use 1, 2 ou 3)."))
        if reg_ap_ibs_cbs_sn not in (1, 2):
            diagnosticos.append(self._err_obj("VSN-010", f"regApIBSCBSSN={reg_ap_ibs_cbs_sn} inválido (use 1 ou 2)."))

        if (crt_eff == 4 or op_simp_nac == 2) and reg_ap_ibs_cbs_sn == 2:
            diagnosticos.append(
                self._err_obj("VSN-024", "MEI não pode optar pela apuração regular de IBS/CBS fora do DAS.")
            )

        if modo == "nao-assistido":
            if (reg_ap_trib_sn == 3 and reg_ap_ibs_cbs_sn == 1) or (
                reg_ap_trib_sn == 1 and reg_ap_ibs_cbs_sn == 2
            ):
                diagnosticos.append(
                    self._err_obj(
                        "VSN-039",
                        f"Combinação inconsistente no modo não-assistido: regApTribSN={reg_ap_trib_sn} com regApIBSCBSSN={reg_ap_ibs_cbs_sn}. "
                        "Use (1,1) para DAS integral ou (2,2) para regime híbrido IBS/CBS por fora.",
                    )
                )

        if anexo_efetivo == "IV":
            diagnosticos.append(
                self._err_obj(
                    "VSN-029",
                    "Anexo IV não inclui CPP patronal (20% sobre folha) no DAS; considerar este encargo à parte.",
                )
            )

        # Faixa de RBT12 e alíquota efetiva do Anexo
        anexo_data = ANEXOS_SIMPLES[anexo_efetivo]
        faixa_sel = anexo_data["faixas"][-1]
        for faixa in anexo_data["faixas"]:
            if rbt12 <= faixa["rbt12_max"]:
                faixa_sel = faixa
                break

        if modo == "nao-assistido":
            chave_anexo = f"anexo{anexo_efetivo}"
            if not aliquotas_efetivas or chave_anexo not in aliquotas_efetivas:
                diagnosticos.append(
                    self._err_obj(
                        "VSN-040",
                        f"Modo não-assistido exige `aliquotasEfetivas.{chave_anexo}` preenchido.",
                    )
                )
                aliq_efetiva_das = self._calc_aliq_simples_faixa(rbt12, faixa_sel)
                memoria.append(
                    f"Fallback de cálculo pela faixa {faixa_sel['faixa']} do Anexo {anexo_efetivo}: {aliq_efetiva_das:.4f}% (VSN-040)."
                )
            else:
                aliq_efetiva_das = float(aliquotas_efetivas[chave_anexo])
                if aliq_efetiva_das < 0 or aliq_efetiva_das > 100:
                    diagnosticos.append(
                        self._err_obj("VSN-018", f"Alíquota efetiva '{aliq_efetiva_das}' fora de [0, 100].")
                    )
                elif aliq_efetiva_das > anexo_data["faixas"][-1]["aliquota_nominal"]:
                    diagnosticos.append(
                        self._err_obj(
                            "VSN-037",
                            f"Alíquota efetiva {aliq_efetiva_das:.2f}% excede o teto nominal do Anexo {anexo_efetivo} ({anexo_data['faixas'][-1]['aliquota_nominal']:.2f}%).",
                        )
                    )
                memoria.append(
                    f"Modo não-assistido: alíquota efetiva informada em `aliquotasEfetivas.{chave_anexo}` = {aliq_efetiva_das:.4f}%."
                )
        else:
            aliq_efetiva_das = self._calc_aliq_simples_faixa(rbt12, faixa_sel)
            memoria.append(
                f"Faixa {faixa_sel['faixa']} do Anexo {anexo_efetivo} (RBT12 R$ {rbt12:,.2f}): "
                f"((RBT12 x {faixa_sel['aliquota_nominal']:.2f}%) - R$ {faixa_sel['parcela_deduzir']:,.2f}) / RBT12 = {aliq_efetiva_das:.4f}%."
            )

        # Repartição CBS / IBS dentro vs fora do DAS
        partilha_cbs = float(faixa_sel["partilha_cbs_pct"]) / 100.0
        partilha_ibs = 0.0 if impedimento_eff else float(faixa_sel["partilha_ibs_pct"]) / 100.0

        # Exportação ou monofásico zera parcela de consumo no DAS
        incide_consumo = bool(ativ_info["incide_ibs_cbs"])
        if not incide_consumo:
            partilha_cbs = 0.0
            partilha_ibs = 0.0
            memoria.append(
                f"Atividade {ativ_code} ({ativ_info['descricao']}): parcelas CBS/IBS zeradas no DAS."
            )

        recolhe_ibs_cbs_por_fora = reg_ap_ibs_cbs_sn == 2
        aliquotas_ref = get_aliquotas_para_ano(ano=ano, uf=uf, municipio=municipio)

        valor_dec = Decimal(str(max(0.0, valor_operacao)))
        das_bruto = _round2(valor_dec * Decimal(str(aliq_efetiva_das)) / Decimal("100"))
        cbs_no_das_potencial = _round2(Decimal(str(das_bruto)) * Decimal(str(partilha_cbs)))
        ibs_no_das_potencial = _round2(Decimal(str(das_bruto)) * Decimal(str(partilha_ibs)))
        outros_no_das = _round2(
            Decimal(str(das_bruto)) - Decimal(str(cbs_no_das_potencial)) - Decimal(str(ibs_no_das_potencial))
        )

        cbs_fora_das = 0.0
        ibs_uf_fora_das = 0.0
        ibs_mun_fora_das = 0.0

        if recolhe_ibs_cbs_por_fora and incide_consumo:
            # Opção Híbrida LC 214/2025 art. 41: exclui CBS e IBS do DAS e paga alíquota cheia fora
            cbs_no_das = 0.0
            ibs_no_das = 0.0
            das_a_recolher = outros_no_das
            cbs_fora_das = _round2(valor_dec * Decimal(str(aliquotas_ref["aliquota_cbs"])) / Decimal("100"))
            ibs_uf_fora_das = _round2(valor_dec * Decimal(str(aliquotas_ref["aliquota_ibs_uf"])) / Decimal("100"))
            ibs_mun_fora_das = _round2(valor_dec * Decimal(str(aliquotas_ref["aliquota_ibs_mun"])) / Decimal("100"))
            memoria.append(
                f"Opção Híbrida (LC 214/2025, art. 41): parcelas CBS/IBS excluídas do DAS (DAS reduzido para R$ {das_a_recolher:.2f}) "
                f"e recolhimento pelo Regime Regular fora do DAS: CBS R$ {cbs_fora_das:.2f} + IBS R$ {ibs_uf_fora_das + ibs_mun_fora_das:.2f}."
            )
        elif impedimento_eff and incide_consumo:
            # Excesso de sublimite: IBS estadual/municipal fora do DAS, CBS federal permanece no DAS
            cbs_no_das = cbs_no_das_potencial
            ibs_no_das = 0.0
            das_a_recolher = _round2(Decimal(str(outros_no_das)) + Decimal(str(cbs_no_das)))
            ibs_uf_fora_das = _round2(valor_dec * Decimal(str(aliquotas_ref["aliquota_ibs_uf"])) / Decimal("100"))
            ibs_mun_fora_das = _round2(valor_dec * Decimal(str(aliquotas_ref["aliquota_ibs_mun"])) / Decimal("100"))
            memoria.append(
                f"Excesso de sublimite (VSN-035): IBS recolhido fora do DAS (UF R$ {ibs_uf_fora_das:.2f} + Mun R$ {ibs_mun_fora_das:.2f}); "
                f"tributos federais + CBS mantidos no DAS (R$ {das_a_recolher:.2f})."
            )
        else:
            cbs_no_das = cbs_no_das_potencial
            ibs_no_das = ibs_no_das_potencial
            das_a_recolher = das_bruto
            memoria.append(
                f"Recolhimento integral pelo DAS: total R$ {das_a_recolher:.2f} "
                f"(IRPJ/CSLL/CPP R$ {outros_no_das:.2f} | parcela CBS R$ {cbs_no_das:.2f} | parcela IBS R$ {ibs_no_das:.2f})."
            )

        ibs_fora_total = _round2(Decimal(str(ibs_uf_fora_das)) + Decimal(str(ibs_mun_fora_das)))
        total_fora_das = _round2(Decimal(str(cbs_fora_das)) + Decimal(str(ibs_fora_total)))
        total_tributos = _round2(Decimal(str(das_a_recolher)) + Decimal(str(total_fora_das)))
        carga_efetiva_total = _round2(Decimal(str(total_tributos)) / valor_dec * Decimal("100")) if valor_dec > 0 else 0.0

        # Crédito transferível a adquirentes B2B (LC 214/2025 art. 41 §2º)
        credito_transferivel_b2b = _round2(
            Decimal(str(cbs_no_das)) + Decimal(str(ibs_no_das)) + Decimal(str(total_fora_das))
        )
        credito_pct_b2b = (
            _round2(Decimal(str(credito_transferivel_b2b)) / valor_dec * Decimal("100")) if valor_dec > 0 else 0.0
        )

        return {
            "engine_mode": "sandbox",
            "fallback_reason": fallback_reason,
            "modo": modo,
            "ano": ano,
            "uf": uf.upper(),
            "municipio": str(municipio),
            "tpDoc": tp_doc_eff,
            "CRT": crt_eff,
            "opSimpNac": op_simp_nac,
            "regApTribSN": reg_ap_trib_sn,
            "regApIBSCBSSN": reg_ap_ibs_cbs_sn,
            "atividade": {
                "codigo": ativ_code,
                "descricao": ativ_info["descricao"],
                "sujeitoFatorR": ativ_info["sujeito_fator_r"],
            },
            "enquadramento": {
                "anexoEfetivo": anexo_efetivo,
                "faixa": faixa_sel["faixa"],
                "rbt12": _round2(rbt12),
                "fatorR": _round4(fator_r_eff) if fator_r_eff is not None else None,
                "impedimentoSublimite": impedimento_eff,
                "excessoLimiteGlobal": excesso_limite_global,
                "recolhimentoIBSCBSPorFora": recolhe_ibs_cbs_por_fora,
                "aliquotaNominalFaixaPct": faixa_sel["aliquota_nominal"],
                "parcelaDeduzir": faixa_sel["parcela_deduzir"],
                "aliquotaEfetivaDASPct": _round4(aliq_efetiva_das),
            },
            "tributosDAS": {
                "valorOperacao": _round2(valor_operacao),
                "irpjCsllCppOutros": outros_no_das,
                "parcelaCBS": cbs_no_das,
                "parcelaIBS": ibs_no_das,
                "totalDAS": das_a_recolher,
            },
            "tributosForaDAS": {
                "vCBS": cbs_fora_das,
                "vIBSUF": ibs_uf_fora_das,
                "vIBSMun": ibs_mun_fora_das,
                "vIBS": ibs_fora_total,
                "totalForaDAS": total_fora_das,
            },
            "creditoTransferivelB2B": {
                "valor": credito_transferivel_b2b,
                "percentualOperacao": credito_pct_b2b,
                "regra": (
                    "Crédito integral IBS/CBS transferível ao tomador B2B (opção híbrida art. 41 LC 214/2025)."
                    if recolhe_ibs_cbs_por_fora
                    else "Crédito limitado à parcela efetiva de IBS/CBS recolhida dentro do DAS (art. 41 §2º LC 214/2025)."
                ),
            },
            "resumo": {
                "totalTributos": total_tributos,
                "cargaTributariaEfetivaPct": carga_efetiva_total,
                "statusValidacao": (
                    "COM_INCONSISTENCIAS"
                    if any(d["severidade"] in ("ERRO_BLOQUEANTE", "INCONSISTENCIA_ENTRADA") for d in diagnosticos)
                    else "VALIDO"
                ),
            },
            "memoriaCalculo": memoria,
            "diagnosticos": diagnosticos,
            "fundamentoLegal": [
                "LC 123/2006, arts. 18, 19 e Anexos I a V",
                "LC 214/2025, art. 41 (Simples Nacional e opção híbrida IBS/CBS)",
                "NT 2026.005 — Calculadora Oficial RFB Simples Nacional",
            ],
        }

    @staticmethod
    def _calc_aliq_simples_faixa(rbt12: float, faixa: dict[str, Any]) -> float:
        if rbt12 <= 0:
            return float(faixa["aliquota_nominal"])
        eff = ((rbt12 * (faixa["aliquota_nominal"] / 100.0)) - faixa["parcela_deduzir"]) / rbt12 * 100.0
        return _round4(max(0.0, eff))

    # =========================================================================
    # 3. COMPARADOR DE REGIMES TRIBUTÁRIOS (REGIME GERAL vs SIMPLES vs HÍBRIDO)
    # =========================================================================

    async def comparar_regimes_tributarios(
        self,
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
        municipio: str | int = "3550308",
    ) -> dict[str, Any]:
        """Compara lado a lado Regime Geral (IBS/CBS/IS), Simples DAS Integral e Simples Híbrido."""
        # Resolve NCM/NBS padrão coerente com a atividade se omitido
        ativ_code = str(atividade_simples).strip().zfill(2)
        if not ncm and not nbs:
            if ativ_code in ("01", "02", "03", "04"):
                ncm = "84713012"
            elif ativ_code == "10":
                nbs = "123011100"
            elif ativ_code == "09":
                nbs = "113011000"
            elif ativ_code == "06":
                nbs = "122011200"
            else:
                nbs = "115021000"

        item_rg: dict[str, Any] = {
            "numero": 1,
            "baseCalculo": valor_operacao,
        }
        if ncm:
            item_rg["ncm"] = ncm
        if nbs:
            item_rg["nbs"] = nbs
        if cst:
            item_rg["cst"] = cst
        if cclasstrib:
            item_rg["cClassTrib"] = cclasstrib

        res_rg = await self.calcular_regime_geral(
            itens=[item_rg],
            uf=uf,
            municipio=municipio,
            ano=ano,
            operacao_id="comp-rg-001",
        )
        res_sn_das = await self.calcular_simples_nacional(
            valor_operacao=valor_operacao,
            rbt12=rbt12,
            atividade=ativ_code,
            folha_12m=folha_12m,
            fator_r=fator_r,
            ano=ano,
            uf=uf,
            municipio=municipio,
            reg_ap_trib_sn=1,
            reg_ap_ibs_cbs_sn=1,
        )
        res_sn_hibrido = await self.calcular_simples_nacional(
            valor_operacao=valor_operacao,
            rbt12=rbt12,
            atividade=ativ_code,
            folha_12m=folha_12m,
            fator_r=fator_r,
            ano=ano,
            uf=uf,
            municipio=municipio,
            reg_ap_trib_sn=2,
            reg_ap_ibs_cbs_sn=2,
        )

        # Créditos de insumos no regime não-cumulativo (Regime Geral e parcela fora do DAS no Híbrido)
        pct_ins = max(0.0, min(90.0, float(percentual_insumos_creditaveis)))
        aliquotas_ref = res_rg["aliquotasReferencia"]
        base_insumos = _round2(Decimal(str(valor_operacao)) * Decimal(str(pct_ins)) / Decimal("100"))
        credito_insumos_rg = _round2(
            Decimal(str(base_insumos)) * Decimal(str(aliquotas_ref["aliquota_combinada"])) / Decimal("100")
        )

        rg_bruto = float(res_rg["total"]["vTotalTributos"])
        rg_liquido = _round2(max(0.0, rg_bruto - credito_insumos_rg))
        rg_credito_b2b = _round2(float(res_rg["total"]["vCBS"]) + float(res_rg["total"]["vIBS"]))

        sn_das_total = float(res_sn_das["resumo"]["totalTributos"])
        sn_das_credito_b2b = float(res_sn_das["creditoTransferivelB2B"]["valor"])

        sn_hib_bruto = float(res_sn_hibrido["resumo"]["totalTributos"])
        sn_hib_fora = float(res_sn_hibrido["tributosForaDAS"]["totalForaDAS"])
        sn_hib_credito_insumos = _round2(min(credito_insumos_rg, sn_hib_fora))
        sn_hib_liquido = _round2(max(0.0, sn_hib_bruto - sn_hib_credito_insumos))
        sn_hib_credito_b2b = float(res_sn_hibrido["creditoTransferivelB2B"]["valor"])

        # Se RBT12 > 4.8M, Simples não é elegível
        simples_elegivel = rbt12 <= 4_800_000.0

        cenarios = [
            {
                "codigo": "regime_geral",
                "nome": "Regime Geral (IBS + CBS + IS não-cumulativo)",
                "elegivel": True,
                "tributosBrutos": rg_bruto,
                "creditosInsumosAproveitados": credito_insumos_rg,
                "tributosLiquidos": rg_liquido,
                "cargaLiquidaPct": _round2((rg_liquido / valor_operacao) * 100.0) if valor_operacao > 0 else 0.0,
                "creditoTransferivelB2B": rg_credito_b2b,
                "custoLiquidoClienteB2B": _round2(valor_operacao - rg_credito_b2b),
                "detalhes": res_rg["total"],
            },
            {
                "codigo": "simples_das_integral",
                "nome": f"Simples Nacional Tradicional (Anexo {res_sn_das['enquadramento']['anexoEfetivo']} — IBS/CBS no DAS)",
                "elegivel": simples_elegivel,
                "tributosBrutos": sn_das_total,
                "creditosInsumosAproveitados": 0.0,
                "tributosLiquidos": sn_das_total,
                "cargaLiquidaPct": _round2((sn_das_total / valor_operacao) * 100.0) if valor_operacao > 0 else 0.0,
                "creditoTransferivelB2B": sn_das_credito_b2b,
                "custoLiquidoClienteB2B": _round2(valor_operacao - sn_das_credito_b2b),
                "detalhes": res_sn_das["enquadramento"],
            },
            {
                "codigo": "simples_hibrido",
                "nome": f"Simples Nacional Híbrido (Anexo {res_sn_hibrido['enquadramento']['anexoEfetivo']} — IBS/CBS por fora do DAS)",
                "elegivel": simples_elegivel,
                "tributosBrutos": sn_hib_bruto,
                "creditosInsumosAproveitados": sn_hib_credito_insumos,
                "tributosLiquidos": sn_hib_liquido,
                "cargaLiquidaPct": _round2((sn_hib_liquido / valor_operacao) * 100.0) if valor_operacao > 0 else 0.0,
                "creditoTransferivelB2B": sn_hib_credito_b2b,
                "custoLiquidoClienteB2B": _round2(valor_operacao - sn_hib_credito_b2b),
                "detalhes": res_sn_hibrido["tributosForaDAS"],
            },
        ]

        elegiveis = [c for c in cenarios if c["elegivel"]]
        ordenados = sorted(elegiveis, key=lambda c: c["tributosLiquidos"])
        melhor = ordenados[0]
        pior = ordenados[-1]
        economia_abs = _round2(pior["tributosLiquidos"] - melhor["tributosLiquidos"])
        economia_pct = (
            _round2((economia_abs / pior["tributosLiquidos"]) * 100.0)
            if pior["tributosLiquidos"] > 0
            else 0.0
        )

        nota_b2b = ""
        if perfil_clientes == "B2B" and melhor["codigo"] == "simples_das_integral":
            dif_cred = _round2(rg_credito_b2b - sn_das_credito_b2b)
            if dif_cred > 0:
                nota_b2b = (
                    f" Atenção B2B: embora o Simples DAS tenha menor desembolso direto, transfere R$ {dif_cred:.2f} "
                    f"a menos de crédito ao cliente PJ frente ao Regime Geral/Híbrido (LC 214/2025, art. 41 §2º)."
                )

        return {
            "engine_mode": res_rg.get("engine_mode", "sandbox"),
            "parametros": {
                "valorOperacao": _round2(valor_operacao),
                "rbt12": _round2(rbt12),
                "ano": ano,
                "uf": uf.upper(),
                "municipio": str(municipio),
                "atividadeSimples": ativ_code,
                "ncm": ncm,
                "nbs": nbs,
                "percentualInsumosCreditaveis": pct_ins,
                "perfilClientes": perfil_clientes,
            },
            "melhorRegime": melhor["nome"],
            "melhorCenarioCodigo": melhor["codigo"],
            "economiaAbsoluta": economia_abs,
            "economiaPercentual": economia_pct,
            "cenarios": cenarios,
            "recomendacaoTecnica": (
                f"Para operação de R$ {valor_operacao:,.2f} em {ano} ({uf.upper()}), o cenário de menor desembolso tributário líquido é "
                f"**{melhor['nome']}** (R$ {melhor['tributosLiquidos']:,.2f} — {melhor['cargaLiquidaPct']:.2f}%), "
                f"gerando economia direta de R$ {economia_abs:,.2f} ({economia_pct:.1f}%) frente ao cenário mais oneroso.{nota_b2b}"
            ),
            "fundamentoLegal": [
                "LC 214/2025, arts. 4º a 15, 41 e 47 (Não-cumulatividade plena e Simples Híbrido)",
                "LC 123/2006, art. 18 (Fator R e faixas do Simples Nacional)",
            ],
        }

    # =========================================================================
    # 4. BASE DE CÁLCULO UNIFICADA (VIGÊNCIA 2026–2033)
    # =========================================================================

    async def calcular_base_unificada(
        self,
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
        """Calcula baseRG, baseIS e baseSN aplicando rigorosamente a vigência de transição 2026–2033."""
        live_payload = {
            "anoFatoGerador": ano_fato_gerador,
            "tipoDocumento": tipo_documento,
            "natureza": natureza,
            "vProd": v_prod,
            "vFrete": v_frete,
            "vSeg": v_seg,
            "vOutro": v_outro,
            "vDesc": v_desc,
            "vIS": v_is,
            "vPIS": v_pis,
            "vCOFINS": v_cofins,
            "vICMS": v_icms,
            "vFCP": v_fcp,
            "vISS": v_iss,
        }
        ok, live_data, fallback_reason = await self._try_live_request(
            "regime_geral", "/base-unificada", json_payload=live_payload
        )
        if ok and isinstance(live_data, dict):
            live_data.setdefault("engine_mode", "live")
            return live_data

        trans = get_transicao_ano(ano_fato_gerador)
        avisos: list[str] = []
        memoria: list[str] = []
        componentes_ignorados: dict[str, float] = {}

        v_bruto = (
            Decimal(str(v_prod))
            + Decimal(str(v_frete))
            + Decimal(str(v_seg))
            + Decimal(str(v_outro))
            - Decimal(str(v_desc))
        )
        memoria.append(
            f"Valor bruto comercial: vProd ({v_prod:.2f}) + vFrete ({v_frete:.2f}) + vSeg ({v_seg:.2f}) "
            f"+ vOutro ({v_outro:.2f}) - vDesc ({v_desc:.2f}) = R$ {_round2(v_bruto):.2f}."
        )

        # Regra 2026 vs 2027–2032 vs 2033+
        deducao_pis_cofins = Decimal("0.00")
        if trans["deduz_pis_cofins_base"]:
            deducao_pis_cofins = Decimal(str(v_pis)) + Decimal(str(v_cofins))
            if deducao_pis_cofins > 0:
                memoria.append(
                    f"Vigência {ano_fato_gerador}: PIS (R$ {v_pis:.2f}) e COFINS (R$ {v_cofins:.2f}) "
                    "deduzidos da base de IBS/CBS e IS (LC 214/2025, art. 12 §2º c/c art. 343)."
                )
        else:
            if v_pis > 0 or v_cofins > 0:
                componentes_ignorados["vPIS"] = v_pis
                componentes_ignorados["vCOFINS"] = v_cofins
                avisos.append(
                    f"Vigência {ano_fato_gerador}: PIS (R$ {v_pis:.2f}) e COFINS (R$ {v_cofins:.2f}) foram IGNORADOS "
                    "pois foram extintos a partir de 01/01/2027 (LC 214/2025, art. 346; EC 132/2023)."
                )

        deducao_icms_fcp_iss = Decimal("0.00")
        if trans["deduz_icms_fcp_iss_base"]:
            deducao_icms_fcp_iss = Decimal(str(v_icms)) + Decimal(str(v_fcp)) + Decimal(str(v_iss))
            if deducao_icms_fcp_iss > 0:
                memoria.append(
                    f"Vigência {ano_fato_gerador}: ICMS (R$ {v_icms:.2f}), FCP (R$ {v_fcp:.2f}) e ISS (R$ {v_iss:.2f}) "
                    f"deduzidos da base de IBS/CBS e IS (redução gradual ICMS/ISS no ano: {trans['reducao_icms_iss_pct']:.0f}%)."
                )
        else:
            if v_icms > 0 or v_fcp > 0 or v_iss > 0:
                componentes_ignorados["vICMS"] = v_icms
                componentes_ignorados["vFCP"] = v_fcp
                componentes_ignorados["vISS"] = v_iss
                avisos.append(
                    f"Vigência {ano_fato_gerador}: ICMS (R$ {v_icms:.2f}), FCP (R$ {v_fcp:.2f}) e ISS (R$ {v_iss:.2f}) "
                    "foram IGNORADOS pois foram definitivamente extintos em 2033 (IVA Dual pleno — EC 132/2023)."
                )

        if v_is > 0 and not trans["imposto_seletivo_vigente"]:
            avisos.append(
                f"Atenção: vIS (R$ {v_is:.2f}) informado em {ano_fato_gerador}, antes da vigência legal do Imposto Seletivo (2027). "
                "Mantido na composição de baseRG para fins de simulação."
            )

        base_is_dec = max(Decimal("0.00"), v_bruto - deducao_pis_cofins - deducao_icms_fcp_iss)
        base_rg_dec = max(Decimal("0.00"), base_is_dec + Decimal(str(v_is)))
        base_sn_dec = max(Decimal("0.00"), v_bruto)

        memoria.append(
            f"baseIS = max(0, {_round2(v_bruto):.2f} - {_round2(deducao_pis_cofins):.2f} - {_round2(deducao_icms_fcp_iss):.2f}) = R$ {_round2(base_is_dec):.2f}."
        )
        memoria.append(
            f"baseRG (IBS/CBS) = baseIS ({_round2(base_is_dec):.2f}) + vIS ({v_is:.2f}) = R$ {_round2(base_rg_dec):.2f} (LC 214/2025, art. 12 §1º IV)."
        )
        memoria.append(
            f"baseSN (Receita Bruta Simples Nacional) = R$ {_round2(base_sn_dec):.2f} (LC 123/2006, art. 3º §1º)."
        )

        return {
            "engine_mode": "sandbox",
            "fallback_reason": fallback_reason,
            "anoFatoGerador": ano_fato_gerador,
            "faseTransicao": trans["fase"],
            "tipoDocumento": tipo_documento,
            "natureza": natureza,
            "baseRG": _round2(base_rg_dec),
            "baseIS": _round2(base_is_dec),
            "baseSN": _round2(base_sn_dec),
            "componentesAplicados": {
                "vBrutoComercial": _round2(v_bruto),
                "deducaoPisCofins": _round2(deducao_pis_cofins),
                "deducaoIcmsFcpIss": _round2(deducao_icms_fcp_iss),
                "adicaoISNaBaseRG": _round2(v_is),
            },
            "componentesIgnorados": componentes_ignorados,
            "avisos": avisos,
            "memoriaCalculo": memoria,
            "fundamentoLegal": [
                "LC 214/2025, art. 12, §1º, IV e §2º (Composição da Base de Cálculo)",
                trans["fundamento_legal"],
                "NT 2026.005 — Base de Cálculo Unificada",
            ],
        }

    # =========================================================================
    # 5. DADOS ABERTOS & CONSULTAS DETERMINÍSTICAS
    # =========================================================================

    def consultar_ncm_nbs(
        self,
        codigo_ou_termo: str,
        tipo: Literal["auto", "ncm", "nbs"] = "auto",
    ) -> dict[str, Any]:
        """Consulta enquadramento LC 214/2025 e Simples Nacional para NCM ou NBS por código ou descrição."""
        termo_raw = codigo_ou_termo.strip()
        digits = _digits_only(termo_raw)
        termo_low = termo_raw.lower()

        pools: list[dict[str, dict[str, Any]]] = []
        if tipo in ("auto", "ncm"):
            pools.append(NCM_CATALOG)
        if tipo in ("auto", "nbs"):
            pools.append(NBS_CATALOG)

        resultados: list[dict[str, Any]] = []
        for pool in pools:
            if digits and digits in pool:
                resultados.append(pool[digits])
                continue
            for code, entry in pool.items():
                if (digits and code.startswith(digits)) or (
                    termo_low
                    and (
                        termo_low in entry["descricao"].lower()
                        or termo_low in entry["fundamento_legal"].lower()
                        or termo_low == entry["cClassTrib_padrao"]
                    )
                ):
                    resultados.append(entry)

        # Deduplica mantendo ordem
        seen: set[str] = set()
        unicos: list[dict[str, Any]] = []
        for item in resultados:
            key = f"{item['tipo']}:{item['codigo']}"
            if key not in seen:
                seen.add(key)
                cct = CCLASSTRIB_CATALOG.get(item["cClassTrib_padrao"])
                enriched = dict(item)
                if cct:
                    enriched["cClassTrib_detalhe"] = {
                        "titulo": cct["titulo"],
                        "reducao_ibs_pct": cct["reducao_ibs_pct"],
                        "reducao_cbs_pct": cct["reducao_cbs_pct"],
                    }
                unicos.append(enriched)

        return {
            "engine_mode": "sandbox",
            "consulta": termo_raw,
            "tipo": tipo,
            "totalEncontrados": len(unicos),
            "resultados": unicos,
            "dica": (
                None
                if unicos
                else "Código não listado no catálogo resumido; para mercadorias/serviços sem regime diferenciado nos Anexos I–XV da LC 214/2025, aplica-se tributação integral (CST 000 / cClassTrib 000001)."
            ),
        }

    def consultar_aliquotas_referencia(
        self,
        uf: str | None = "SP",
        municipio: str | int | None = None,
        ano: int = 2026,
        incluir_cronograma: bool = False,
    ) -> dict[str, Any]:
        """Consulta alíquotas de referência CBS, IBS UF e IBS Municipal para o ano/UF/município."""
        uf_norm = (uf or "SP").strip().upper()
        uf_valida = uf_norm in ALIQUOTAS_UF
        aliquotas = get_aliquotas_para_ano(ano=ano, uf=uf_norm if uf_valida else "SP", municipio=municipio)
        mun_info = resolve_municipio(municipio, uf_norm if uf_valida else None)

        resp: dict[str, Any] = {
            "engine_mode": "sandbox",
            "ufValida": uf_valida,
            "aliquotas": aliquotas,
            "municipioEncontrado": mun_info,
            "municipiosDisponiveisNaUF": [
                m for m in ALIQUOTAS_MUNICIPIOS.values() if m["uf"] == aliquotas["uf"]
            ],
        }
        if incluir_cronograma:
            resp["cronogramaTransicao"] = TRANSICAO_LC214
        return resp

    def consultar_atividades_simples(
        self,
        codigo: str | None = None,
        termo: str | None = None,
        anexo: str | None = None,
        incluir_faixas: bool = True,
    ) -> dict[str, Any]:
        """Consulta catálogo de atividades (01..14) e tabelas de faixas dos Anexos I–V do Simples Nacional."""
        atividades = list(ATIVIDADES_SIMPLES.values())

        if codigo:
            cod_norm = str(codigo).strip().zfill(2)
            atividades = [a for a in atividades if a["codigo"] == cod_norm]
        if anexo:
            anx_norm = anexo.strip().upper()
            atividades = [
                a
                for a in atividades
                if a["anexo"] == anx_norm or a.get("anexo_com_fator_r") == anx_norm
            ]
        if termo:
            t = termo.strip().lower()
            atividades = [
                a
                for a in atividades
                if t in a["descricao"].lower() or t in a["fundamento_legal"].lower()
            ]

        anexos_out: dict[str, Any] = {}
        if incluir_faixas:
            if anexo and anexo.strip().upper() in ANEXOS_SIMPLES:
                key = anexo.strip().upper()
                anexos_out[key] = ANEXOS_SIMPLES[key]
            else:
                anexos_out = ANEXOS_SIMPLES

        return {
            "engine_mode": "sandbox",
            "totalAtividades": len(atividades),
            "atividades": atividades,
            "anexos": anexos_out,
            "regraFatorR": "Atividades sujeitas ao Fator R (10 e 11) migram do Anexo V para o Anexo III quando folha_12m / rbt12 >= 28% (LC 123/2006, art. 18, §5º-J).",
            "sublimiteEstadualMunicipal": 3_600_000.0,
            "limiteGlobalSimples": 4_800_000.0,
        }

    def explicar_erro_fiscal(self, codigo_ou_termo: str) -> dict[str, Any]:
        """Explica e fornece remediação exata para códigos REG-001..REG-020 e VSN-001..VSN-040."""
        exact = lookup_error(codigo_ou_termo)
        if exact is not None:
            return {
                "engine_mode": "sandbox",
                "encontrado": True,
                "erro": exact,
                "relacionados": [],
            }

        termo = codigo_ou_termo.strip().lower()
        matches = [
            err
            for err in ERROR_CATALOG.values()
            if termo in err["titulo"].lower()
            or termo in err["descricao"].lower()
            or termo in err["causa_provavel"].lower()
            or any(termo in c.lower() for c in err["campos_afetados"])
        ]
        return {
            "engine_mode": "sandbox",
            "encontrado": len(matches) > 0,
            "erro": matches[0] if len(matches) == 1 else None,
            "relacionados": matches[:10],
            "totalCatalogo": len(ERROR_CATALOG),
            "faixasSuportadas": ["REG-001..REG-020", "VSN-001..VSN-040"],
        }

    # =========================================================================
    # 6. XML TRIBUTÁRIO (GERAR E VALIDAR GRUPOS <IBSCBS> / <IS> VIA LXML)
    # =========================================================================

    async def gerar_validar_xml_tributario(
        self,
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
        """Gera e/ou valida XML tributário NT 2026.005 (<IBSCBS> e <IS>) com precisão via lxml."""
        generated_xml: str | None = None

        if acao in ("gerar", "gerar_e_validar"):
            aliq_ref = get_aliquotas_para_ano(ano=ano, uf=uf)
            cct = CCLASSTRIB_CATALOG.get(cclasstrib, CCLASSTRIB_CATALOG["000001"])
            red_cbs = float(cct["reducao_cbs_pct"])
            red_ibs = float(cct["reducao_ibs_pct"])

            pcbs = float(p_cbs) if p_cbs is not None else _round4(aliq_ref["aliquota_cbs"] * (1 - red_cbs / 100.0))
            pibs_uf = float(p_ibs_uf) if p_ibs_uf is not None else _round4(aliq_ref["aliquota_ibs_uf"] * (1 - red_ibs / 100.0))
            pibs_mun = float(p_ibs_mun) if p_ibs_mun is not None else _round4(aliq_ref["aliquota_ibs_mun"] * (1 - red_ibs / 100.0))

            v_is_val = 0.0
            has_is = (v_bc_is is not None and p_is is not None and p_is > 0)
            if has_is:
                v_is_val = _round2(Decimal(str(v_bc_is)) * Decimal(str(p_is)) / Decimal("100"))

            vbc_efet = _round2(Decimal(str(v_bc)) + Decimal(str(v_is_val))) if has_is and v_bc == v_bc_is else _round2(v_bc)
            vcbs = _round2(Decimal(str(vbc_efet)) * Decimal(str(pcbs)) / Decimal("100"))
            vibs_uf = _round2(Decimal(str(vbc_efet)) * Decimal(str(pibs_uf)) / Decimal("100"))
            vibs_mun = _round2(Decimal(str(vbc_efet)) * Decimal(str(pibs_mun)) / Decimal("100"))

            ibscbs_el = etree.Element("IBSCBS")
            etree.SubElement(ibscbs_el, "CST").text = str(cst).zfill(3)
            etree.SubElement(ibscbs_el, "cClassTrib").text = str(cclasstrib)

            if str(cst).zfill(3) not in ("400", "410", "550"):
                gibscbs = etree.SubElement(ibscbs_el, "gIBSCBS")
                etree.SubElement(gibscbs, "vBC").text = f"{vbc_efet:.2f}"

                guf = etree.SubElement(gibscbs, "gIBSUF")
                etree.SubElement(guf, "pIBSUF").text = f"{pibs_uf:.4f}"
                if red_ibs > 0:
                    gred_uf = etree.SubElement(guf, "gRed")
                    etree.SubElement(gred_uf, "pRedAliq").text = f"{red_ibs:.2f}"
                etree.SubElement(guf, "vIBSUF").text = f"{vibs_uf:.2f}"

                gmun = etree.SubElement(gibscbs, "gIBSMun")
                etree.SubElement(gmun, "pIBSMun").text = f"{pibs_mun:.4f}"
                if red_ibs > 0:
                    gred_mun = etree.SubElement(gmun, "gRed")
                    etree.SubElement(gred_mun, "pRedAliq").text = f"{red_ibs:.2f}"
                etree.SubElement(gmun, "vIBSMun").text = f"{vibs_mun:.2f}"

                gcbs = etree.SubElement(gibscbs, "gCBS")
                etree.SubElement(gcbs, "pCBS").text = f"{pcbs:.4f}"
                if red_cbs > 0:
                    gred_cbs = etree.SubElement(gcbs, "gRed")
                    etree.SubElement(gred_cbs, "pRedAliq").text = f"{red_cbs:.2f}"
                etree.SubElement(gcbs, "vCBS").text = f"{vcbs:.2f}"

            is_el: etree._Element | None = None
            if has_is:
                is_el = etree.Element("IS")
                etree.SubElement(is_el, "CSTIS").text = "000"
                etree.SubElement(is_el, "cClassTribIS").text = "000001"
                etree.SubElement(is_el, "vBCIS").text = f"{float(v_bc_is):.2f}"
                etree.SubElement(is_el, "pIS").text = f"{float(p_is):.4f}"
                etree.SubElement(is_el, "vIS").text = f"{v_is_val:.2f}"

            if subtipo == "nota":
                root_tag = {"nfe": "NFe", "nfce": "NFCe", "nfse": "NFSe"}[tipo]
                root = etree.Element(root_tag, versao="4.00" if tipo != "nfse" else "1.00")
                inf = etree.SubElement(root, f"inf{root_tag}")
                det = etree.SubElement(inf, "det", nItem="1")
                imposto = etree.SubElement(det, "imposto")
                imposto.append(ibscbs_el)
                if is_el is not None:
                    imposto.append(is_el)
                xml_target = root
            else:
                if is_el is not None:
                    wrapper = etree.Element("imposto")
                    wrapper.append(ibscbs_el)
                    wrapper.append(is_el)
                    xml_target = wrapper
                else:
                    xml_target = ibscbs_el

            generated_xml = etree.tostring(
                xml_target, pretty_print=True, encoding="unicode", xml_declaration=False
            ).strip()

        xml_to_validate = xml_conteudo if (acao == "validar" and xml_conteudo is not None) else generated_xml
        validacao: dict[str, Any] | None = None
        if acao in ("validar", "gerar_e_validar"):
            validacao = self._validate_xml_string(xml_to_validate or "")

        return {
            "engine_mode": "sandbox",
            "acao": acao,
            "tipo": tipo,
            "subtipo": subtipo,
            "xml": generated_xml if generated_xml is not None else xml_to_validate,
            "validacao": validacao,
            "valido": validacao["valido"] if validacao is not None else True,
            "fundamentoLegal": "NT 2026.005 — Leiaute XML dos grupos <IBSCBS> e <IS>",
        }

    def _validate_xml_string(self, xml_text: str) -> dict[str, Any]:
        erros: list[dict[str, Any]] = []
        if not xml_text or not xml_text.strip():
            return {
                "valido": False,
                "erros": [{"linha": 1, "coluna": 1, "codigo": "XML-001", "mensagem": "Conteúdo XML vazio."}],
                "resumoTags": {},
            }

        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        try:
            root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
        except etree.XMLSyntaxError as exc:
            line, col = exc.position if hasattr(exc, "position") and exc.position else (1, 1)
            return {
                "valido": False,
                "erros": [
                    {
                        "linha": int(line),
                        "coluna": int(col),
                        "codigo": "XML-SYNTAX",
                        "mensagem": f"Erro de sintaxe XML: {exc.msg}",
                    }
                ],
                "resumoTags": {},
            }

        def local(tag: str) -> str:
            return tag.split("}")[-1] if "}" in tag else tag

        def find_desc(node: etree._Element, name: str) -> etree._Element | None:
            if local(node.tag) == name:
                return node
            for el in node.iter():
                if local(el.tag) == name:
                    return el
            return None

        ibscbs = find_desc(root, "IBSCBS")
        is_node = find_desc(root, "IS")

        if ibscbs is None and is_node is None:
            erros.append(
                {
                    "linha": getattr(root, "sourceline", 1) or 1,
                    "coluna": 1,
                    "codigo": "XML-002",
                    "mensagem": "Nenhum grupo tributário <IBSCBS> ou <IS> encontrado no XML.",
                }
            )
            return {"valido": False, "erros": erros, "resumoTags": {"raiz": local(root.tag)}}

        resumo: dict[str, Any] = {"raiz": local(root.tag)}

        if ibscbs is not None:
            cst_el = find_desc(ibscbs, "CST")
            cct_el = find_desc(ibscbs, "cClassTrib")

            if cst_el is None or not (cst_el.text or "").strip():
                erros.append(
                    {
                        "linha": getattr(ibscbs, "sourceline", 1) or 1,
                        "coluna": 1,
                        "codigo": "REG-009",
                        "mensagem": "Tag obrigatória <CST> ausente ou vazia dentro de <IBSCBS>.",
                    }
                )
            else:
                cst_val = cst_el.text.strip()
                resumo["CST"] = cst_val
                if cst_val not in CST_CATALOG:
                    erros.append(
                        {
                            "linha": getattr(cst_el, "sourceline", 1) or 1,
                            "coluna": 1,
                            "codigo": "REG-009",
                            "mensagem": f"CST '{cst_val}' inexistente na tabela oficial IBS/CBS.",
                        }
                    )

            if cct_el is None or not (cct_el.text or "").strip():
                erros.append(
                    {
                        "linha": getattr(ibscbs, "sourceline", 1) or 1,
                        "coluna": 1,
                        "codigo": "REG-010",
                        "mensagem": "Tag obrigatória <cClassTrib> ausente ou vazia dentro de <IBSCBS>.",
                    }
                )
            else:
                cct_val = cct_el.text.strip()
                resumo["cClassTrib"] = cct_val
                if cct_val not in CCLASSTRIB_CATALOG:
                    erros.append(
                        {
                            "linha": getattr(cct_el, "sourceline", 1) or 1,
                            "coluna": 1,
                            "codigo": "REG-010",
                            "mensagem": f"cClassTrib '{cct_val}' não reconhecido na tabela oficial.",
                        }
                    )
                elif "CST" in resumo and CCLASSTRIB_CATALOG[cct_val]["cst"] != resumo["CST"]:
                    erros.append(
                        {
                            "linha": getattr(cct_el, "sourceline", 1) or 1,
                            "coluna": 1,
                            "codigo": "REG-010",
                            "mensagem": f"cClassTrib '{cct_val}' incompatível com CST '{resumo['CST']}'.",
                        }
                    )

            gibscbs = find_desc(ibscbs, "gIBSCBS")
            if gibscbs is not None:
                vbc_el = find_desc(gibscbs, "vBC")
                try:
                    vbc_val = float((vbc_el.text or "").strip()) if vbc_el is not None else -1.0
                except ValueError:
                    vbc_val = -1.0
                if vbc_val < 0:
                    erros.append(
                        {
                            "linha": getattr(vbc_el if vbc_el is not None else gibscbs, "sourceline", 1) or 1,
                            "coluna": 1,
                            "codigo": "REG-012",
                            "mensagem": "Tag <vBC> ausente ou inválida em <gIBSCBS>.",
                        }
                    )
                else:
                    resumo["vBC"] = vbc_val
                    for grp_name, p_tag, v_tag in (
                        ("gCBS", "pCBS", "vCBS"),
                        ("gIBSUF", "pIBSUF", "vIBSUF"),
                        ("gIBSMun", "pIBSMun", "vIBSMun"),
                    ):
                        grp = find_desc(gibscbs, grp_name)
                        if grp is None:
                            erros.append(
                                {
                                    "linha": getattr(gibscbs, "sourceline", 1) or 1,
                                    "coluna": 1,
                                    "codigo": "XML-003",
                                    "mensagem": f"Subgrupo obrigatório <{grp_name}> ausente em <gIBSCBS>.",
                                }
                            )
                            continue
                        p_el = find_desc(grp, p_tag)
                        v_el = find_desc(grp, v_tag)
                        try:
                            p_val = float((p_el.text or "").strip())
                            v_val = float((v_el.text or "").strip())
                            resumo[v_tag] = v_val
                            esperado = _round2(Decimal(str(vbc_val)) * Decimal(str(p_val)) / Decimal("100"))
                            if abs(v_val - esperado) > 0.02:
                                erros.append(
                                    {
                                        "linha": getattr(v_el if v_el is not None else grp, "sourceline", 1) or 1,
                                        "coluna": 1,
                                        "codigo": "REG-019",
                                        "mensagem": f"Divergência em <{v_tag}>: informado {v_val:.2f}, esperado {esperado:.2f} (vBC={vbc_val:.2f} x {p_tag}={p_val:.4f}%).",
                                    }
                                )
                        except (AttributeError, ValueError):
                            erros.append(
                                {
                                    "linha": getattr(grp, "sourceline", 1) or 1,
                                    "coluna": 1,
                                    "codigo": "XML-004",
                                    "mensagem": f"Valores numéricos inválidos em <{grp_name}> (<{p_tag}> / <{v_tag}>).",
                                }
                            )

        if is_node is not None:
            vbc_is_el = find_desc(is_node, "vBCIS")
            pis_el = find_desc(is_node, "pIS")
            vis_el = find_desc(is_node, "vIS")
            try:
                vbc_is_v = float((vbc_is_el.text or "").strip())
                pis_v = float((pis_el.text or "").strip())
                vis_v = float((vis_el.text or "").strip())
                resumo["vIS"] = vis_v
                esp_is = _round2(Decimal(str(vbc_is_v)) * Decimal(str(pis_v)) / Decimal("100"))
                if abs(vis_v - esp_is) > 0.02:
                    erros.append(
                        {
                            "linha": getattr(vis_el if vis_el is not None else is_node, "sourceline", 1) or 1,
                            "coluna": 1,
                            "codigo": "REG-019",
                            "mensagem": f"Divergência em <vIS>: informado {vis_v:.2f}, esperado {esp_is:.2f}.",
                        }
                    )
            except (AttributeError, ValueError):
                erros.append(
                    {
                        "linha": getattr(is_node, "sourceline", 1) or 1,
                        "coluna": 1,
                        "codigo": "XML-005",
                        "mensagem": "Tags obrigatórias <vBCIS>, <pIS> ou <vIS> ausentes/inválidas em <IS>.",
                    }
                )

        return {
            "valido": len(erros) == 0,
            "erros": erros,
            "resumoTags": resumo,
        }

    # =========================================================================
    # 7. GERADOR REAL DE DANFSe PDF (VIA LXML + FPDF2)
    # =========================================================================

    async def gerar_danfse_pdf(
        self,
        xml_nfse: str | None = None,
        stc: int = 0,
        canhoto: bool = False,
        output_path: str | None = None,
    ) -> dict[str, Any]:
        """Gera DANFSe em PDF real (%PDF-) a partir de XML NFS-e (Padrão Nacional LC 214/2025)."""
        xml_source = xml_nfse.strip() if (xml_nfse and xml_nfse.strip()) else SAMPLE_NFSE_XML
        usou_exemplo = not bool(xml_nfse and xml_nfse.strip())

        if stc not in (0, 1, 2):
            raise ValueError("Parâmetro `stc` deve ser 0 (Normal), 1 (Cancelada) ou 2 (Substituída/Homologação).")

        ok, live_bytes, fallback_reason = await self._try_live_request(
            "danfse",
            "/danfse/pdf",
            raw_content=xml_source.encode("utf-8"),
            content_type="application/xml",
            params={"stc": stc, "canhoto": str(canhoto).lower()},
            expect_bytes=True,
        )
        if ok and isinstance(live_bytes, bytes) and live_bytes.startswith(b"%PDF-"):
            resumo = self._parse_nfse_fields(xml_source)
            return self._finalize_pdf_response(
                live_bytes,
                engine_mode="live",
                fallback_reason=None,
                stc=stc,
                canhoto=canhoto,
                usou_exemplo=usou_exemplo,
                resumo=resumo,
                output_path=output_path,
            )

        resumo = self._parse_nfse_fields(xml_source)
        pdf_bytes = self._render_danfse_fpdf(resumo, stc=stc, canhoto=canhoto)
        return self._finalize_pdf_response(
            pdf_bytes,
            engine_mode="sandbox",
            fallback_reason=fallback_reason,
            stc=stc,
            canhoto=canhoto,
            usou_exemplo=usou_exemplo,
            resumo=resumo,
            output_path=output_path,
        )

    def _parse_nfse_fields(self, xml_text: str) -> dict[str, str]:
        parser = etree.XMLParser(resolve_entities=False, no_network=True)
        try:
            root = etree.fromstring(xml_text.encode("utf-8"), parser=parser)
        except etree.XMLSyntaxError as exc:
            raise ValueError(f"XML NFS-e inválido na linha {exc.position[0]}: {exc.msg}") from exc

        def find_text(parent: etree._Element | None, *tag_names: str, default: str = "-") -> str:
            if parent is None:
                return default
            for el in parent.iter():
                local = el.tag.split("}")[-1] if "}" in el.tag else el.tag
                if local in tag_names and el.text and el.text.strip():
                    return el.text.strip()
            return default

        def find_node(parent: etree._Element, *tag_names: str) -> etree._Element | None:
            for el in parent.iter():
                local = el.tag.split("}")[-1] if "}" in el.tag else el.tag
                if local in tag_names:
                    return el
            return None

        emit = find_node(root, "emit", "prest", "Prestador")
        toma = find_node(root, "toma", "Tomador")
        serv = find_node(root, "serv", "Servico")
        valores = find_node(root, "valores", "Valores")
        ibscbs = find_node(root, "IBSCBS")
        inf = find_node(root, "infNFSe", "InfNfse")

        serv_node = serv if serv is not None else root
        valores_node = valores if valores is not None else root
        return {
            "chave": (inf.get("Id") if inf is not None and inf.get("Id") else None)
            or find_text(root, "chNFSe", "CodigoVerificacao", default="NFS35503082027000000001"),
            "numero": find_text(root, "nNFSe", "Numero", default="202700000001"),
            "serie": find_text(root, "serie", "Serie", default="1"),
            "emissao": find_text(root, "dhEmi", "DataEmissao", default=datetime.now().strftime("%Y-%m-%dT%H:%M:%S-03:00")),
            "competencia": find_text(root, "dCompet", "Competencia", default="2027-03-01"),
            "local_emissao": find_text(root, "xLocEmi", default="Sao Paulo - SP"),
            "prestador_nome": find_text(emit, "xNome", "RazaoSocial", default="PRESTADOR EXEMPLO LTDA"),
            "prestador_cnpj": find_text(emit, "CNPJ", "CPF", default="00000000000100"),
            "prestador_end": find_text(emit, "xLgr", "Endereco", default="Endereco nao informado"),
            "tomador_nome": find_text(toma, "xNome", "RazaoSocial", default="TOMADOR EXEMPLO S.A."),
            "tomador_cnpj": find_text(toma, "CNPJ", "CPF", default="00000000000200"),
            "tomador_end": find_text(toma, "xLgr", "Endereco", default="Endereco nao informado"),
            "c_nbs": find_text(serv_node, "cNBS", "ItemListaServico", default="115021000"),
            "descricao_serv": find_text(serv_node, "xDescServ", "Discriminacao", default="Prestacao de servicos"),
            "v_serv": find_text(valores_node, "vServ", "ValorServicos", default="0.00"),
            "v_bc": find_text(valores_node, "vBC", "BaseCalculo", default="0.00"),
            "v_iss": find_text(valores_node, "vISS", "ValorIss", default="0.00"),
            "v_liq": find_text(valores_node, "vLiq", "ValorLiquidoNfse", default=find_text(valores_node, "vServ", default="0.00")),
            "cst_ibscbs": find_text(ibscbs, "CST", default="000"),
            "cclasstrib": find_text(ibscbs, "cClassTrib", default="000001"),
            "v_cbs": find_text(ibscbs, "vCBS", default="0.00"),
            "v_ibs_uf": find_text(ibscbs, "vIBSUF", default="0.00"),
            "v_ibs_mun": find_text(ibscbs, "vIBSMun", default="0.00"),
        }

    def _render_danfse_fpdf(self, d: dict[str, str], *, stc: int, canhoto: bool) -> bytes:
        pdf = FPDF(orientation="P", unit="mm", format="A4")
        pdf.set_auto_page_break(auto=True, margin=12)
        pdf.add_page()

        # Canhoto destacável opcional
        if canhoto:
            pdf.set_draw_color(100, 116, 139)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(
                0,
                6,
                _safe_pdf_text(
                    f"RECEBEMOS DE {d['prestador_nome']} OS SERVICOS CONSTANTES DA NFS-e N. {d['numero']}"
                ),
                border="LTR",
                new_x="LMARGIN",
                new_y="NEXT",
            )
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(65, 8, "DATA DE RECEBIMENTO: ____/____/________", border="LB")
            pdf.cell(0, 8, "IDENTIFICACAO E ASSINATURA DO RECEBEDOR: ___________________________", border="RB", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)
            pdf.set_font("Helvetica", "", 7)
            pdf.cell(0, 3, "- " * 70, align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(3)

        # Cabeçalho DANFSe
        pdf.set_fill_color(15, 23, 42)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 13)
        pdf.cell(0, 10, "DANFSe - Documento Auxiliar da NFS-e (Padrao Nacional)", fill=True, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(
            0,
            6,
            _safe_pdf_text(f"Reforma Tributaria LC 214/2025 & NT 2026.005 | Chave: {d['chave']}"),
            fill=True,
            align="C",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.set_text_color(15, 23, 42)
        pdf.ln(3)

        # Bloco Identificação
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(45, 7, _safe_pdf_text(f"Numero NFS-e: {d['numero']}"), border=1)
        pdf.cell(25, 7, _safe_pdf_text(f"Serie: {d['serie']}"), border=1)
        pdf.cell(65, 7, _safe_pdf_text(f"Emissao: {d['emissao'][:19]}"), border=1)
        pdf.cell(0, 7, _safe_pdf_text(f"Competencia: {d['competencia']}"), border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        # Prestador
        pdf.set_fill_color(241, 245, 249)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "PRESTADOR DE SERVICOS", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(125, 6, _safe_pdf_text(f"Razao Social: {d['prestador_nome']}"), border="LB")
        pdf.cell(0, 6, _safe_pdf_text(f"CNPJ/CPF: {d['prestador_cnpj']}"), border="RB", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, _safe_pdf_text(f"Endereco: {d['prestador_end']} | Local: {d['local_emissao']}"), border="LRB", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        # Tomador
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "TOMADOR DE SERVICOS", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(125, 6, _safe_pdf_text(f"Razao Social: {d['tomador_nome']}"), border="LB")
        pdf.cell(0, 6, _safe_pdf_text(f"CNPJ/CPF: {d['tomador_cnpj']}"), border="RB", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, _safe_pdf_text(f"Endereco: {d['tomador_end']}"), border="LRB", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

        # Discriminação dos Serviços
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, _safe_pdf_text(f"DISCRIMINACAO DOS SERVICOS (NBS: {d['c_nbs']})"), border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.multi_cell(0, 6, _safe_pdf_text(d["descricao_serv"]), border="LRB")
        pdf.ln(2)

        # Quadro de Valores & Tributos LC 214/2025
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 6, "VALORES E TRIBUTOS (ISS + IVA DUAL IBS/CBS - LC 214/2025)", border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8.5)
        pdf.cell(48, 7, _safe_pdf_text(f"Valor Servicos: R$ {d['v_serv']}"), border=1)
        pdf.cell(48, 7, _safe_pdf_text(f"Base Calculo: R$ {d['v_bc']}"), border=1)
        pdf.cell(47, 7, _safe_pdf_text(f"ISS: R$ {d['v_iss']}"), border=1)
        pdf.cell(0, 7, _safe_pdf_text(f"Valor Liquido: R$ {d['v_liq']}"), border=1, new_x="LMARGIN", new_y="NEXT")

        pdf.cell(48, 7, _safe_pdf_text(f"CST/cClassTrib: {d['cst_ibscbs']}/{d['cclasstrib']}"), border=1)
        pdf.cell(48, 7, _safe_pdf_text(f"CBS: R$ {d['v_cbs']}"), border=1)
        pdf.cell(47, 7, _safe_pdf_text(f"IBS UF: R$ {d['v_ibs_uf']}"), border=1)
        pdf.cell(0, 7, _safe_pdf_text(f"IBS Mun: R$ {d['v_ibs_mun']}"), border=1, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

        # Marca d'água / tarja de situação (stc=1 Cancelada, stc=2 Substituída/Homologação)
        if stc in (1, 2):
            watermark = "DOCUMENTO CANCELADO - SEM VALOR FISCAL" if stc == 1 else "DOCUMENTO SUBSTITUIDO / HOMOLOGACAO"
            pdf.set_text_color(220, 38, 38)
            pdf.set_draw_color(220, 38, 38)
            pdf.set_font("Helvetica", "B", 16)
            pdf.cell(0, 14, watermark, border=1, align="C", new_x="LMARGIN", new_y="NEXT")
            pdf.set_text_color(15, 23, 42)
            pdf.ln(2)

        pdf.set_font("Helvetica", "I", 7.5)
        pdf.cell(
            0,
            5,
            "Gerado pelo RFB RTC MCP Copilot (Contrato Oficial calculadora-rtc-gerador-danfse / NT 2026.005).",
            align="C",
        )

        raw = pdf.output()
        return bytes(raw)

    def _finalize_pdf_response(
        self,
        pdf_bytes: bytes,
        *,
        engine_mode: str,
        fallback_reason: str | None,
        stc: int,
        canhoto: bool,
        usou_exemplo: bool,
        resumo: dict[str, str],
        output_path: str | None,
    ) -> dict[str, Any]:
        saved_path: str | None = None
        if output_path:
            target = Path(output_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(pdf_bytes)
            saved_path = str(target.resolve())

        status_label = {0: "NORMAL", 1: "CANCELADA", 2: "SUBSTITUIDA_HOMOLOGACAO"}[stc]
        return {
            "engine_mode": engine_mode,
            "fallback_reason": fallback_reason,
            "situacao": status_label,
            "stc": stc,
            "canhoto": canhoto,
            "usouXmlExemplo": usou_exemplo,
            "headerValido": pdf_bytes.startswith(b"%PDF-"),
            "tamanhoBytes": len(pdf_bytes),
            "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
            "arquivoSalvo": saved_path,
            "resumoNfse": resumo,
            "pdfBase64": base64.b64encode(pdf_bytes).decode("ascii"),
        }

    @staticmethod
    def _err_obj(codigo: str, detalhe: str) -> dict[str, Any]:
        meta = ERROR_CATALOG.get(codigo, {})
        return {
            "codigo": codigo,
            "severidade": meta.get("severidade", "ERRO_BLOQUEANTE"),
            "titulo": meta.get("titulo", codigo),
            "mensagem": detalhe,
            "fundamentoLegal": meta.get("fundamento_legal", "NT 2026.005"),
        }
