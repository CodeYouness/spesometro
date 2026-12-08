"""Comando `simulatore` su Postgres usa e getta (eval-finale 04): due famiglie piccole."""

import asyncio
from pathlib import Path

import asyncpg
import pytest
from spesometro_eval.cli import main
from spesometro_eval.corsa_simulatore import leggi_predizione


@pytest.mark.usefixtures("senza_docker")
def test_famiglie_scritte_lette_e_database_eliminato(
    tmp_path: Path, url_server: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argomenti = ["simulatore", "--famiglie", "2", "--oggi", "2026-12-08"]
    argomenti += ["--out", str(tmp_path / "sim"), "--report", str(tmp_path / "report")]
    argomenti += ["--database-url", url_server]

    assert main(argomenti) == 0

    predizione = leggi_predizione(tmp_path / "sim" / "simulatore.json")
    assert [e.indice for e in predizione.esiti] == [0, 1]
    assert all(e.magazzino and e.verdetti for e in predizione.esiti)
    assert all({p.soglia for p in e.proposte} == {5, 0} for e in predizione.esiti if e.proposte)
    report = (tmp_path / "report" / "report-simulatore-2026-12-08.md").read_text()
    for sezione in ("## Magazzino", "## Verdetto", "## Carrello", "## Limiti"):
        assert sezione in report
    assert "OK: 2 famiglie" in capsys.readouterr().out

    async def residui() -> list[str]:
        connessione = await asyncpg.connect(url_server)
        try:
            righe = await connessione.fetch(
                "SELECT datname FROM pg_database WHERE datname LIKE 'sim\\_%'"
            )
        finally:
            await connessione.close()
        return [r["datname"] for r in righe]

    assert asyncio.run(residui()) == []


def test_host_non_locale_rifiutato(capsys: pytest.CaptureFixture[str]) -> None:
    argomenti = ["simulatore", "--database-url", "postgresql://u:p@db.esempio.test:5432/postgres"]
    assert main(argomenti) == 1
    assert "non è locale" in capsys.readouterr().err
