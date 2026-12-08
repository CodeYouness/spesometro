"""`confronto_del_gruppo` del tool `confronta_prezzi`: regole pure, senza database."""

import uuid
from datetime import date
from decimal import Decimal as D

from spesometro_core import Catena, CondizioneOfferta, UnitaBase
from spesometro_core.verdetto import Etichetta, Verdetto
from spesometro_db.chat import PrezzoPerCatena
from spesometro_db.chat_strumenti import confronto_del_gruppo
from spesometro_db.verdetti import OffertaConVerdetto
from spesometro_db.volantini import OffertaLetta

GRUPPO = uuid.uuid4()


def _gruppo(unita: UnitaBase, *pagati: tuple[Catena, str, date]) -> tuple:
    return "caffè", unita, tuple(PrezzoPerCatena(c, D(p), 3, u) for c, p, u in pagati)


def _offerta(
    catena: Catena,
    *,
    unitario: str | None = None,
    unita: str | None = None,
    confezione: str | None = None,
    pezzi: str | None = None,
    condizione: CondizioneOfferta = CondizioneOfferta.NESSUNA,
    etichetta: Etichetta = Etichetta.CONVIENE,
) -> OffertaConVerdetto:
    letta = OffertaLetta(
        id=uuid.uuid4(),
        catena=catena.value,
        testo_grezzo=f"offerta {catena.value}",
        marca=None,
        prezzo_confezione=None if confezione is None else D(confezione),
        prezzo_unitario=None if unitario is None else D(unitario),
        unita=unita,
        condizione=condizione.value,
        quantita_minima=None,
        limite_pezzi=None,
        validita_da=date(2026, 12, 1),
        validita_a=date(2026, 12, 14),
        group_id=GRUPPO,
        nome_gruppo="caffè",
        confidenza=None,
        confezione_quantita=None if pezzi is None else D(pezzi),
        confezione_unita=None if pezzi is None else "pezzo",
    )
    return OffertaConVerdetto(letta, Verdetto(etichetta, None, None, None, False), False)


LIDL_PAGATO = (Catena.LIDL, "11.93", date(2026, 11, 28))


def test_il_piu_basso_e_l_offerta_usabile_con_scadenza() -> None:
    r = confronto_del_gruppo(
        *_gruppo(UnitaBase.KG, LIDL_PAGATO),
        [
            _offerta(Catena.EUROSPIN, unitario="8.96", unita="kg"),
            _offerta(Catena.COOP, unitario="13.96", unita="kg"),
        ],
    )
    assert r["prezzo_piu_basso_noto"] == {
        "catena": "eurospin",
        "prezzo_per_unita": D("8.96"),
        "da": "offerta",
        "valida_al": date(2026, 12, 14),
    }
    lidl = r["per_catena"][0]
    assert lidl["pagato_in_media_per_unita"] == D("11.93")
    assert lidl["ultimo_acquisto"] == date(2026, 11, 28)
    assert r["catene_senza_dati"] == []


def test_carta_multi_acquisto_e_anomalo_restano_fuori_ma_si_vedono() -> None:
    r = confronto_del_gruppo(
        *_gruppo(UnitaBase.KG, LIDL_PAGATO),
        [
            _offerta(Catena.LIDL, unitario="0.99", unita="kg", etichetta=Etichetta.ANOMALO),
            _offerta(Catena.COOP, unitario="5", unita="kg", etichetta=Etichetta.SERVE_CARTA),
            _offerta(
                Catena.EUROSPIN,
                unitario="4",
                unita="kg",
                condizione=CondizioneOfferta.MULTI_ACQUISTO,
            ),
        ],
    )
    assert r["prezzo_piu_basso_noto"]["catena"] == "lidl"
    assert r["prezzo_piu_basso_noto"]["da"] == "pagato_in_media"
    motivi = {v["catena"]: v["offerta"]["fuori_dal_prezzo_piu_basso"] for v in r["per_catena"]}
    assert "anomalo" in motivi["lidl"]
    assert "carta" in motivi["coop"]
    assert "multi_acquisto" in motivi["eurospin"]


def test_multipack_al_pezzo_non_si_divide_per_i_pezzi() -> None:
    pezzo = (Catena.LIDL, "1.60", date(2026, 11, 28))
    r = confronto_del_gruppo(
        *_gruppo(UnitaBase.PEZZO, pezzo),
        [
            _offerta(Catena.COOP, confezione="3.00", pezzi="4"),
            _offerta(Catena.EUROSPIN, confezione="1.20"),
        ],
    )
    assert r["prezzo_piu_basso_noto"]["catena"] == "eurospin"
    coop = next(v for v in r["per_catena"] if v["catena"] == "coop")
    assert "non confrontabile" in coop["offerta"]["fuori_dal_prezzo_piu_basso"]


def test_catene_senza_dati_e_nessun_prezzo() -> None:
    r = confronto_del_gruppo(*_gruppo(UnitaBase.KG), [])
    assert r["catene_senza_dati"] == ["lidl", "eurospin", "coop"]
    assert "prezzo_piu_basso_noto" not in r


def test_senza_acquisti_e_pari_merito() -> None:
    r = confronto_del_gruppo(
        *_gruppo(UnitaBase.KG),
        [
            _offerta(Catena.LIDL, unitario="9", unita="kg"),
            _offerta(Catena.COOP, unitario="9", unita="kg"),
        ],
    )
    assert r["nessun_acquisto_nell_ultimo_anno"] is True
    assert r["prezzo_piu_basso_noto"]["catena"] == "coop"
    assert r["prezzo_piu_basso_noto"]["pari_merito_con"] == ["lidl"]
