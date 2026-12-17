# code/analiseInventarios/scripts/etl_inventarios.py
# -*- coding: utf-8 -*-

"""Orquestra o ETL de Inventários no mesmo processo Python.

Esta versão de teste em DEV mantém a ordem e as regras dos cinco scripts,
mas usa runpy em vez de iniciar um novo processo para cada etapa. Assim,
imports pesados como pandas podem ser reutilizados entre as etapas.
"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path
from time import perf_counter


def _registrar_tempo(step_name: str, start: float) -> None:
    """Exibe a duração do script, inclusive quando ele termina com erro."""
    elapsed = perf_counter() - start
    print(f"[TEMPO INVENTARIOS] {step_name}: {elapsed:.3f} s")


def run_step(step_name: str, script_path: Path) -> None:
    """Executa um script no processo atual e mantém falhas como impeditivas."""
    print()
    print("=" * 70)
    print(step_name)
    print("=" * 70)

    if not script_path.exists():
        raise FileNotFoundError(f"Script não encontrado: {script_path}")

    start = perf_counter()
    try:
        # Cada script recebe um espaço de nomes próprio e é executado como
        # programa principal, portanto seu bloco if __name__ == '__main__'
        # continua funcionando normalmente.
        runpy.run_path(str(script_path), run_name="__main__")
    except SystemExit as exc:
        _registrar_tempo(step_name, start)
        code = exc.code
        if code not in (None, 0):
            raise SystemExit(
                f"[ERRO] Falha na etapa: {step_name} | retorno={code}"
            ) from exc
    except BaseException:
        _registrar_tempo(step_name, start)
        raise
    else:
        _registrar_tempo(step_name, start)


def main() -> None:
    scripts_dir = Path(__file__).resolve().parent

    # A ordem é igual à rotina atual: schema, contagens, snapshot MM,
    # baseline mensal e geração dos KPIs/relatórios.
    steps = [
        ("[1/5] Garantindo schema do banco...", scripts_dir / "00_init_db.py"),
        ("[2/5] Carregando contagens MM/EWM (counts)...", scripts_dir / "01_load_excels.py"),
        ("[3/5] Carregando snapshot MM (mm_snapshot)...", scripts_dir / "02_load_mm_snapshot.py"),
        ("[4/5] Carregando baseline mensal (baseline_items)...", scripts_dir / "load_baseline_snapshot.py"),
        ("[5/5] Gerando KPIs / outputs...", scripts_dir / "03_build_kpis.py"),
    ]

    print("=" * 70)
    print("ETL INVENTARIOS - ORQUESTRADOR (PROCESSO ÚNICO / TESTE DEV)")
    print("Python:", sys.executable)
    print("=" * 70)

    total_start = perf_counter()
    for step_name, script_path in steps:
        run_step(step_name, script_path)

    print()
    print("=" * 70)
    print("ETL INVENTARIOS FINALIZADO COM SUCESSO")
    print(f"[TEMPO INVENTARIOS] total: {perf_counter() - total_start:.3f} s")
    print("=" * 70)


if __name__ == "__main__":
    main()
