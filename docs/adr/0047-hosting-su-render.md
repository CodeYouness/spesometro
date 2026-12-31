# 0047 — Hosting su Render, piano gratuito, al posto di Railway

**Stato:** decisa da Youness il 31/12; vale dal giorno del passaggio, quando si unisce la PR. Sostituisce l'ADR 0013 e la parte Railway dell'ADR 0034. Il numero 0046 è della PR #64.
**Contesto:** Railway Hobby costa 5 $ al mese più IVA (6,10 $) e Youness vuole chiuderlo. L'app è in sola manutenzione; database, accessi e file stanno su Supabase.
**Decisione:** servizio web gratuito di Render a Francoforte, descritto in `render.yaml`, con lo stesso Dockerfile. Render spegne un servizio gratuito dopo 15 minuti senza richieste: lo tiene sveglio UptimeRobot, che chiama già `/health`. Un mese intero sono al più 744 ore, sulle 750 gratuite di tutto il workspace: nessun altro servizio gratuito sempre acceso accanto. Nessuna carta collegata: oltre i limiti il servizio si ferma, non si paga. Il dominio resta `spesometro.younesslijassi.com`. Scartati: il server condiviso con PersonalOS (un'app pubblica accanto a finanze e diario) e Railway Free (nessun dominio personalizzato, regione non scelta).

**Misure (31/12, in locale, cgroup con 512 MB e 0,1 CPU, senza database vero):** avvio 52 s; 314 MB di picco all'avvio e sulle prime pagine; 409 MB con una foto da 12 Mpx e una pagina di PDF nello stesso processo, con `/health` sempre sotto 0,4 s. Fuori dall'app, memoria in più: foto da 29 Mpx 224 MB, PDF da 12 pagine 74 MB, PDF da 40 pagine 139 MB. Polling della coda: circa 1–2 GB al mese in uscita sui 5 inclusi.

**Conseguenze:**
- Una foto vicina ai 30 Mpx caricata intera può superare i 512 MB e far ripartire l'app. Dal telefono la foto arriva già ridotta (ADR 0045); resta il file caricato da computer.
- Render può riavviare in ogni momento, e il riavvio dura circa un minuto. I `Job` interrotti tornano in coda e la sessione si ricrea da Postgres (ADR 0042); una chiamata al modello in corso si può pagare due volte. Il disco locale non serve a nulla che debba restare.
- Render sostituisce le copie con circa un minuto di sovrapposizione, come faceva Railway. Al di fuori del deploy, **mai due copie sullo stesso database**: all'avvio l'app rimette in coda i `Job` `running` (`riaccoda_all_avvio`), anche quelli di un'altra copia viva.
- L'indirizzo del client arriva da `CF-Connecting-IP`, scelto con `INTESTAZIONE_INDIRIZZO`. Render non lo documenta: va provato sul servizio di prova, anche mandando un valore falso. Se non regge, i limiti per indirizzo restano spenti; quelli per email no.
- Render può sospendere un servizio gratuito con molto traffico in uscita verso database esterni, e sconsiglia il piano gratuito per la produzione. Se succede: piano da 7 $ al mese, senza altre modifiche.

**Passaggio:**
1. Servizio di prova su Render dal branch della PR, con un progetto Supabase separato. Prove: accesso, scontrino, volantino PDF, limite dei tentativi di accesso, un riavvio, 24 ore di memoria.
2. Backup riuscito e TTL del DNS a 5 minuti, il giorno prima.
3. Si spegne l'app su Railway e si toglie il suo deploy automatico.
4. Sul servizio Render si mettono le variabili di produzione (le stesse di Railway, più `INTESTAZIONE_INDIRIZZO`; `NICEGUI_STORAGE_SECRET` e `MCP_INDIRIZZO` identici), si unisce la PR e si punta il servizio a `main`.
5. Si aggiunge il dominio nella console di Render e si cambia il CNAME su Spaceship. UptimeRobot resta sul dominio; si toglie il controllo su `*.up.railway.app`.
6. Dopo qualche giorno stabile si disdice Railway e si tolgono `.railway/`, `package.json`, `package-lock.json` e i comandi `railway run` di `docs/demo.md`. Per tornare indietro prima di allora: si sospende Render, si riaccende Railway, si rimette il vecchio CNAME.
