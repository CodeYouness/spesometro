# Decisioni di architettura (ADR)

Un file per decisione, numerato in ordine di tempo. Ogni ADR ha tre parti: **contesto**, **decisione**, **conseguenze** (spesso con le alternative scartate). Una decisione presa non si riscrive: quando cambia qualcosa si aggiunge in fondo una **precisazione datata**, così si vede cosa si sapeva e quando.

Qui sotto gli stessi 47 file raggruppati per tema. Per un primo giro bastano 0006, 0012, 0026, 0027 e 0035.

## Dominio e regole

| ADR | Decisione |
|---|---|
| [0005](0005-gruppi-di-prodotto.md) | Gruppi di prodotto al posto delle equivalenze a coppie |
| [0006](0006-prezzo-di-riferimento.md) | Prezzo di riferimento dagli scontrini |
| [0022](0022-magazzino-e-lista-in-s2.md) | Magazzino ai livelli 0–1 e lista per catena prima delle offerte |
| [0023](0023-offerte-per-gruppo.md) | Le offerte si abbinano ai gruppi; il volantino non crea catalogo |
| [0036](0036-riuso-della-lettura-dei-volantini.md) | Riuso della lettura dei volantini: lo stesso file su un altro account copia le offerte, l'abbinamento resta per utente |
| [0039](0039-catalogo-comune-dei-volantini.md) | Catalogo comune dei volantini: soli dati, ritiro per catena, spento |
| [0024](0024-verdetto-a-confezione.md) | Verdetto sulle offerte: confronto a confezione per i gruppi al pezzo |
| [0026](0026-lista-ottimizzata.md) | Lista ottimizzata: prezzo per catena, soglia di viaggio, scorta extra e approvazione nel grafo |
| [0043](0043-indice-dei-prezzi-personale.md) | Indice dei prezzi personale: stesso prodotto, stessa catena, 8 settimane contro 8 |
| [0029](0029-magazzino-completo.md) | Magazzino completo: feedback come consumo osservato, livello 2, ricalcolo notturno come Job |

## Modelli, estrazione e matching

| ADR | Decisione |
|---|---|
| [0002](0002-no-new-models-in-prod.md) | Nessun modello uscito da meno di 30 giorni in produzione d'esame |
| [0012](0012-provider-proprio.md) | `Provider` proprio, una sola strada |
| [0010](0010-matching-trigrammi.md) | Matching: trigrammi prima degli embedding |
| [0021](0021-matching-a-catalogo-vuoto.md) | Matching a catalogo vuoto: prodotti e gruppi creati in automatico, revisione dopo |
| [0027](0027-matching-con-haiku.md) | Matching con Claude Haiku 5.5 ad effort `xhigh` |
| [0017](0017-retry-mistral-approssimati.md) | Retry Mistral approssimati con un tempo massimo |
| [0018](0018-validatore-delle-offerte.md) | Validatore delle offerte e offerte scartate |
| [0019](0019-testo-grezzo-delle-pagine-v2.md) | `testo_grezzo` delle pagine: regola ricavata dalle annotazioni, prompt `volantino-v2` |
| [0041](0041-peso-sgocciolato.md) | Con due pesi stampati la confezione è quella del prezzo al kg, prompt `volantino-v3` |
| [0020](0020-bozza-nel-job.md) | La bozza dello scontrino vive nel `Job`; sconti di scontrino sul `Receipt` |
| [0031](0031-chat-mistral-tool-sola-lettura.md) | Chat: Mistral con tool in sola lettura, `mistral-embed`, spesa contata anche dai messaggi (in produzione Claude Haiku 5.5 dall'8/12, vedi la precisazione) |

## Valutazione

| ADR | Decisione |
|---|---|
| [0015](0015-criterio-offerta-corretta.md) | Criterio di offerta corretta per il gate di precision |
| [0033](0033-simulatore-di-famiglie.md) | Magazzino, verdetto e carrello misurati su famiglie simulate con verità nascosta |
| [0035](0035-eval-senza-ragas-scorer-a-tolleranza.md) | Eval: niente RAGAS, scorer deterministici a tolleranza numerica, intervalli dichiarati |

## Privacy, guardrail e accesso

| ADR | Decisione |
|---|---|
| [0007](0007-minimizzazione.md) | Minimizzazione senza taglio automatico |
| [0008](0008-login-lato-server.md) | Login lato server, niente JWKS |
| [0042](0042-sessione-su-postgres.md) | Le sessioni aperte anche su Postgres, così reggono ai deploy |
| [0038](0038-connettore-mcp.md) | Connettore MCP con OAuth proprio: l'assistente dell'utente legge i suoi dati e crea bozze di scontrini |
| [0030](0030-guardrail-contati-dai-job.md) | Guardrail contati dai `Job`: tetti di spesa, quote e caricamenti all'ora controllati agli ingressi; sopra l'allarme globale anche il worker aspetta (precisazione del 29/12) |
| [0044](0044-limiti-dei-caricamenti.md) | Caricamenti: 40 MB, sessione e pixel controllati dal server. Coda: secondo tentativo di salvataggio, fine pagina e abbinamento insieme |
| [0045](0045-scontrino-in-due-tocchi.md) | Scontrino in due tocchi: icona sul telefono, fotocamera diretta, foto ridotta nel browser, canali scartati |
| [0028](0028-account-demo-sintetico.md) | Account demo con storico sintetico generato da script |

## Dati e schema

| ADR | Decisione |
|---|---|
| [0001](0001-pooler-5432.md) | Session pooler Supabase porta 5432 per ogni connessione |
| [0014](0014-forma-dello-schema.md) | Forma dello schema dati (ticket 02) |
| [0004](0004-niente-backfill-volantini.md) | Niente backfill dei volantini passati |

## Interfaccia

| ADR | Decisione |
|---|---|
| [0003](0003-nicegui-4.md) | NiceGUI 4.0 adottato con accettazione del rischio |
| [0037](0037-nicegui-4-2-senza-orjson.md) | NiceGUI 4.2.0 e librerie senza `orjson` |
| [0032](0032-interfaccia-scaffale.md) | Interfaccia «Scaffale», font nel repo, niente testo sotto 11 px |

## Deploy e operatività

| ADR | Decisione |
|---|---|
| [0013](0013-railway-iac.md) | Config Railway in `.railway/railway.ts`, non in `railway.json` |
| [0034](0034-sottodominio-spesometro.md) | L'app su `spesometro.younesslijassi.com` |
| [0047](0047-pronti-per-render-gratuito.md) | L'app pronta per Render gratuito |
| [0009](0009-ricalcolo-notturno-in-process.md) | Ricalcolo notturno nel processo, forecasting solo nei notebook |
| [0011](0011-operativita-ridotta.md) | Operatività ridotta |
| [0016](0016-heartbeat-del-backup.md) | Heartbeat del backup su healthchecks.io |
| [0040](0040-sentinella-che-avvia-claude.md) | Sentinella su GitHub Actions che avvia Claude quando qualcosa si rompe |
| [0048](0048-hosting-su-render.md) | Hosting su Render, piano gratuito, al posto di Railway |
| [0025](0025-nessuna-licenza.md) | Nessuna licenza sul repo |
