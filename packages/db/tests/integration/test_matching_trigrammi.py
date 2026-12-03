"""Trigrammi e soglia alta (ticket 10): una riga simile a un prodotto noto si abbina senza modello.

Candidati per somiglianza `pg_trgm` tra il testo normalizzato della riga e (a) il
`testo_normalizzato` degli alias della stessa catena, (b) il nome dei `Product` dell'utente.
Il catalogo è scritto direttamente nel database; righe sintetiche (ADR 0011).

Somiglianze di riferimento (`pg_trgm`, misurate): «biscotti frolini 350g» ~ «biscotti frollini
350g» 0,875; «latte parzialmente scremato uht 1l» ~ «Latte parzialmente scremato UHT» 0,912;
«latte intero uht 1l» ~ «latte parzialmente scremato uht 1l» 0,35.

Un prodotto rifiutato per un testo in una catena (ticket 17) non torna candidato per le righe
con quel testo in quella catena.
"""

import itertools
import uuid
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from spesometro_core import Fonte
from spesometro_core.decisione_matching import Candidato, Passo
from spesometro_core.matching_modello import MotivoRigaNonValida
from spesometro_core.provider.finto import ProviderFinto, risposta_finta
from spesometro_db import crea_profilo, create_engine, create_session_factory
from spesometro_db.matching import EsitoMatching, EsitoRigaMatching, abbina_scontrino
from spesometro_db.models import Product, ProductAlias, ProductGroup, Receipt, ReceiptLine
from spesometro_db.revisione import rifiuta_abbinamento
from sqlalchemy import RowMapping, insert, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

type Fabbrica = async_sessionmaker[AsyncSession]

# Un orario diverso per ogni scontrino: la chiave naturale del `Receipt` è unica.
_MINUTI = itertools.count()


@pytest.fixture
async def fabbrica(migrated, database_url: str) -> AsyncIterator[Fabbrica]:
    engine = create_engine(database_url, pool_size=2)
    try:
        yield create_session_factory(engine)
    finally:
        await engine.dispose()


async def _utente(fabbrica: Fabbrica) -> uuid.UUID:
    user_id = uuid.uuid4()
    await crea_profilo(fabbrica, user_id)
    return user_id


@pytest.fixture
async def utente(fabbrica: Fabbrica) -> uuid.UUID:
    return await _utente(fabbrica)


async def _prodotto(
    fabbrica: Fabbrica,
    user_id: uuid.UUID,
    nome: str,
    *,
    alias: Sequence[tuple[str, str, str]] = (),
    formato: tuple[str, str] | None = None,
) -> uuid.UUID:
    """Un `Product` `auto` col suo gruppo e gli alias (catena, testo grezzo, normalizzato).

    `formato` (`unità_base`, `dimensione_base`): quello delle righe che gli si abbinano per
    somiglianza senza modello; senza, il prodotto è a pezzi senza formato.
    Senza alias ha un alias `rivisto` di un'altra catena e di un testo suo: un prodotto `auto`
    senza righe né alias non rifiutati non è candidato per nome (`catalogo.prodotto_in_uso`)."""
    product_id, group_id = uuid.uuid4(), uuid.uuid4()
    unita_base, dimensione = formato or ("pezzo", None)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(ProductGroup).values(
                id=group_id,
                user_id=user_id,
                nome=nome,
                categoria="altro",
                unita_base=unita_base,
                tipo_durata="durata_stimata",
            )
        )
        await session.execute(
            insert(Product).values(
                id=product_id,
                user_id=user_id,
                nome=nome,
                group_id=group_id,
                unita_di_vendita="pezzo",
                unita_base=unita_base,
                dimensione_base=None if dimensione is None else Decimal(dimensione),
                fonte=Fonte.SCONTRINO.value,
                confidenza=Decimal("0.9"),
            )
        )
        in_uso = alias or [("altra", f"IN USO {product_id}", f"in uso {product_id}")]
        for catena, grezzo, normalizzato in in_uso:
            await session.execute(
                insert(ProductAlias).values(
                    user_id=user_id,
                    catena=catena,
                    testo_grezzo=grezzo,
                    testo_normalizzato=normalizzato,
                    product_id=product_id,
                    fonte=Fonte.SCONTRINO.value,
                    confidenza=Decimal("0.9"),
                )
            )
    return product_id


async def _scontrino(
    fabbrica: Fabbrica, user_id: uuid.UUID, righe: list[str], *, catena: str = "lidl"
) -> uuid.UUID:
    receipt_id = uuid.uuid4()
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(Receipt).values(
                id=receipt_id,
                user_id=user_id,
                catena=catena,
                data_ora=datetime(2026, 11, 2, 9) + timedelta(minutes=next(_MINUTI)),
                totale=Decimal("10.09"),
            )
        )
        await session.execute(
            insert(ReceiptLine),
            [
                {
                    "user_id": user_id,
                    "receipt_id": receipt_id,
                    "testo_grezzo": testo,
                    "quantita": Decimal(1),
                    "prezzo": Decimal("1.00"),
                    "fonte": Fonte.SCONTRINO.value,
                    "fonte_id": receipt_id,
                }
                for testo in righe
            ],
        )
    return receipt_id


def _nuovo(riga: int, nome: str, *, unita_base: str = "pezzo") -> dict[str, Any]:
    return {
        "riga": riga,
        "prodotto_id": None,
        "prodotto_nuovo": {
            "nome": nome,
            "marca": None,
            "unita_di_vendita": "pezzo",
            "dimensione": None,
            "unita_base": unita_base,
            "categoria": "altro",
            "attributi": [],
            "gruppo_id": None,
            "gruppo_nuovo": {"nome": nome, "tipo_durata": "durata_stimata"},
        },
        "confidenza": 0.8,
    }


def _risposta(*righe: dict[str, Any]) -> Any:
    return risposta_finta({"righe": list(righe)})


async def _righe(fabbrica: Fabbrica, query: str, **parametri: Any) -> list[RowMapping]:
    async with fabbrica() as session:
        return list((await session.execute(text(query), parametri)).mappings().all())


async def _abbina(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, receipt_id: uuid.UUID
) -> EsitoMatching:
    esito = await abbina_scontrino(fabbrica, provider, user_id=user_id, receipt_id=receipt_id)
    assert esito is not None
    return esito


async def _unica(
    fabbrica: Fabbrica, provider: ProviderFinto, user_id: uuid.UUID, testo: str, **opzioni: Any
) -> EsitoRigaMatching:
    """Abbina uno scontrino con la sola riga `testo` e ne restituisce l'esito."""
    receipt_id = await _scontrino(fabbrica, user_id, [testo], **opzioni)
    (riga,) = (await _abbina(fabbrica, provider, user_id, receipt_id)).righe
    return riga


BISCOTTI_LIDL = ("lidl", "BISCOTTI FROLLINI 350G", "biscotti frollini 350g")
# Per abbinarsi senza modello il prodotto ha il formato stampato sulla riga.
BISCOTTI_350G = ("kg", "0.350")


async def test_una_riga_sopra_soglia_alta_si_abbina_senza_modello_con_alias_auto(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    biscotti = await _prodotto(
        fabbrica, utente, "Frollini", alias=[BISCOTTI_LIDL], formato=BISCOTTI_350G
    )
    provider = ProviderFinto([])

    riga = await _unica(fabbrica, provider, utente, "BISCOTTI FROLINI 350G")

    assert provider.chiamate == []
    assert riga.passo is Passo.TRIGRAMMI
    assert riga.product_id == biscotti
    assert riga.group_id is not None
    assert riga.confidenza == Decimal("0.875")
    (abbinata,) = await _righe(
        fabbrica, "SELECT product_id FROM receipt_line WHERE testo_grezzo = 'BISCOTTI FROLINI 350G'"
    )
    assert abbinata["product_id"] == biscotti
    (alias,) = await _righe(
        fabbrica, "SELECT * FROM product_alias WHERE testo_grezzo = 'BISCOTTI FROLINI 350G'"
    )
    assert alias["product_id"] == biscotti
    assert alias["stato"] == "auto"
    assert alias["catena"] == "lidl"
    assert alias["testo_normalizzato"] == "biscotti frolini 350g"
    assert alias["confidenza"] == Decimal("0.875")


LATTE_PS = ("lidl", "LATTE PS UHT 1L", "latte parzialmente scremato uht 1l")


async def test_una_riga_sotto_soglia_alta_va_al_modello_e_l_esito_porta_i_candidati(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    latte = await _prodotto(fabbrica, utente, "Latte", alias=[LATTE_PS])
    provider = ProviderFinto([_risposta(_nuovo(1, "Latte intero UHT", unita_base="L"))])

    riga = await _unica(fabbrica, provider, utente, "LATTE INTERO UHT 1L")

    assert len(provider.chiamate) == 1
    assert riga.passo is Passo.MODELLO_NUOVO
    assert riga.product_id != latte
    assert riga.candidati == (Candidato(latte, Decimal("0.350")),)
    assert riga.miglior_candidato == latte
    assert riga.somiglianza == Decimal("0.350")


async def test_l_esito_porta_i_primi_dieci_candidati_in_ordine_di_somiglianza(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Nomi sempre più lontani dalla riga: dal più simile al meno simile.
    parole = ["Frollini"] + [f"Frollini {'x' * n}" for n in range(1, 12)]
    prodotti = [await _prodotto(fabbrica, utente, nome) for nome in parole]
    provider = ProviderFinto([_risposta(_nuovo(1, "Frollini al cacao"))])

    riga = await _unica(fabbrica, provider, utente, "FROLLINI CACAO")

    assert len(riga.candidati) == 10
    somiglianze = [c.somiglianza for c in riga.candidati]
    assert somiglianze == sorted(somiglianze, reverse=True)
    assert riga.candidati[0].product_id == prodotti[0]
    assert {c.product_id for c in riga.candidati} <= set(prodotti)


async def test_la_somiglianza_con_un_alias_si_calcola_sul_testo_normalizzato(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Testo grezzo diverso, stesso testo normalizzato («YOG» → «yogurt»): somiglianza 1.
    yogurt = await _prodotto(
        fabbrica,
        utente,
        "Bianco",
        alias=[("lidl", "YOGURT BIANCO 2X125G", "yogurt bianco 2x125g")],
        formato=("kg", "0.250"),
    )

    riga = await _unica(fabbrica, ProviderFinto([]), utente, "YOG BIANCO 2X125G")

    assert riga.passo is Passo.TRIGRAMMI
    assert riga.product_id == yogurt
    assert riga.confidenza == Decimal("1.000")


async def test_l_alias_di_un_altra_catena_non_e_candidato_il_nome_del_prodotto_si(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # L'alias Eurospin ha lo stesso testo normalizzato della riga Lidl (somiglianza 1): non
    # conta. Il nome del prodotto conta a prescindere dalla catena (0,912).
    latte = await _prodotto(
        fabbrica,
        utente,
        "Latte parzialmente scremato UHT",
        alias=[("eurospin", "LATTE P.S. UHT 1L", "latte parzialmente scremato uht 1l")],
        formato=("L", "1"),
    )

    riga = await _unica(fabbrica, ProviderFinto([]), utente, "LATTE PS UHT 1L", catena="lidl")

    assert riga.passo is Passo.TRIGRAMMI
    assert riga.product_id == latte
    assert riga.confidenza == Decimal("0.912")


async def test_i_prodotti_dell_altro_utente_non_sono_mai_candidati(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    altro = await _utente(fabbrica)
    await _prodotto(fabbrica, altro, "Biscotti frollini 350g", alias=[BISCOTTI_LIDL])
    provider = ProviderFinto([_risposta(_nuovo(1, "Frollini", unita_base="kg"))])

    riga = await _unica(fabbrica, provider, utente, "BISCOTTI FROLLINI 350G")

    assert len(provider.chiamate) == 1
    assert riga.passo is Passo.MODELLO_NUOVO
    assert riga.candidati == ()
    (prodotto,) = await _righe(
        fabbrica, "SELECT user_id FROM product WHERE id = :id", id=riga.product_id
    )
    assert prodotto["user_id"] == utente


# Prodotti rifiutati (ticket 17).


async def _rifiuta(fabbrica: Fabbrica, user_id: uuid.UUID, testo: str) -> None:
    """Rifiuta dalla coda l'abbinamento `auto` del testo nella catena Lidl."""
    (alias,) = await _righe(
        fabbrica,
        "SELECT id FROM product_alias WHERE user_id = :u AND testo_grezzo = :t AND stato = 'auto'",
        u=user_id,
        t=testo,
    )
    async with fabbrica() as session, session.begin():
        assert await rifiuta_abbinamento(session, user_id=user_id, alias_id=alias["id"])


def _scelta(riga: int, prodotto_id: str) -> dict[str, Any]:
    return {"riga": riga, "prodotto_id": prodotto_id, "prodotto_nuovo": None, "confidenza": 0.7}


async def test_dopo_il_rifiuto_riprovando_il_prodotto_rifiutato_non_e_candidato_un_altro_si(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # Il nome del rifiutato è il testo della riga (somiglianza 1): senza l'esclusione vincerebbe
    # per somiglianza. L'altro prodotto è in zona grigia (0,793).
    rifiutato = await _prodotto(fabbrica, utente, "biscotti frollini 350g", formato=BISCOTTI_350G)
    cacao = await _prodotto(
        fabbrica,
        utente,
        "Cacao",
        alias=[("lidl", "BISCOTTI FROLLINI CACAO 350G", "biscotti frollini cacao 350g")],
        formato=BISCOTTI_350G,
    )
    receipt_id = await _scontrino(fabbrica, utente, ["BISCOTTI FROLLINI 350G"])
    (prima,) = (await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)).righe
    assert prima.product_id == rifiutato
    await _rifiuta(fabbrica, utente, "BISCOTTI FROLLINI 350G")

    # «Riprova»: il matching rigira sulle righe tornate da abbinare.
    provider = ProviderFinto([_risposta(_scelta(1, "p1"))])
    (riga,) = (await _abbina(fabbrica, provider, utente, receipt_id)).righe

    assert [c.product_id for c in riga.candidati] == [cacao]
    assert len(provider.chiamate) == 1
    assert (riga.passo, riga.product_id) == (Passo.MODELLO_CANDIDATI, cacao)


async def test_dopo_il_rifiuto_il_prodotto_rifiutato_scelto_dal_modello_non_e_accettato(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    await _prodotto(fabbrica, utente, "biscotti frollini 350g", formato=BISCOTTI_350G)
    receipt_id = await _scontrino(fabbrica, utente, ["BISCOTTI FROLLINI 350G"])
    await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)
    await _rifiuta(fabbrica, utente, "BISCOTTI FROLLINI 350G")

    # Il modello prova a scegliere un prodotto: senza candidati la scelta non vale.
    provider = ProviderFinto([_risposta(_scelta(1, "p1"))])
    (riga,) = (await _abbina(fabbrica, provider, utente, receipt_id)).righe

    assert riga.candidati == ()
    assert (riga.passo, riga.motivo) == (None, MotivoRigaNonValida.PRODOTTO_NON_CANDIDATO)
    (letta,) = await _righe(
        fabbrica, "SELECT product_id FROM receipt_line WHERE receipt_id = :r", r=receipt_id
    )
    assert letta["product_id"] is None


async def test_il_rifiuto_vale_solo_per_quella_catena(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    biscotti = await _prodotto(fabbrica, utente, "biscotti frollini 350g", formato=BISCOTTI_350G)
    receipt_id = await _scontrino(fabbrica, utente, ["BISCOTTI FROLLINI 350G"])
    await _abbina(fabbrica, ProviderFinto([]), utente, receipt_id)
    await _rifiuta(fabbrica, utente, "BISCOTTI FROLLINI 350G")

    riga = await _unica(
        fabbrica, ProviderFinto([]), utente, "BISCOTTI FROLLINI 350G", catena="eurospin"
    )

    assert (riga.passo, riga.product_id) == (Passo.TRIGRAMMI, biscotti)


async def test_il_rifiuto_vale_per_il_testo_grezzo_anche_se_la_normalizzazione_e_cambiata(
    fabbrica: Fabbrica, utente: uuid.UUID
) -> None:
    # L'alias rifiutato porta il testo normalizzato di una versione precedente della
    # normalizzazione: il testo grezzo basta a escludere il prodotto.
    rifiutato = await _prodotto(fabbrica, utente, "biscotti frollini 350g", formato=BISCOTTI_350G)
    async with fabbrica() as session, session.begin():
        await session.execute(
            insert(ProductAlias).values(
                user_id=utente,
                catena="lidl",
                testo_grezzo="BISCOTTI FROLLINI 350G",
                testo_normalizzato="biscotti frollini 350 gr",
                product_id=rifiutato,
                fonte=Fonte.UMANO.value,
                stato="rifiutato",
            )
        )
    provider = ProviderFinto([_risposta(_nuovo(1, "Frollini", unita_base="kg"))])

    riga = await _unica(fabbrica, provider, utente, "BISCOTTI FROLLINI 350G")

    assert rifiutato not in [c.product_id for c in riga.candidati]
    assert riga.passo is Passo.MODELLO_NUOVO
