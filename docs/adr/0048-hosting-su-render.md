# 0048 — Hosting su Render, piano gratuito, al posto di Railway

**Stato:** vale dal giorno del passaggio, quando si unisce la PR. Sostituisce l'ADR 0013 e la parte Railway dell'ADR 0034. Il codice che serve è già in produzione con l'ADR 0047.
**Contesto:** Railway costa 6,10 $ al mese con l'IVA e Youness vuole togliere il costo fisso (31/12). Database, accessi e file stanno su Supabase, quindi si sposta solo il processo.
**Decisione:** servizio web gratuito di Render a Francoforte, descritto in `render.yaml`, con lo stesso Dockerfile. Lo tiene sveglio UptimeRobot, che chiama già `/health` ogni 5 minuti. Un mese intero sono al più 744 ore sulle 750 gratuite: nessun altro servizio gratuito sempre acceso nello stesso workspace. Nessuna carta collegata: oltre i limiti il servizio si ferma, non si paga. Il passaggio si fa in una sera sul database vero, con Railway spento, senza un secondo progetto Supabase: sostituisce la prova separata prevista dall'ADR 0047.

**Passaggio:**
1. Prima: un run riuscito del workflow `Backup`; TTL del CNAME a 5 minuti; nessuna estrazione in corso.
2. Si spegne il deploy automatico di Railway, poi il servizio. Da qui il sito è fermo. **Mai due copie sullo stesso database:** all'avvio ognuna rimette in coda i `Job` dell'altra.
3. Si crea il servizio su Render da `main` con `render.yaml`. Le variabili le incolla Youness da Railway: `NICEGUI_STORAGE_SECRET` e `MCP_INDIRIZZO` identici.
4. Prove sull'indirizzo `onrender.com`: `/health`, accesso, uno scontrino, un volantino PDF, un riavvio, memoria dal pannello, limite dei tentativi con un `CF-Connecting-IP` falso.
5. Se tutto regge: dominio nella console di Render, CNAME, certificato, poi si unisce questa PR. UptimeRobot resta sul dominio; si toglie il controllo su `*.up.railway.app`. Si prova il connettore MCP. Si accendono le email di Render sui deploy falliti.
6. Se qualcosa non va: si sospende Render, poi si riaccende Railway e, se era già cambiato, si rimette il CNAME.
7. Dopo due settimane buone si disdice Railway e si tolgono `.railway/`, `package.json`, `package-lock.json` e i comandi `railway run` di `docs/demo.md`.

**Conseguenze:**
- Render può riavviare in ogni momento, e la ripartenza dura circa un minuto. I `Job` interrotti tornano in coda e la sessione si ricrea da Postgres (ADR 0042); una chiamata al modello in corso si può pagare due volte.
- Render non segnala i deploy a GitHub: la sentinella non vede più un deploy fallito, restano le email di Render. Continua a vedere il sito fermo.
- Render può sospendere un servizio gratuito e sconsiglia quel piano per la produzione. Se succede si riaccende Railway finché c'è; dopo la disdetta serve un altro ospite. Le pulizie orarie ripartono da sole al primo avvio dell'app, ovunque sia.
- Se `CF-Connecting-IP` si può falsificare i limiti per indirizzo non proteggono; quelli per email sì.
