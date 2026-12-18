# -*- coding: utf-8 -*-
"""Carrega e normaliza processamento de materiais retornado pela API ASSIST."""
from __future__ import annotations

import time
import unicodedata

import pandas as pd

from analiseEstoques.services.assist_api_service import consultar_processamento


# As categorias são mantidas como usadas pela dimensão consolidada.
# Os prefixos numéricos são os novos rótulos recebidos da API ASSIST.
MAPA_PROCESSAMENTO = {
    "DESCARTE": "DESCARTE",
    "02 - DESCARTE": "DESCARTE",
    "DESCARTE DEFEITUOSO": "DESCARTE DEFEITUOSO",
    "03 - DESCARTE DEFEITUOSO": "DESCARTE DEFEITUOSO",
    "TRATATIVA DIFERENCIADA": "TRATATIVA DIFERENCIADA",
    "TESTE CONSERTO": "TESTE CONSERTO",
    "REPARO": "REPARO",
    # No HUB, o rótulo numerado conta na mesma categoria de REPARO.
    "04 - REPARO": "REPARO",
    "CANIBALIZACAO": "CANIBALIZAÇÃO",
    "TESTE": "TESTE",
}


def _normalizar_material(valor: object) -> str:
    """Normaliza código de material sem converter inteiros em formato decimal."""
    if valor is None or pd.isna(valor):
        return ""

    texto = str(valor).strip()
    return texto[:-2] if texto.endswith(".0") else texto


def _corrigir_mojibake(texto: str) -> str:
    """Tenta corrigir textos UTF-8 interpretados incorretamente como CP1252."""
    atual = texto

    for _ in range(3):
        corrigiu = False

        for encoding in ("cp1252", "latin1"):
            try:
                candidato = atual.encode(encoding).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue

            if candidato != atual:
                atual = candidato
                corrigiu = True
                break

        if not corrigiu:
            break

    return atual


def _chave_processamento(valor: object) -> str:
    """Gera uma chave sem acentos, em maiúsculas e com espaços consolidados."""
    if valor is None or pd.isna(valor):
        return ""

    texto = _corrigir_mojibake(str(valor).strip())
    sem_acento = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto)
        if not unicodedata.combining(caractere)
    )

    return " ".join(sem_acento.upper().split())


def normalizar_processamento(valor: object) -> str | None:
    """Converte os rótulos da origem para as categorias da dimensão."""
    chave = _chave_processamento(valor)
    if not chave:
        return None
    return MAPA_PROCESSAMENTO.get(chave)


def load_processamento_assist() -> pd.DataFrame:
    """Consulta a API, valida o retorno e gera material/processamento normalizados."""
    inicio = time.perf_counter()

    # A consulta à API já valida endpoint, HTTPS, token, timeout e formato JSON.
    df = consultar_processamento().copy()
    df.columns = [str(coluna).strip().lower() for coluna in df.columns]

    esperadas = {"material", "processamento"}
    faltantes = esperadas.difference(df.columns)
    if faltantes:
        raise ValueError(
            "API ASSIST retornou layout inesperado. "
            f"Colunas faltantes: {sorted(faltantes)}. "
            f"Colunas encontradas: {list(df.columns)}"
        )

    df["material"] = df["material"].apply(_normalizar_material)
    df["processamento_origem"] = (
        df["processamento"].astype("string").str.strip()
    )

    df = df[df["material"] != ""].copy()
    df = df[df["processamento_origem"].notna()].copy()
    df = df[df["processamento_origem"] != ""].copy()

    if df.empty:
        raise ValueError(
            "API ASSIST não retornou materiais com processamento válido."
        )

    df["processamento"] = df["processamento_origem"].apply(
        normalizar_processamento
    )

    nao_mapeados = sorted(
        df.loc[df["processamento"].isna(), "processamento_origem"]
        .dropna()
        .astype(str)
        .unique()
        .tolist()
    )
    if nao_mapeados:
        raise ValueError(
            "API ASSIST retornou processamentos ainda não mapeados: "
            f"{nao_mapeados}"
        )

    duplicados = int(df["material"].duplicated(keep=False).sum())

    # Mantém a mesma regra anterior de consolidação: uma linha por material.
    df = (
        df.drop_duplicates(subset=["material"], keep="last")
        .sort_values("material")
        .reset_index(drop=True)
    )

    tempo = time.perf_counter() - inicio

    print("=" * 64)
    print("ASSIST - PROCESSAMENTO DE MATERIAIS (API)")
    print("=" * 64)
    print(f"Linhas carregadas............. {len(df):,}".replace(",", "."))
    print(f"Materiais únicos.............. {df['material'].nunique():,}".replace(",", "."))
    print(f"Duplicidades encontradas...... {duplicados:,}".replace(",", "."))
    print(f"Categorias normalizadas....... {df['processamento'].nunique():,}".replace(",", "."))
    tempo_formatado = f"{tempo:.2f}".replace(".", ",")
    print(f"Tempo de consulta.............. {tempo_formatado} s")
    print("=" * 64)

    return df[["material", "processamento_origem", "processamento"]]


def main() -> None:
    """Executa uma consulta de diagnóstico sem gravar dados no SQLite."""
    df = load_processamento_assist()

    print("\nDistribuição normalizada:")
    print(df["processamento"].value_counts().to_string())

    print("\nAmostra:")
    print(df.head(10).to_string(index=False))


if __name__ == "__main__":
    main()
