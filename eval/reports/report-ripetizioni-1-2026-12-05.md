# Report eval: ripetizioni per modello

Golden set: versione 1, data 2026-12-01.
Giri per modello: `claude-haiku-5-5` 6, `claude-opus-5-5` 6, `claude-sonnet-5-5` 6, `mistral-small-2603` 6.

## Matching

Ogni cella: media ± deviazione standard campionaria (minimo–massimo, giri). Stesse metriche e criteri del report del matching (ADR 0021).

| Metrica | `claude-haiku-5-5` | `claude-opus-5-5` | `claude-sonnet-5-5` | `mistral-small-2603` |
|---|---|---|---|---|
| F1 prodotto (%) | 72,1 ± 14,0 (59,3–84,8, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 84,5 ± 2,4 (80,0–87,5, 6 giri) | 52,4 ± 4,8 (43,5–55,2, 6 giri) |
| Precision prodotto (%) | 67,6 ± 6,7 (61,5–73,7, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 73,2 ± 3,6 (66,7–77,8, 6 giri) | 53,1 ± 1,8 (50,0–55,6, 6 giri) |
| Recall prodotto (%) | 78,6 ± 23,5 (57,1–100,0, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 52,4 ± 8,7 (35,7–57,1, 6 giri) |
| F1 gruppo (%) | 85,4 ± 9,5 (69,9–93,2, 6 giri) | 87,3 ± 2,0 (83,1–88,1, 6 giri) | 84,0 ± 0,0 (84,0–84,0, 6 giri) | 77,0 ± 11,0 (57,1–86,7, 6 giri) |
| Precision gruppo (%) | 94,0 ± 9,4 (80,6–100,0, 6 giri) | 98,0 ± 4,9 (88,1–100,0, 6 giri) | 100,0 ± 0,0 (100,0–100,0, 6 giri) | 87,5 ± 21,1 (49,2–100,0, 6 giri) |
| Recall gruppo (%) | 78,4 ± 10,1 (61,7–87,2, 6 giri) | 78,7 ± 0,0 (78,7–78,7, 6 giri) | 72,3 ± 0,0 (72,3–72,3, 6 giri) | 70,6 ± 5,3 (61,7–76,6, 6 giri) |
| Accuracy coppie «stesso gruppo» (%) | 81,0 ± 5,5 (74,0–88,0, 6 giri) | 91,3 ± 1,6 (88,0–92,0, 6 giri) | 86,0 ± 0,0 (86,0–86,0, 6 giri) | 72,0 ± 12,8 (52,0–86,0, 6 giri) |
| Risolte dal modello, tra i candidati (%) | 3,8 ± 0,0 (3,8–3,8, 6 giri) | 1,3 ± 0,0 (1,3–1,3, 6 giri) | 4,1 ± 0,5 (3,8–5,1, 6 giri) | 4,7 ± 1,0 (2,6–5,1, 6 giri) |
| Risolte dal modello, prodotto nuovo (%) | 73,7 ± 3,1 (70,5–78,2, 6 giri) | 84,6 ± 0,0 (84,6–84,6, 6 giri) | 81,6 ± 0,7 (80,8–82,1, 6 giri) | 69,9 ± 7,0 (56,4–74,4, 6 giri) |
| Rimaste da abbinare (%) | 8,3 ± 3,1 (3,8–11,5, 6 giri) | 0,0 ± 0,0 (0,0–0,0, 6 giri) | 0,2 ± 0,5 (0,0–1,3, 6 giri) | 12,0 ± 9,0 (6,4–29,5, 6 giri) |
| Costo per rigioco (USD) | 0,0156 ± 0,0006 (0,0148–0,0163, 6 giri) | 0,5029 ± 0,0035 (0,4983–0,5061, 6 giri) | 0,1919 ± 0,0005 (0,1912–0,1924, 6 giri) | 0,0077 ± 0,0003 (0,0073–0,0079, 6 giri) |
| Tempo per rigioco (s) | 108 ± 11 (93–123, 6 giri) | 134 ± 3 (129–139, 6 giri) | 54 ± 1 (52–55, 6 giri) | 39 ± 2 (37–41, 6 giri) |

## Estrazione

Scontrini annotati: 10. Pagine annotate: 7. Stessi criteri del report dell'estrazione (ADR 0015); ogni cella come sopra.

| Metrica | `claude-haiku-5-5` | `claude-opus-5-5` | `claude-sonnet-5-5` | `mistral-small-2603` |
|---|---|---|---|---|
| Scontrini: accuratezza `totale` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 73,3 ± 30,6 (40,0–100,0, 3 giri) |
| Scontrini: accuratezza `data` (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 6,7 ± 5,8 (0,0–10,0, 3 giri) |
| Scontrini: accuratezza `testo_grezzo` (%) | 89,7 ± 11,2 (76,9–97,4, 3 giri) | 97,9 ± 0,7 (97,4–98,7, 3 giri) | 10,7 ± 7,4 (6,4–19,2, 3 giri) | 53,8 ± 29,6 (23,1–82,1, 3 giri) |
| Scontrini: accuratezza `prezzo` (%) | 89,7 ± 11,2 (76,9–97,4, 3 giri) | 98,3 ± 0,7 (97,4–98,7, 3 giri) | 10,7 ± 7,4 (6,4–19,2, 3 giri) | 53,8 ± 29,6 (23,1–82,1, 3 giri) |
| Scontrini: tasso di cifre errate (%) | 16,8 ± 17,0 (4,8–36,2, 3 giri) | 3,2 ± 1,4 (2,4–4,8, 3 giri) | 92,2 ± 4,2 (87,3–94,6, 3 giri) | 54,1 ± 22,8 (33,1–78,3, 3 giri) |
| Scontrini: costo per giro (USD) | 0,0182 ± 0,0003 (0,0181–0,0185, 3 giri) | 0,5812 ± 0,0008 (0,5804–0,5820, 3 giri) | 0,2905 ± 0,0006 (0,2898–0,2911, 3 giri) | 0,0212 ± 0,0078 (0,0126–0,0278, 3 giri) |
| Volantini: precision gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 99,3 ± 1,2 (98,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 91,8 (1 giro) |
| Volantini: recall gate (%) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 99,3 ± 1,2 (98,0–100,0, 3 giri) | 100,0 ± 0,0 (100,0–100,0, 3 giri) | 90,0 (1 giro) |
| Volantini: precision severo (%) | 34,0 ± 7,2 (28,0–42,0, 3 giri) | 63,3 ± 9,2 (58,0–74,0, 3 giri) | 0,0 ± 0,0 (0,0–0,0, 3 giri) | 0,0 (1 giro) |
| Volantini: costo per giro (USD) | 0,0115 ± 0,0002 (0,0113–0,0117, 3 giri) | 0,3278 ± 0,0027 (0,3255–0,3307, 3 giri) | 0,1209 ± 0,0010 (0,1198–0,1218, 3 giri) | 0,0068 (1 giro) |

## Note di lettura (5/12)

- **Costo totale delle ripetizioni: 8,43 USD** (Opus 5,74, Sonnet 2,39, Haiku 0,18, Mistral 0,11), sul credito promozionale API.
- **Matching:** il giro singolo del report precedente (Haiku 84,8% di F1 prodotto) era un giro fortunato: su 6 giri Haiku fa 72,1% ± 14,0, con recall prodotto tra 57% e 100%. Opus è stabile al 100% di F1 prodotto e alla migliore accuracy sulle coppie (91,3%), a 0,50 USD per rigioco (~32 volte Haiku). Sonnet sta in mezzo (84,5% ± 2,4) a 0,19 USD. Mistral resta il più debole sul prodotto (52,4%) e il più variabile sul gruppo.
- **Estrazione, Sonnet:** le accuratezze di `testo_grezzo` e `prezzo` basse (10,7%) e la precision severa a 0% sono un artefatto: Sonnet copia nel testo della riga anche aliquota IVA e prezzo (`LATTE IT PS NO OGM 4% 0,99`), le righe non si allineano col golden set e contano come mancanti. I prezzi estratti sono giusti (verificato su `2026-09-14_lidl`). Non è un confronto valido senza adattare il prompt.
- **Estrazione, Mistral:** i giri 1 e 2 sono parziali (4 e 8 predizioni su 17) per i 429 di Mistral e un output non valido: gli elementi mancanti contano come estrazione vuota e abbassano le medie. Solo il giro 3 è completo. Mistral lascia spesso `data` vuota.
- **Estrazione, Opus:** il migliore sugli scontrini (cifre errate 3,2% contro 16,8% di Haiku) a 0,58 USD per 10 scontrini (~32 volte Haiku).
- Nessun cambio ai default di produzione: la scelta resta di Youness (Opus 5.5 e Sonnet 5.5 erano già nel listino Anthropic al 3/11, quindi usciti da più di 30 giorni: ADR 0002 non li esclude).
