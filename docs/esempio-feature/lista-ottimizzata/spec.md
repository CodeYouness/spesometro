# Spec: lista ottimizzata con approvazione (prezzo in catena → soglia di viaggio → scorta extra → grafo con approvazione)

**Status:** ready-for-agent
**Origine:** terza feature di S3 (SPEC §9), grilling del 5/12/2026 (Q1–Q8, risposte in `grill.md`)
**Riferimenti:** SPEC §1 (flusso da preservare), §2.2, §2.3 (quantità in lista, verdetto, scorta extra, offerte condizionate, esclusioni, soglia di viaggio, prezzo anomalo), §3.5 (grafo), §7 (LangGraph 1.2.x, pooler 5432); ADR 0001, 0005, 0006, 0022, 0024, **0026 (nuova)**; `GLOSSARY.md` (Catena abituale, Prezzo in catena, Scorta extra, Lista, Lista approvata, Soglia di viaggio); spec `.scratch/verdetto-offerte/spec.md`

## Problem Statement

L'app sa cosa sta finendo (magazzino ai livelli 0–1) e se un'offerta conviene (S3-2), ma la lista si divide ancora per catena dell'ultimo acquisto (ADR 0022 punto 5): non usa le offerte, non applica la soglia di viaggio, e nessuno la approva. Mancano gli ultimi due passi del flusso dell'MVP d'esame: «lista ottimizzata → approvazione umana». Senza di loro la demo non mostra né il grafo con checkpoint né «quanto risparmi andando anche da Lidl».

## Solution

Un grafo LangGraph deterministico (nessun modello) costruisce la proposta: legge il magazzino e le quantità da comprare, trova il prezzo di ogni gruppo in ogni catena, sceglie le catene con la soglia di viaggio, aggiunge la scorta extra sulle offerte forti, poi si ferma con `interrupt()`. La pagina `/lista` mostra la proposta divisa per catena con prezzi, risparmio e spiegazione; l'utente toglie righe o cambia quantità e il grafo ricalcola; all'approvazione la lista si salva in `shopping_list` e si copia come testo. Il checkpoint del grafo sta su Postgres (pooler 5432), così una proposta sopravvive a un riavvio. Una pagina `/preferenze` minima rende visibili catena abituale, carte, soglia di viaggio, esclusioni e numeri della scorta extra.

## User Stories

1. Come utente, voglio che la lista parta dalla mia catena abituale senza doverla impostare, e poterla cambiare nelle preferenze.
2. Come utente, voglio vedere per ogni riga il prezzo che pagherò e da dove viene (offerta, ultimo prezzo pagato lì, prezzo di solito).
3. Come utente, voglio che una catena in più entri nella lista solo se mi fa risparmiare almeno la mia soglia (default 5 €), con il risparmio scritto («andando anche da Lidl risparmi 6,40 €»).
4. Come utente, voglio al massimo `max_negozi` catene (default 2).
5. Come utente, voglio che un'offerta con carta fedeltà valga solo se ho la carta, e un multi-acquisto solo se la quantità in lista arriva alla quantità minima.
6. Come utente con un'allergia, voglio che le offerte su prodotti con attributi non verificati non entrino nel calcolo, con «da verificare».
7. Come utente, voglio che un prezzo anomalo (≤ −80%) non finisca mai in lista.
8. Come utente, voglio che un gruppo senza nessun prezzo resti nella catena abituale con «prezzo sconosciuto», senza inventare cifre.
9. Come utente, voglio la scorta extra quando un'offerta è almeno del 20% sotto il mio prezzo, entro 15 € per lista, solo se riesco a consumarla prima che si deteriori, con la riga segnata «scorta extra».
10. Come utente, voglio togliere una riga o cambiarne la quantità prima di approvare, e vedere catene e totali ricalcolati.
11. Come utente, voglio approvare la lista, ritrovarla salvata in `/lista` e copiarla come testo.
12. Come utente, voglio scartare una proposta e prepararne una nuova.
13. Come utente, voglio che una proposta aperta sopravviva a un deploy (checkpoint su Postgres).
14. Come utente, voglio una pagina `/preferenze` con catena abituale, carte fedeltà, soglia di viaggio, numero massimo di negozi, esclusioni, sconto minimo e budget della scorta extra.
15. Come utente dell'account demo, non voglio vedere liste, prezzi o preferenze dell'account personale.
16. Come docente, voglio vedere nel README e nella demo un grafo con checkpoint e approvazione umana, non un agente autonomo.

## Implementation Decisions

**Già decise (SPEC e ADR), non si riaprono**
- Lista, magazzino e confronto prezzi sul `ProductGroup` (ADR 0005). Quantità in lista = `da_comprare` del magazzino (ADR 0022 punto 4), arrotondata con `arrotonda_quantita`.
- Prezzo di riferimento e verdetto come in S3-2 (ADR 0006, 0024): si riusano `prezzo_di_riferimento`, `misura_pagata`, `prezzi_da_confrontare`, `serve_carta`, `escluso_dal_confronto`, `SCARTO_ANOMALO`.
- Default della soglia di viaggio: 5 € e 2 catene (`app_user`, appendice B punto 7).
- Grafo: un solo grafo LangGraph 1.2.x, `interrupt()` + `Command(resume=)`, checkpoint `langgraph-checkpoint-postgres` sul session pooler 5432 con `prepare_threshold=None`, nessun side-effect prima dell'interrupt, `setup()` come migrazione (SPEC §3.5). Nessun multi-agente; nel README «workflow con approvazione umana».

**Catena abituale (Q1)**
- `app_user.catena_abituale` se non nulla; altrimenti la catena con più giorni distinti di spesa (scontrini confermati) negli ultimi 90 giorni; a parità la più recente; senza scontrini nei 90 giorni la catena dell'ultimo scontrino. `altra` è ammessa (nessuna offerta, solo prezzi pagati).
- Senza nessuno scontrino la lista è vuota come oggi.

**Prezzo in catena (Q2)**
- Per ogni gruppo in lista e per ogni catena (`lidl`, `eurospin`, `coop`, `altra`): (1) l'offerta usabile più conveniente in quella catena; (2) l'ultimo prezzo pagato in quella catena (`price_observation`, fonte scontrino, `promo = false`, giorno più recente; mediana delle righe di quel giorno); (3) solo nella catena abituale, il prezzo di riferimento. Ogni prezzo porta la sua `Misura` e la sua fonte (`offerta`, `ultimo_pagato`, `riferimento`).
- **Misura del gruppo:** la misura del prezzo della catena abituale se c'è; altrimenti quella del prezzo di riferimento; altrimenti la prima misura disponibile in ordine `ORDINE_CATENE`. Un prezzo in un'altra misura non si usa per quel gruppo (nessuna conversione: ADR 0024).
- Prezzo di un'offerta nella misura del gruppo: con `prezzi_da_confrontare` (kg/L con stessa unità; pezzo unitario o a confezione).
- **Offerta usabile:** valida oggi, abbinata al gruppo; non `serve_carta`; `multi_acquisto` solo se la quantità in lista arrotondata è ≥ `quantita_minima` e il gruppo non è al pezzo (sui gruppi al pezzo il multi-acquisto ha solo lo sconto dichiarato, ADR 0024); non anomala (scarto ≤ −80% sul riferimento); non esclusa dalle esclusioni.
- **Esclusioni (SPEC §2.3):** attributi dell'offerta = quelli del suo `Product` se l'offerta ne ha uno, altrimenti l'unione degli attributi dei prodotti del gruppo; verificati solo se tutti i prodotti considerati hanno `attributi_verificati`. Un'esclusione `allergia` scarta l'offerta se l'attributo c'è o se gli attributi non sono verificati (fail-closed, «da verificare»); `dieta` scarta solo se l'attributo c'è. Le esclusioni non tolgono gruppi dalla lista: li ha comprati l'utente.
- Costo di una riga in una catena = quantità arrotondata × prezzo nella misura del gruppo (per i gruppi al pezzo a confezione: pezzi × prezzo di un articolo venduto).
- Un gruppo senza nessun prezzo nella misura del gruppo resta nella catena abituale con «prezzo sconosciuto» e non conta nei totali né nel risparmio.

**Soglia di viaggio (Q3)**
- Insiemi candidati: ogni insieme di catene che contiene l'abituale, con al più `max_negozi` catene, tra le catene che hanno almeno un prezzo per almeno un gruppo.
- In un insieme, ogni gruppo va nella catena dell'insieme dove costa meno; a pari costo l'abituale, poi `ORDINE_CATENE`. Un gruppo senza prezzo nell'abituale ma con prezzo altrove va nella catena più economica dell'insieme, ma non conta nel risparmio (non c'è un termine di confronto).
- Risparmio di una catena aggiunta = somma, sui gruppi assegnati a lei con un prezzo anche nell'abituale, di (costo nell'abituale − costo lì). Un insieme è valido se ogni catena aggiunta ha risparmio ≥ `risparmio_minimo_per_negozio`.
- Vince l'insieme valido col costo totale più basso; a parità quello con meno catene. Se nessun insieme con catene aggiunte è valido, tutto nell'abituale.
- La spiegazione è testo deterministico: catena abituale e perché (scelta o dedotta), per ogni catena aggiunta il risparmio, per una catena scartata il risparmio che avrebbe dato sotto soglia (solo la migliore scartata).
- Funzione pura in `packages/core/src/spesometro_core/lista.py`. Con 4 catene e `max_negozi ≤ 3` gli insiemi sono al più 7: si provano tutti.

**Scorta extra (Q7, Q7b)**
- Dopo la scelta delle catene. Candidati: i gruppi del magazzino (in lista o no) con un'offerta usabile in una catena della lista, un prezzo di riferimento nella stessa misura e scarto ≤ −`scorta_sconto_minimo` (default 20%).
- Ammessi per `tipo_durata` (SPEC §2.3): `non_deperibile` sempre; `durata_stimata` solo con `livello_confidenza` ≥ media e `durata_stimata_giorni` ≥ 1,5 × giorni per consumare scorta stimata + quantità in lista + extra; `scadenza_reale` mai finché non c'è la scadenza inserita a mano (pezzo «magazzino completo»). Serve un `tasso_consumo`: senza, niente scorta extra.
- Quantità extra = `tasso_consumo` × 14 giorni, arrotondata con `arrotonda_quantita`; per i gruppi al pezzo entro `limite_pezzi` meno la quantità già in lista.
- Budget: candidati per scarto crescente (lo sconto più forte prima); si aggiungono finché la somma dei costi extra resta ≤ `scorta_budget` (default 15 €), saltando quelli che sforano. Il gruppo già in lista si somma alla sua riga, segnata «scorta extra»; un gruppo non in lista diventa una riga nuova nella catena dell'offerta.
- La scorta extra non cambia la scelta delle catene. Funzione pura in `lista.py`.

**Grafo (Q4, Q5)**
- Modulo `apps/web/src/spesometro_web/lista/grafo.py` (dipende da DB e web: non in core). Stato tipizzato: `user_id`, `oggi`, gruppi da comprare, prezzi per catena, preferenze, modifiche dell'utente (righe tolte, quantità cambiate), proposta, esito.
- Nodi: `stima_fabbisogno` (ricalcolo e lettura del magazzino, quantità da comprare) → `genera_lista` (applica le modifiche dell'utente) → `confronta_offerte` (prezzi in catena, offerte usabili, esclusioni) → `ottimizza_carrello` (soglia di viaggio, scorta extra, spiegazione) → `approvazione` (`interrupt()` con la proposta) → `esporta` (salva in `shopping_list`).
- Ripresa con `Command(resume=…)`: `{"azione": "modifica", "tolte": [...], "quantita": {...}}` torna a `genera_lista`; `{"azione": "approva"}` va a `esporta`; `{"azione": "scarta"}` finisce senza salvare. Prima dell'interrupt solo letture; `esporta` è l'unico nodo che scrive.
- Checkpointer: `AsyncPostgresSaver` su un `psycopg_pool.AsyncConnectionPool` dalla stessa `DATABASE_URL` (pooler 5432) con `autocommit=True`, `prepare_threshold=None`, `row_factory=dict_row`, pool piccolo (`max_size` 2), aperto nel `lifespan` dell'app. Non chiama `setup()`: le tabelle le crea la migrazione.
- `thread_id` = id della riga `shopping_list` in stato `proposta`. Una nuova proposta scarta quella aperta dell'utente.

**Persistenza: migrazione 0006**
- `app_user`: `scorta_sconto_minimo` `numeric(4,2)` default 0.20 (check 0 < x < 1), `scorta_budget` `numeric(8,2)` default 15 (check ≥ 0).
- `shopping_list`: `id`, `user_id` (FK, filtro in ogni query), `stato` ∈ {proposta, approvata, scartata}, `creata_il`, `approvata_il`, `righe` JSONB (gruppo, nome, catena, quantità, unità, prezzo, fonte, costo, scorta extra), `totale`, `risparmio`, `spiegazione`, `testo`. Indice su (`user_id`, `stato`, `creata_il`). RLS senza policy come le altre tabelle (ADR 0014 punto 5).
- Tabelle del checkpointer: le istruzioni di `AsyncPostgresSaver.MIGRATIONS` della versione pinnata, eseguite in ordine, più le righe di `checkpoint_migrations`; RLS senza policy. Il `downgrade` le elimina.
- Le migrazioni non partono col deploy: 0006 si applica a mano alla produzione prima del merge, con l'ok di Youness (ticket 08).

**Pagine**
- `/lista` sostituisce la divisione per catena dell'ultimo acquisto. In alto l'ultima lista approvata (data, righe per catena, totale, «Copia»); poi «Prepara la lista» oppure la proposta aperta: sezioni per catena con righe (nome, quantità, prezzo e fonte, costo, badge «scorta extra», «prezzo sconosciuto», «stima provvisoria», «non rivisto», «da verificare»), totale per catena, risparmio, spiegazione; per riga «Togli» e il campo quantità; «Ricalcola», «Approva», «Scarta». Col database giù un messaggio, non un errore.
- «Copia»: testo semplice per catena («Lidl: latte parzialmente scremato 2 L, …»), copiato con `ui.clipboard.write`.
- `/preferenze`: catena abituale (con «dedotta dagli scontrini»: mostra quale), carte fedeltà, soglia di viaggio, numero massimo di negozi (1–3), esclusioni (attributo + tipo, aggiungi/togli), sconto minimo e budget della scorta extra. Salvataggio con validazione; link da home e da `/lista`.
- Regole NiceGUI 4.0 del `CLAUDE.md`: input svuotati sono `''`, `CancelledError` rilanciata, selettori propri (`mark`).

**Dipendenze**
- `langgraph==1.2.25`, `langgraph-checkpoint-postgres==3.2.1`, `psycopg[binary]` e `psycopg-pool` pinnati, nel pacchetto `apps/web`. Prima di scrivere codice LangGraph, consultare la documentazione aggiornata (context7 o il sito ufficiale) per `interrupt`, `Command` e `AsyncPostgresSaver`.

## Testing Decisions

- `lista.py`: test unitari puri per catena abituale dedotta, prezzo in catena (ordine delle fonti, misure diverse, offerte non usabili per carta, multi-acquisto, anomalia, esclusioni allergia/dieta), soglia di viaggio (sotto soglia, sopra soglia, `max_negozi` 1/2/3, pari costo, gruppo senza prezzo), scorta extra (tipo_durata, margine 50%, `limite_pezzi`, budget con salto), spiegazione.
- Letture dal DB: integrazione su Postgres usa e getta con due utenti (filtro `user_id`), ultimo prezzo pagato per catena, attributi dell'offerta.
- Migrazione 0006: `upgrade`/`downgrade` in `test_migrazione.py`; `alembic check` pulito.
- Grafo: integrazione con il checkpointer su Postgres dei test (proposta → modifica → approva; proposta → scarta; ripresa da un nuovo processo con lo stesso `thread_id`); nessuna scrittura prima di `esporta`.
- Pagine: test con lo `user` di NiceGUI su testi e azioni (`mark`).
- Sul deploy: una proposta, una modifica, un'approvazione e la copia (ticket 08).

## Out of Scope

- Feedback «ne ho ancora / è finito prima», livello 2, scadenza inserita a mano, ricalcolo notturno: pezzo «magazzino completo».
- Account demo e seed sintetico: pezzo a parte.
- Alternative di gruppo (`GroupAlternative`) come suggerimento in lista.
- Ottimizzazione su più settimane, prezzi da volantini scaduti, minimo storico.
- Conversione tra misure diverse dello stesso gruppo.

## Further Notes

- Budget: 20 h. Ordine di taglio (Q8): `/preferenze` (restano i default; il seed imposta la demo), poi «Copia», poi la scorta extra. Grafo, soglia di viaggio e approvazione non si tagliano.
- Con i dati di oggi (un acquisto per gruppo) quasi nessun gruppo ha prezzi in due catene: la lista resterà quasi tutta nella catena abituale. La demo convincente arriva col seed sintetico.
