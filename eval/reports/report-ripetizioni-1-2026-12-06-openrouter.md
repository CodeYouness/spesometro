# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `google--gemini-3.1-flash-lite` 6, `google--gemini-3.5-flash-lite` 6, `openai--gpt-6-luna` 6, `openai--gpt-6-luna-pro` 6, `qwen--qwen3-vl-8b-instruct` 6, `xiaomi--mimo-v2.6-flash` 2.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `google--gemini-3.1-flash-lite` | `google--gemini-3.5-flash-lite` | `openai--gpt-6-luna` | `openai--gpt-6-luna-pro` | `qwen--qwen3-vl-8b-instruct` | `xiaomi--mimo-v2.6-flash` |
|---|---|---|---|---|---|---|
| F1 prodotto (%) | 55,8 ± 1,0 (55,2–57,1, 6 giri) | 83,6 ± 2,0 (80,0–84,8, 6 giri) | 80,6 ± 10,4 (59,3–84,8, 6 giri) | 80,6 ± 10,4 (59,3–84,8, 6 giri) | 62,0 ± 12,8 (50,0–80,0, 6 giri) | 41,7 (1 giro) |
| Precision prodotto (%) | 54,6 ± 2,0 (53,3–57,1, 6 giri) | 71,9 ± 3,0 (66,7–73,7, 6 giri) | 71,7 ± 5,0 (61,5–73,7, 6 giri) | 71,7 ± 5,0 (61,5–73,7, 6 giri) | 56,9 ± 7,0 (50,0–66,7, 6 giri) | 50,0 (1 giro) |
| Recall prodotto (%) | 57,1 ± 0,0 (57,1–57,1, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 92,9 ± 17,5 (57,1–100,0, 6 giri) | 92,9 ± 17,5 (57,1–100,0, 6 giri) | 69,0 ± 21,5 (50,0–100,0, 6 giri) | 35,7 (1 giro) |
| F1 gruppo (%) | 70,2 ± 5,4 (61,5–75,3, 6 giri) | 89,5 ± 5,2 (81,0–95,6, 6 giri) | 57,0 ± 6,7 (43,3–60,0, 6 giri) | 56,7 ± 6,6 (43,3–59,7, 6 giri) | 28,1 ± 7,4 (21,6–40,4, 6 giri) | 35,1 (1 giro) |
| Precision gruppo (%) | 70,8 ± 9,7 (56,1–84,2, 6 giri) | 99,6 ± 1,1 (97,4–100,0, 6 giri) | 98,6 ± 3,5 (91,3–100,0, 6 giri) | 98,5 ± 3,7 (90,9–100,0, 6 giri) | 23,5 ± 11,0 (15,8–42,9, 6 giri) | 100,0 (1 giro) |
| Recall gruppo (%) | 70,2 ± 2,7 (68,1–74,5, 6 giri) | 81,6 ± 8,3 (68,1–91,5, 6 giri) | 40,4 ± 6,3 (27,7–44,7, 6 giri) | 40,1 ± 6,1 (27,7–42,6, 6 giri) | 39,0 ± 5,5 (34,0–46,8, 6 giri) | 21,3 (1 giro) |
| Accuracy coppie «stesso gruppo» (%) | 79,0 ± 4,1 (76,0–86,0, 6 giri) | 89,7 ± 3,4 (84,0–94,0, 6 giri) | 70,3 ± 5,1 (60,0–74,0, 6 giri) | 70,0 ± 4,9 (60,0–72,0, 6 giri) | 63,3 ± 2,7 (60,0–66,0, 6 giri) | 50,0 (1 giro) |
| Risolte dal modello, tra i candidati (%) | 5,1 ± 0,0 (5,1–5,1, 6 giri) | 4,3 ± 0,7 (3,8–5,1, 6 giri) | 3,8 ± 0,0 (3,8–3,8, 6 giri) | 3,8 ± 0,0 (3,8–3,8, 6 giri) | 4,7 ± 0,7 (3,8–5,1, 6 giri) | 3,8 (1 giro) |
| Risolte dal modello, prodotto nuovo (%) | 73,5 ± 1,8 (71,8–75,6, 6 giri) | 81,0 ± 2,1 (76,9–82,1, 6 giri) | 80,3 ± 4,2 (71,8–82,1, 6 giri) | 80,3 ± 4,2 (71,8–82,1, 6 giri) | 74,8 ± 2,4 (71,8–78,2, 6 giri) | 60,3 (1 giro) |
| Rimaste da abbinare (%) | 7,3 ± 1,8 (5,1–9,0, 6 giri) | 0,6 ± 1,6 (0,0–3,8, 6 giri) | 1,7 ± 4,2 (0,0–10,3, 6 giri) | 1,7 ± 4,2 (0,0–10,3, 6 giri) | 6,4 ± 2,1 (3,8–9,0, 6 giri) | 21,8 (1 giro) |
| Costo per rigioco (USD) | 0,0222 ± 0,0002 (0,0220–0,0224, 6 giri) | 0,0334 ± 0,0017 (0,0302–0,0347, 6 giri) | 0,0095 ± 0,0003 (0,0093–0,0100, 6 giri) | 0,0286 ± 0,0006 (0,0279–0,0296, 6 giri) | 0,0117 ± 0,0001 (0,0116–0,0119, 6 giri) | 0,0592 (1 giro) |
| Tempo per rigioco (s) | 47 ± 16 (30–62, 6 giri) | 29 ± 2 (25–31, 6 giri) | 77 ± 6 (72–84, 6 giri) | 155 ± 5 (148–162, 6 giri) | 102 ± 8 (90–110, 6 giri) | 886 (1 giro) |

## Estrazione

Scontrini annotati: 10. Pagine annotate: 7. Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.

| Metrica | `google--gemini-3.1-flash-lite` | `google--gemini-3.5-flash-lite` | `openai--gpt-6-luna` | `openai--gpt-6-luna-pro` | `qwen--qwen3-vl-8b-instruct` | `xiaomi--mimo-v2.6-flash` |
|---|---|---|---|---|---|---|
| Scontrini: accuratezza `totale` (%) | 83,3 ± 5,8 (80,0–90,0, 3 giri) | 96,7 ± 5,8 (90,0–100,0, 3 giri) | 10,0 (1 giro) | 10,0 (1 giro) | 20,0 ± 0,0 (20,0–20,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 2 giri) |
| Scontrini: accuratezza `data` (%) | 83,3 ± 5,8 (80,0–90,0, 3 giri) | 93,3 ± 5,8 (90,0–100,0, 3 giri) | 10,0 (1 giro) | 10,0 (1 giro) | 20,0 ± 0,0 (20,0–20,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 2 giri) |
| Scontrini: accuratezza `testo_grezzo` (%) | 76,5 ± 2,0 (74,4–78,2, 3 giri) | 73,5 ± 18,9 (59,0–94,9, 3 giri) | 6,4 (1 giro) | 16,7 (1 giro) | 22,2 ± 0,7 (21,8–23,1, 3 giri) | 1,3 ± 1,8 (0,0–2,6, 2 giri) |
| Scontrini: accuratezza `prezzo` (%) | 73,1 ± 3,4 (69,2–75,6, 3 giri) | 73,5 ± 18,9 (59,0–94,9, 3 giri) | 6,4 (1 giro) | 16,7 (1 giro) | 22,2 ± 0,7 (21,8–23,1, 3 giri) | 1,3 ± 1,8 (0,0–2,6, 2 giri) |
| Scontrini: tasso di cifre errate (%) | 27,3 ± 1,6 (25,7–28,9, 3 giri) | 37,1 ± 23,0 (10,5–51,5, 3 giri) | 93,5 (1 giro) | 83,8 (1 giro) | 79,8 ± 0,8 (78,9–80,3, 3 giri) | 97,3 ± 0,9 (96,6–97,9, 2 giri) |
| Scontrini: costo per giro (USD) | 0,0511 ± 0,0322 (0,0232–0,0864, 3 giri) | 0,0350 ± 0,0021 (0,0326–0,0368, 3 giri) | 0,0016 (1 giro) | 0,0049 (1 giro) | 0,0092 ± 0,0000 (0,0092–0,0092, 3 giri) | 0,0329 ± 0,0110 (0,0251–0,0407, 2 giri) |
| Volantini: precision gate (%) | 98,0 ± 0,0 (98,0–98,0, 3 giri) | 96,7 ± 1,2 (96,0–98,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 98,4 ± 1,4 (97,3–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 98,3 ± 2,4 (96,6–100,0, 2 giri) |
| Volantini: recall gate (%) | 97,3 ± 1,2 (96,0–98,0, 3 giri) | 96,7 ± 1,2 (96,0–98,0, 3 giri) | 64,0 ± 0,0 (64,0–64,0, 3 giri) | 82,7 ± 9,2 (72,0–88,0, 3 giri) | 76,0 ± 0,0 (76,0–76,0, 3 giri) | 42,0 ± 19,8 (28,0–56,0, 2 giri) |
| Volantini: precision severo (%) | 22,1 ± 0,3 (22,0–22,4, 3 giri) | 30,0 ± 11,1 (20,0–42,0, 3 giri) | 18,8 ± 0,0 (18,8–18,8, 3 giri) | 16,2 ± 4,7 (13,3–21,6, 3 giri) | 0,0 ± 0,0 (0,0–0,0, 3 giri) | 0,0 ± 0,0 (0,0–0,0, 2 giri) |
| Volantini: costo per giro (USD) | 0,0141 ± 0,0001 (0,0140–0,0142, 3 giri) | 0,0295 ± 0,0002 (0,0293–0,0297, 3 giri) | 0,0080 ± 0,0001 (0,0080–0,0082, 3 giri) | 0,0216 ± 0,0001 (0,0216–0,0217, 3 giri) | 0,0066 ± 0,0000 (0,0066–0,0066, 3 giri) | 0,0064 ± 0,0047 (0,0032–0,0097, 2 giri) |

## Note di lettura (6/12)

- Giri via OpenRouter (solo eval), con `data_collection: deny` e ZDR. Spesa calcolata dai prezzi di listino OpenRouter: circa 1,30 USD in tutto.
- Confronto con Haiku 5.5 (`report-ripetizioni-1-2026-12-05-haiku-xhigh.md` per il matching, `report-ripetizioni-1-2026-12-05.md` per l'estrazione a effort medium):
  - **Matching:** solo Gemini 3.5 Flash-Lite è alla pari con Haiku xhigh: F1 prodotto 83,6 ± 2,0 contro 86,3 ± 3,5, F1 gruppo 89,5 contro 89,6, costo 0,033 contro 0,035 USD. È però circa 8 volte più veloce: 29 s contro 251 s a rigioco. Tutti gli altri modelli restano sotto.
  - **Estrazione:** nessun modello supera Haiku medium. Sugli scontrini, accuratezza del totale 100% per Haiku e 96,7% per Gemini 3.5. Sui volantini, precision severa 34% per Haiku e 30% per Gemini 3.5.
- gpt-6-luna e gpt-6-luna-pro: buoni sui gruppi (precision 98–99%) ma recall dei gruppi al 40%. Sugli scontrini 1 solo giro valido su 3 per modello: gli altri falliscono per date non valide (`data: value_error`). Per i modelli OpenAI lo schema strict rende obbligatori tutti i campi; il primo giro sui volantini era fallito per questo, a costo zero, ed è stato rifatto.
- MiMo v2.6 Flash: ha fatto solo 1 giro di matching e 2 di estrazione; molto lento (886 s a rigioco), fermato a mano.
- Esito: i default restano quelli dell'ADR 0027. Passare a Gemini richiederebbe un nuovo provider in produzione, un ADR e la dichiarazione del trasferimento a Google in `/privacy`, a meno di due settimane dal freeze, per una qualità pari a quella di Haiku.
