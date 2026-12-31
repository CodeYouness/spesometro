# 0047 — L'app pronta per il piano gratuito di Render; Railway resta finché la prova non riesce

**Contesto:** Railway costa 6,10 $ al mese IVA compresa anche con un uso minimo. Youness vuole togliere il costo fisso e ha scelto il piano gratuito di Render (31/12), al posto di un server condiviso. Quel piano dà 0,1 CPU, 512 MB, 750 ore e 5 GB in uscita al mese, spegne l'app dopo 15 minuti senza richieste, può riavviarla o sospenderla e non è pensato per la produzione. Misurato il 31/12 con gli stessi limiti di CPU e memoria: avvio in 36 s, 240 MB a riposo, 459 MB leggendo una foto da 29 Mpx, circa 2,1 GB al mese di sola coda a riposo.
**Decisione:** una PR che vale su tutti e due, poi la prova, poi il passaggio col via di Youness.
1. `INTESTAZIONE_INDIRIZZO` dice da quale intestazione leggere l'indirizzo di chi chiama: `x-real-ip` (default, Railway) o `cf-connecting-ip` (Render, che toglie la prima). Su Render senza variabile l'app non parte.
2. Un caricamento alla volta in memoria. Un JPEG in una passata si decodifica già ridotto oltre 13 Mpx (prima 30), così la foto comune da 12 si legge come oggi; PNG e JPEG progressivi si respingono oltre 24 Mpx, i WEBP oltre 12,5 (prima 30 per tutti). Precisa l'ADR 0044.
3. La coda si interroga ogni 5 secondi (prima 2): 0,83 GB al mese misurati a riposo.
4. `/vivo` risponde senza toccare il database: è il controllo di Render, che riavvia l'app agli errori. `/health` resta a UptimeRobot e alla sentinella; dopo un deploy si guarda quello, perché una `DATABASE_URL` sbagliata passa `/vivo`.
5. All'avvio i `Job` in corso si riprendono dopo 180 secondi (prima 90), e uvicorn aspetta le richieste aperte 10 secondi al più: su Render la copia vecchia vive fino a 90 secondi dopo lo scambio.
6. `render.yaml` descrive il servizio. Non pubblica nulla finché Render non viene collegato al repo.
**Conseguenze:**
- Un PNG o un JPEG progressivo tra 24 e 30 Mpx, o un WEBP tra 12,5 e 30, prima accettato, ora è respinto. Vicino al tetto l'app arriva a circa 470 MB su 512 con un caricamento in corso: va provato su Render.
- Il posto di caricamento resta occupato anche mentre i file vanno allo Storage: con un volantino pesante in arrivo, la foto di un altro utente aspetta su «Invio la foto…».
- Un lavoro parte al più 3 secondi più tardi. Dopo un deploy un'estrazione interrotta riprende 90 secondi più tardi di prima.
- **Da provare su Render prima del passaggio:** che `CF-Connecting-IP` non si possa falsificare (misurato da terzi, non documentato da Render), memoria e traffico veri, il connettore MCP, 48 ore di accensione con UptimeRobot. Il ping che tiene sveglia l'app non è vietato né permesso in modo esplicito.
- **Mai due copie sul database vero:** all'avvio ognuna rimette in coda i lavori dell'altra. Railway si spegne, col suo deploy automatico, prima di accendere Render.
- Se Render sospende l'app si fermano anche le pulizie orarie: la procedura per lanciarle a mano va scritta prima del passaggio. ADR 0013 e 0034, `/privacy`, `docs/demo.md` e la sentinella cambiano solo nella PR del passaggio.
- **Si torna al server condiviso** se nella prova la memoria finisce, se l'indirizzo si falsifica o se il traffico supera 4 GB al mese. Render da 7 $ ha la stessa memoria: non è un passo utile.
