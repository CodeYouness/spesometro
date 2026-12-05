# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `claude-haiku-5-5` 6.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `claude-haiku-5-5` |
|---|---|
| F1 prodotto (%) | 72,1 ± 14,0 (59,3–84,8, 6 giri) |
| Precision prodotto (%) | 67,6 ± 6,7 (61,5–73,7, 6 giri) |
| Recall prodotto (%) | 78,6 ± 23,5 (57,1–100,0, 6 giri) |
| F1 gruppo (%) | 89,9 ± 4,5 (85,4–96,7, 6 giri) |
| Precision gruppo (%) | 100,0 ± 0,0 (100,0–100,0, 6 giri) |
| Recall gruppo (%) | 81,9 ± 7,5 (74,5–93,6, 6 giri) |
| Accuracy coppie «stesso gruppo» (%) | 85,7 ± 5,3 (82,0–96,0, 6 giri) |
| Risolte dal modello, tra i candidati (%) | 3,8 ± 0,0 (3,8–3,8, 6 giri) |
| Risolte dal modello, prodotto nuovo (%) | 75,6 ± 3,8 (71,8–82,1, 6 giri) |
| Rimaste da abbinare (%) | 6,4 ± 3,8 (0,0–10,3, 6 giri) |
| Costo per rigioco (USD) | 0,0211 ± 0,0015 (0,0193–0,0231, 6 giri) |
| Tempo per rigioco (s) | 140 ± 13 (124–155, 6 giri) |

## Estrazione

Scontrini annotati: 10. Pagine annotate: 7. Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.

| Metrica | `claude-haiku-5-5` |
|---|---|
| Scontrini: accuratezza `totale` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `data` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `testo_grezzo` (%) | 90,2 ± 7,1 (82,1–94,9, 3 giri) |
| Scontrini: accuratezza `prezzo` (%) | 90,2 ± 7,1 (82,1–94,9, 3 giri) |
| Scontrini: tasso di cifre errate (%) | 16,8 ± 11,0 (9,4–29,4, 3 giri) |
| Scontrini: costo per giro (USD) | 0,0195 ± 0,0001 (0,0194–0,0196, 3 giri) |
| Volantini: precision gate (%) | 99,3 ± 1,2 (98,0–100,0, 3 giri) |
| Volantini: recall gate (%) | 99,3 ± 1,2 (98,0–100,0, 3 giri) |
| Volantini: precision severo (%) | 52,7 ± 10,3 (44,0–64,0, 3 giri) |
| Volantini: costo per giro (USD) | 0,0140 ± 0,0005 (0,0134–0,0143, 3 giri) |
