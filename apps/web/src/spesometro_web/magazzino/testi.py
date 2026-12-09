"""Testi e ordini della pagina `/magazzino`, e il promemoria dell'ultimo acquisto per `/lista`:
funzioni pure, testate senza NiceGUI.

Le regole sono quelle di `spesometro_core.magazzino` (stato, residuo, quantità in lista,
arrotondamenti); qui solo come si mostrano. I numeri sono all'italiana, con la virgola.
"""

import re
import uuid
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal

from spesometro_core import LivelloConfidenza, UnitaBase, UnitaDiVendita
from spesometro_core.magazzino import (
    Scorta,
    StatoScorta,
    arrotonda_quantita,
    scorta,
)
from spesometro_db.magazzino import EsitoScadenza, UltimoAcquisto, VoceMagazzino

from spesometro_web.salvataggio.vista_bozza import numero

TESTO_STIMA_PROVVISORIA = "stima provvisoria"
TESTO_MAGAZZINO_VUOTO = "Nessun prodotto in magazzino: carica uno scontrino"
TESTO_MAGAZZINO_NON_DISPONIBILE = "Il magazzino non si può leggere ora: riprova tra poco."
TESTO_NON_LO_COMPRI_PIU = "non lo compri più"
TESTO_E_FINITO = "È finito"
TESTO_SCADE_IL = "Scade il"
TESTO_SALVA = "Salva"
TESTO_SCADENZA_SALVATA = "Scadenza salvata."
TESTO_SCADENZA_TOLTA = "Scadenza tolta."
TESTO_DATA_NON_VALIDA = "Data non valida: scrivila come AAAA-MM-GG o sceglila dal calendario."
TESTO_NON_SALVATO = "Non sono riuscito a salvarlo: riprova tra poco."
TESTO_RICALCOLA_ORA = "Ricalcola ora"
TESTO_RICALCOLO_IN_CORSO = "Ricalcolo in corso…"
TESTO_RICALCOLO_LENTO = "Il ricalcolo sta impiegando più del solito: ricarica tra poco."
TESTO_RICALCOLO_NON_ACCODATO = "Non sono riuscito a far partire il ricalcolo: riprova tra poco."
TESTO_RICALCOLO_FATTO = "Magazzino ricalcolato."
TESTO_RICALCOLO_FALLITO = "Il ricalcolo non è riuscito: riprova tra poco."
TESTO_FINITO = "Probabilmente finito"
TESTO_IN_ESAURIMENTO = "Finisce entro 7 giorni"
TESTO_IN_CASA = "In casa"
RIGHE_VISIBILI_IN_CASA = 10
GIORNI_IN_ESAURIMENTO = 7
TESTO_RICALCOLO_SPARITO = "Non trovo più il ricalcolo: ricarica la pagina e riprova."


def _numero(valore: Decimal) -> str:
    """Con la virgola e senza decimali inutili: 2.0 → 2; 1.50 → 1,5."""
    if valore == valore.to_integral_value():
        return numero(valore.quantize(Decimal(1)))
    return numero(valore.normalize())


def _unita(quantita: Decimal, unita_base: UnitaBase) -> str:
    if unita_base is UnitaBase.PEZZO:
        return "pezzo" if quantita == 1 else "pezzi"
    return unita_base.value


def testo_quantita(quantita: Decimal, unita_base: UnitaBase, *, approssimata: bool = True) -> str:
    """La quantità stimata, arrotondata con `arrotonda_quantita` e con «≈»: «≈ 2 L», «≈ 1,5 kg»,
    «≈ 3 pezzi». Una quantità positiva non si mostra mai come «≈ 0». Senza «≈» se non
    `approssimata` (in `/magazzino` al livello 2, `approssimata_al_livello`): «2 L»."""
    arrotondata = arrotonda_quantita(quantita, unita_base)
    testo = f"{_numero(arrotondata)} {_unita(arrotondata, unita_base)}"
    return f"≈ {testo}" if approssimata else testo


def approssimata_al_livello(livello: int) -> bool:
    """La quantità in casa si mostra con «≈» sotto il livello 2 (ADR 0029)."""
    return livello < 2


def testo_livello(livello: int, confidenza: LivelloConfidenza) -> str:
    """Livello e confidenza della stima: «livello 2 · alta»."""
    return f"livello {livello} · {confidenza.value}"


_DATA_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def data_della_scadenza(testo: str) -> date | None:
    """La data scritta nel campo «Scade il» (`ui.date_input`, formato AAAA-MM-GG); `None` se il
    campo è vuoto (NiceGUI 4.0: un input svuotato vale `''`), cioè scadenza da togliere.
    `ValueError` se il testo non è una data valida in quel formato."""
    pulito = testo.strip()
    if not pulito:
        return None
    if not _DATA_ISO.fullmatch(pulito):
        raise ValueError("formato della data non valido")
    return date.fromisoformat(pulito)


def testo_esito_scadenza(esito: EsitoScadenza, ultimo_acquisto: date) -> str:
    """Il messaggio di un esito di `imposta_scadenza` diverso da `SALVATA`."""
    if esito is EsitoScadenza.PRIMA_DELL_ACQUISTO:
        return (
            f"La scadenza non può essere prima dell'ultimo acquisto ({ultimo_acquisto:%d/%m/%Y})."
        )
    if esito is EsitoScadenza.NON_A_SCADENZA:
        return "La scadenza si inserisce solo per i prodotti a scadenza."
    return "Questo prodotto non è più in magazzino: ricarica la pagina."


_TESTI_STATO = {
    StatoScorta.IN_CASA: "in casa",
    StatoScorta.PROBABILMENTE_FINITO: "probabilmente finito",
    StatoScorta.NON_STIMABILE: "consumo non ancora stimabile",
}


def testo_stato(stato: StatoScorta) -> str:
    return _TESTI_STATO[stato]


def testo_ultimo_acquisto(giorno: date) -> str:
    return f"ultimo acquisto: {giorno:%d/%m/%Y}"


# Prima ciò che è finito, poi ciò che è in casa, in fondo ciò che non si stima.
_POSTO_DELLO_STATO = {
    StatoScorta.PROBABILMENTE_FINITO: 0,
    StatoScorta.IN_CASA: 1,
    StatoScorta.NON_STIMABILE: 2,
}


def voci_in_ordine(
    voci: Iterable[VoceMagazzino], *, oggi: date
) -> list[tuple[VoceMagazzino, Scorta]]:
    """Le voci con la loro scorta di `oggi`, nell'ordine della pagina: prima «probabilmente
    finito», poi «in casa» per data di fine stimata, in fondo «consumo non ancora stimabile»; a
    parità per nome del gruppo (decisione 9 del 3/12), poi per id."""
    con_scorta = [(voce, scorta(voce.stima, voce.tipo_durata, oggi=oggi)) for voce in voci]

    def chiave(coppia: tuple[VoceMagazzino, Scorta]) -> tuple[int, date, str, uuid.UUID]:
        voce, adesso = coppia
        fine = adesso.fine_stimata if adesso.stato is StatoScorta.IN_CASA else None
        return (
            _POSTO_DELLO_STATO[adesso.stato],
            fine or date.min,
            voce.nome_gruppo.casefold(),
            voce.group_id,
        )

    return sorted(con_scorta, key=chiave)


def _compatto(testo: str) -> str:
    return "".join(testo.split()).casefold()


# Un formato scritto nel nome: un numero seguito da un'unità («350 g», «6x1,5 L», «6 pz»).
_FORMATO_NEL_NOME = re.compile(
    r"\d(?:[.,]\d+)?\s*(?:g|gr|kg|ml|cl|l|lt|pz|pezz[oi])\b", re.IGNORECASE
)


def testo_promemoria(ultimo: UltimoAcquisto) -> str:
    """Il prodotto comprato l'ultima volta, come promemoria in lista (user story 6): nome, marca
    tra parentesi, formato (unità in una forma sola) e pezzi, «l'ultima volta: Latte PS 1 L × 2».
    A peso variabile il peso, senza «×»: «l'ultima volta: Banane ≈ 0,8 kg» (decisione 6 del
    3/12)."""
    prodotto = ultimo.nome_prodotto
    if ultimo.marca:
        prodotto += f" ({ultimo.marca})"
    if ultimo.unita_di_vendita is UnitaDiVendita.PESO_VARIABILE:
        return f"l'ultima volta: {prodotto} {testo_quantita(ultimo.quantita, UnitaBase.KG)}"
    quantita, unita = ultimo.dimensione_originale_quantita, ultimo.dimensione_originale_unita
    if quantita is not None and unita is not None:
        formato = f"{_numero(quantita)} {_unita_del_formato(quantita, unita)}"
        # «Pesto 350 g»: il formato già nel nome non si ripete (rifiniture 09), nemmeno scritto
        # in un altro modo: «Acqua naturale 6x1,5 L», non «… 6x1,5 L 9 L» (rifiniture 12).
        nome = ultimo.nome_prodotto
        if _compatto(formato) not in _compatto(nome) and not _FORMATO_NEL_NOME.search(nome):
            prodotto += f" {formato}"
    return f"l'ultima volta: {prodotto} × {_numero(ultimo.quantita)}"


# Il formato salvato ha forme diverse: `l`, `g`, `ml` della regex della normalizzazione, `L` e
# `pezzo` dell'`unita_base` proposta dal modello, `UNITA_FORMATO` della revisione. Nel promemoria
# una forma sola: «1 L», «500 g», «6 pezzi» / «1 pezzo»; un'unità sconosciuta resta com'è.
_UNITA_LEGGIBILI = {
    "g": "g",
    "gr": "g",
    "kg": "kg",
    "ml": "ml",
    "cl": "cl",
    "l": "L",
    "lt": "L",
}
_UNITA_A_PEZZI = {"pezzo", "pezzi", "pz"}


def _unita_del_formato(quantita: Decimal, unita: str) -> str:
    chiave = unita.strip().casefold()
    if chiave in _UNITA_A_PEZZI:
        return _unita(quantita, UnitaBase.PEZZO)
    return _UNITA_LEGGIBILI.get(chiave, unita)


type Riga = tuple[VoceMagazzino, Scorta]


def in_esaurimento(adesso: Scorta, *, oggi: date) -> bool:
    """«In casa» ma con la fine stimata entro `GIORNI_IN_ESAURIMENTO` giorni da oggi."""
    return (
        adesso.stato is StatoScorta.IN_CASA
        and adesso.fine_stimata is not None
        and adesso.fine_stimata <= oggi + timedelta(days=GIORNI_IN_ESAURIMENTO)
    )


def sezioni(righe: Iterable[Riga], *, oggi: date) -> list[tuple[str, list[Riga]]]:
    """Le righe (già in ordine, `voci_in_ordine`) nelle tre sezioni della pagina, ordine interno
    invariato: «Probabilmente finito», «Finisce entro 7 giorni», «In casa» (anche «consumo non
    ancora stimabile»). Solo le sezioni con righe."""
    finite: list[Riga] = []
    in_esaurimento_: list[Riga] = []
    in_casa: list[Riga] = []
    for voce, adesso in righe:
        if adesso.stato is StatoScorta.PROBABILMENTE_FINITO:
            finite.append((voce, adesso))
        elif in_esaurimento(adesso, oggi=oggi):
            in_esaurimento_.append((voce, adesso))
        else:
            in_casa.append((voce, adesso))
    tutte = [
        (TESTO_FINITO, finite),
        (TESTO_IN_ESAURIMENTO, in_esaurimento_),
        (TESTO_IN_CASA, in_casa),
    ]
    return [(titolo, righe) for titolo, righe in tutte if righe]


def titolo_magazzino(righe: Iterable[Riga], *, oggi: date) -> str:
    """Il titolo della pagina dai dati: «3 probabilmente finiti, 2 in esaurimento»."""
    finite = in_esaurimento_ = 0
    for _, adesso in righe:
        if adesso.stato is StatoScorta.PROBABILMENTE_FINITO:
            finite += 1
        elif in_esaurimento(adesso, oggi=oggi):
            in_esaurimento_ += 1
    if not finite and not in_esaurimento_:
        return "Niente sta finendo"
    parti = []
    if finite:
        parti.append(f"{finite} probabilmente {'finito' if finite == 1 else 'finiti'}")
    if in_esaurimento_:
        parti.append(f"{in_esaurimento_} in esaurimento")
    return ", ".join(parti)


def testo_mostra_altre(nascoste: int) -> str:
    """«Mostra le altre 4 voci» in fondo a «In casa» (rifiniture 09: prima «Mostra tutti (14)»,
    che contava anche le righe già visibili)."""
    return "Mostra l'altra voce" if nascoste == 1 else f"Mostra le altre {nascoste} voci"


def testo_segnato_finito(nome_gruppo: str) -> str:
    return f"«{nome_gruppo}» segnato come finito."
