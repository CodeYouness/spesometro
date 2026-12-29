# Spesometro

Assistente per la spesa alimentare: da scontrini e volantini di Lidl, Eurospin e Coop costruisce lo storico di prezzi e acquisti, stima cosa sta finendo in casa e propone una lista spesa per catena da approvare. I termini sono scritti con il nome esatto usato nel codice.

## Linguaggio

### Utenti

**`User`**:
Profilo di una persona ammessa all'app, con le sue preferenze; ha lo stesso identificativo dell'account con cui la persona si autentica. Chi ha un account ma non un `User` non entra.
_Avoid_: account (è la credenziale, non il profilo), registrazione (non esiste: i `User` si creano a mano)

**Account demo**:
Il `User` con cui chi non ha un account proprio prova l'app, riconosciuto da `DEMO_USER_ID`; il suo storico è sintetico, scritto da `python -m spesometro_db.demo` (scenario deterministico, date relative al giorno del seed) e dichiarato nel README e in `/privacy` (ADR 0028).
_Avoid_: utente di test, dati di esempio

**conto bloccato**:
Un `User` con `bloccato_il` impostato: non entra, le sue sessioni si chiudono entro due minuti, i suoi `Job` non si eseguono e i suoi collegamenti non valgono. Si blocca, sblocca ed elimina con `python -m spesometro_web.conto` (ADR 0045). Nel codice «conto» è il `User` visto dal lato dell'accesso (`conti.py`).
_Avoid_: utente sospeso, ban

**`collegamento`**:
Il permesso dato da un `User` a un assistente (per esempio Claude) di usare gli strumenti del connettore MCP a suo nome; si toglie da «Assistenti collegati». Vale al più 180 giorni dal consenso, poi serve ricollegare.
_Avoid_: integrazione, sessione

### Catalogo

**`ProductGroup`**:
Il bisogno che un prodotto soddisfa (es. "latte parzialmente scremato UHT 1 L"), con categoria, `unità_base`, formato normalizzato e `tipo_durata`; è l'unità su cui lavorano magazzino, lista e confronto prezzi.
_Avoid_: famiglia, categoria (è più larga), equivalenza

**`Product`**:
Articolo concreto del catalogo, indipendente dalla catena, descritto da nome, marca, `unità_di_vendita` (pezzo | peso variabile), dimensione, `attributi` e dal `ProductGroup` a cui appartiene.
_Avoid_: articolo, referenza

**`ProductAlias`**:
Stringa grezza con cui una catena indica un `Product` su scontrino o volantino; porta la provenienza.
_Avoid_: sinonimo, nome catena

**`equivalente`**:
Due `Product` dello stesso `ProductGroup`: sostituibili senza chiedere e confrontati insieme nel confronto prezzi tra catene. Non è una tabella: è l'appartenenza allo stesso gruppo.

**`GroupAlternative`**:
Relazione orientata tra due `ProductGroup` (`group_a`, `group_b`) in cui il secondo soddisfa lo stesso bisogno del primo, non il contrario; nasce solo da conferma umana e porta la provenienza.
_Avoid_: `ProductEquivalence` (rimossa in v1.4), sostituto

**`alternativa`**:
Il gruppo collegato da una `GroupAlternative`: viene solo proposto come suggerimento di risparmio, mai sostituito in automatico.
_Avoid_: sostituto

**formato stimato**:
Il formato di un `Product` proposto dal modello perché la riga non lo stampava (`dimensione_stimata`): resta fuori dal prezzo di riferimento finché una persona non lo conferma o lo corregge.
_Avoid_: formato provvisorio

**`attributi`**:
Insieme chiuso di tag di un `Product` (es. `maiale`, `alcol`, `glutine`) su cui lavorano le esclusioni alimentari; proposti dal modello a partire dal nome, confermati da una persona (`attributi_verificati`).
_Avoid_: ingredienti (la lista ingredienti non viene letta)

**`Exclusion`**:
Esclusione alimentare di un utente su un attributo, di tipo `allergia` (un prodotto con attributi non verificati è escluso) o `dieta` (filtro sui tag proposti, con avviso finché manca la conferma).
_Avoid_: preferenza, filtro, intolleranza

**`tipo_durata`**:
Modo in cui un `ProductGroup` si deteriora, con tre valori: `scadenza_reale` (data di scadenza inserita a mano), `durata_stimata` (durata tipica in giorni) e `non_deperibile`.
_Avoid_: shelf life, conservabilità

### Prezzi e acquisti

**`catena`**:
Azienda della grande distribuzione a cui appartiene un negozio: `lidl`, `eurospin`, `coop` oppure `altra` (scontrini di catene fuori dal perimetro, salvati senza catalogo né volantini).
_Avoid_: negozio, supermercato, `insegna` (è il marchio o la cooperativa dentro la catena)

**`Flyer`**:
Volantino di una catena: `insegna`, validità, `tipo` (settimanale | catalogo), `sha256` del file e flag `incluso`, che decide se entra nell'estrazione.
_Avoid_: offerta (il volantino è la fonte, non l'offerta)

**catalogo comune**:
I `Flyer` di un account dedicato, le cui offerte si copiano negli altri account (`consegna`). Spento finché non lo si decide (ADR 0039).
_Avoid_: catalogo da solo (sono i `Product` e i `ProductGroup`)

**`insegna`**:
Marchio o cooperativa sotto cui esce un `Flyer` (es. Coop Alleanza 3.0, Ipercoop): "Coop" da sola non identifica i prezzi validi per un negozio.

**`Offer`**:
Prezzo di un prodotto in un `Flyer`, con il testo grezzo del volantino, marca, confezione, validità propria (`validità_da/a`), prezzo a confezione e unitario, prezzo barrato, sconto dichiarato e `condizione`; si abbina a un `ProductGroup` (ADR 0023) e resta «non mappata» finché non ne ha uno. Un volantino non crea mai prodotti né gruppi.
_Avoid_: promozione, volantino

**Riuso della lettura**:
Copia, alla conferma della testata, delle `Offer` di un `Flyer` di un altro account con lo stesso `sha256`, letto per intero, con la stessa catena e le stesse date: si copia solo il contenuto (testo, prezzi, confezione, validità, condizione), mai l'abbinamento né l'embedding, che rifà il `matching_volantino` dell'utente. Nessuna pagina riletta e nessun lavoro della quota (ADR 0036).
_Avoid_: volantino condiviso, catalogo condiviso (ogni account ha le sue righe), doppione (il doppione è sempre dello stesso utente)

**`condizione`**:
Vincolo a cui vale il prezzo di una `Offer`: `nessuna`, `carta_fedelta` (anche i prezzi per soci) o `multi_acquisto` (con `quantità_minima`).

**`Receipt`**:
Scontrino d'acquisto di una catena, confermato dall'utente, con data e ora, totale, sconti di scontrino, `impronta` per la deduplica ed `estrazione_grezza`.
_Avoid_: ricevuta

**originale**:
La foto dello scontrino come arriva dal telefono, già ridotta in larghezza se serviva; vive nel bucket privato solo fino alla conferma, allo scarto o alla scadenza della bozza.
_Avoid_: foto intera, allegato

**riepilogo dello scontrino**:
La pagina di uno scontrino salvato: quanti prodotti ha e quali sono in offerta questa settimana. Si calcola alla lettura, non è un documento salvato.
_Avoid_: dettaglio (non elenca le righe), ricevuta

**`ReceiptLine`**:
Singola riga di un `Receipt`: testo grezzo, quantità, prezzo, sconto riga e `Product` riconosciuto; porta la provenienza.
_Avoid_: voce, item

**`estrazione_grezza`**:
JSON prodotto dal modello per un `Receipt` prima di ogni correzione umana, redatto, con modello e versione del prompt; resta dopo l'eliminazione dell'originale.

**`PriceObservation`**:
Vista che unisce i prezzi pagati (`ReceiptLine`) e i prezzi da volantino (`Offer`) per gruppo, catena e data, con `fonte` e `promo`.
_Avoid_: storico prezzi come tabella separata

**Prezzo di riferimento**:
Mediana dei prezzi unitari pagati dall'utente per un `ProductGroup` negli ultimi acquisti (solo scontrini); è il termine di confronto del verdetto sulle offerte.
_Avoid_: mediana storica (quella dei volantini contiene solo promozioni)

**Indice dei prezzi personale**:
Di quanto sono cambiati i prezzi di ciò che l'utente compra: stesso `Product` nella stessa catena, 8 settimane contro 8, con le quantità di allora; si mostra per `ProductGroup` in `/prezzi` (ADR 0043).
_Avoid_: inflazione (è una media nazionale su un altro paniere), spesa in più (cambia anche con le abitudini)

**Copertura (dell'indice)**:
Quota della spesa di allora fatta di prodotti che si possono confrontare; sotto il 30% l'indice non si mostra. Con il numero di gruppi decide il suo `livello_confidenza`.

**Verdetto**:
Giudizio su una `Offer` rispetto al prezzo di riferimento e al miglior prezzo dello stesso gruppo negli altri volantini della settimana.

**Confronto a confezione**:
Verdetto per un gruppo al `pezzo` senza formato: il prezzo di una confezione dell'offerta contro il prezzo a pezzo pagato, con la confezione sempre visibile (ADR 0024).
_Avoid_: prezzo al pezzo dell'offerta (l'offerta ha un'unità sua, €/kg o €/L)

**Soglia di viaggio**:
Risparmio minimo (`risparmio_minimo_per_negozio`) e numero massimo di catene (`max_negozi`) perché una catena in più entri nella lista.

**Catena abituale**:
La catena dove l'utente fa di solito la spesa: quella scelta nelle preferenze o, se manca, la catena con più giorni di spesa negli ultimi 90 giorni. Nella lista ottimizzata è la catena di partenza (ADR 0026).

**Prezzo in catena**:
Quanto costa un gruppo in una catena per la lista: l'offerta valida lì, altrimenti l'ultimo prezzo pagato lì, altrimenti il prezzo di riferimento (solo nella catena abituale) (ADR 0026).
_Avoid_: prezzo medio

**Scorta extra**:
Quantità in più di un gruppo comprata perché un'offerta è almeno del 20% sotto il prezzo di riferimento, entro un tetto di spesa per lista e solo se la scorta si consuma prima di deteriorarsi (SPEC §2.3, ADR 0026).
_Avoid_: scorta (da sola è la scorta stimata del magazzino)

### Magazzino

**`InventoryItem`**:
Stima di quanto resta in casa di un `ProductGroup`, ricavata da ultimo acquisto e `tasso_consumo` (unità/giorno), con `probabilmente_finito`, `livello` e `livello_confidenza`.
_Avoid_: dispensa

**Acquisto (di un gruppo)**:
Un giorno in cui l'utente ha comprato almeno un prodotto di un `ProductGroup`: le righe del gruppo negli scontrini di quel giorno, sommate in `unità_base`. È l'unità che i livelli contano; le righe da abbinare e i «non prodotto» non ne fanno parte.
_Avoid_: riga, scontrino (uno scontrino contiene acquisti di più gruppi)

**Lotto**:
Acquisti dello stesso gruppo a meno di 3 giorni dal primo giorno del lotto precedente, sommati: una spesa sola ai fini del consumo osservato (ADR 0029). I livelli contano gli acquisti, non i lotti.
_Avoid_: acquisto (un lotto può contenerne più d'uno)

**Feedback (di magazzino)**:
Correzione dell'utente sulla stima di un gruppo: «Ne ho ancora» dalla lista, «È finito» dal magazzino. Diventa un consumo osservato e corregge il tasso, non la durata; due feedback portano il gruppo al livello 2 (ADR 0029).
_Avoid_: valutazione, voto

**Scorta stimata**:
Quanto resta in casa di un gruppo secondo la stima: al livello 0 solo uno stato («in casa» o «probabilmente finito»), dal livello 1 una quantità in `unità_base`, mostrata con «≈» al livello 1 e senza al livello 2.
_Avoid_: giacenza, quantità reale

**Lista**:
Elenco dei gruppi la cui scorta stimata finisce entro 7 giorni, con la quantità per le 2 settimane successive, diviso per catena. Fino all'approvazione nel grafo è una proposta calcolata, non un documento salvato.
_Avoid_: carrello, lista della spesa approvata (è quella uscita dal grafo)

**Lista approvata**:
La lista uscita dal grafo dopo l'approvazione dell'utente, salvata con righe, catene e totali in `shopping_list`; si copia come testo.
_Avoid_: carrello

**`livello`**:
Grado di affidabilità della stima di un `InventoryItem` (0, 1, 2), che sale da solo con l'accumularsi dei dati.

**Livello 0**:
Da 0 a 1 acquisti del gruppo: stato dedotto dalla durata tipica della categoria, `livello_confidenza` bassa, mostrato come "stima provvisoria".

**Livello 1**:
Da 2 a 3 acquisti, con almeno 7 giorni tra il primo e l'ultimo: `tasso_consumo` = quantità acquistata / intervallo medio di riacquisto, `livello_confidenza` media, quantità mostrata con "≈".

**Livello 2**:
Almeno 4 acquisti o almeno 2 feedback dalla lista: `tasso_consumo` come media mobile esponenziale, `livello_confidenza` alta, quantità mostrata.

**`livello_confidenza`**:
Etichetta qualitativa della stima di un `InventoryItem`, `bassa` | `media` | `alta`, che corrisponde al `livello`.
_Avoid_: `confidenza` (riservata alla provenienza, numero 0–1)

### Provenienza

**Provenienza**:
Insieme di quattro attributi (`fonte`, `acquisito_il`, `confidenza`, `stato`) che dice da dove viene e quanto è affidabile un dato di `Offer`, `ReceiptLine`, `ProductAlias`, `Product` (assegnazione al gruppo e attributi) e `GroupAlternative`; la revisione umana è lo `stato`, non una registrazione separata.
_Avoid_: audit, storico revisioni

**`fonte`**:
Origine del dato: un `volantino` o uno `scontrino` (con il riferimento a quale), `umano` o `regola`.

**`acquisito_il`**:
Momento in cui il dato è entrato nel sistema.

**`confidenza` (di provenienza)**:
Affidabilità numerica del dato, tra 0 e 1.
_Avoid_: `livello_confidenza` (è del magazzino, bassa/media/alta)

**`stato` (di provenienza)**:
Esito della revisione del dato: `auto` (non rivisto), `rivisto` o `rifiutato`.
_Avoid_: confusione con lo `stato` di un `Job`

### Previsioni

**`soglie_dati`**:
Tabella delle quantità minime di dati sotto cui una previsione (consumo/fabbisogno, prezzo "davvero conveniente", ritorno promozione) non viene data come affidabile e si mostra il ripiego con badge di confidenza.
_Avoid_: soglie di matching (quelle decidono auto-accetta/revisione, non le previsioni)

### Dati personali

**Minimizzazione**:
Insieme delle riduzioni applicate a uno scontrino perché all'esterno e in archivio arrivi solo ciò che serve: immagine rimpicciolita e senza metadati, nessun dato di pagamento richiesto, redazione di ciò che è stato estratto. L'immagine va intera al provider: il ritaglio manuale previsto all'inizio non è stato realizzato (ADR 0007, precisazione 9/12).
_Avoid_: anonimizzazione (lo scontrino resta dell'utente), taglio automatico e ritaglio (non esistono)

**Redazione**:
Sostituzione, nel testo estratto da uno scontrino, dei dati personali riconoscibili (numero di carta mascherato, codice fiscale, codice fidelity) con un segnaposto che ne dice solo il tipo; avviene prima che il dato venga salvato o tracciato.
_Avoid_: censura, mascheramento, oscuramento dell'immagine (la redazione agisce sul testo, non sulla foto)

### Estrazione

**`Provider`**:
Servizio esterno che esegue un modello su immagini e restituisce un JSON conforme a uno schema; non sa nulla di scontrini o volantini.
_Avoid_: modello (il provider ne offre più d'uno), client

**Fetta**:
Porzione verticale di uno scontrino troppo lungo per stare in una sola immagine; le fette si sovrappongono e vanno al `Provider` insieme, in ordine, come un unico scontrino.
_Avoid_: pagina (è del volantino), ritaglio (previsto per l'utente, non realizzato)

**Discrepanza**:
Differenza tra la somma delle righe di uno scontrino, tolti gli sconti, e il totale stampato; zero se lo scontrino torna al centesimo. Una discrepanza fa ripetere l'estrazione una sola volta; se resta, lo scontrino arriva alla conferma dell'utente con la discrepanza dichiarata.
_Avoid_: errore di somma, tolleranza (non c'è)

**Versione del prompt**:
Etichetta che identifica istruzioni e parametri con cui è stata fatta un'estrazione; cambia a ogni loro modifica e accompagna l'`estrazione_grezza`.

**Offerta scartata**:
Offerta letta dal modello su una pagina di volantino ma tolta dal risultato, perché fuori dai limiti ammessi o perché prezzo unitario e prezzo della confezione non tornano tra loro; resta dichiarata con il motivo e nell'eval conta come offerta non estratta. Le altre offerte della pagina restano valide.
_Avoid_: offerta rifiutata (`rifiutato` è uno stato di provenienza, deciso da una persona), offerta invalida

### Valutazione

**Golden set**:
Insieme congelato di annotazioni fatte a mano (scontrini e pagine di volantino), con versione e data, contro cui si misura l'estrazione; va annotato prima di implementarla.
_Avoid_: dataset di test, ground truth

**Offerta corretta**:
Offerta estratta che corrisponde a un'offerta annotata della stessa pagina per prodotto e `prezzo_confezione` identico al centesimo; è il criterio che decide il gate di precision. Il criterio severo richiede in più tutti gli altri campi uguali ed è solo informativo.

**Tasso di cifre errate**:
Quota dei campi numerici di uno scontrino (prezzi, quantità, sconti, totale) il cui valore estratto è diverso dall'annotazione, contando anche le righe mancanti e quelle inventate.

**Sconto di scontrino**:
Sconto stampato sullo scontrino che non appartiene a una riga (buono, coupon sul totale); distinto dallo sconto di riga, che sta sulla `ReceiptLine`.
_Avoid_: coupon come riga

### Esecuzione

**`Job`**:
Unità di lavoro accodata ed eseguita in background, descritta da tipo, payload, stato, tentativi e lease.

**`stato` (di `Job`)**:
`pending` (in coda, nessun worker) | `running` (preso da un worker, lease attivo) | `done` (lavoro eseguito: per un'estrazione non vuol dire «scontrino salvato», lo dice l'esito della bozza) | `failed` (tentativi esauriti o errore senza rimedio). Insieme minimo per la coda con lease.
_Avoid_: confusione con lo `stato` della provenienza (`auto` | `rivisto` | `rifiutato`)

**Bozza**:
Scontrino estratto che aspetta la conferma dell'utente; vive nel `Job` di estrazione, non nel database degli scontrini, e ha un esito: `da_confermare` | `confermata` | `scartata` | `duplicata` | `scaduta`. Il `Receipt` nasce solo alla conferma (ADR 0020).
_Avoid_: scontrino provvisorio, `Receipt` non confermato

**Testata** (del volantino):
Catena, insegna, validità e tipo di un `Flyer`, proposti dal modello sulla prima pagina e confermati dall'utente con `incluso` e URL di origine; finché non è confermata vive nel `Job` di preparazione e il `Flyer` non esiste (ADR 0023).
_Avoid_: intestazione, copertina

**Tetto di spesa**:
Spesa massima in modelli di un utente in un giorno italiano: 1 $, contando la spesa pagata e quella prevista. Raggiunto, l'app rifiuta le nuove azioni che accodano lavoro per i modelli e le domande alla chat; ciò che l'utente ha già in coda finisce (ADR 0030, 0031).
_Avoid_: budget (è il tetto mensile in console dei provider), kill switch (`CARICAMENTO_*`, spento a mano), allarme globale (è di tutti)

**Allarme globale**:
Spesa pagata da tutti in un giorno italiano oltre la quale l'app non chiama modelli fino al giorno dopo: 5 $. Gli ingressi rifiutano e il worker lascia in coda i `Job` che pagano un modello; il ricalcolo del magazzino continua (ADR 0030).
_Avoid_: tetto globale, blocco

**Spesa pagata** e **spesa prevista**:
Pagata: il costo registrato dei `Job` (ultima esecuzione e tentativi precedenti) e dei messaggi della chat, nel giorno in cui si è pagato. Prevista: la stima per tipo dei `Job` ancora `pending` o `running`. Il tetto dell'utente guarda la somma, l'allarme globale solo la pagata (ADR 0030).
_Avoid_: consumo (comprende anche i conteggi delle quote), costo stimato (è quello mostrato alla conferma di un volantino)

**Offerta non mappata**:
`Offer` senza gruppo: nessun gruppo dell'utente le corrisponde (o l'utente ha detto «non è questo»); resta visibile sotto «tutte» e si riprova quando nascono gruppi nuovi.
_Avoid_: offerta orfana, offerta rifiutata

### Matching

**Non prodotto**:
Riga di scontrino che non è un articolo del catalogo (sacchetto, cauzione, vuoto a rendere); riconosciuta per regola, non viene abbinata e non passa dalla coda di revisione. La pagina di revisione la elenca tra le «righe messe da parte»: con «È un prodotto» l'utente la rimette da abbinare (`receipt_line.prodotto_forzato` vero) e il matching non la mette più da parte; un alias esatto dello stesso testo nella stessa catena vince anch'esso sulla regola.
_Avoid_: riga scartata, riga ignorata

**Riga da abbinare**:
`ReceiptLine` senza `Product` che non è un «non prodotto»: il matching non l'ha ancora risolta, oppure il suo abbinamento è stato rifiutato, oppure l'utente ha detto «è un prodotto» di una riga messa da parte (`prodotto_forzato`).
_Avoid_: riga non mappata (è delle offerte), riga orfana

**Coda di revisione**:
Elenco di ciò che il matching ha deciso da solo (`stato` `auto`): abbinamenti, gruppo, formato e attributi dei prodotti. Non blocca magazzino e lista; l'utente conferma, corregge o rifiuta (ADR 0021).
_Avoid_: coda (da sola è quella dei `Job`), approvazione (è quella della lista nel grafo)

### Chat

**Chat**:
Pagina `/chat` dove l'utente fa domande in italiano sui propri dati; Mistral Small 4 risponde chiamando tool in sola lettura (acquisti, offerte valide, magazzino, ricerca nei volantini). Una sola conversazione aperta per utente, salvata; «Nuova conversazione» la archivia (ADR 0031).
_Avoid_: assistente, agente (non agisce: nessun tool scrive)

**Fonti**:
Riga sotto ogni risposta della chat che dice da quali dati vengono i numeri (scontrini e periodo, offerte e volantino con le pagine, magazzino e giorno della stima). La costruisce il codice dai risultati dei tool chiamati per quella risposta, mai il testo del modello; «nessun dato consultato» se non ne ha chiamati.
_Avoid_: citazioni, riferimenti

**Quota demo**:
Limite giornaliero (giorno italiano) dell'account demo, separato dai tetti di spesa: 30 `Job` dei caricamenti, cioè dei tipi in `TIPI_JOB_QUOTA` (`estrazione_scontrino`, `preparazione_volantino`, `estrazione_pagina_volantino`; ogni pagina di volantino vale 1), mentre matching, embedding e ricalcolo non la consumano e «Riprova»/«Riabbina» entrano con 0 lavori; e, a parte, 40 domande alla chat (messaggi `utente` del giorno). Un'azione che la sforerebbe è rifiutata per intero; le domande non contano nei `Job` né nei caricamenti all'ora (ADR 0030, 0031).
_Avoid_: limite della demo, crediti
