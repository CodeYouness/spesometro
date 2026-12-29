"""I cinque tool in sola lettura della chat (ADR 0031).

`StrumentiChat` riceve `user_id` dal codice (dalla sessione) e lo passa a ogni lettura: il
modello sceglie solo tool e argomenti, validati con Pydantic (nessun campo in più, quindi nessun
identificativo). Risultati di al più `RIGHE_MASSIME` righe, in JSON compatto; le fonti si
costruiscono dai risultati, mai dal testo del modello. Senza UI: lo usano la pagina `/chat` e
l'eval della chat.
"""

import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from spesometro_core.chat import (
    GIORNI_DEL_CONFRONTO,
    GIORNI_DI_DEFAULT_ACQUISTI,
    GRUPPI_DEL_CONFRONTO,
    NOTA_CATEGORIA,
    NOTA_CATEGORIA_SENZA_RICERCA,
    OFFERTE_DALLA_RICERCA,
    RIGHE_MASSIME,
    TOOL_PER_NOME,
    ArgomentiAcquisti,
    ArgomentiCercaNeiVolantini,
    ArgomentiConfrontaPrezzi,
    ArgomentiMagazzino,
    ArgomentiOfferteValide,
    ArgomentoNonValido,
    Fonte,
    FonteMagazzino,
    FonteOfferte,
    FonteScontrini,
    in_json,
    valida_argomenti,
)
from spesometro_core.enumerazioni import Catena, CondizioneOfferta, UnitaBase
from spesometro_core.lista import ORDINE_CATENE
from spesometro_core.provider.chat import DefinizioneTool, Incorporatore
from spesometro_core.provider.listino import costo_usd
from spesometro_core.verdetto import Etichetta, Misura, prezzi_da_confrontare
from sqlalchemy.exc import SQLAlchemyError

from spesometro_db.chat import (
    PrezzoPerCatena,
    acquisti,
    gruppi_cercati,
    magazzino_per_chat,
    offerte_simili,
    offerte_vicine,
)
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.verdetti import OffertaConVerdetto, da_giudicare, offerte_con_verdetto
from spesometro_db.volantini import OffertaLetta, offerte_per_id

log = logging.getLogger(__name__)

# --- Tool -------------------------------------------------------------------------------------


@dataclass(slots=True)
class EsitoTool:
    """Il risultato di una tool call per il modello, le fonti e il costo (embedding)."""

    testo: str
    fonti: list[Fonte] = field(default_factory=list)
    costo_usd: Decimal = Decimal(0)
    token: int = 0


def _indirizzo_web(url: str | None) -> str | None:
    """L'indirizzo scritto a mano nella testata, solo se è una pagina web."""
    return url if url is not None and url.startswith("https://") else None


def _offerta_in_json(o: OffertaLetta, verdetto: OffertaConVerdetto | None) -> dict[str, Any]:
    riga: dict[str, Any] = {
        "testo": o.testo_grezzo,
        "marca": o.marca,
        "catena": o.catena,
        "prezzo_confezione": o.prezzo_confezione,
        "prezzo_per_unita": o.prezzo_unitario,
        "unita": o.unita,
        "condizione": o.condizione,
        "quantita_minima": o.quantita_minima,
        "valida_dal": o.validita_da,
        "valida_al": o.validita_a,
        "pagina": o.pagina,
        "gruppo": o.nome_gruppo,
        "volantino_ufficiale": _indirizzo_web(o.url_origine),
    }
    if verdetto is not None and verdetto.verdetto is not None:
        riga["verdetto"] = verdetto.verdetto.etichetta.value
        if verdetto.piu_bassa_tra_le_catene:
            riga["piu_bassa_tra_le_catene"] = True
    return {k: v for k, v in riga.items() if v is not None}


CATENE_DEL_CONFRONTO = tuple(c for c in ORDINE_CATENE if c is not Catena.ALTRA)


def prezzo_nella_misura_del_pagato(o: OffertaLetta, unita_base: UnitaBase) -> Decimal | None:
    """Il prezzo dell'offerta confrontabile col pagato medio del gruppo (€/kg, €/L, € a pezzo),
    dalle regole del verdetto (ADR 0024). Un multipack su un gruppo al pezzo si confronta intero,
    mai diviso per i pezzi: qui non ha prezzo (lo si mostra, fuori dal più basso)."""
    for p in prezzi_da_confrontare(da_giudicare(o), unita_base):
        if p.misura.value == unita_base.value:
            return p.prezzo
        if p.misura is Misura.CONFEZIONE and o.confezione_quantita in (None, Decimal(1)):
            return p.prezzo
    return None


def motivo_fuori_dal_confronto(o: OffertaConVerdetto) -> str | None:
    """Perché un'offerta non entra nel «prezzo più basso noto»: multi-acquisto, carta non
    dichiarata o prezzo anomalo (abbinamento da controllare), come nella lista (ADR 0026)."""
    if o.offerta.condizione == CondizioneOfferta.MULTI_ACQUISTO.value:
        return "multi_acquisto: il prezzo vale solo comprandone più di uno"
    etichetta = None if o.verdetto is None else o.verdetto.etichetta
    if etichetta is Etichetta.SERVE_CARTA:
        return "serve la carta fedeltà della catena, che non risulta dichiarata"
    if etichetta is Etichetta.ANOMALO:
        return "prezzo anomalo rispetto al riferimento: abbinamento da controllare"
    return None


def confronto_del_gruppo(
    gruppo: str,
    unita_base: UnitaBase,
    pagati_per_catena: Sequence[PrezzoPerCatena],
    offerte: Sequence[OffertaConVerdetto],
) -> dict[str, Any]:
    """Un gruppo tra le catene: pagato medio dagli scontrini con l'ultimo acquisto, l'offerta
    più bassa usabile (o, se nessuna lo è, la prima col motivo), catene senza dati e il prezzo
    più basso noto con da dove viene."""
    pagati = {p.catena: p for p in pagati_per_catena}
    catene: list[dict[str, Any]] = []
    candidati: list[tuple[Decimal, str, dict[str, Any]]] = []
    for catena in ORDINE_CATENE:
        sue = [o for o in offerte if o.offerta.catena == catena.value]
        pagato = pagati.get(catena)
        if pagato is None and not sue:
            continue
        voce: dict[str, Any] = {"catena": catena.value}
        if pagato is not None:
            voce["pagato_in_media_per_unita"] = pagato.prezzo_medio_per_unita
            voce["scontrini"] = pagato.scontrini
            voce["ultimo_acquisto"] = pagato.ultimo
            da = {"da": "pagato_in_media", "ultimo_acquisto": pagato.ultimo}
            candidati.append((pagato.prezzo_medio_per_unita, catena.value, da))
        usabili = [
            (prezzo, o)
            for o in sue
            if motivo_fuori_dal_confronto(o) is None
            and (prezzo := prezzo_nella_misura_del_pagato(o.offerta, unita_base)) is not None
        ]
        if usabili:
            prezzo, migliore = min(usabili, key=lambda x: (x[0], str(x[1].offerta.id)))
            offerta = _offerta_in_json(migliore.offerta, migliore)
            offerta["prezzo_nella_unita_del_gruppo"] = prezzo
            if migliore.verdetto is not None and migliore.verdetto.scarto is not None:
                # In percento e col nome che lo dice: come frazione il modello la leggeva in euro.
                offerta["scarto_percentuale_dal_riferimento"] = (
                    migliore.verdetto.scarto * 100
                ).quantize(Decimal("0.1"))
            voce["offerta"] = offerta
            da = {"da": "offerta", "valida_al": migliore.offerta.validita_a}
            candidati.append((prezzo, catena.value, {k: v for k, v in da.items() if v}))
        elif sue:
            primo = min(sue, key=lambda o: (o.offerta.testo_grezzo, str(o.offerta.id)))
            offerta = _offerta_in_json(primo.offerta, primo)
            offerta["fuori_dal_prezzo_piu_basso"] = (
                motivo_fuori_dal_confronto(primo)
                or f"prezzo non confrontabile in {unita_base.value} (es. multipack)"
            )
            voce["offerta"] = offerta
        catene.append(voce)
    risultato: dict[str, Any] = {
        "gruppo": gruppo,
        "unita_base": unita_base.value,
        "per_catena": catene,
        "catene_senza_dati": [
            c.value for c in CATENE_DEL_CONFRONTO if c.value not in {v["catena"] for v in catene}
        ],
    }
    if not pagati_per_catena:
        risultato["nessun_acquisto_nell_ultimo_anno"] = True
    if candidati:
        prezzo, catena, da = min(candidati, key=lambda x: (x[0], x[1]))
        risultato["prezzo_piu_basso_noto"] = {"catena": catena, "prezzo_per_unita": prezzo, **da}
        pari = sorted({c for p, c, _ in candidati if p == prezzo} - {catena})
        if pari:
            risultato["prezzo_piu_basso_noto"]["pari_merito_con"] = pari
    return risultato


def _fonti_offerte(offerte: Sequence[OffertaLetta]) -> list[Fonte]:
    if not offerte:
        return [FonteOfferte(None)]
    return [
        FonteOfferte(Catena(o.catena), o.validita_a, () if o.pagina is None else (o.pagina,))
        for o in offerte
    ]


class StrumentiChat:
    """I cinque tool di un utente in un giorno. `incorporatore` serve alla ricerca nei
    volantini: senza, quel tool non è offerto. `righe_massime` per risultato: la chat ne tiene
    poche, il connettore MCP di più (ADR 0038)."""

    def __init__(
        self,
        session_factory: FabbricaSessioni,
        *,
        user_id: uuid.UUID,
        oggi: date,
        incorporatore: Incorporatore | None,
        righe_massime: int = RIGHE_MASSIME,
    ) -> None:
        self._session_factory = session_factory
        self._user_id = user_id
        self._oggi = oggi
        self._incorporatore = incorporatore
        self._righe_massime = righe_massime

    def definizioni(self) -> list[DefinizioneTool]:
        return [
            DefinizioneTool(t.nome, t.descrizione, t.schema())
            for t in TOOL_PER_NOME.values()
            if t.nome != "cerca_nei_volantini" or self._incorporatore is not None
        ]

    async def esegui(self, nome: str, argomenti: str) -> EsitoTool:
        """Esegue una tool call; argomenti non validi o tool sconosciuto → testo d'errore breve
        per il modello. Gli errori delle letture salgono a chi chiama."""
        try:
            match nome:
                case "acquisti":
                    return await self._acquisti(valida_argomenti(ArgomentiAcquisti, argomenti))
                case "offerte_valide":
                    return await self._offerte(valida_argomenti(ArgomentiOfferteValide, argomenti))
                case "magazzino":
                    return await self._magazzino(valida_argomenti(ArgomentiMagazzino, argomenti))
                case "confronta_prezzi":
                    return await self._confronta(
                        valida_argomenti(ArgomentiConfrontaPrezzi, argomenti)
                    )
                case "cerca_nei_volantini" if self._incorporatore is not None:
                    return await self._cerca(
                        valida_argomenti(ArgomentiCercaNeiVolantini, argomenti)
                    )
                case _:
                    return EsitoTool(in_json({"errore": f"tool sconosciuto: {nome}"}))
        except ArgomentoNonValido as errore:
            return EsitoTool(in_json({"errore": str(errore)}))

    async def _acquisti(self, arg: ArgomentiAcquisti) -> EsitoTool:
        a = arg.a or self._oggi
        da = arg.da or (a - timedelta(days=GIORNI_DI_DEFAULT_ACQUISTI))
        async with self._session_factory() as session:
            esito = await acquisti(
                session, user_id=self._user_id, testo=arg.testo, da=da, a=a, catena=arg.catena
            )
        gruppi = [
            {
                "gruppo": g.gruppo,
                "unita_base": g.unita_base.value,
                "spesa_totale_euro": g.spesa_totale,
                "quantita_totale": g.quantita_totale,
                "prezzo_medio_per_unita": g.prezzo_medio_per_unita,
                "prezzo_di_riferimento": {m.value: p for m, p in g.prezzi_di_riferimento.items()},
                "per_catena": [
                    {
                        "catena": c.catena.value,
                        "prezzo_medio_per_unita": c.prezzo_medio_per_unita,
                        "scontrini": c.scontrini,
                    }
                    for c in g.per_catena
                ],
                "scontrini": g.scontrini,
                "primo_acquisto": g.primo,
                "ultimo_acquisto": g.ultimo,
            }
            for g in esito.gruppi[: self._righe_massime]
        ]
        risultato: dict[str, Any] = {
            "periodo": {"da": da, "a": a},
            "catena": None if arg.catena is None else arg.catena.value,
            "scontrini": esito.scontrini,
            "gruppi": gruppi,
        }
        if esito.gruppi_trovati == 0:
            risultato["nota"] = f"nessun gruppo di prodotti trovato per «{arg.testo}»"
        elif not esito.gruppi:
            risultato["nota"] = "nessun acquisto di questi gruppi nel periodo"
        if len(esito.gruppi) > self._righe_massime:
            risultato["troncato"] = True
        return EsitoTool(in_json(risultato), [FonteScontrini(esito.scontrini, esito.dal, esito.al)])

    async def _offerte(self, arg: ArgomentiOfferteValide) -> EsitoTool:
        giorno = arg.giorno or self._oggi
        offerte = await offerte_con_verdetto(
            self._session_factory, user_id=self._user_id, oggi=giorno
        )
        scelte = [
            o
            for o in offerte
            if (arg.catena is None or o.offerta.catena == arg.catena.value)
            and (not arg.solo_miei_gruppi or o.offerta.group_id is not None)
            and (arg.categoria is None or o.offerta.categoria_gruppo == arg.categoria.value)
        ]
        testo_ignorato = False
        if arg.testo:
            async with self._session_factory() as session:
                simili = await offerte_simili(
                    session,
                    user_id=self._user_id,
                    testo=arg.testo,
                    ids=[o.offerta.id for o in scelte],
                )
            con_testo = [o for o in scelte if o.offerta.id in simili]
            # Categoria e testo insieme («frutta» + «frutta»): se il testo non trova niente nella
            # categoria, si danno tutte quelle della categoria invece di un elenco vuoto.
            if con_testo or arg.categoria is None:
                scelte = con_testo
            else:
                testo_ignorato = True
        scelte.sort(key=lambda o: (o.offerta.catena, o.offerta.testo_grezzo, str(o.offerta.id)))
        mostrate = scelte[: self._righe_massime]
        risultato: dict[str, Any] = {
            "giorno": giorno,
            "offerte": [_offerta_in_json(o.offerta, o) for o in mostrate],
        }
        if len(scelte) > self._righe_massime:
            risultato["troncato"] = True
            risultato["offerte_in_tutto"] = len(scelte)
        if arg.categoria is not None:
            risultato["nota"] = (
                NOTA_CATEGORIA if self._incorporatore else NOTA_CATEGORIA_SENZA_RICERCA
            )
        if testo_ignorato:
            risultato["testo_ignorato"] = (
                f"nessuna offerta della categoria contiene «{arg.testo}»: sono tutte quelle "
                "della categoria"
            )
        return EsitoTool(in_json(risultato), _fonti_offerte([o.offerta for o in mostrate]))

    async def _confronta(self, arg: ArgomentiConfrontaPrezzi) -> EsitoTool:
        async with self._session_factory() as session:
            esito = await acquisti(
                session,
                user_id=self._user_id,
                testo=arg.testo,
                da=self._oggi - timedelta(days=GIORNI_DEL_CONFRONTO),
                a=self._oggi,
            )
        offerte = await offerte_con_verdetto(
            self._session_factory, user_id=self._user_id, oggi=self._oggi
        )
        gruppi = esito.gruppi[:GRUPPI_DEL_CONFRONTO]
        # Gruppi trovati ma non comprati nell'ultimo anno: si mostrano lo stesso se hanno
        # offerte abbinate, senza pagato, nei posti rimasti.
        async with self._session_factory() as session:
            trovati = await gruppi_cercati(session, user_id=self._user_id, testo=arg.testo)
        comprati = {g.group_id for g in esito.gruppi}
        senza_acquisti: dict[uuid.UUID, list[OffertaConVerdetto]] = {}
        for o in offerte:
            gid = o.offerta.group_id
            if gid is not None and gid in trovati and gid not in comprati:
                senza_acquisti.setdefault(gid, []).append(o)
        da_mostrare = sorted(senza_acquisti, key=lambda gid: (trovati[gid], str(gid)))
        da_mostrare = da_mostrare[: GRUPPI_DEL_CONFRONTO - len(gruppi)]
        ids = {g.group_id for g in gruppi} | set(da_mostrare)
        abbinate = [o for o in offerte if o.offerta.group_id in ids]
        non_abbinate = [o.offerta for o in offerte if o.offerta.group_id is None]
        async with self._session_factory() as session:
            simili = await offerte_simili(
                session, user_id=self._user_id, testo=arg.testo, ids=[o.id for o in non_abbinate]
            )
        altre = sorted(
            (o for o in non_abbinate if o.id in simili),
            key=lambda o: (o.catena, o.testo_grezzo, str(o.id)),
        )[: self._righe_massime]
        risultato: dict[str, Any] = {
            "oggi": self._oggi,
            "periodo_scontrini": {"da": self._oggi - timedelta(days=GIORNI_DEL_CONFRONTO)},
            "gruppi": [
                confronto_del_gruppo(
                    g.gruppo,
                    g.unita_base,
                    g.per_catena,
                    [o for o in abbinate if o.offerta.group_id == g.group_id],
                )
                for g in gruppi
            ]
            + [
                confronto_del_gruppo(
                    trovati[gid],
                    UnitaBase(senza_acquisti[gid][0].offerta.unita_base_gruppo),
                    (),
                    senza_acquisti[gid],
                )
                for gid in da_mostrare
            ],
        }
        if altre:
            risultato["altre_offerte_simili_senza_verdetto"] = [
                _offerta_in_json(o, None) for o in altre
            ]
        if not gruppi:
            risultato["nota"] = (
                f"nessun acquisto di «{arg.testo}» nell'ultimo anno: nessun prezzo pagato da "
                "confrontare"
            )
        usate = [o.offerta for o in abbinate] + altre
        fonti: list[Fonte] = [FonteScontrini(esito.scontrini, esito.dal, esito.al)]
        if usate:
            fonti += _fonti_offerte(usate)
        return EsitoTool(in_json(risultato), fonti)

    async def _magazzino(self, arg: ArgomentiMagazzino) -> EsitoTool:
        async with self._session_factory() as session:
            voci = await magazzino_per_chat(
                session,
                user_id=self._user_id,
                oggi=self._oggi,
                solo_in_esaurimento=arg.solo_in_esaurimento,
                testo=arg.testo,
            )
        righe = [
            {
                k: v
                for k, v in {
                    "gruppo": v.gruppo,
                    "unita_base": v.unita_base.value,
                    "livello": v.livello,
                    "confidenza": v.livello_confidenza,
                    "quantita_stimata": v.quantita_stimata,
                    "giorni_alla_fine": v.giorni_alla_fine,
                    "probabilmente_finito": v.probabilmente_finito,
                    "scadenza": v.scadenza,
                }.items()
                if v is not None
            }
            for v in voci[: self._righe_massime]
        ]
        risultato: dict[str, Any] = {"oggi": self._oggi, "gruppi": righe}
        if len(voci) > self._righe_massime:
            risultato["troncato"] = True
        return EsitoTool(in_json(risultato), [FonteMagazzino(self._oggi)])

    async def _cerca(self, arg: ArgomentiCercaNeiVolantini) -> EsitoTool:
        assert self._incorporatore is not None
        incorporamento = await self._incorporatore.incorpora([arg.domanda])
        costo = costo_usd(incorporamento.modello, incorporamento.token, 0)
        try:
            return await self._offerte_vicine(
                arg, incorporamento.vettori[0], costo, incorporamento.token
            )
        except SQLAlchemyError:
            # L'embedding è già pagato: il costo resta anche se la lettura non riesce.
            log.warning("Chat: ricerca nei volantini non riuscita (lettura dal database)")
            return EsitoTool(
                in_json({"errore": "il tool cerca_nei_volantini non è riuscito a leggere i dati"}),
                costo_usd=costo,
                token=incorporamento.token,
            )

    async def _offerte_vicine(
        self, arg: ArgomentiCercaNeiVolantini, vettore: Sequence[float], costo: Decimal, token: int
    ) -> EsitoTool:
        async with self._session_factory() as session:
            vicine = await offerte_vicine(
                session,
                user_id=self._user_id,
                vettore=vettore,
                oggi=self._oggi,
                solo_valide=arg.solo_valide,
                limite=OFFERTE_DALLA_RICERCA,
                catena=arg.catena,
            )
        distanze = dict(vicine)
        lette = {
            o.id: o
            for o in await offerte_per_id(
                self._session_factory, user_id=self._user_id, ids=distanze
            )
        }
        verdetti = {
            v.offerta.id: v
            for v in await offerte_con_verdetto(
                self._session_factory, user_id=self._user_id, oggi=self._oggi
            )
            if v.offerta.id in distanze
        }
        ordinate = [lette[i] for i, _ in vicine if i in lette]
        risultato = {
            "offerte": [
                _offerta_in_json(o, verdetti.get(o.id)) | {"distanza": round(distanze[o.id], 4)}
                for o in ordinate
            ]
        }
        return EsitoTool(in_json(risultato), _fonti_offerte(ordinate), costo, token)
