# -*- coding: utf-8 -*-
"""Cliente somente leitura para a API PHP do ASSIST.

Este módulo mantém a comunicação com o ASSIST fora da lógica de carga da
dimensão de materiais. O token e os endereços da API são lidos do ambiente ou
do arquivo .env na raiz do HUB_indicadores.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import requests
from dotenv import load_dotenv


# O arquivo ficará em code/analiseEstoques/services; quatro níveis acima está
# a raiz do repositório HUB_indicadores.
ROOT = Path(__file__).resolve().parents[3]

COLUNAS_LANCAMENTOS = (
    "ID",
    "OS",
    "Produto",
    "DescricaoProduto",
    "Unidade",
    "Origem",
    "Item",
    "DescricaoItem",
    "Quantidade",
    "DataHora",
    "NS",
    "Defeito",
    "Solucao",
    "Observacao",
    "Usuario",
)
COLUNAS_PROCESSAMENTO = ("material", "processamento")


class AssistAPIError(RuntimeError):
    """Falha de configuração, comunicação ou contrato da API ASSIST."""


def _configurar(variavel_url: str) -> tuple[str, str, int]:
    """Valida endpoint, token e timeout antes de fazer uma chamada HTTP."""
    load_dotenv(ROOT / ".env", override=False)

    url = os.getenv(variavel_url, "").strip()
    token = os.getenv("ASSIST_API_TOKEN", "").strip()

    if (
        not token
        or token == "INSIRA_SEU_TOKEN_AQUI"
        or any(caractere.isspace() or caractere in "&=" for caractere in token)
        or "://" in token
    ):
        raise AssistAPIError("Token ASSIST ausente ou inválido.")

    try:
        partes = urlsplit(url)
        endpoint_valido = (
            partes.scheme == "https"
            and partes.hostname == "assist.intelbras.com.br"
            and partes.port in (None, 443)
            and not partes.username
            and not partes.password
            and not partes.query
            and not partes.fragment
        )
    except ValueError:
        endpoint_valido = False

    if not endpoint_valido:
        raise AssistAPIError(f"Endpoint inválido: {variavel_url}.")

    try:
        timeout = int(os.getenv("ASSIST_API_TIMEOUT", "120"))
        if timeout <= 0:
            raise ValueError
    except ValueError:
        raise AssistAPIError(
            "ASSIST_API_TIMEOUT deve ser inteiro positivo."
        ) from None

    return url, token, timeout


def _consultar(
    variavel_url: str,
    colunas: tuple[str, ...],
    filtros: dict[str, str] | None = None,
) -> pd.DataFrame:
    """Consulta a API e valida integralmente o formato da resposta JSON."""
    url, token, timeout = _configurar(variavel_url)
    parametros = {"token": token, "formato": "json"}
    parametros.update(filtros or {})

    # Não propagar exceções de requests: elas podem incluir a URL com token.
    try:
        resposta = requests.get(
            url,
            params=parametros,
            timeout=timeout,
            verify=True,
            allow_redirects=False,
        )
    except requests.exceptions.Timeout:
        raise AssistAPIError("Tempo limite excedido na API ASSIST.") from None
    except requests.exceptions.SSLError:
        raise AssistAPIError("Falha na validação TLS da API ASSIST.") from None
    except requests.exceptions.RequestException:
        raise AssistAPIError("Falha de comunicação com a API ASSIST.") from None

    with resposta:
        if resposta.status_code != 200:
            raise AssistAPIError(
                f"API ASSIST retornou HTTP {resposta.status_code}."
            )
        try:
            dados = resposta.json()
        except ValueError:
            raise AssistAPIError("Resposta ASSIST não contém JSON válido.") from None

    # Uma resposta vazia não pode apagar/substituir a dimensão atual.
    if not isinstance(dados, list) or not dados:
        raise AssistAPIError("Resposta ASSIST vazia ou fora do contrato.")

    colunas_esperadas = set(colunas)
    for numero, registro in enumerate(dados, start=1):
        if not isinstance(registro, dict) or set(registro) != colunas_esperadas:
            raise AssistAPIError(
                f"Estrutura inválida no registro {numero} da resposta ASSIST."
            )

        valores_invalidos = any(
            (valor is not None and not isinstance(valor, (str, int, float)))
            or isinstance(valor, bool)
            for valor in registro.values()
        )
        if valores_invalidos:
            raise AssistAPIError(
                f"Tipo de dado inválido no registro {numero} da resposta ASSIST."
            )

    # Os textos são mantidos como recebidos; a normalização fica no ETL.
    return pd.DataFrame(dados, columns=colunas, dtype=object)


def consultar_lancamentos(data_inicio: str) -> pd.DataFrame:
    """Retorna lançamentos desde uma data ISO (AAAA-MM-DD), inclusive."""
    try:
        if (
            not isinstance(data_inicio, str)
            or date.fromisoformat(data_inicio).isoformat() != data_inicio
        ):
            raise ValueError
    except ValueError:
        raise AssistAPIError(
            "Data inicial deve estar no formato AAAA-MM-DD."
        ) from None

    return _consultar(
        "ASSIST_API_URL_LANCAMENTOS",
        COLUNAS_LANCAMENTOS,
        {"data_inicio": data_inicio},
    )


def consultar_processamento() -> pd.DataFrame:
    """Retorna o cadastro completo de material e processamento."""
    return _consultar(
        "ASSIST_API_URL_PROCESSAMENTO",
        COLUNAS_PROCESSAMENTO,
    )
