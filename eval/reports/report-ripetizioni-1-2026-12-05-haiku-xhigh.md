# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `claude-haiku-5-5` 6.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `claude-haiku-5-5` |
|---|---|
| F1 prodotto (%) | 86,3 ± 3,5 (84,8–93,3, 6 giri) |
| Precision prodotto (%) | 76,0 ± 5,6 (73,7–87,5, 6 giri) |
| Recall prodotto (%) | 100,0 ± 0,0 (100,0–100,0, 6 giri) |
| F1 gruppo (%) | 89,6 ± 4,4 (83,3–93,2, 6 giri) |
| Precision gruppo (%) | 99,1 ± 2,2 (94,6–100,0, 6 giri) |
| Recall gruppo (%) | 81,9 ± 6,3 (74,5–87,2, 6 giri) |
| Accuracy coppie «stesso gruppo» (%) | 89,3 ± 2,7 (86,0–94,0, 6 giri) |
| Risolte dal modello, tra i candidati (%) | 3,6 ± 0,5 (2,6–3,8, 6 giri) |
| Risolte dal modello, prodotto nuovo (%) | 81,4 ± 1,6 (78,2–82,1, 6 giri) |
| Rimaste da abbinare (%) | 0,9 ± 2,1 (0,0–5,1, 6 giri) |
| Costo per rigioco (USD) | 0,0351 ± 0,0025 (0,0319–0,0386, 6 giri) |
| Tempo per rigioco (s) | 251 ± 21 (228–281, 6 giri) |

## Estrazione

Scontrini annotati: 10. Pagine annotate: 7. Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.

| Metrica | `claude-haiku-5-5` |
|---|---|
| Scontrini: accuratezza `totale` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `data` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Scontrini: accuratezza `testo_grezzo` (%) | 91,0 ± 8,9 (80,8–96,2, 3 giri) |
| Scontrini: accuratezza `prezzo` (%) | 91,0 ± 8,9 (80,8–96,2, 3 giri) |
| Scontrini: tasso di cifre errate (%) | 15,1 ± 13,9 (7,1–31,1, 3 giri) |
| Scontrini: costo per giro (USD) | 0,0243 ± 0,0006 (0,0238–0,0250, 3 giri) |
| Volantini: precision gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Volantini: recall gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) |
| Volantini: precision severo (%) | 69,3 ± 4,2 (66,0–74,0, 3 giri) |
| Volantini: costo per giro (USD) | 0,0207 ± 0,0003 (0,0204–0,0210, 3 giri) |
