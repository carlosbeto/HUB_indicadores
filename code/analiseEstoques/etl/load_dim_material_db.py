# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from time import perf_counter

import pandas as pd

from analiseEstoques.etl.build_dim_material import build_dim_material


def _registrar_tempo(etapa: str, inicio: float) -> None:
    """Imprime a duração de uma etapa sem alterar a lógica da carga."""
    duracao = perf_counter() - inicio
    print(f"[TEMPO DIM_MATERIAL] {etapa}: {duracao:.3f} s")


def _material_db_key(value):
    """Converte uma chave para o mesmo texto usado pelo SQLite.

    Não remove espaços nem sufixos: a comparação precisa reproduzir a
    igualdade da chave primária e o comportamento da anti-junção anterior.
    """
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except Exception:
        pass
    if hasattr(value, "item"):
        try:
            value = value.item()
        except Exception:
            pass
    return str(value)


def _to_sql_value(value):
    if value is None:
        return None

    try:
        if pd.isna(value):
            return None
    except Exception:
        pass

    if isinstance(value, bool):
        return int(value)

    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass

    return value


def garantir_schema_dim_material(con: sqlite3.Connection) -> None:
    """
    Garante o schema definitivo da dim_material.

    Como a tabela já existe na DEV, adiciona somente as colunas ausentes.
    Não remove dados nem colunas legadas nesta etapa.
    """

    con.execute("""
        CREATE TABLE IF NOT EXISTS dim_material (
            material TEXT PRIMARY KEY
        );
    """)

    colunas_esperadas = {
        "descricao_material": "TEXT",
        "segmento": "TEXT",
        "bu": "TEXT",
        "diretoria": "TEXT",
        "centro_custo": "TEXT",
        "centro_lucro": "TEXT",
        "codigo_centro_lucro": "TEXT",
        "codigo_centro_sap": "TEXT",
        "status_classificacao": "TEXT",
        "status_segmento": "TEXT",
        "status_centro_custo": "TEXT",
        "processamento_origem": "TEXT",
        "processamento": "TEXT",
        "status_processamento": "TEXT",
        "encontrado_base_familia": "INTEGER NOT NULL DEFAULT 0",
        "encontrado_assist": "INTEGER NOT NULL DEFAULT 0",
        "origem_registro": "TEXT",
        "origem_classificacao_comercial": "TEXT",
        "origem_processamento": "TEXT",
        "origem_hierarquia": "TEXT",
        "source_familia_file": "TEXT",
        "source_familia_last_modified": "TEXT",
        "source_assist_database": "TEXT",
        "load_ts": "TEXT",
    }

    existentes = {
        row[1]
        for row in con.execute(
            "PRAGMA table_info(dim_material);"
        ).fetchall()
    }

    for coluna, tipo in colunas_esperadas.items():
        if coluna not in existentes:
            con.execute(
                f"ALTER TABLE dim_material ADD COLUMN {coluna} {tipo};"
            )

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_segmento
        ON dim_material (segmento);
    """)

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_bu
        ON dim_material (bu);
    """)

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_diretoria
        ON dim_material (diretoria);
    """)

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_centro_custo
        ON dim_material (centro_custo);
    """)

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_processamento
        ON dim_material (processamento);
    """)

    con.execute("""
        CREATE INDEX IF NOT EXISTS idx_dim_material_origem_registro
        ON dim_material (origem_registro);
    """)


def carregar_dim_material(
    db_path: str | Path,
    familia_csv: str | Path,
) -> pd.DataFrame:
    """Atualiza a dimensão e devolve as colunas de cache para os OUTPUTs.

    O DataFrame já montado é reutilizado pelo ETL, evitando reler toda a
    dim_material do SQLite após a carga. Registros antigos que não vieram
    nas fontes atuais são lidos separadamente e anexados ao cache.
    """
    tempo_total_inicio = perf_counter()

    banco = Path(db_path)
    csv_bi = Path(familia_csv)

    if not banco.exists():
        raise FileNotFoundError(
            f"Banco Estoques não encontrado: {banco}"
        )

    if not csv_bi.exists():
        raise FileNotFoundError(
            f"CSV da Base Família Comercial não encontrado: {csv_bi}"
        )

    etapa_inicio = perf_counter()
    dim = build_dim_material(
        familia_csv=csv_bi,
        db_path=banco,
    ).copy()
    _registrar_tempo("montagem do DataFrame (CSV + ASSIST + cruzamentos)", etapa_inicio)

    etapa_inicio = perf_counter()
    load_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    familia_last_modified = datetime.fromtimestamp(
        csv_bi.stat().st_mtime
    ).strftime("%Y-%m-%d %H:%M:%S")

    dim["source_familia_file"] = csv_bi.name
    dim["source_familia_last_modified"] = familia_last_modified
    dim["source_assist_database"] = "ASSIST_INTELBRAS"
    dim["load_ts"] = load_ts

    colunas = [
        "material",
        "descricao_material",
        "segmento",
        "bu",
        "diretoria",
        "centro_custo",
        "centro_lucro",
        "codigo_centro_lucro",
        "codigo_centro_sap",
        "status_classificacao",
        "status_segmento",
        "status_centro_custo",
        "processamento_origem",
        "processamento",
        "status_processamento",
        "encontrado_base_familia",
        "encontrado_assist",
        "origem_registro",
        "origem_classificacao_comercial",
        "origem_processamento",
        "origem_hierarquia",
        "source_familia_file",
        "source_familia_last_modified",
        "source_assist_database",
        "load_ts",
    ]

    rows = [
        tuple(_to_sql_value(value) for value in row)
        for row in dim[colunas].itertuples(index=False, name=None)
    ]
    _registrar_tempo("preparação e conversão das linhas para SQLite", etapa_inicio)

    etapa_inicio = perf_counter()
    con = sqlite3.connect(str(banco))
    _registrar_tempo("abertura da conexão SQLite", etapa_inicio)

    try:
        etapa_inicio = perf_counter()
        garantir_schema_dim_material(con)
        _registrar_tempo("garantia do schema e índices", etapa_inicio)

        placeholders = ",".join(["?"] * len(colunas))
        nomes_colunas = ",".join(colunas)

        # Lê somente a chave primária, que cabe no índice de materiais. A
        # comparação em memória evita uma anti-junção que, no banco de rede,
        # percorria a tabela larga inteira para encontrar poucos históricos.
        colunas_cache = [
            "material",
            "bu",
            "diretoria",
            "segmento",
            "centro_custo",
            "centro_lucro",
            "codigo_centro_lucro",
            "codigo_centro_sap",
            "processamento",
        ]
        etapa_inicio = perf_counter()
        chaves_db_df = pd.read_sql_query(
            "SELECT material FROM dim_material;",
            con,
        )
        _registrar_tempo("leitura somente das chaves existentes", etapa_inicio)

        etapa_inicio = perf_counter()
        chaves_fonte = {
            chave
            for chave in (_material_db_key(row[0]) for row in rows)
            if chave is not None
        }
        chaves_db = {
            chave
            for chave in (
                _material_db_key(valor)
                for valor in chaves_db_df["material"].tolist()
            )
            if chave is not None
        }
        chaves_historicas = sorted(chaves_db - chaves_fonte)
        possui_chave_nula = chaves_db_df["material"].isna().any()
        _registrar_tempo("comparação em memória das chaves", etapa_inicio)

        # Busca os dados completos apenas das chaves históricas ausentes na
        # fonte. Lotes de 500 mantêm compatibilidade com limites SQLite de
        # parâmetros e usam o índice da chave primária.
        etapa_inicio = perf_counter()
        partes_historicas = []
        colunas_cache_sql = ",".join(colunas_cache)
        tamanho_lote_historico = 500
        for inicio_lote in range(0, len(chaves_historicas), tamanho_lote_historico):
            chaves_lote = chaves_historicas[
                inicio_lote:inicio_lote + tamanho_lote_historico
            ]
            placeholders_historicos = ",".join(["?"] * len(chaves_lote))
            partes_historicas.append(
                pd.read_sql_query(
                    f"""
                    SELECT {colunas_cache_sql}
                    FROM dim_material
                    WHERE material IN ({placeholders_historicos});
                    """,
                    con,
                    params=chaves_lote,
                )
            )
        if possui_chave_nula:
            partes_historicas.append(
                pd.read_sql_query(
                    f"""
                    SELECT {colunas_cache_sql}
                    FROM dim_material
                    WHERE material IS NULL;
                    """,
                    con,
                )
            )
        materiais_historicos = (
            pd.concat(partes_historicas, ignore_index=True)
            if partes_historicas
            else pd.DataFrame(columns=colunas_cache)
        )
        _registrar_tempo("leitura dos materiais históricos por chave", etapa_inicio)

        # Compara os campos funcionais. O load_ts e a identificação global do
        # arquivo-fonte não entram na comparação, pois mudam entre execuções
        # mesmo quando os dados do material permanecem iguais.
        colunas_comparadas = colunas[1:21]
        colunas_atualizadas = colunas[1:]
        set_atualizacao = ",\n                ".join(
            f"{coluna}=excluded.{coluna}"
            for coluna in colunas_atualizadas
        )
        condicao_alteracao = " OR\n                ".join(
            f"dim_material.{coluna} IS NOT excluded.{coluna}"
            for coluna in colunas_comparadas
        )

        # A transação do banco oficial começa somente após preparar a tabela
        # temporária e identificar os materiais históricos.
        con.execute("BEGIN IMMEDIATE;")

        # O UPSERT inclui materiais novos e atualiza os existentes apenas
        # quando algum campo funcional mudou. Materiais ausentes da carga
        # atual permanecem no banco para preservar registros históricos.
        total_alteracoes_antes = con.total_changes
        etapa_inicio = perf_counter()
        con.executemany(
            f"""
            INSERT INTO dim_material (
                {nomes_colunas}
            )
            VALUES ({placeholders})
            ON CONFLICT(material) DO UPDATE SET
                {set_atualizacao}
            WHERE
                {condicao_alteracao};
            """,
            rows,
        )
        _registrar_tempo("UPSERT incremental (inclusão e comparação)", etapa_inicio)
        registros_alterados = con.total_changes - total_alteracoes_antes
        registros_inalterados = len(dim) - registros_alterados

        etapa_inicio = perf_counter()
        total_db = con.execute(
            "SELECT COUNT(*) FROM dim_material;"
        ).fetchone()[0]
        _registrar_tempo("contagem de validação", etapa_inicio)

        if total_db < len(dim):
            raise RuntimeError(
                "Falha de consistência após o UPSERT da dim_material. "
                f"Registros da fonte={len(dim)} | Banco={total_db}"
            )

        etapa_inicio = perf_counter()
        con.commit()
        _registrar_tempo("commit da transação", etapa_inicio)

    except Exception:
        con.rollback()
        raise

    finally:
        etapa_inicio = perf_counter()
        con.close()
        _registrar_tempo("fechamento da conexão SQLite", etapa_inicio)

    print()
    print("=" * 72)
    print("CARGA DA DIM_MATERIAL DEFINITIVA CONCLUÍDA")
    print("=" * 72)
    print(f"Banco.......................... {banco}")
    print(f"Registros recebidos da fonte... {len(dim):,}".replace(",", "."))
    print(f"Registros inseridos/atualizados {registros_alterados:,}".replace(",", "."))
    print(f"Registros sem alteração........ {registros_inalterados:,}".replace(",", "."))
    print(f"Total de registros no banco.... {total_db:,}".replace(",", "."))
    print(f"Fonte comercial................ {csv_bi.name}")
    print("Fonte processamento............ ASSIST_INTELBRAS")
    print("Fonte hierarquia comercial..... CSV_BI_BASE_FAMILIA_COMERCIAL")
    print("Fonte centro de custo........... map_centro_lucro_centro_custo")
    print(f"Data/hora da carga............. {load_ts}")
    print("=" * 72)
    # Cache mínimo necessário para os relatórios: dados atuais em memória
    # mais os materiais históricos ainda guardados no SQLite.
    dim_cache = dim[colunas_cache].copy()
    if not materiais_historicos.empty:
        # Todas as colunas da dimensão são textuais no cache. O alinhamento
        # dos dtypes antes da concatenação também evita FutureWarning quando
        # uma coluna inteira está vazia em uma das duas fontes.
        dim_cache = dim_cache.astype(object)
        materiais_historicos = materiais_historicos[
            colunas_cache
        ].astype(object)
        dim_cache = pd.concat(
            [dim_cache, materiais_historicos],
            ignore_index=True,
        )
    _registrar_tempo("tempo total da função", tempo_total_inicio)
    return dim_cache


def main() -> None:
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--db",
        required=False,
        help="Caminho do Banco Estoques estoque.sqlite",
    )

    parser.add_argument(
        "--familia-csv",
        required=False,
        help="CSV oficial da Base Família Comercial",
    )

    parser.add_argument(
        "--config",
        required=False,
        help="Lê db_path e familia_csv do config.json do HUB",
    )

    args = parser.parse_args()

    if args.config:
        # Permite executar o diagnóstico sem copiar manualmente os caminhos
        # configurados no projeto.
        config_path = Path(args.config).resolve()
        config = json.loads(config_path.read_text(encoding="utf-8"))
        project_root = Path(
            config.get("project_root", config_path.parent)
        ).resolve()

        db_cfg = config.get("estoques", {}).get(
            "db_path",
            project_root / "DB" / "estoque.sqlite",
        )
        familia_cfg = config.get("familia_csv", "")

        if not familia_cfg:
            parser.error("familia_csv não está configurado no config.json")

        banco = Path(db_cfg)
        familia_csv = Path(familia_cfg)

        if not banco.is_absolute():
            banco = (project_root / banco).resolve()
        if not familia_csv.is_absolute():
            familia_csv = (project_root / familia_csv).resolve()
    else:
        if not args.db or not args.familia_csv:
            parser.error("Informe --config ou ambos --db e --familia-csv")

        banco = Path(args.db)
        familia_csv = Path(args.familia_csv)

    carregar_dim_material(
        db_path=banco,
        familia_csv=familia_csv,
    )


if __name__ == "__main__":
    main()
