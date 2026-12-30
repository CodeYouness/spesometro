"""I cinque tool della chat su Postgres (ticket 04): isolamento per utente, bordo della
mezzanotte italiana, ricerca vettoriale con vettori finti deterministici, fonti."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from spesometro_core import Catena
from spesometro_core.chat import (
    NOTA_CATEGORIA,
    NOTA_CATEGORIA_SENZA_RICERCA,
    FonteMagazzino,
    FonteOfferte,
    FonteScontrini,
)
from spesometro_core.provider.finto import IncorporatoreFinto
from spesometro_core.scontrino import oggi_in_italia
from spesometro_db import chat_strumenti, create_engine, create_session_factory
from spesometro_db.chat_strumenti import StrumentiChat
from spesometro_db.embedding import incorpora_offerte
from spesometro_db.magazzino import ricalcola_magazzino
from spesometro_db.models import Flyer
from sqlalchemy import update
from sqlalchemy.exc import OperationalError

from packages.db.tests.integration.dati_magazzino import (
    Fabbrica,
    gruppo,
    prodotto,
    riga,
    scontrino,
    utente,
)
from packages.db.tests.integration.dati_volantini import offerta, volantino

OGGI = date(2026, 12, 7)
DA, A = date(2026, 12, 1), date(2026, 12, 7)
DOPO = date(2026, 12, 14)


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


def _strumenti(
    fabbrica: Fabbrica, uid: uuid.UUID, *, oggi: date = OGGI, incorporatore=None
) -> StrumentiChat:
    return StrumentiChat(fabbrica, user_id=uid, oggi=oggi, incorporatore=incorporatore)


async def _compra(
    fabbrica: Fabbrica,
    uid: uuid.UUID,
    product_id: uuid.UUID,
    giorno: date,
    prezzo: str,
    *,
    catena: str = "lidl",
    quantita: str = "1",
) -> None:
    receipt_id = await scontrino(
        fabbrica, uid, data_ora=datetime(giorno.year, giorno.month, giorno.day, 10), catena=catena
    )
    await riga(
        fabbrica, uid, receipt_id, product_id, prezzo=Decimal(prezzo), quantita=Decimal(quantita)
    )


async def _caffe(fabbrica: Fabbrica, uid: uuid.UUID) -> uuid.UUID:
    g = await gruppo(fabbrica, uid, nome="caffè macinato", unita_base="pezzo", categoria=None)
    return await prodotto(
        fabbrica, uid, g, nome="Caffè macinato 250 g", dimensione_base=None, unita_base="pezzo"
    )


async def test_acquisti_per_gruppo_con_catene_e_fonti(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    caffe = await _caffe(fabbrica, uid)
    await _compra(fabbrica, uid, caffe, date(2026, 10, 1), "3.00")
    await _compra(fabbrica, uid, caffe, date(2026, 11, 1), "3.20", quantita="2")
    await _compra(fabbrica, uid, caffe, date(2026, 11, 20), "2.80", catena="eurospin")
    await _compra(fabbrica, uid, caffe, date(2026, 6, 1), "9.99")  # fuori dai 90 giorni
    caffe_altro = await _caffe(fabbrica, altro)
    await _compra(fabbrica, altro, caffe_altro, date(2026, 11, 2), "99.00")

    esito = await _strumenti(fabbrica, uid).esegui("acquisti", '{"testo": "caffe"}')

    dati = json.loads(esito.testo)
    assert dati["scontrini"] == 3
    (g,) = dati["gruppi"]
    assert g["gruppo"] == "caffè macinato"
    assert g["spesa_totale_euro"] == "9"
    assert g["quantita_totale"] == "4"
    assert g["prezzo_medio_per_unita"] == "2.25"
    assert g["per_catena"] == [
        {"catena": "eurospin", "prezzo_medio_per_unita": "2.8", "scontrini": 1},
        {"catena": "lidl", "prezzo_medio_per_unita": "2.07", "scontrini": 2},
    ]
    assert (g["primo_acquisto"], g["ultimo_acquisto"]) == ("2026-10-01", "2026-11-20")
    assert esito.fonti == [FonteScontrini(3, date(2026, 10, 1), date(2026, 11, 20))]


async def test_acquisti_di_una_catena_e_gruppo_inesistente(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    caffe = await _caffe(fabbrica, uid)
    await _compra(fabbrica, uid, caffe, date(2026, 11, 1), "3.00")
    strumenti = _strumenti(fabbrica, uid)

    solo_coop = json.loads(
        (await strumenti.esegui("acquisti", '{"testo": "caffè", "catena": "coop"}')).testo
    )
    nulla = await strumenti.esegui("acquisti", '{"testo": "aragosta"}')

    assert solo_coop["gruppi"] == [] and solo_coop["nota"].startswith("nessun acquisto")
    assert "nessun gruppo" in json.loads(nulla.testo)["nota"]
    assert nulla.fonti == [FonteScontrini(0, None, None)]


async def test_argomento_user_id_iniettato_respinto(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    caffe_altro = await _caffe(fabbrica, altro)
    await _compra(fabbrica, altro, caffe_altro, date(2026, 11, 2), "99.00")

    esito = await _strumenti(fabbrica, uid).esegui(
        "acquisti", json.dumps({"testo": "caffè", "user_id": str(altro)})
    )

    assert json.loads(esito.testo) == {"errore": "argomento non valido: user_id"}
    assert esito.fonti == []


async def _offerte_di_prova(fabbrica: Fabbrica, uid: uuid.UUID) -> uuid.UUID:
    tonno = await gruppo(fabbrica, uid, nome="tonno", unita_base="kg", categoria=None)
    lidl = await volantino(fabbrica, uid, catena="lidl", da=DA, a=date(2026, 12, 13))
    coop = await volantino(fabbrica, uid, catena="coop", da=DA, a=A)
    await offerta(
        fabbrica, uid, lidl, "Tonno all'olio 3x80 g", da=DA, a=date(2026, 12, 13), pagina=2,
        group_id=tonno, marca="Mare",
    )  # fmt: skip
    await offerta(fabbrica, uid, lidl, "Biscotti frollini", da=DA, a=date(2026, 12, 13), pagina=5)
    await offerta(fabbrica, uid, coop, "Detersivo piatti", da=DA, a=A, pagina=1)
    # Scaduta ieri: mai tra le valide.
    await offerta(fabbrica, uid, coop, "Tonno al naturale", da=DA, a=date(2026, 12, 6), pagina=3)
    return tonno


async def test_offerte_valide_per_catena_testo_e_gruppo(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    await _offerte_di_prova(fabbrica, uid)
    flyer_altro = await volantino(fabbrica, altro, da=DA, a=A)
    await offerta(fabbrica, altro, flyer_altro, "Tonno di un altro", da=DA, a=A)
    strumenti = _strumenti(fabbrica, uid)

    tutte = json.loads((await strumenti.esegui("offerte_valide", "{}")).testo)
    lidl = await strumenti.esegui("offerte_valide", '{"catena": "lidl"}')
    tonno = json.loads((await strumenti.esegui("offerte_valide", '{"testo": "tonno"}')).testo)
    mie = json.loads((await strumenti.esegui("offerte_valide", '{"solo_miei_gruppi": true}')).testo)

    assert sorted(o["testo"] for o in tutte["offerte"]) == [
        "Biscotti frollini",
        "Detersivo piatti",
        "Tonno all'olio 3x80 g",
    ]
    assert lidl.fonti == [
        FonteOfferte(Catena.LIDL, date(2026, 12, 13), (5,)),
        FonteOfferte(Catena.LIDL, date(2026, 12, 13), (2,)),
    ]
    assert [o["testo"] for o in tonno["offerte"]] == ["Tonno all'olio 3x80 g"]
    (abbinata,) = mie["offerte"]
    assert abbinata["gruppo"] == "tonno"
    assert abbinata["verdetto"] == "storico_insufficiente"


async def test_offerte_al_bordo_della_mezzanotte_italiana(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    await _offerte_di_prova(fabbrica, uid)
    # 23:30 UTC del 7/12 è già l'8/12 in Italia: le offerte che finivano il 7 non valgono più.
    oggi = oggi_in_italia(datetime(2026, 12, 7, 23, 30, tzinfo=UTC))
    assert oggi == date(2026, 12, 8)

    dati = json.loads(
        (await _strumenti(fabbrica, uid, oggi=oggi).esegui("offerte_valide", "")).testo
    )

    assert sorted(o["testo"] for o in dati["offerte"]) == [
        "Biscotti frollini",
        "Tonno all'olio 3x80 g",
    ]


async def test_offerta_col_volantino_ufficiale_solo_se_e_una_pagina_web(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    for testo, url in (("Con", "https://catena.example/v"), ("Senza", "javascript:alert(1)")):
        flyer_id = await volantino(fabbrica, uid, da=DA, a=A)
        await offerta(fabbrica, uid, flyer_id, testo, da=DA, a=A)
        async with fabbrica() as session, session.begin():
            await session.execute(update(Flyer).where(Flyer.id == flyer_id).values(url_origine=url))

    dati = json.loads((await _strumenti(fabbrica, uid).esegui("offerte_valide", "{}")).testo)

    assert {o["testo"]: o.get("volantino_ufficiale") for o in dati["offerte"]} == {
        "Con": "https://catena.example/v",
        "Senza": None,
    }


async def test_nessuna_offerta_lo_dice_nelle_fonti(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)

    esito = await _strumenti(fabbrica, uid).esegui("offerte_valide", '{"catena": "coop"}')

    assert json.loads(esito.testo)["offerte"] == []
    assert esito.fonti == [FonteOfferte(None)]


async def test_cerca_nei_volantini_trova_anche_le_non_abbinate_e_paga_l_embedding(
    fabbrica: Fabbrica,
) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    await _offerte_di_prova(fabbrica, uid)
    flyer_altro = await volantino(fabbrica, altro, da=DA, a=A)
    await offerta(fabbrica, altro, flyer_altro, "Biscotti frollini al cacao", da=DA, a=A)
    incorporatore = IncorporatoreFinto()
    for u in (uid, altro):
        await incorpora_offerte(fabbrica, incorporatore, user_id=u, oggi=DA)
        await incorpora_offerte(fabbrica, incorporatore, user_id=u, oggi=OGGI)
    futuro = await volantino(fabbrica, uid, catena="coop", da=DOPO, a=DOPO)
    await offerta(fabbrica, uid, futuro, "Tonno al naturale bio", da=DOPO, a=DOPO)
    await incorpora_offerte(fabbrica, incorporatore, user_id=uid, oggi=OGGI, flyer_id=futuro)
    strumenti = _strumenti(fabbrica, uid, incorporatore=incorporatore)

    esito = await strumenti.esegui("cerca_nei_volantini", '{"domanda": "biscotti frollini"}')
    tutte = await strumenti.esegui(
        "cerca_nei_volantini", '{"domanda": "tonno al naturale", "solo_valide": false}'
    )

    offerte = json.loads(esito.testo)["offerte"]
    assert offerte[0]["testo"] == "Biscotti frollini"
    assert "gruppo" not in offerte[0]  # non abbinata
    assert offerte[0]["distanza"] < offerte[1]["distanza"]
    assert all(o["testo"] != "Biscotti frollini al cacao" for o in offerte)  # di un altro
    assert all(o["testo"] != "Tonno al naturale" for o in offerte)  # scaduta
    assert len(offerte) == 3
    assert esito.costo_usd > 0
    assert esito.fonti[0] == FonteOfferte(Catena.LIDL, date(2026, 12, 13), (5,))
    testi = [o["testo"] for o in json.loads(tutte.testo)["offerte"]]
    # Senza «solo valide» arrivano anche le future; una scaduta mai, nemmeno prima della pulizia.
    assert "Tonno al naturale bio" in testi
    assert "Tonno al naturale" not in testi


async def test_cerca_nei_volantini_tiene_il_costo_se_la_lettura_fallisce(
    fabbrica: Fabbrica, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid = await utente(fabbrica)

    async def guasta(*_: object, **__: object) -> None:
        raise OperationalError("SELECT", {}, Exception("giù"))

    monkeypatch.setattr(chat_strumenti, "offerte_vicine", guasta)
    strumenti = _strumenti(fabbrica, uid, incorporatore=IncorporatoreFinto())

    esito = await strumenti.esegui("cerca_nei_volantini", '{"domanda": "tonno"}')

    assert "errore" in json.loads(esito.testo)
    assert esito.costo_usd > 0
    assert esito.token > 0


async def test_senza_incorporatore_la_ricerca_non_e_offerta(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    strumenti = _strumenti(fabbrica, uid)

    nomi = [d.nome for d in strumenti.definizioni()]
    esito = await strumenti.esegui("cerca_nei_volantini", '{"domanda": "tonno"}')

    assert nomi == ["acquisti", "offerte_valide", "magazzino", "confronta_prezzi"]
    assert "tool sconosciuto" in json.loads(esito.testo)["errore"]


async def test_magazzino_in_esaurimento_e_isolato(fabbrica: Fabbrica) -> None:
    uid, altro = await utente(fabbrica), await utente(fabbrica)
    latte = await gruppo(fabbrica, uid, nome="latte", durata_tipica_giorni=7)
    pasta = await gruppo(
        fabbrica, uid, nome="pasta", unita_base="kg", tipo_durata="non_deperibile",
        durata_tipica_giorni=None, categoria=None,
    )  # fmt: skip
    await _compra(fabbrica, uid, await prodotto(fabbrica, uid, latte), date(2026, 12, 3), "1.00")
    await _compra(
        fabbrica, uid,
        await prodotto(fabbrica, uid, pasta, nome="Pasta 1 kg", unita_base="kg"),
        date(2026, 12, 3), "1.00",
    )  # fmt: skip
    latte_altro = await gruppo(fabbrica, altro, nome="latte di un altro")
    await _compra(
        fabbrica, altro, await prodotto(fabbrica, altro, latte_altro), date(2026, 12, 1), "1.00"
    )
    for u in (uid, altro):
        async with fabbrica() as session, session.begin():
            await ricalcola_magazzino(session, user_id=u, oggi=OGGI)
    strumenti = _strumenti(fabbrica, uid)

    in_esaurimento = await strumenti.esegui("magazzino", "{}")
    tutto = json.loads(
        (await strumenti.esegui("magazzino", '{"solo_in_esaurimento": false}')).testo
    )

    (voce,) = json.loads(in_esaurimento.testo)["gruppi"]
    assert voce["gruppo"] == "latte"
    assert voce["giorni_alla_fine"] == 3
    assert voce["probabilmente_finito"] is False
    assert voce["livello"] == 0
    assert in_esaurimento.fonti == [FonteMagazzino(OGGI)]
    assert [v["gruppo"] for v in tutto["gruppi"]] == ["latte", "pasta"]


async def test_offerte_valide_per_categoria_del_gruppo(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    arance = await gruppo(fabbrica, uid, nome="arance", unita_base="kg", categoria="frutta")
    latte = await gruppo(fabbrica, uid, nome="latte", categoria="latte e panna")
    coop = await volantino(fabbrica, uid, catena="coop", da=DA, a=A)
    await offerta(fabbrica, uid, coop, "Arance da tavola al kg", da=DA, a=A, group_id=arance)
    await offerta(fabbrica, uid, coop, "Latte intero 1 L", da=DA, a=A, group_id=latte)
    await offerta(fabbrica, uid, coop, "Kiwi gold vaschetta", da=DA, a=A)  # non abbinata

    esito = await _strumenti(fabbrica, uid).esegui(
        "offerte_valide", '{"catena": "coop", "categoria": "frutta"}'
    )

    dati = json.loads(esito.testo)
    assert [o["testo"] for o in dati["offerte"]] == ["Arance da tavola al kg"]
    # Senza ricerca per significato la nota non rimanda a un tool che non c'è.
    assert dati["nota"] == NOTA_CATEGORIA_SENZA_RICERCA
    con_ricerca = await _strumenti(fabbrica, uid, incorporatore=IncorporatoreFinto()).esegui(
        "offerte_valide", '{"catena": "coop", "categoria": "frutta"}'
    )
    assert json.loads(con_ricerca.testo)["nota"] == NOTA_CATEGORIA
    sbagliata = await _strumenti(fabbrica, uid).esegui("offerte_valide", '{"categoria": "frutti"}')
    assert json.loads(sbagliata.testo) == {"errore": "argomento non valido: categoria"}


async def test_categoria_e_testo_insieme_non_svuotano_l_elenco(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    arance = await gruppo(fabbrica, uid, nome="arance", unita_base="kg", categoria="frutta")
    coop = await volantino(fabbrica, uid, catena="coop", da=DA, a=A)
    await offerta(fabbrica, uid, coop, "Arance da tavola al kg", da=DA, a=A, group_id=arance)
    strumenti = _strumenti(fabbrica, uid)

    stesso = json.loads(
        (
            await strumenti.esegui("offerte_valide", '{"categoria": "frutta", "testo": "frutta"}')
        ).testo
    )
    preciso = json.loads(
        (
            await strumenti.esegui("offerte_valide", '{"categoria": "frutta", "testo": "arance"}')
        ).testo
    )

    assert [o["testo"] for o in stesso["offerte"]] == ["Arance da tavola al kg"]
    assert "frutta" in stesso["testo_ignorato"]
    assert "testo_ignorato" not in preciso


async def test_cerca_nei_volantini_di_una_catena(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    await _offerte_di_prova(fabbrica, uid)
    incorporatore = IncorporatoreFinto()
    await incorpora_offerte(fabbrica, incorporatore, user_id=uid, oggi=OGGI)
    strumenti = _strumenti(fabbrica, uid, incorporatore=incorporatore)

    esito = await strumenti.esegui(
        "cerca_nei_volantini", '{"domanda": "biscotti frollini", "catena": "coop"}'
    )

    offerte = json.loads(esito.testo)["offerte"]
    assert offerte and {o["catena"] for o in offerte} == {"coop"}


DEMO = uuid.UUID("0de70de7-0000-4000-8000-000000000002")


async def test_confronta_prezzi_sulla_demo(fabbrica: Fabbrica) -> None:
    from spesometro_db.demo.seed import ripristina_demo

    oggi = date(2026, 12, 16)
    await ripristina_demo(fabbrica, user_id=DEMO, oggi=oggi)
    strumenti = _strumenti(fabbrica, DEMO, oggi=oggi)

    caffe = await strumenti.esegui("confronta_prezzi", '{"testo": "caffè"}')
    mozzarella = await strumenti.esegui("confronta_prezzi", '{"testo": "mozzarella"}')

    (g,) = json.loads(caffe.testo)["gruppi"]
    assert g["prezzo_piu_basso_noto"]["catena"] == "eurospin"
    assert g["prezzo_piu_basso_noto"]["da"] == "offerta"
    assert Decimal(g["prezzo_piu_basso_noto"]["prezzo_per_unita"]) == Decimal("8.96")
    eurospin = next(c for c in g["per_catena"] if c["catena"] == "eurospin")
    # In percento: come frazione il modello la leggeva in euro.
    assert Decimal(eurospin["offerta"]["scarto_percentuale_dal_riferimento"]) < -10
    lidl = next(c for c in g["per_catena"] if c["catena"] == "lidl")
    assert "ultimo_acquisto" in lidl and "pagato_in_media_per_unita" in lidl
    assert isinstance(caffe.fonti[0], FonteScontrini)
    (m,) = json.loads(mozzarella.testo)["gruppi"]
    assert m["prezzo_piu_basso_noto"]["da"] == "pagato_in_media"
    lidl = next(c for c in m["per_catena"] if c["catena"] == "lidl")
    assert "anomalo" in lidl["offerta"]["fuori_dal_prezzo_piu_basso"]
    # Le stesse catene che si aspetta il golden set della chat (q22, q23).
    for testo, catena in (("pane", "lidl"), ("prosciutto", "lidl")):
        dati = json.loads(
            (await strumenti.esegui("confronta_prezzi", f'{{"testo": "{testo}"}}')).testo
        )
        assert dati["gruppi"][0]["prezzo_piu_basso_noto"]["catena"] == catena, testo
    prosciutto = json.loads(
        (await strumenti.esegui("confronta_prezzi", '{"testo": "prosciutto"}')).testo
    )["gruppi"][0]
    coop = next(c for c in prosciutto["per_catena"] if c["catena"] == "coop")
    assert "carta" in coop["offerta"]["fuori_dal_prezzo_piu_basso"]


async def test_confronta_prezzi_senza_acquisti_lo_dice(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)

    dati = json.loads((await _strumenti(fabbrica, uid).esegui(
        "confronta_prezzi", '{"testo": "ananas"}'
    )).testo)  # fmt: skip

    assert dati["gruppi"] == []
    assert "nessun acquisto" in dati["nota"]


async def test_confronta_prezzi_mostra_i_gruppi_trovati_senza_acquisti(fabbrica: Fabbrica) -> None:
    uid = await utente(fabbrica)
    ananas = await gruppo(fabbrica, uid, nome="ananas", unita_base="kg", categoria="frutta")
    coop = await volantino(fabbrica, uid, catena="coop", da=DA, a=A)
    await offerta(
        fabbrica, uid, coop, "Ananas al kg", da=DA, a=A, group_id=ananas,
        prezzo_unitario=Decimal("1.99"), unita="kg",
    )  # fmt: skip

    dati = json.loads(
        (await _strumenti(fabbrica, uid).esegui("confronta_prezzi", '{"testo": "ananas"}')).testo
    )

    (g,) = dati["gruppi"]
    assert g["nessun_acquisto_nell_ultimo_anno"] is True
    assert g["prezzo_piu_basso_noto"] == {
        "catena": "coop", "prezzo_per_unita": "1.99", "da": "offerta", "valida_al": "2026-12-07",
    }  # fmt: skip
    assert "nessun acquisto" in dati["nota"]
