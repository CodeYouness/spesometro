"""I testi di `/scontrini`: funzioni pure, testate in CI."""

from datetime import datetime

from spesometro_core import StatoJob
from spesometro_core.scontrino import oggi_in_italia

from spesometro_web.salvataggio.esecuzione import EsitoBozza
from spesometro_web.salvataggio.letture import LavoroInElenco
from spesometro_web.salvataggio.pulizie import DURATA_BOZZA, bozza_scaduta

TESTO_IN_LETTURA = "In lettura…"
TESTO_NON_LETTO = "Non letto: riprova con un'altra foto."
TESTO_SCADUTO = "Scaduto: non confermato in 7 giorni."


def testo_scadenza(creato_il: datetime, adesso: datetime) -> str:
    """Quando scade una bozza ancora aperta, contando i giorni sul calendario italiano: «scade
    domani» vuol dire domani, anche se mancano trenta ore.

    La riusa S6-4 nell'email.
    """
    giorni = (oggi_in_italia(creato_il + DURATA_BOZZA) - oggi_in_italia(adesso)).days
    if giorni <= 0:
        return "scade oggi"
    return "scade domani" if giorni == 1 else f"scade tra {giorni} giorni"


def testo_stato(lavoro: LavoroInElenco, adesso: datetime) -> str:
    if lavoro.stato in (StatoJob.PENDING.value, StatoJob.RUNNING.value):
        return TESTO_IN_LETTURA
    if lavoro.stato == StatoJob.FAILED.value:
        return TESTO_NON_LETTO
    # La pulizia passa ogni ora: fino ad allora una bozza vecchia si dice già scaduta.
    if lavoro.esito == EsitoBozza.SCADUTA.value or bozza_scaduta(
        creato_il=lavoro.creato_il, esito=lavoro.esito, adesso=adesso
    ):
        return TESTO_SCADUTO
    return f"Da confermare · {testo_scadenza(lavoro.creato_il, adesso)}"
