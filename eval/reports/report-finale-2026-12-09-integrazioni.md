# Report eval finale: integrazioni, 2026-12-09

Integra [report-finale-2026-12-08.md](report-finale-2026-12-08.md), che resta com'è (storico). Rifiniture 13, ADR 0035. Nessuna chiamata a modelli o servizi esterni: i numeri qui sotto vengono dal simulatore (Postgres locale, costo zero) o dai conteggi già versionati nel report dell'8/12. Quelli che servono i file di predizione (in `data/`, fuori da git) non sono qui: si rigenerano dal Mac (ultima sezione).

## Simulatore su 20 semi

Stesso codice e stesso giorno della corsa dell'8/12 (2026-12-08); il seme 1 riproduce i numeri del report dell'8/12 (accuratezza 83,0%, «conviene» 97,1%/81,5%, risparmio vero 15,26 € alla soglia di 5 €).

20 semi (1–20), 20 famiglie per seme, giorno della corsa 2026-12-08. Ogni cella: media ± deviazione standard campionaria (minimo–massimo, semi).

| Metrica | Valore |
|---|---|
| Magazzino: accuratezza «finito sì/no» (%) | 82,9 ± 2,5 (78,5–87,5, 20 semi) |
| Magazzino: baseline «mai finito» (%) | 90,8 ± 1,4 (87,5–93,4, 20 semi) |
| Magazzino: precision «finito» (%) | 32,8 ± 4,5 (25,3–42,0, 20 semi) |
| Magazzino: recall «finito» (%) | 81,9 ± 6,6 (72,7–91,9, 20 semi) |
| Magazzino: errore medio sulla fine (giorni) | 6,9 ± 0,9 (5,2–8,3, 20 semi) |
| Magazzino: fine stimata entro ±3 giorni (%) | 44,9 ± 2,7 (38,9–49,2, 20 semi) |
| Verdetto: offerte con riferimento (%) | 84,0 ± 1,6 (81,6–87,5, 20 semi) |
| Verdetto: precision «conviene» (%) | 97,9 ± 1,0 (95,9–99,1, 20 semi) |
| Verdetto: recall «conviene» (%) | 82,6 ± 2,0 (79,9–86,9, 20 semi) |
| Carrello: risparmio vero a soglia 5 € (%) | 4,7 ± 2,0 (2,5–10,7, 20 semi) |
| Carrello: risparmio vero a soglia 5 € (€) | 22,19 ± 10,30 (11,26–47,39, 20 semi) |
| Carrello: risparmio vero a soglia 0 € (%) | 12,2 ± 1,8 (9,5–16,3, 20 semi) |
| Carrello: risparmio vero a soglia 0 € (€) | 62,71 ± 12,01 (47,89–97,48, 20 semi) |

### Seme 1 per livello, con baseline e margine di ±3 giorni

Gruppi comprati dalle famiglie, stato del magazzino il giorno della corsa contro la scorta vera (finito = scorta vera a zero). «Non stimabili»: «consumo non ancora stimabile» (non deperibili al livello 0), fuori da accuratezza, precision e recall.

Baseline «mai finito»: un magazzino che dice sempre «in casa», sugli stessi gruppi stimabili. «Entro ±3 giorni»: fini stimate (livelli ≥ 1) a non più di 3 giorni dalla fine vera.

| Livello | Gruppi | Non stimabili | Accuratezza | Baseline «mai finito» | Precision «finito» | Recall «finito» | Errore medio sulla fine (giorni) | Fine entro ±3 giorni |
|---|---|---|---|---|---|---|---|---|
| 0 | 35 | 13 | 4,5% | 100,0% | 0,0% | n/d | n/d | n/d |
| 1 | 72 | 0 | 88,9% | 69,4% | 79,2% | 86,4% | 13,9 | 31,9% |
| 2 | 206 | 0 | 89,3% | 92,7% | 40,5% | 100,0% | 4,0 | 50,0% |
| tutti | 313 | 13 | 83,0% | 87,7% | 41,5% | 91,9% | 6,6 | 45,3% |

### Lettura

- **La baseline «mai finito» batte l'accuratezza dell'app**: 90,8% ± 1,4 contro 82,9% ± 2,5 sui 20 semi. I gruppi davvero finiti il giorno della corsa sono pochi (circa uno su dieci), quindi dire sempre «in casa» è quasi sempre giusto. L'accuratezza non è la metrica giusta per il magazzino: conta trovare ciò che è finito (recall 81,9% ± 6,6) senza troppi falsi allarmi (precision 32,8% ± 4,5: due «probabilmente finito» su tre sono ancora in casa).
- **Livello 0**: sui deperibili stimabili l'app dice «finito» quasi sempre (seme 1: accuratezza 4,5% su 22 gruppi, nessuno davvero finito): 414 dei 1062 falsi allarmi dei 20 semi (39%) vengono da qui, il resto dai livelli 1 e 2.
- **Fine stimata**: entro ±3 giorni dalla fine vera nel 44,9% ± 2,7 dei casi; errore medio 6,9 ± 0,9 giorni (al livello 1 quasi 14 giorni sul seme 1).
- **Verdetto e carrello**: il seme 1 sta dentro la variabilità dei 20 semi. Il risparmio vero a soglia 5 € varia molto tra semi (4,7% ± 2,0, da 2,5% a 10,7%): un seme solo non basta per citarlo.

## Volantini: intervalli di Wilson al 95%

Dai conteggi di `claude-haiku-5-5` con `volantino-v2` nel report dell'8/12 (7 pagine, 50 offerte annotate). Le offerte della stessa pagina non sono indipendenti e le pagine sono 7: l'intervallo vero è più largo di questo.

| Livello | Precision gate | IC 95% | Recall gate | IC 95% | Precision severa | IC 95% |
|---|---|---|---|---|---|---|
| Totale | 50/50 | 92,9–100,0% | 50/50 | 92,9–100,0% | 26/50 | 38,5–65,2% |
| Coop (1 pagina) | 13/13 | 77,2–100,0% | 13/13 | 77,2–100,0% | 12/13 | 66,7–98,6% |
| Eurospin (1 pagina) | 14/14 | 78,5–100,0% | 14/14 | 78,5–100,0% | 10/14 | 45,4–88,3% |
| Lidl (5 pagine) | 23/23 | 85,7–100,0% | 23/23 | 85,7–100,0% | 4/23 | 7,0–37,1% |

## Estrazione scontrini: due cause separate (da rigenerare)

Il «tasso di cifre errate» dell'8/12 (21,9%) somma due cose diverse: cifre lette male sulle righe allineate col golden set, e righe che non si allineano (mancanti o inventate, per esempio per un `testo_grezzo` diverso: una riga col testo sbagliato conta 3 cifre mancanti più 3 inventate anche se il prezzo è giusto). Lo scorer ora le separa (`cifre_errate_allineate`, `righe_mancanti`, `righe_inventate`) e dà per ognuna un intervallo bootstrap al 95% ricampionando gli scontrini (2000 ricampionamenti, seme fisso). I numeri non sono qui: servono i file di predizione dell'8/12, che stanno in `data/` sul Mac.

## Minacce alla validità

- **Golden set precompilato da un modello.** Scontrini, pagine di volantino e righe del matching sono stati precompilati da un modello e verificati a mano: un errore sistematico del modello sfuggito alla verifica lo favorisce nel confronto, e favorisce chi ragiona come lui.
- **Regola `volantino-v2` vista dopo.** La regola del `testo_grezzo` delle pagine è stata ricavata dalle annotazioni dopo aver visto le predizioni `volantino-v1` sulle stesse 7 pagine (ADR 0019): il numero v2 è misurato sui dati usati per scriverla, nessuna pagina tenuta da parte.
- **Prompt `chat-v3` sulle stesse domande.** Prompt e tool della chat sono stati rifiniti guardando le risposte sulle domande del golden set della chat, poi misurati sulle stesse domande: senza domande mai viste il numero è ottimista.
- **Simulatore senza errori di estrazione.** Le famiglie simulate entrano con righe, prezzi e abbinamenti giusti (nessun errore di estrazione né di matching): magazzino, verdetto e carrello misurano le regole dell'app nel caso migliore, non la catena intera.
- **Simulatore scritto da noi.** Consumi, prezzi e offerte seguono regole scelte da noi (ADR 0033): le metriche dicono quanto l'app recupera quelle regole, non quanto vale su famiglie vere; per questo c'è la baseline «mai finito» accanto all'accuratezza.
- **Chat senza RAGAS.** Lo scorer della chat controlla numeri, date, parole attese e offerte trovate, non fedeltà e pertinenza del testo libero (ADR 0035): una risposta giusta con una frase inventata accanto passa.
- **Una sola famiglia vera.** Scontrini e volantini del golden set vengono da una famiglia e da tre catene: gli intervalli di confidenza coprono il caso, non la varietà.

## Confronti tra modelli: equi o no

| Confronto | Report | Equo | Perché |
|---|---|---|---|
| Estrazione scontrini: Haiku 5.5 contro Opus 5.5 | `report-ripetizioni-1-2026-12-05.md` | sì | stesso prompt `scontrino-v2`, stessi 10 scontrini, 3 giri completi a testa |
| Estrazione scontrini: Haiku 5.5 contro Sonnet 5.5 | `report-ripetizioni-1-2026-12-05.md` | no | Sonnet copia aliquota IVA e prezzo nel `testo_grezzo`: le righe non si allineano e contano come mancanti (artefatto dello scorer, non errori di lettura) |
| Estrazione scontrini: Haiku 5.5 contro Mistral Small 4 | `report-ripetizioni-1-2026-12-05.md` | no | 2 giri Mistral su 3 parziali (429 e output non valido): gli scontrini mancanti contano come estrazione vuota |
| Volantini: `volantino-v1` contro `volantino-v2` | `report-golden-1-2026-12-02-*.md` | no | la regola v2 è ricavata dalle stesse pagine su cui si misura (ADR 0019) |
| Matching: Haiku 5.5, Opus 5.5, Sonnet 5.5, Mistral Small 4 | `report-ripetizioni-1-2026-12-05.md` | sì | stesso golden set e prompt `matching-v1`, 6 giri a testa; un giro solo oscilla molto |
| Matching: Haiku 5.5 a effort low, high, xhigh | `report-ripetizioni-1-2026-12-05-haiku-*.md` | sì | stesso modello e prompt, 6 giri per effort |
| Matching: Gemini 3.5 Flash-Lite contro Haiku 5.5 xhigh | `report-ripetizioni-1-2026-12-06-openrouter.md` | sì | 6 giri a testa sullo stesso golden set; Gemini via OpenRouter, fuori dalla produzione |
| Estrazione: modelli OpenRouter (GPT-6 Luna, MiMo) contro Haiku 5.5 | `report-ripetizioni-1-2026-12-06-openrouter.md` | no | 1 solo giro valido su 3 per GPT-6 Luna (schema strict e date non valide), MiMo fermato a mano dopo 2 giri |
| Chat: Haiku 5.5 contro Mistral Small 4 | `report-finale-2026-12-08.md` | sì, con riserva | stesso prompt e stesse domande, 3 giri a testa; il prompt è nato con Mistral come unico modello, e le domande sono state viste mentre lo si scriveva |

## Da rigenerare dal Mac

Con le predizioni dell'8/12 in `data/eval-finale/2026-12-08/` e il Postgres usa e getta avviato (eval/README.md), senza chiamare modelli:

```sh
make eval-sim GIORNO=2026-12-08   # 20 semi (SEMI=20), costo zero
uv run spesometro-eval report-finale --predizioni data/eval-finale/2026-12-08 \
  --commit $(git rev-parse --short HEAD) --oggi 2026-12-09
```

Il report che ne esce (`report-finale-2026-12-09.md`) ha tutte le sezioni nuove: cifre errate sulle righe allineate, righe non allineate e i loro intervalli bootstrap per scontrino; Wilson sul totale dei volantini; baseline «mai finito», ±3 giorni e i 20 semi nel magazzino. Una corsa nuova con `make eval` (con le chiavi, < 1 $) li produce tutti insieme. Attenzione: il golden set della chat è ora alla versione 3 (23 domande) mentre le corse della chat dell'8/12 sono su 20 domande con `chat-v2`: per la chat vale il report dell'8/12 finché non si rifà la corsa.
