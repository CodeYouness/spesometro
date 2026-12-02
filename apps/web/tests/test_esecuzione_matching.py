"""Logica pura del `Job` di matching, senza database: payload e `risultato` (ticket 08)."""

import uuid
from decimal import Decimal

from spesometro_core.decisione_matching import Passo
from spesometro_core.matching_modello import VERSIONE_PROMPT_MATCHING, MotivoRigaNonValida
from spesometro_db.matching import EsitoMatching, EsitoRigaMatching
from spesometro_web.matching.esecuzione import (
    TIPO_MATCHING,
    payload_matching,
    receipt_id_del_payload,
    risultato_matching,
)

RECEIPT = uuid.uuid4()


def _abbinata(passo: Passo) -> EsitoRigaMatching:
    return EsitoRigaMatching(
        uuid.uuid4(), passo, product_id=uuid.uuid4(), group_id=uuid.uuid4(), confidenza=Decimal(1)
    )


def _rimasta(motivo: MotivoRigaNonValida) -> EsitoRigaMatching:
    return EsitoRigaMatching(uuid.uuid4(), None, motivo=motivo)


def _esito(*righe: EsitoRigaMatching, costo: str = "0.0012") -> EsitoMatching:
    return EsitoMatching(
        receipt_id=RECEIPT,
        righe=righe,
        modello="mistral-small-2603",
        versione_prompt=VERSIONE_PROMPT_MATCHING,
        costo_usd=Decimal(costo),
        tempo_s=1.5,
    )


def test_il_tipo_del_job_e_matching_scontrino() -> None:
    assert TIPO_MATCHING == "matching_scontrino"


def test_il_payload_porta_solo_l_id_del_receipt_e_si_rilegge() -> None:
    payload = payload_matching(RECEIPT)

    assert payload == {"receipt_id": str(RECEIPT)}
    assert receipt_id_del_payload(payload) == RECEIPT


def test_un_payload_senza_receipt_valido_non_ha_receipt() -> None:
    assert receipt_id_del_payload(None) is None
    assert receipt_id_del_payload({}) is None
    assert receipt_id_del_payload({"receipt_id": "non-un-uuid"}) is None
    assert receipt_id_del_payload({"receipt_id": 12}) is None


def test_il_risultato_porta_costo_modello_versione_del_prompt_e_receipt() -> None:
    risultato = risultato_matching(_esito(_abbinata(Passo.MODELLO_NUOVO)))

    assert risultato["receipt_id"] == str(RECEIPT)
    assert risultato["modello"] == "mistral-small-2603"
    assert risultato["versione_prompt"] == "matching-v1"
    # Importi come stringhe decimali, mai `float` (come nel `Job` di estrazione).
    assert risultato["costo_usd"] == "0.0012"


def test_i_conteggi_contano_le_righe_per_passo_e_quelli_non_implementati_sono_zero() -> None:
    risultato = risultato_matching(
        _esito(
            EsitoRigaMatching(uuid.uuid4(), Passo.NON_PRODOTTO),
            _abbinata(Passo.MODELLO_NUOVO),
            _abbinata(Passo.MODELLO_NUOVO),
            _rimasta(MotivoRigaNonValida.CATEGORIA_FUORI_LISTA),
        )
    )

    assert risultato["righe_per_passo"] == {
        "non_prodotto": 1,
        "alias": 0,
        "trigrammi": 0,
        "modello_candidati": 0,
        "modello_nuovo": 2,
    }


def test_le_righe_non_valide_si_contano_per_motivo() -> None:
    risultato = risultato_matching(
        _esito(
            _abbinata(Passo.MODELLO_NUOVO),
            _rimasta(MotivoRigaNonValida.OUTPUT_NON_VALIDO),
            _rimasta(MotivoRigaNonValida.OUTPUT_NON_VALIDO),
            _rimasta(MotivoRigaNonValida.RIGA_MANCANTE),
        )
    )

    assert risultato["righe_non_valide"] == 3
    assert risultato["motivi_non_valide"] == {"output_non_valido": 2, "riga_mancante": 1}


def test_senza_righe_da_abbinare_tutto_a_zero() -> None:
    risultato = risultato_matching(_esito(costo="0"))

    assert set(risultato["righe_per_passo"].values()) == {0}
    assert risultato["righe_non_valide"] == 0
    assert risultato["motivi_non_valide"] == {}
    assert risultato["costo_usd"] == "0"
