# 0038 — Connettore MCP: l'assistente dell'utente legge Spesometro

**Contesto:** chi fa la spesa usa già un assistente. Con un server MCP chiede lì, e il modello lo paga il suo account. Youness ha scelto (25/12) l'ingresso dentro Claude e ChatGPT, cominciando da una versione privata per pochi invitati. Supera la premessa di ADR 0008 e SPEC §7 («nessun client presenta token all'API»); il login resta quello.
**Decisione:** server MCP nello stesso processo su `/mcp` (SDK `mcp` 2.4.1, HTTP senza stato, risposte JSON), acceso solo se c'è `MCP_INDIRIZZO`: senza, tutti i suoi percorsi danno 404, ed è anche l'interruttore. OAuth 2.1 scritto nel progetto sopra il login esistente: registrazione dinamica, soli client pubblici, PKCE, consenso su `/collega`. Token opachi `tipo.collegamento.generazione.mac`, senza JWKS: il mac usa una chiave derivata da `NICEGUI_STORAGE_SECRET` e un sale della riga, nel database non c'è nessun token. Accesso 1 ora, rinnovo 60 giorni con rotazione. Sei strumenti: cinque letture (quattro della chat, ADR 0031, più la lista approvata) e `registra_scontrino`, che crea una bozza da confermare nell'app. Migrazione 0009, solo tabelle nuove.

**Minacce considerate:**

| Minaccia | Difesa |
|---|---|
| Un client finto si registra per rubare il codice | Redirect ammessi solo verso Claude, ChatGPT e il computer dell'utente, controllati alla registrazione e di nuovo al consenso; PKCE S256 |
| L'utente autorizza un collegamento iniziato da altri | `/collega` dice l'account, il nome dichiarato, dove si torna e «solo se hai iniziato tu»; avviso in più per i ritorni locali; niente frame; richiesta monouso di 10 minuti |
| Token rubato | Accesso di 1 ora; un rinnovo vecchio ripresentato dopo 60 secondi elimina il collegamento (nei primi 60 vale ancora la generazione prima, per le chiamate già partite); «Scollega» ha effetto subito |
| Copia del database o del solo segreto | Per falsificare un token servono tutti e due |
| Token usato altrove, DNS rebinding | Token legati a `<MCP_INDIRIZZO>/mcp`; Host e Origin controllati |
| Un utente legge i dati di un altro | `user_id` solo dal token, mai dagli argomenti; campi in più respinti; test per strumento con due utenti |
| Istruzioni nascoste in un volantino o in uno scontrino | Nessuno strumento conferma, cancella o compra; la bozza la conferma la persona |
| Memoria o spazio riempiti senza login | Corpo fino a 256 KB, indirizzi di ritorno fino a 512 caratteri, `state` fino a 2.048, 5 richieste di consenso aperte per client e 500 in tutto, 30 registrazioni l'ora |
| Abuso e costi | 60 chiamate al minuto per utente, 100 righe per risultato, guardrail dei caricamenti; nessuno strumento chiama un modello. L'abbinamento delle righe parte alla conferma, come per ogni scontrino |
| Credenziali demo condivise | L'account demo non si collega |

**Conseguenze:** richieste di consenso e codici sono in memoria: un deploy durante un collegamento lo fa ricominciare, i collegamenti fatti restano. Cambiare `NICEGUI_STORAGE_SECRET` o `MCP_INDIRIZZO` scollega tutti. I dati letti dall'assistente arrivano al suo fornitore, scelto dall'utente: è scritto nel consenso e in `/privacy`. La qualità di `registra_scontrino` dipende dal modello dell'utente, che non misuriamo: per questo resta una bozza e la somma si controlla nel codice. Fuori da questa versione: ricerca per significato (l'embedding lo pagheremmo noi), modifica della lista, registrazione aperta, invio alle directory. ChatGPT non è stato provato. Resta possibile, a chi registra molti client, riempire le 500 richieste e far ricominciare un collegamento in corso: nessun dato è esposto.

**Precisazione del 29/12 (S5-16):** un conto bloccato (`app_user.bloccato_il`) non crea, non usa e non rinnova collegamenti, da subito: la condizione sta nelle query, senza memoria. Un collegamento dura al massimo 180 giorni dal consenso anche se rinnovato; un consenso nuovo riparte da zero, e `/collegamenti` lo dice. Le registrazioni ammesse sono 5 l'ora per indirizzo e 300 l'ora in tutto, al posto delle 30 di prima; l'indirizzo è `X-Real-IP` (ADR 0042), e se manca o non è un indirizzo pubblico il limite per indirizzo non si applica (resta quello comune). L'indirizzo di ritorno si ricontrolla con l'elenco degli ammessi anche a ogni `/authorize`.

**Precisazione del 30/12 (S5-16):** il comando `blocca` cancella i collegamenti del conto: dopo `sblocca` vanno rifatti (ADR 0046).
