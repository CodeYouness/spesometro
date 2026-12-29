# 0042 — La sessione regge ai deploy: archivio su Postgres

**Contesto:** `app.storage.user` di NiceGUI sta su file nel container, che Railway ricrea a ogni deploy e a ogni cambio di variabile: uscivano tutti gli utenti. Il cookie con l'id di sessione, invece, resta valido.
**Decisione:** `app.storage.user` resta la sessione in uso (ADR 0008); accanto, la tabella `sessione_accesso` (migrazione 0010) tiene le sessioni aperte: impronta SHA-256 dell'id, utente, email, istante del login. Si scrive al login, si cancella con «Esci» o alla scadenza e si legge solo quando lo storage è vuoto e il browser ha già un cookie. Scartati: il volume Railway (ferma l'app a ogni deploy) e il cookie con dentro l'utente (dopo «Esci» una copia varrebbe ancora).
**Conseguenze:**
- La sessione dura 30 giorni dal login: il ripristino non la allunga. Il cookie, che scadeva 14 giorni dopo la prima visita anche usando l'app, ora si rinnova a ogni pagina, dura 30 giorni e viaggia solo su HTTPS (in locale, su `http://localhost`, Safari può rifiutarlo).
- Database giù: non si entra (il login ne aveva già bisogno per la lista degli ammessi) e «Esci» chiede di riprovare, perché una riga rimasta riaprirebbe la sessione. Senza la migrazione 0010 nessuno entra: va applicata prima del merge.
- Un deploy non chiude più le sessioni, neanche dopo un cambio di password. Per chiudere quelle di un utente si cancellano le sue righe di `sessione_accesso` e si fa un nuovo deploy.
- Le sessioni aperte prima di questa versione non hanno una riga: il primo deploy fa uscire tutti un'ultima volta.
- Chi sta usando l'app durante un deploy vede la pagina ricaricarsi: quello che non aveva ancora salvato si perde.
