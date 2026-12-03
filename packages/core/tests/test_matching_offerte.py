"""Abbinamento delle offerte ai gruppi: regole pure e lettura della risposta del modello."""

import json
import uuid
from decimal import Decimal
from typing import Any

from spesometro_core import Catena, UnitaBase
from spesometro_core.categorie import Categoria
from spesometro_core.matching_modello import GruppoCandidato, MotivoRigaNonValida
from spesometro_core.matching_offerte import (
    OFFERTE_PER_BLOCCO,
    VERSIONE_PROMPT_MATCHING_OFFERTE,
    CandidatoGruppo,
    EsitoPassoOfferta,
    NessunGruppo,
    OffertaDaDecidere,
    OffertaNonValida,
    SceltaGruppo,
    decidi_offerta,
    decidi_offerte,
    riduci_candidati_gruppi,
    unita_compatibile,
    unita_dell_offerta,
)
from spesometro_core.matching_offerte import testo_offerta as normalizza_offerta
from spesometro_core.provider.base import MotivoArresto
from spesometro_core.provider.finto import ProviderFinto, risposta_finta

G1, G2, G3 = (uuid.UUID(int=n) for n in (1, 2, 3))
LATTE = GruppoCandidato(G1, "Latte parzialmente scremato", Categoria.LATTE_E_PANNA, UnitaBase.L)
YOGURT = GruppoCandidato(G2, "Yogurt bianco", Categoria.YOGURT_E_DESSERT, UnitaBase.KG)


def test_testo_dell_offerta_e_marca_piu_testo_normalizzati() -> None:
    assert normalizza_offerta("Latte P.S. 1 L", "Milbona", Catena.LIDL) == normalizza_offerta(
        "milbona latte p.s. 1l", None, Catena.LIDL
    )
    assert "milbona" in normalizza_offerta("Latte", "Milbona", Catena.LIDL)


def test_unita_dell_offerta_e_compatibilita_col_gruppo() -> None:
    assert unita_dell_offerta(UnitaBase.KG, UnitaBase.PEZZO) is UnitaBase.KG
    assert unita_dell_offerta(None, UnitaBase.L) is UnitaBase.L
    assert unita_dell_offerta(None, None) is None
    assert unita_compatibile(UnitaBase.L, UnitaBase.L)
    assert not unita_compatibile(UnitaBase.PEZZO, UnitaBase.KG)
    assert unita_compatibile(None, UnitaBase.KG)  # l'offerta non dice l'unità


def test_un_candidato_per_gruppo_il_migliore_solo_tra_gli_ammessi() -> None:
    trovati = [
        CandidatoGruppo(G1, Decimal("0.5")),
        CandidatoGruppo(G1, Decimal("0.7")),
        CandidatoGruppo(G2, Decimal("0.9")),
        CandidatoGruppo(G3, Decimal("0.6")),
    ]
    assert riduci_candidati_gruppi(trovati) == [
        CandidatoGruppo(G2, Decimal("0.9")),
        CandidatoGruppo(G1, Decimal("0.7")),
        CandidatoGruppo(G3, Decimal("0.6")),
    ]
    assert riduci_candidati_gruppi(trovati, ammessi={G1, G3}) == [
        CandidatoGruppo(G1, Decimal("0.7")),
        CandidatoGruppo(G3, Decimal("0.6")),
    ]
    molti = [CandidatoGruppo(uuid.UUID(int=n), Decimal("0.5")) for n in range(20)]
    assert len(riduci_candidati_gruppi(molti)) == 10


def test_decisione_del_passo_dalle_soglie() -> None:
    assert decidi_offerta([]).esito is EsitoPassoOfferta.NON_MAPPATA
    alta = decidi_offerta(
        [CandidatoGruppo(G1, Decimal("0.85")), CandidatoGruppo(G2, Decimal("0.5"))]
    )
    assert (alta.esito, alta.group_id, alta.confidenza) == (
        EsitoPassoOfferta.TRIGRAMMI,
        G1,
        Decimal("0.85"),
    )
    assert decidi_offerta([CandidatoGruppo(G1, Decimal("0.84"))]).esito is EsitoPassoOfferta.MODELLO
    assert decidi_offerta([CandidatoGruppo(G1, Decimal("0.40"))]).esito is EsitoPassoOfferta.MODELLO
    bassa = decidi_offerta([CandidatoGruppo(G1, Decimal("0.39"))])
    assert bassa.esito is EsitoPassoOfferta.NON_MAPPATA


def test_somiglianza_di_pg_trgm_alla_precisione_della_confidenza() -> None:
    assert CandidatoGruppo.da_trigrammi(G1, 0.8500000238).somiglianza == Decimal("0.850")


def _offerta(testo: str, *candidati: GruppoCandidato) -> OffertaDaDecidere:
    return OffertaDaDecidere(testo, None, testo.lower(), candidati)


def _ingresso(chiamata: Any) -> dict[str, Any]:
    return json.loads(chiamata.prompt.rsplit("DATI:\n", 1)[1])


async def test_il_modello_sceglie_un_gruppo_candidato_o_nessuno() -> None:
    provider = ProviderFinto(
        [
            risposta_finta(
                {
                    "offerte": [
                        {"offerta": 1, "gruppo_id": "g1", "confidenza": 0.8},
                        {"offerta": 2, "gruppo_id": None, "confidenza": 0.9},
                    ]
                }
            )
        ]
    )
    esito = await decidi_offerte(
        provider, [_offerta("Latte Milbona", LATTE, YOGURT), _offerta("Detersivo", YOGURT)]
    )
    assert esito.decisioni == (SceltaGruppo(G1, Decimal("0.800")), NessunGruppo())
    assert esito.versione_prompt == VERSIONE_PROMPT_MATCHING_OFFERTE
    assert esito.costo_usd > 0
    [chiamata] = provider.chiamate
    assert chiamata.immagini == ()
    ingresso = _ingresso(chiamata)
    assert [c["nome"] for c in ingresso["offerte"][0]["candidati"]] == [LATTE.nome, YOGURT.nome]
    assert [c["id"] for c in ingresso["offerte"][1]["candidati"]] == ["g2"]


async def test_un_gruppo_fuori_dai_candidati_dell_offerta_non_vale() -> None:
    provider = ProviderFinto(
        [
            risposta_finta(
                {
                    "offerte": [
                        {"offerta": 1, "gruppo_id": "g2", "confidenza": 0.8},  # di un'altra
                        {"offerta": 2, "gruppo_id": "g9", "confidenza": 0.8},  # inesistente
                        {"offerta": 3, "gruppo_id": "g1", "confidenza": 1.5},
                    ]
                }
            )
        ]
    )
    esito = await decidi_offerte(
        provider,
        [_offerta("Latte", LATTE), _offerta("Yogurt", YOGURT), _offerta("Latte 2", LATTE)],
    )
    assert esito.decisioni == (
        OffertaNonValida(MotivoRigaNonValida.GRUPPO_NON_CANDIDATO),
        OffertaNonValida(MotivoRigaNonValida.GRUPPO_NON_CANDIDATO),
        OffertaNonValida(MotivoRigaNonValida.CONFIDENZA_FUORI_INTERVALLO),
    )


async def test_un_blocco_rotto_lascia_non_mappate_solo_le_sue_offerte() -> None:
    offerte = [_offerta(f"Latte {n}", LATTE) for n in range(OFFERTE_PER_BLOCCO + 1)]
    provider = ProviderFinto(
        [
            risposta_finta("{non json"),
            risposta_finta({"offerte": [{"offerta": 1, "gruppo_id": "g1", "confidenza": 0.7}]}),
        ]
    )
    esito = await decidi_offerte(provider, offerte)
    assert len(provider.chiamate) == 2
    assert esito.decisioni[:OFFERTE_PER_BLOCCO] == (
        (OffertaNonValida(MotivoRigaNonValida.OUTPUT_NON_VALIDO),) * OFFERTE_PER_BLOCCO
    )
    assert esito.decisioni[-1] == SceltaGruppo(G1, Decimal("0.700"))


async def test_rifiuto_righe_mancanti_e_ripetute() -> None:
    rifiuto = ProviderFinto([risposta_finta("no", motivo_arresto=MotivoArresto.RIFIUTO)])
    esito = await decidi_offerte(rifiuto, [_offerta("Latte", LATTE)])
    assert esito.decisioni == (OffertaNonValida(MotivoRigaNonValida.RIFIUTO_DEL_MODELLO),)

    ripetuta = {"offerta": 1, "gruppo_id": "g1", "confidenza": 0.7}
    provider = ProviderFinto([risposta_finta({"offerte": [ripetuta, ripetuta]})])
    esito = await decidi_offerte(provider, [_offerta("Latte", LATTE), _offerta("Latte 2", LATTE)])
    assert esito.decisioni == (
        OffertaNonValida(MotivoRigaNonValida.RIGA_RIPETUTA),
        OffertaNonValida(MotivoRigaNonValida.RIGA_MANCANTE),
    )


async def test_nessuna_offerta_nessuna_chiamata() -> None:
    provider = ProviderFinto([])
    esito = await decidi_offerte(provider, [])
    assert (esito.decisioni, esito.modello, esito.costo_usd) == ((), None, Decimal(0))
    assert provider.chiamate == []
