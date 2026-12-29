"""Bloccare, sbloccare ed eliminare un conto (S5-16, ADR 0046; procedura in `docs/conti.md`).

Uso, dal Mac con le variabili di Railway:

    uv run python -m spesometro_web.conto blocca|sblocca|elimina <uuid>
    uv run python -m spesometro_web.conto elimina <uuid> --conferma <email>

`elimina` senza `--conferma` stampa solo ciò che verrebbe cancellato. La configurazione si legge
dall'ambiente e non da `Impostazioni`, che nasconde l'account del catalogo quando è spento e
pretende le chiavi dei modelli.
"""

import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from spesometro_db import create_engine, create_session_factory
from spesometro_db.coda import DURATA_LEASE, FabbricaSessioni
from spesometro_db.eliminazione import (
    DatiDelConto,
    blocca,
    cancella_checkpoint_orfani,
    cancella_conto,
    conta_checkpoint_orfani,
    dati_del_conto,
    lavori_in_corso,
    sblocca,
    stato_del_conto,
)
from sqlalchemy.exc import SQLAlchemyError

from spesometro_web.orologio import Orologio, orologio_utc
from spesometro_web.storage import (
    BUCKET,
    BUCKET_VOLANTINI,
    ClienteSupabaseStorage,
    ErroreStorage,
    Storage,
    conta_oggetti,
    svuota,
)
from spesometro_web.supabase_auth import AmministrazioneAuth, ErroreAuth, UtenteAuth

VARIABILE_PROPRIETARIO = "OWNER_USER_ID"
VARIABILI_PROTETTE = (VARIABILE_PROPRIETARIO, "DEMO_USER_ID", "CATALOGO_USER_ID")
# Un minuto di memoria del ricontrollo, un minuto fra due giri di una scheda aperta, e margine:
# prima, una scheda del conto può ancora scrivere (ADR 0042).
ATTESA_DOPO_IL_BLOCCO = timedelta(minutes=3)
PASSO_ATTESA_S = 5.0
# Un `Job` interrotto si libera allo scadere del lease.
ATTESA_MASSIMA_LAVORI = DURATA_LEASE + timedelta(minutes=1)
ITALIA = ZoneInfo("Europe/Rome")
RILANCIA = "Rilancia lo stesso comando; se dice che l'utente non c'è più, con l'UUID come conferma."

type Aspetta = Callable[[float], Awaitable[None]]


class Auth(Protocol):
    async def leggi(self, user_id: uuid.UUID) -> UtenteAuth | None: ...

    async def elimina(self, user_id: uuid.UUID) -> None: ...


class ContoProtetto(Exception):
    """La demo, il catalogo o il proprietario: non si eliminano."""


class LavoriAncoraInCorso(Exception):
    """I lavori del conto non sono finiti in tempo: nulla è stato cancellato, si rilancia."""


@dataclass(frozen=True, slots=True)
class Esito:
    """Cosa si è tolto e cosa si è riletto alla fine (`resta`: vuoto se è andato tutto bene)."""

    file: int
    resta: DatiDelConto
    file_rimasti: int
    # Senza più la lista non si sa di chi fossero: a pulizia riuscita non ce n'è di nessuno.
    checkpoint_orfani: int
    utente_rimasto: bool

    @property
    def completa(self) -> bool:
        return self.resta.vuoto and not (
            self.file_rimasti or self.checkpoint_orfani or self.utente_rimasto
        )


async def elimina_conto(
    user_id: uuid.UUID,
    *,
    storage: Storage,
    storage_volantini: Storage,
    auth: Auth,
    session_factory: FabbricaSessioni,
    protetti: Collection[uuid.UUID],
    orologio: Orologio = orologio_utc,
    aspetta: Aspetta = asyncio.sleep,
) -> Esito:
    """Elimina il conto e tutto ciò che ha lasciato. Chi chiama ha già la conferma.

    La riga `app_user` è l'ultima a sparire e porta lo stato: un errore a un passo qualunque sale
    com'è, e rilanciare completa il lavoro. Le schede ancora aperte le chiude chi chiama, prima.
    """
    if user_id in protetti:
        raise ContoProtetto
    await blocca(session_factory, user_id, adesso=orologio(), per_eliminare=True)
    await _aspetta_i_lavori(session_factory, user_id, aspetta)
    prefisso = f"{user_id}/"
    depositi = (storage, storage_volantini)
    file = sum([await svuota(d, prefisso) for d in depositi])
    await auth.elimina(user_id)
    await cancella_conto(session_factory, user_id)
    # Ciò che è arrivato mentre il conto spariva: un caricamento a metà, un grafo che finiva.
    file += sum([await svuota(d, prefisso) for d in depositi])
    await cancella_checkpoint_orfani(session_factory)
    return Esito(
        file=file,
        resta=await dati_del_conto(session_factory, user_id),
        file_rimasti=sum([await conta_oggetti(d, prefisso) for d in depositi]),
        checkpoint_orfani=await conta_checkpoint_orfani(session_factory),
        utente_rimasto=await auth.leggi(user_id) is not None,
    )


async def _aspetta_i_lavori(
    session_factory: FabbricaSessioni, user_id: uuid.UUID, aspetta: Aspetta
) -> None:
    """Un lavoro in corso ricaricherebbe file dopo la cancellazione."""
    for _ in range(int(ATTESA_MASSIMA_LAVORI.total_seconds() / PASSO_ATTESA_S)):
        if not await lavori_in_corso(session_factory, user_id):
            return
        await aspetta(PASSO_ATTESA_S)
    if await lavori_in_corso(session_factory, user_id):
        raise LavoriAncoraInCorso


class Rifiuto(Exception):
    """Il comando non si può eseguire: il messaggio è per chi lo ha lanciato."""


def conti_protetti(ambiente: Mapping[str, str]) -> frozenset[uuid.UUID]:
    """Demo, catalogo e proprietario. Senza `OWNER_USER_ID` si rifiuta: la protezione non può
    mancare in silenzio."""
    protetti = set()
    for variabile in VARIABILI_PROTETTE:
        valore = ambiente.get(variabile, "").strip()
        if not valore and variabile == VARIABILE_PROPRIETARIO:
            raise Rifiuto(f"manca {variabile}: senza, il tuo conto non sarebbe protetto.")
        if valore:
            try:
                protetti.add(uuid.UUID(valore))
            except ValueError:
                raise Rifiuto(f"{variabile} non è un UUID valido.") from None
    return frozenset(protetti)


def _in_italia(istante: datetime) -> str:
    return istante.astimezone(ITALIA).strftime("%d/%m/%Y alle %H:%M")


@dataclass(frozen=True, slots=True)
class Comando:
    """I tre comandi, con le dipendenze iniettate. Restituiscono il testo da stampare."""

    session_factory: FabbricaSessioni
    storage: Storage
    storage_volantini: Storage
    auth: Auth
    ambiente: Mapping[str, str]
    orologio: Orologio = orologio_utc
    aspetta: Aspetta = asyncio.sleep

    async def blocca(self, user_id: uuid.UUID) -> str:
        if not await blocca(self.session_factory, user_id, adesso=self.orologio()):
            raise Rifiuto(f"il conto {user_id} non esiste.")
        return (
            f"Conto {user_id} bloccato. Gli assistenti collegati si fermano subito, le pagine "
            "entro un minuto, le schede aperte entro due. Si riapre con sblocca, ma i "
            "caricamenti che erano in coda andranno rifatti."
        )

    async def sblocca(self, user_id: uuid.UUID) -> str:
        if not await sblocca(self.session_factory, user_id):
            raise Rifiuto(f"il conto {user_id} non esiste, non è bloccato o è già in eliminazione.")
        return (
            f"Conto {user_id} sbloccato. La persona deve rientrare dal login e ricollegare gli "
            "assistenti. I caricamenti che erano in coda vanno rifatti; pagine di volantino e "
            "abbinamenti si riprovano dall'app."
        )

    async def elimina(self, user_id: uuid.UUID, conferma: str | None) -> str:
        if conferma is None:
            return await self._riepilogo(user_id)
        protetti = conti_protetti(self.ambiente)
        if user_id in protetti:
            raise Rifiuto(f"{user_id} è la demo, il catalogo o il tuo conto: non si elimina.")
        stato = await stato_del_conto(self.session_factory, user_id)
        if stato is not None and stato.eliminazione_chiesta_il is None:
            await self._controlla_conferma(user_id, conferma)
            if stato.bloccato_il is None:
                await blocca(self.session_factory, user_id, adesso=self.orologio())
                pronto = self.orologio() + ATTESA_DOPO_IL_BLOCCO
                return (
                    f"Conto {user_id} bloccato, niente ancora cancellato. Rilancia lo stesso "
                    f"comando dopo il {_in_italia(pronto)}. Per fermarsi qui: sblocca."
                    f"{self._avviso_protetti()}"
                )
            pronto = stato.bloccato_il + ATTESA_DOPO_IL_BLOCCO
            if self.orologio() < pronto:
                raise Rifiuto(
                    "il blocco è troppo recente, una scheda aperta può ancora scrivere: "
                    f"rilancia dopo il {_in_italia(pronto)}."
                )
        elif stato is None:
            # Un'eliminazione interrotta dopo la riga lascia solo file: la conferma è l'UUID.
            await self._controlla_conferma(user_id, conferma)
        esito = await elimina_conto(
            user_id,
            storage=self.storage,
            storage_volantini=self.storage_volantini,
            auth=self.auth,
            session_factory=self.session_factory,
            protetti=protetti,
            orologio=self.orologio,
            aspetta=self.aspetta,
        )
        if not esito.completa:
            raise Rifiuto(
                f"resta ancora qualcosa (righe: {_conteggi(esito.resta)}; file: "
                f"{esito.file_rimasti}; checkpoint: {esito.checkpoint_orfani}; utente in "
                f"Supabase Auth: {'sì' if esito.utente_rimasto else 'no'}). {RILANCIA}"
            )
        return (
            f"Conto {user_id} eliminato: nessuna riga, nessun checkpoint, nessun file "
            f"({esito.file} tolti), nessun utente in Supabase Auth.\n{self._cosa_resta()}"
        )

    async def _controlla_conferma(self, user_id: uuid.UUID, conferma: str) -> None:
        utente = await self.auth.leggi(user_id)
        attesa = str(user_id) if utente is None else utente.email
        if conferma.strip().casefold() != attesa.casefold():
            if utente is None:
                raise Rifiuto(
                    "in Supabase Auth non c'è (o non c'è più) un utente per questo conto, quindi "
                    "la conferma è il suo UUID al posto dell'email. Se un'eliminazione si è "
                    f"interrotta, per finirla rilancia con --conferma {user_id}"
                )
            raise Rifiuto("la conferma non è l'email del conto: nessuna modifica.")

    async def _riepilogo(self, user_id: uuid.UUID) -> str:
        stato = await stato_del_conto(self.session_factory, user_id)
        dati = await dati_del_conto(self.session_factory, user_id)
        utente = await self.auth.leggi(user_id)
        prefisso = f"{user_id}/"
        ultimo = dati.ultimo_scontrino
        if stato is None:
            riga_stato = "non esiste nel database"
        elif stato.eliminazione_chiesta_il is not None:
            riga_stato = f"eliminazione cominciata il {_in_italia(stato.eliminazione_chiesta_il)}"
        elif stato.bloccato_il is not None:
            riga_stato = f"bloccato il {_in_italia(stato.bloccato_il)}"
        else:
            riga_stato = "attivo"
        return "\n".join(
            [
                f"Conto {user_id}: {riga_stato}.",
                f"Email: {'nessun utente in Supabase Auth' if utente is None else utente.email}",
                f"Ultimo accesso: {(utente and utente.ultimo_accesso) or 'mai'}",
                f"Scontrini: {dati.righe.get('receipt', 0)}, "
                f"ultimo del {'—' if ultimo is None else ultimo.strftime('%d/%m/%Y')}",
                f"Righe da cancellare: {_conteggi(dati)}",
                f"File: {await conta_oggetti(self.storage, prefisso)} di scontrini, "
                f"{await conta_oggetti(self.storage_volantini, prefisso)} di volantini",
                "Nessuna modifica. Per eliminare: prima un run riuscito del workflow Backup, poi "
                f"--conferma {'<uuid del conto>' if utente is None else '<email del conto>'}"
                + self._avviso_protetti(),
            ]
        )

    def _avviso_protetti(self) -> str:
        assenti = [v for v in VARIABILI_PROTETTE if not self.ambiente.get(v, "").strip()]
        if not assenti:
            return ""
        return f"\nAttenzione: {', '.join(assenti)} non impostata, quel conto non è protetto."

    def _cosa_resta(self) -> str:
        nascosti = all(
            self.ambiente.get(f"LANGSMITH_HIDE_{lato}", "").strip().lower() == "true"
            for lato in ("INPUTS", "OUTPUTS")
        )
        tracce = "tracce LangSmith senza contenuti" if nascosti else "tracce tecniche LangSmith"
        return (
            f"Resta: backup cifrati (30 giorni), {tracce} (14 giorni), registri tecnici ed "
            "eventuali backup propri di Supabase e registri di Railway fino alla loro scadenza, "
            "il file di sessione nel container fino al prossimo deploy, ciò che è già stato "
            "inviato ai fornitori dei modelli, le offerte di volantini pubblici già copiate ad "
            "altri conti."
        )


def _conteggi(dati: DatiDelConto) -> str:
    voci = [f"{nome} {quante}" for nome, quante in dati.righe.items()]
    if dati.checkpoint:
        voci.append(f"checkpoint {dati.checkpoint}")
    return ", ".join(voci) or "nessuna"


async def _esegui(azione: str, user_id: uuid.UUID, conferma: str | None) -> str:
    ambiente = os.environ
    mancanti = [
        n for n in ("DATABASE_URL", "SUPABASE_URL", "SUPABASE_SECRET_KEY") if not ambiente.get(n)
    ]
    if mancanti:
        raise Rifiuto(f"mancano {', '.join(mancanti)}: usa `railway run`.")
    url, chiave = ambiente["SUPABASE_URL"], ambiente["SUPABASE_SECRET_KEY"]
    engine = create_engine(pool_size=1)
    try:
        comando = Comando(
            session_factory=create_session_factory(engine),
            storage=ClienteSupabaseStorage(url, chiave, bucket=BUCKET),
            storage_volantini=ClienteSupabaseStorage(url, chiave, bucket=BUCKET_VOLANTINI),
            auth=AmministrazioneAuth(url, chiave),
            ambiente=ambiente,
        )
        if azione == "elimina":
            return await comando.elimina(user_id, conferma)
        return await (comando.blocca if azione == "blocca" else comando.sblocca)(user_id)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="spesometro_web.conto", description="Blocca, sblocca o elimina un conto."
    )
    azioni = parser.add_subparsers(dest="azione", required=True)
    for nome in ("blocca", "sblocca", "elimina"):
        azione = azioni.add_parser(nome)
        azione.add_argument("user_id", type=uuid.UUID, help="UUID del conto")
    azione.add_argument(
        "--conferma", metavar="EMAIL", help="l'email del conto; senza, stampa solo il riepilogo"
    )
    args = parser.parse_args(argv)
    try:
        print(asyncio.run(_esegui(args.azione, args.user_id, getattr(args, "conferma", None))))
    except Rifiuto as rifiuto:
        print(f"Errore: {rifiuto}", file=sys.stderr)
        return 2
    except LavoriAncoraInCorso:
        print(
            "Errore: un lavoro del conto è ancora in corso. Niente cancellato: rilancia tra "
            "qualche minuto.",
            file=sys.stderr,
        )
        return 1
    except (ErroreStorage, ErroreAuth, SQLAlchemyError, OSError) as errore:
        # Dei nostri errori il messaggio, che non ha segreti; degli altri solo il tipo.
        nostro = isinstance(errore, (ErroreStorage, ErroreAuth))
        print(
            f"Errore: {type(errore).__name__}{f' ({errore})' if nostro else ''}. "
            f"Se l'eliminazione era cominciata: {RILANCIA}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
