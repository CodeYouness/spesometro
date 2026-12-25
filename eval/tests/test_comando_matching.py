"""Comando `matching` dell'eval (ticket 20): la logica senza database.

Il rigioco vero su Postgres è nei test `integration`. Qui: ordine degli scontrini, URL del
database, provider, esito → predizione, scrittura e report. Scontrini sintetici (ADR 0011).
"""

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import pytest
from spesometro_core import Catena, RigaScontrino, Scontrino
from spesometro_core.decisione_matching import SOGLIA_ALTA, SOGLIA_BASSA, Candidato, Passo
from spesometro_core.matching_modello import MotivoRigaNonValida
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db.matching import EsitoMatching, EsitoRigaMatching
from spesometro_eval.caricamento import ErroreGolden
from spesometro_eval.cli import main
from spesometro_eval.modelli import AnnotazioneScontrino, PredizioneMatching
from spesometro_eval.rigioco_matching import (
    OPZIONE_DATABASE,
    VARIABILE_DATABASE,
    ErroreRigioco,
    ProviderMisurato,
    ScontrinoDaRigiocare,
    predizione_matching,
    scontrini_in_ordine,
    scrivi_predizione,
    unisci_scontrini,
    url_del_database,
    valori_da_caricare,
)


def _annotazione(data: date | None, ora: time | None = time(9, 0)) -> AnnotazioneScontrino:
    return AnnotazioneScontrino(
        immagine="scontrini/sintetico.jpg",
        contenuto=Scontrino(
            catena=Catena.LIDL,
            data=data,
            ora=ora,
            totale=Decimal("1.00"),
            righe=[RigaScontrino(testo_grezzo="LATTE PS UHT 1L", quantita=1, prezzo=1)],
        ),
    )


def test_gli_scontrini_si_rigiocano_in_ordine_di_data_e_ora_non_di_nome() -> None:
    scontrini = [
        (Path("a.json"), _annotazione(date(2026, 11, 9))),
        (Path("b.json"), _annotazione(date(2026, 11, 2), time(18, 0))),
        (Path("c.json"), _annotazione(date(2026, 11, 2), time(8, 30))),
    ]

    ordinati = scontrini_in_ordine(scontrini)

    assert [s.nome for s in ordinati] == ["c", "b", "a"]
    assert ordinati[0].data_ora == datetime(2026, 11, 2, 8, 30)


def test_uno_scontrino_senza_data_e_un_errore_che_nomina_il_file() -> None:
    with pytest.raises(ErroreGolden, match="senza_data.json.*data"):
        scontrini_in_ordine([(Path("golden/senza_data.json"), _annotazione(None))])


def test_uno_scontrino_senza_ora_va_a_mezzanotte_del_suo_giorno() -> None:
    (scontrino,) = scontrini_in_ordine([(Path("s.json"), _annotazione(date(2026, 11, 2), None))])

    assert scontrino.data_ora == datetime(2026, 11, 2)


def test_dallo_scontrino_del_golden_set_alle_righe_da_caricare() -> None:
    annotazione = _annotazione(date(2026, 11, 2))
    annotazione.contenuto.righe.append(
        RigaScontrino(testo_grezzo="BANANE", quantita=Decimal("1.250"), prezzo=2, sconto=1)
    )
    (scontrino,) = scontrini_in_ordine([(Path("s.json"), annotazione)])
    user_id, receipt_id = uuid.uuid4(), uuid.uuid4()

    valori = valori_da_caricare(scontrino, user_id=user_id, receipt_id=receipt_id)

    assert valori.receipt == {
        "id": receipt_id,
        "user_id": user_id,
        "catena": "lidl",
        "data_ora": datetime(2026, 11, 2, 9, 0),
        "totale": Decimal("1.00"),
    }
    latte, banane = valori.righe
    assert (banane["testo_grezzo"], banane["quantita"], banane["prezzo"], banane["sconto"]) == (
        "BANANE",
        Decimal("1.250"),
        Decimal(2),
        Decimal(1),
    )
    for riga in valori.righe:
        assert (riga["user_id"], riga["receipt_id"]) == (user_id, receipt_id)
        assert (riga["fonte"], riga["fonte_id"], riga["stato"]) == ("scontrino", receipt_id, "auto")
        assert riga["product_id"] is None
    assert valori.posizioni == {latte["id"]: ("s", 1), banane["id"]: ("s", 2)}


LOCALE = "postgresql://postgres:segreta@127.0.0.1:55432/postgres"


def test_l_url_del_database_viene_dall_opzione_o_dalla_variabile() -> None:
    altro = "postgresql://postgres:segreta@localhost:5433/postgres"

    assert url_del_database(LOCALE, {VARIABILE_DATABASE: altro}) == LOCALE
    assert url_del_database(None, {VARIABILE_DATABASE: altro}) == altro


def test_senza_url_l_errore_nomina_l_opzione_e_la_variabile() -> None:
    # `DATABASE_URL` è quella dell'app (Supabase): il rigioco non la legge mai.
    with pytest.raises(ErroreRigioco) as errore:
        url_del_database(None, {"DATABASE_URL": LOCALE})

    assert OPZIONE_DATABASE in str(errore.value)
    assert VARIABILE_DATABASE in str(errore.value)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://postgres.ref:segreta@aws-0-eu-central-1.pooler.supabase.com:5432/postgres",
        "postgresql://postgres:segreta@10.0.0.5:5432/postgres",
        "postgresql://postgres:segreta@/postgres",
    ],
)
def test_un_host_non_locale_e_rifiutato_senza_mostrare_la_password(url: str) -> None:
    with pytest.raises(ErroreRigioco) as errore:
        url_del_database(url, {})

    assert "segreta" not in str(errore.value)
    assert OPZIONE_DATABASE in str(errore.value)
    assert "locale" in str(errore.value)


PRODOTTO_A, PRODOTTO_B, GRUPPO = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()


def _esito(
    righe: list[EsitoRigaMatching], costo: str = "0.002", tempo: float = 1.5
) -> EsitoMatching:
    return EsitoMatching(
        receipt_id=uuid.uuid4(),
        righe=tuple(righe),
        modello="mistral-small-2603",
        versione_prompt="matching-v1",
        costo_usd=Decimal(costo),
        tempo_s=tempo,
    )


def test_dall_esito_riga_per_riga_alla_predizione_con_id_stabili() -> None:
    righe = [uuid.uuid4() for _ in range(4)]
    posizioni = {righe[0]: ("primo", 2), righe[1]: ("primo", 1), righe[2]: ("secondo", 1)}
    posizioni[righe[3]] = ("secondo", 2)
    primo = _esito(
        [
            EsitoRigaMatching(righe[0], Passo.NON_PRODOTTO),
            EsitoRigaMatching(
                righe[1], Passo.MODELLO_NUOVO, product_id=PRODOTTO_A, group_id=GRUPPO
            ),
        ]
    )
    candidati = (
        Candidato(PRODOTTO_A, Decimal("0.912")),
        Candidato(PRODOTTO_B, Decimal("0.300")),
    )
    secondo = _esito(
        [
            EsitoRigaMatching(
                righe[2],
                Passo.TRIGRAMMI,
                product_id=PRODOTTO_A,
                group_id=GRUPPO,
                candidati=candidati,
            ),
            EsitoRigaMatching(righe[3], None, motivo=MotivoRigaNonValida.OUTPUT_NON_VALIDO),
        ],
        costo="0.001",
        tempo=0.5,
    )

    predizione = predizione_matching(posizioni, [primo, secondo], modello="mistral-small-2603")

    assert [(r.scontrino, r.riga, r.passo) for r in predizione.righe] == [
        ("primo", 1, Passo.MODELLO_NUOVO),
        ("primo", 2, Passo.NON_PRODOTTO),
        ("secondo", 1, Passo.TRIGRAMMI),
        ("secondo", 2, None),
    ]
    nuovo, non_prodotto, per_trigrammi, da_abbinare = predizione.righe
    # Id del rigioco in ordine di comparsa: niente UUID, due rigiochi uguali danno lo stesso file.
    assert (nuovo.prodotto, nuovo.gruppo) == ("p1", "g1")
    assert (per_trigrammi.prodotto, per_trigrammi.gruppo) == ("p1", "g1")
    assert [(c.prodotto, c.somiglianza) for c in per_trigrammi.candidati] == [
        ("p1", Decimal("0.912")),
        ("p2", Decimal("0.300")),
    ]
    assert non_prodotto.prodotto is None and da_abbinare.prodotto is None
    assert predizione.modello == "mistral-small-2603"
    assert predizione.versione_prompt == "matching-v1"
    assert predizione.costo_usd == Decimal("0.003")
    assert predizione.tempo_s == 2.0
    assert (predizione.soglie.alta, predizione.soglie.bassa) == (SOGLIA_ALTA, SOGLIA_BASSA)


def test_la_predizione_va_nella_cartella_matching_del_modello_e_si_rilegge(
    tmp_path: Path,
) -> None:
    riga = uuid.uuid4()
    esito = _esito([EsitoRigaMatching(riga, Passo.NON_PRODOTTO)])
    predizione = predizione_matching({riga: ("s", 1)}, [esito], modello="x")

    file = scrivi_predizione(tmp_path / "predizioni", predizione)

    assert file == tmp_path / "predizioni" / "mistral-small-2603" / "matching" / "rigioco.json"
    assert PredizioneMatching.model_validate_json(file.read_text()) == predizione


def test_le_predizioni_predefinite_stanno_in_data_fuori_da_git() -> None:
    from spesometro_eval.cli import DATA, PREDIZIONI

    assert PREDIZIONI.parent == DATA
    assert DATA.name == "data"


def _matching(tmp_path: Path, *extra: str) -> list[str]:
    return ["matching", "--golden", str(tmp_path / "golden"), "--out", str(tmp_path), *extra]


def test_il_comando_senza_url_si_ferma_e_nomina_opzione_e_variabile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv(VARIABILE_DATABASE, raising=False)
    monkeypatch.setenv("DATABASE_URL", LOCALE)

    assert main(_matching(tmp_path), provider=ProviderFinto([])) == 1

    err = capsys.readouterr().err
    assert OPZIONE_DATABASE in err and VARIABILE_DATABASE in err
    assert "segreta" not in err
    assert list(tmp_path.iterdir()) == []


def test_il_comando_su_un_host_non_locale_si_ferma_senza_mostrare_la_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    remoto = "postgresql://postgres.ref:segreta@aws-0-eu-central-1.pooler.supabase.com:5432/x"
    monkeypatch.setenv(VARIABILE_DATABASE, remoto)

    assert main(_matching(tmp_path), provider=ProviderFinto([])) == 1

    err = capsys.readouterr().err
    assert "non è locale" in err and "segreta" not in err


@pytest.mark.parametrize(
    ("argomenti", "env", "chiave"),
    [
        ([], {"TEXT_PROVIDER": "mistral"}, "MISTRAL_API_KEY"),
        (["--provider", "anthropic"], {"TEXT_PROVIDER": "mistral"}, "ANTHROPIC_API_KEY"),
    ],
)
def test_senza_la_chiave_del_provider_l_errore_nomina_chiave_opzione_e_variabile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argomenti: list[str],
    env: dict[str, str],
    chiave: str,
) -> None:
    for variabile in ("MISTRAL_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(variabile, raising=False)
    for variabile, valore in env.items():
        monkeypatch.setenv(variabile, valore)

    assert main(_matching(tmp_path, "--database-url", LOCALE, *argomenti)) == 1

    err = capsys.readouterr().err
    assert chiave in err and "--provider" in err and "TEXT_PROVIDER" in err
    assert "segreta" not in err


def _rigioco(base: Path, modello: str) -> Path:
    """Un rigioco minimo sul golden set del repo: due righe dello scontrino dell'8/8."""
    righe = [uuid.uuid4(), uuid.uuid4()]
    esito = EsitoMatching(
        receipt_id=uuid.uuid4(),
        righe=(
            EsitoRigaMatching(
                righe[0], Passo.MODELLO_NUOVO, product_id=PRODOTTO_A, group_id=GRUPPO
            ),
            EsitoRigaMatching(
                righe[1], Passo.MODELLO_NUOVO, product_id=PRODOTTO_B, group_id=GRUPPO
            ),
        ),
        modello=modello,
        versione_prompt="matching-v1",
        costo_usd=Decimal("0.004"),
        tempo_s=3.0,
    )
    posizioni = {righe[0]: ("2026-08-08_lidl", 1), righe[1]: ("2026-08-08_lidl", 2)}
    scrivi_predizione(base, predizione_matching(posizioni, [esito], modello=modello))
    return base / modello


def test_il_report_del_matching_ha_una_colonna_per_modello(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from spesometro_eval.cli import GOLDEN

    cartelle = [_rigioco(tmp_path / "predizioni", m) for m in ("mistral-small-2603", "haiku")]
    reports = tmp_path / "reports"

    codice = main(
        ["report-matching", "--golden", str(GOLDEN), "--out", str(reports), "--predizioni"]
        + [str(c) for c in cartelle]
    )

    assert codice == 0
    (file,) = reports.glob("report-matching-*.md")
    assert file.name == f"report-matching-1-{date.today()}.md"
    testo = file.read_text()
    assert "`mistral-small-2603` (matching-v1)" in testo
    assert "`haiku` (matching-v1)" in testo
    assert str(file) in capsys.readouterr().out


def test_senza_predizioni_il_report_legge_tutti_i_rigiochi_in_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from spesometro_eval import cli

    predizioni = tmp_path / "predizioni"
    _rigioco(predizioni, "mistral-small-2603")
    _rigioco(predizioni, "haiku")
    (predizioni / "solo-estrazione").mkdir()
    monkeypatch.setattr(cli, "PREDIZIONI", predizioni)

    assert main(["report-matching", "--golden", str(cli.GOLDEN), "--out", str(tmp_path)]) == 0

    (file,) = tmp_path.glob("report-matching-*.md")
    assert "`haiku`" in file.read_text() and "`mistral-small-2603`" in file.read_text()


def test_un_modello_senza_rigioco_e_un_errore_che_nomina_il_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from spesometro_eval.cli import GOLDEN

    vuota = tmp_path / "modello"
    vuota.mkdir()

    codice = main(["report-matching", "--golden", str(GOLDEN), "--predizioni", str(vuota)])

    assert codice == 1
    assert str(vuota / "matching" / "rigioco.json") in capsys.readouterr().err


def test_un_url_non_valido_e_rifiutato_senza_ripeterlo() -> None:
    with pytest.raises(ErroreRigioco) as errore:
        url_del_database("non un url :segreta@", {})

    assert "segreta" not in str(errore.value)


def _lungo(nome: str, catena: Catena, giorno: int, righe: int) -> ScontrinoDaRigiocare:
    return ScontrinoDaRigiocare(
        nome=nome,
        data_ora=datetime(2026, 11, giorno),
        contenuto=Scontrino(
            catena=catena,
            data=date(2026, 11, giorno),
            totale=Decimal(righe),
            righe=[
                RigaScontrino(testo_grezzo=f"{nome} {n}", quantita=1, prezzo=1)
                for n in range(righe)
            ],
        ),
    )


def test_unisci_scontrini_stessa_catena_fino_alle_righe_minime_con_le_posizioni_d_origine() -> None:
    uniti = unisci_scontrini(
        [
            _lungo("a", Catena.LIDL, 1, 2),
            _lungo("b", Catena.LIDL, 2, 2),
            _lungo("c", Catena.LIDL, 3, 1),
            _lungo("d", Catena.COOP, 4, 1),
        ],
        3,
    )

    assert [u.posizioni for u in uniti] == [
        (("a", 1), ("a", 2), ("b", 1), ("b", 2)),
        (("c", 1),),
        (("d", 1),),
    ]
    valori = valori_da_caricare(uniti[0], user_id=uuid.uuid4(), receipt_id=uuid.uuid4())
    assert [(r["testo_grezzo"], valori.posizioni[r["id"]]) for r in valori.righe] == [
        ("a 0", ("a", 1)),
        ("a 1", ("a", 2)),
        ("b 0", ("b", 1)),
        ("b 1", ("b", 2)),
    ]


async def test_il_provider_misurato_registra_le_misure_e_mai_i_testi() -> None:
    misurato = ProviderMisurato(ProviderFinto([risposta_finta({}), ConnectionError("rete")]))

    await misurato.genera([], '{"testo_grezzo": "SEGRETO"}', {})
    with pytest.raises(ConnectionError):
        await misurato.genera([], "", {})

    buona, fallita = misurato.chiamate
    assert (buona["righe"], buona["token_uscita"]) == (1, 500)
    assert fallita["errore"] == "ConnectionError"
    assert "SEGRETO" not in str(misurato.chiamate)
