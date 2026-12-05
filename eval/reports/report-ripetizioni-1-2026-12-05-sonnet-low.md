# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `claude-sonnet-5-5` 6.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `claude-sonnet-5-5` |
|---|---|
| F1 prodotto (%) | 94,9 ± 7,8 (84,8–100,0, 6 giri) |
| Precision prodotto (%) | 91,2 ± 13,6 (73,7–100,0, 6 giri) |
| Recall prodotto (%) | 100,0 ± 0,0 (100,0–100,0, 6 giri) |
| F1 gruppo (%) | 80,3 ± 9,1 (61,8–84,0, 6 giri) |
| Precision gruppo (%) | 100,0 ± 0,0 (100,0–100,0, 6 giri) |
| Recall gruppo (%) | 67,7 ± 11,3 (44,7–72,3, 6 giri) |
| Accuracy coppie «stesso gruppo» (%) | 84,0 ± 4,9 (74,0–86,0, 6 giri) |
| Risolte dal modello, tra i candidati (%) | 2,1 ± 1,3 (1,3–3,8, 6 giri) |
| Risolte dal modello, prodotto nuovo (%) | 83,8 ± 1,3 (82,1–84,6, 6 giri) |
| Rimaste da abbinare (%) | 0,0 ± 0,0 (0,0–0,0, 6 giri) |
| Costo per rigioco (USD) | 0,1940 ± 0,0024 (0,1922–0,1988, 6 giri) |
| Tempo per rigioco (s) | 52 ± 1 (51–53, 6 giri) |

## Estrazione

Scontrini annotati: 10. Pagine annotate: 7. Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.

| Metrica | `claude-sonnet-5-5` |
|---|---|
| Scontrini: accuratezza `totale` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `data` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `testo_grezzo` (%) | 7,7 ± 2,2 (6,4–10,3, 3 giri) |
| Scontrini: accuratezza `prezzo` (%) | 7,7 ± 2,2 (6,4–10,3, 3 giri) |
| Scontrini: tasso di cifre errate (%) | 93,9 ± 1,2 (92,5–94,6, 3 giri) |
| Scontrini: costo per giro (USD) | 0,2906 ± 0,0001 (0,2905–0,2908, 3 giri) |
| Volantini: precision gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Volantini: recall gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Volantini: precision severo (%) | 0,0 ± 0,0 (0,0–0,0, 3 giri) |
| Volantini: costo per giro (USD) | 0,1163 ± 0,0009 (0,1152–0,1168, 3 giri) |
