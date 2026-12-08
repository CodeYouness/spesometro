"""I quattro tool in sola lettura della chat (ADR 0031).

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
    GIORNI_DI_DEFAULT_ACQUISTI,
    NOTA_CATEGORIA,
    OFFERTE_DALLA_RICERCA,
    RIGHE_MASSIME,
    TOOL_PER_NOME,
    ArgomentiAcquisti,
    ArgomentiCercaNeiVolantini,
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
from spesometro_core.enumerazioni import Catena
from spesometro_core.provider.chat import DefinizioneTool, Incorporatore
from spesometro_core.provider.listino import costo_usd
from sqlalchemy.exc import SQLAlchemyError

from spesometro_db.chat import acquisti, magazzino_per_chat, offerte_simili, offerte_vicine
from spesometro_db.coda import FabbricaSessioni
from spesometro_db.verdetti import OffertaConVerdetto, offerte_con_verdetto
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
    }
    if verdetto is not None and verdetto.verdetto is not None:
        riga["verdetto"] = verdetto.verdetto.etichetta.value
        if verdetto.piu_bassa_tra_le_catene:
            riga["piu_bassa_tra_le_catene"] = True
    return {k: v for k, v in riga.items() if v is not None}


def _fonti_offerte(offerte: Sequence[OffertaLetta]) -> list[Fonte]:
    if not offerte:
        return [FonteOfferte(None)]
    return [
        FonteOfferte(Catena(o.catena), o.validita_a, () if o.pagina is None else (o.pagina,))
        for o in offerte
    ]


class StrumentiChat:
    """I quattro tool di un utente in un giorno. `incorporatore` serve alla ricerca nei
    volantini: senza, quel tool non è offerto."""

    def __init__(
        self,
        session_factory: FabbricaSessioni,
        *,
        user_id: uuid.UUID,
        oggi: date,
        incorporatore: Incorporatore | None,
    ) -> None:
        self._session_factory = session_factory
        self._user_id = user_id
        self._oggi = oggi
        self._incorporatore = incorporatore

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
            for g in esito.gruppi[:RIGHE_MASSIME]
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
        if len(esito.gruppi) > RIGHE_MASSIME:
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
        if arg.testo:
            async with self._session_factory() as session:
                simili = await offerte_simili(
                    session,
                    user_id=self._user_id,
                    testo=arg.testo,
                    ids=[o.offerta.id for o in scelte],
                )
            scelte = [o for o in scelte if o.offerta.id in simili]
        scelte.sort(key=lambda o: (o.offerta.catena, o.offerta.testo_grezzo, str(o.offerta.id)))
        mostrate = scelte[:RIGHE_MASSIME]
        risultato: dict[str, Any] = {
            "giorno": giorno,
            "offerte": [_offerta_in_json(o.offerta, o) for o in mostrate],
        }
        if len(scelte) > RIGHE_MASSIME:
            risultato["troncato"] = True
            risultato["offerte_in_tutto"] = len(scelte)
        if arg.categoria is not None:
            risultato["nota"] = NOTA_CATEGORIA
        return EsitoTool(in_json(risultato), _fonti_offerte([o.offerta for o in mostrate]))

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
            for v in voci[:RIGHE_MASSIME]
        ]
        risultato: dict[str, Any] = {"oggi": self._oggi, "gruppi": righe}
        if len(voci) > RIGHE_MASSIME:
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
                valide_il=self._oggi if arg.solo_valide else None,
                limite=OFFERTE_DALLA_RICERCA,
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
