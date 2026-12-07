# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `claude-haiku-5-5` 6.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `claude-haiku-5-5` |
|---|---|
| F1 prodotto (%) | 79,1 ± 15,9 (59,3–93,3, 6 giri) |
| Precision prodotto (%) | 74,2 ± 11,6 (61,5–87,5, 6 giri) |
| Recall prodotto (%) | 85,7 ± 22,1 (57,1–100,0, 6 giri) |
| F1 gruppo (%) | 83,2 ± 6,5 (72,7–89,8, 6 giri) |
| Precision gruppo (%) | 92,0 ± 6,7 (86,3–100,0, 6 giri) |
| Recall gruppo (%) | 77,7 ± 14,2 (59,6–93,6, 6 giri) |
| Accuracy coppie «stesso gruppo» (%) | 86,7 ± 5,3 (80,0–92,0, 6 giri) |
| Risolte dal modello, tra i candidati (%) | 3,4 ± 0,7 (2,6–3,8, 6 giri) |
| Risolte dal modello, prodotto nuovo (%) | 79,3 ± 3,9 (73,1–83,3, 6 giri) |
| Rimaste da abbinare (%) | 3,2 ± 3,8 (0,0–9,0, 6 giri) |
| Costo per rigioco (USD) | 0,0133 ± 0,0007 (0,0122–0,0144, 6 giri) |
| Tempo per rigioco (s) | 73 ± 5 (67–81, 6 giri) |

## Estrazione

Nessuna predizione dell'estrazione nei giri.
