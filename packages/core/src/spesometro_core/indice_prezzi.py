"""Indice dei prezzi personale (ADR 0043): di quanto sono cambiati i prezzi di ciò che si compra.

Stesso prodotto nella stessa catena, in due periodi di 8 settimane; le quantità sono quelle di
allora (Laspeyres), il prezzo di un periodo è la mediana delle righe senza sconto. Così un cambio
di marca, di negozio o di abitudini e una promozione non sembrano un cambio dei prezzi. Funzioni
pure: nessuna query e nessun orologio, le righe le legge il pacchetto del database.
"""

import uuid
from collections import defaultdict
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from spesometro_core.categorie import Categoria
from spesometro_core.enumerazioni import Catena, LivelloConfidenza

# `soglie_dati` dell'indice (SPEC §2.3, ADR 0043): tutte qui.
# Settimane intere: ogni giorno della settimana pesa uguale nei due periodi.
GIORNI_DEL_PERIODO = 56
GIORNI_IN_UN_ANNO = 364
# Fuori da questa banda il rapporto tra i due prezzi è un abbinamento da controllare.
RAPPORTO_MINIMO = Decimal("0.5")
RAPPORTO_MASSIMO = Decimal(2)
# Sotto, niente percentuale: solo i confronti uno per uno.
GRUPPI_MINIMI = 5
COPERTURA_MINIMA = Decimal("0.30")
GRUPPI_CONFIDENZA_MEDIA, COPERTURA_CONFIDENZA_MEDIA = 10, Decimal("0.40")
GRUPPI_CONFIDENZA_ALTA, COPERTURA_CONFIDENZA_ALTA = 15, Decimal("0.60")
# Confidenza bassa comunque: un gruppo che decide da solo, o troppi confronti da controllare.
PESO_MASSIMO_DI_UN_GRUPPO = Decimal("0.50")
QUOTA_MASSIMA_DA_CONTROLLARE = Decimal("0.10")
CATEGORIE_DI_STAGIONE = frozenset({Categoria.FRUTTA.value, Categoria.VERDURA.value})


@dataclass(frozen=True, slots=True)
class ProdottoComprato:
    """Il `Product` di una riga, col suo gruppo. A peso variabile il prezzo è al kg."""

    product_id: uuid.UUID
    nome: str
    a_peso: bool
    non_rivisto: bool  # abbinato al gruppo dalla macchina, mai confermato
    group_id: uuid.UUID
    nome_gruppo: str
    categoria: str | None


@dataclass(frozen=True, slots=True)
class RigaComprata:
    """Una riga di scontrino. `prezzo` è il totale di riga prima dello sconto. Senza `prodotto`
    (da abbinare o rifiutata) conta solo nella copertura."""

    giorno: date
    catena: Catena
    quantita: Decimal
    prezzo: Decimal
    sconto: Decimal
    prodotto: ProdottoComprato | None

    @property
    def senza_peso(self) -> bool:
        """Un prodotto a peso con quantità intera: lo scontrino non stampa il peso (ADR 0021
        punto 9), quindi il totale di riga non è un prezzo al kg."""
        return (
            self.prodotto is not None
            and self.prodotto.a_peso
            and self.quantita == self.quantita.to_integral_value()
        )


@dataclass(frozen=True, slots=True)
class Periodo:
    """Giorni dal primo all'ultimo, compresi."""

    dal: date
    al: date

    def __contains__(self, giorno: date) -> bool:
        return self.dal <= giorno <= self.al


@dataclass(frozen=True, slots=True)
class Confronto:
    """Un prodotto in una catena, con i prezzi (a pezzo o al kg) e la quantità di allora."""

    prodotto: ProdottoComprato
    catena: Catena
    quantita_allora: Decimal
    prezzo_allora: Decimal
    prezzo_adesso: Decimal
    spesa_allora: Decimal  # prima degli sconti: serve alla copertura

    @property
    def costo_allora(self) -> Decimal:
        return self.quantita_allora * self.prezzo_allora

    @property
    def costo_adesso(self) -> Decimal:
        return self.quantita_allora * self.prezzo_adesso

    @property
    def da_controllare(self) -> bool:
        rapporto = self.prezzo_adesso / self.prezzo_allora
        return not RAPPORTO_MINIMO <= rapporto <= RAPPORTO_MASSIMO


@dataclass(frozen=True, slots=True)
class Paniere:
    """Le stesse cose nelle stesse quantità, ai prezzi di allora e di adesso."""

    costo_allora: Decimal
    costo_adesso: Decimal

    @property
    def variazione(self) -> Decimal:
        return self.costo_adesso / self.costo_allora - 1

    @property
    def differenza(self) -> Decimal:
        return self.costo_adesso - self.costo_allora


def _paniere(confronti: Iterable[Confronto]) -> Paniere:
    elenco = list(confronti)
    return Paniere(
        sum((c.costo_allora for c in elenco), Decimal(0)),
        sum((c.costo_adesso for c in elenco), Decimal(0)),
    )


@dataclass(frozen=True, slots=True)
class GruppoConfrontato:
    group_id: uuid.UUID
    nome: str
    categoria: str | None
    confronti: tuple[Confronto, ...]
    paniere: Paniere

    @property
    def non_rivisto(self) -> bool:
        return any(c.prodotto.non_rivisto for c in self.confronti)


@dataclass(frozen=True, slots=True)
class Indice:
    """Il paniere di tutti i confronti, solo sopra le soglie, con quanto fidarsene."""

    paniere: Paniere
    livello_confidenza: LivelloConfidenza


@dataclass(frozen=True, slots=True)
class AndamentoPrezzi:
    allora: Periodo
    adesso: Periodo
    a_un_anno: bool
    gruppi: tuple[GruppoConfrontato, ...]  # dal rincaro più forte in euro al calo più forte
    da_controllare: tuple[Confronto, ...]
    copertura: Decimal  # quota della spesa di allora nei confronti, tra 0 e 1
    indice: Indice | None  # `None` sotto le soglie
    # Senza frutta e verdura: solo se il confronto non è nella stessa stagione.
    indice_senza_stagione: Indice | None


@dataclass(frozen=True, slots=True)
class StoricoCorto:
    """I due periodi si sovrapporrebbero: il confronto sarà possibile da `possibile_dal`."""

    primo_acquisto: date
    possibile_dal: date


def andamento_prezzi(
    righe: Iterable[RigaComprata], *, oggi: date
) -> AndamentoPrezzi | StoricoCorto | None:
    """L'andamento dei prezzi a `oggi`; `None` senza acquisti.

    Il termine di confronto sono le stesse 8 settimane di un anno fa se bastano per l'indice,
    altrimenti le prime 8 settimane di storico.
    """
    # I resi (prezzo ≤ 0) non sono acquisti (ADR 0022 punto 9).
    comprate = [r for r in righe if r.prezzo > 0 and r.giorno <= oggi]
    if not comprate:
        return None
    primo = min(r.giorno for r in comprate)
    adesso = _periodo_dal(oggi - timedelta(days=GIORNI_DEL_PERIODO - 1))
    iniziale = _periodo_dal(primo)
    if iniziale.al >= adesso.dal:
        return StoricoCorto(primo, primo + timedelta(days=2 * GIORNI_DEL_PERIODO - 1))
    un_anno_fa = _periodo_dal(adesso.dal - timedelta(days=GIORNI_IN_UN_ANNO))
    if un_anno_fa.al >= primo:
        annuale = _confronta(comprate, un_anno_fa, adesso, a_un_anno=True)
        if annuale.indice is not None:
            return annuale
    return _confronta(comprate, iniziale, adesso, a_un_anno=False)


def _periodo_dal(giorno: date) -> Periodo:
    return Periodo(giorno, giorno + timedelta(days=GIORNI_DEL_PERIODO - 1))


def _confronta(
    righe: Sequence[RigaComprata], allora: Periodo, adesso: Periodo, *, a_un_anno: bool
) -> AndamentoPrezzi:
    di_allora = [r for r in righe if r.giorno in allora]
    confronti = _confronti(di_allora, [r for r in righe if r.giorno in adesso])
    buoni = [c for c in confronti if not c.da_controllare]
    dubbi = [c for c in confronti if c.da_controllare]
    spesa_totale = sum((r.prezzo for r in di_allora), Decimal(0))
    gruppi = _gruppi(buoni)
    copertura = _copertura(buoni, spesa_totale)

    senza_stagione = None
    non_stagionali = [g for g in gruppi if g.categoria not in CATEGORIE_DI_STAGIONE]
    if not a_un_anno and len(non_stagionali) < len(gruppi):
        dubbi_non_stagionali = [
            c for c in dubbi if c.prodotto.categoria not in CATEGORIE_DI_STAGIONE
        ]
        restanti = [c for g in non_stagionali for c in g.confronti]
        senza_stagione = _indice(
            non_stagionali, _copertura(restanti, spesa_totale), dubbi_non_stagionali
        )

    return AndamentoPrezzi(
        allora=allora,
        adesso=adesso,
        a_un_anno=a_un_anno,
        gruppi=tuple(gruppi),
        da_controllare=tuple(sorted(dubbi, key=lambda c: c.prodotto.nome.casefold())),
        copertura=copertura,
        indice=_indice(gruppi, copertura, dubbi),
        indice_senza_stagione=senza_stagione,
    )


def _confronti(allora: Iterable[RigaComprata], adesso: Iterable[RigaComprata]) -> list[Confronto]:
    """I prodotti con un prezzo senza sconto in entrambi i periodi, nella stessa catena."""
    righe_allora, righe_adesso = _per_prodotto_e_catena(allora), _per_prodotto_e_catena(adesso)
    confronti = []
    for chiave, del_prodotto in righe_allora.items():
        prezzo_allora = _prezzo(del_prodotto)
        prezzo_adesso = _prezzo(righe_adesso.get(chiave, []))
        prodotto = del_prodotto[0].prodotto
        if prodotto is None or prezzo_allora is None or prezzo_adesso is None:
            continue
        confronti.append(
            Confronto(
                prodotto=prodotto,
                catena=del_prodotto[0].catena,
                quantita_allora=sum((r.quantita for r in del_prodotto), Decimal(0)),
                prezzo_allora=prezzo_allora,
                prezzo_adesso=prezzo_adesso,
                spesa_allora=sum((r.prezzo for r in del_prodotto), Decimal(0)),
            )
        )
    return confronti


def _per_prodotto_e_catena(righe: Iterable[RigaComprata]) -> dict[Hashable, list[RigaComprata]]:
    """Senza le righe da abbinare, quelle a peso senza il peso e `altra`, che mescola insegne
    diverse."""
    per_chiave: defaultdict[Hashable, list[RigaComprata]] = defaultdict(list)
    for r in righe:
        if r.prodotto is not None and not r.senza_peso and r.catena is not Catena.ALTRA:
            per_chiave[(r.prodotto.product_id, r.catena)].append(r)
    return per_chiave


def _prezzo(righe: Iterable[RigaComprata]) -> Decimal | None:
    """Mediana dei prezzi a pezzo o al kg; le righe scontate sono promozioni (ADR 0006)."""
    prezzi = [r.prezzo / r.quantita for r in righe if r.sconto <= 0]
    return median(prezzi) if prezzi else None


def _gruppi(confronti: Iterable[Confronto]) -> list[GruppoConfrontato]:
    per_gruppo: defaultdict[uuid.UUID, list[Confronto]] = defaultdict(list)
    for c in confronti:
        per_gruppo[c.prodotto.group_id].append(c)
    gruppi = [
        GruppoConfrontato(
            group_id=group_id,
            nome=del_gruppo[0].prodotto.nome_gruppo,
            categoria=del_gruppo[0].prodotto.categoria,
            confronti=tuple(
                sorted(del_gruppo, key=lambda c: (c.prodotto.nome.casefold(), c.catena.value))
            ),
            paniere=_paniere(del_gruppo),
        )
        for group_id, del_gruppo in per_gruppo.items()
    ]
    return sorted(gruppi, key=lambda g: (-g.paniere.differenza, g.nome.casefold()))


def _copertura(confronti: Iterable[Confronto], spesa_totale: Decimal) -> Decimal:
    if not spesa_totale:
        return Decimal(0)
    return sum((c.spesa_allora for c in confronti), Decimal(0)) / spesa_totale


def _indice(
    gruppi: Sequence[GruppoConfrontato], copertura: Decimal, da_controllare: Iterable[Confronto]
) -> Indice | None:
    if len(gruppi) < GRUPPI_MINIMI or copertura < COPERTURA_MINIMA:
        return None
    paniere = _paniere(c for g in gruppi for c in g.confronti)
    return Indice(paniere, _confidenza(gruppi, paniere, copertura, da_controllare))


def _confidenza(
    gruppi: Sequence[GruppoConfrontato],
    paniere: Paniere,
    copertura: Decimal,
    da_controllare: Iterable[Confronto],
) -> LivelloConfidenza:
    peso_massimo = max(g.paniere.costo_allora for g in gruppi) / paniere.costo_allora
    spesa_dubbia = sum((c.spesa_allora for c in da_controllare), Decimal(0))
    spesa_confrontata = sum((c.spesa_allora for g in gruppi for c in g.confronti), Decimal(0))
    quota_dubbia = spesa_dubbia / (spesa_confrontata + spesa_dubbia)
    if peso_massimo > PESO_MASSIMO_DI_UN_GRUPPO or quota_dubbia > QUOTA_MASSIMA_DA_CONTROLLARE:
        return LivelloConfidenza.BASSA
    if len(gruppi) >= GRUPPI_CONFIDENZA_ALTA and copertura >= COPERTURA_CONFIDENZA_ALTA:
        return LivelloConfidenza.ALTA
    if len(gruppi) >= GRUPPI_CONFIDENZA_MEDIA and copertura >= COPERTURA_CONFIDENZA_MEDIA:
        return LivelloConfidenza.MEDIA
    return LivelloConfidenza.BASSA
