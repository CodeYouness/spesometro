# Report eval: scontrini e volantini

Golden set: versione 1, data 2026-12-01.
Scontrini annotati: 10. Pagine di volantino annotate: 7.

## Limiti del golden set

- Annotazioni precompilate da un modello e verificate a mano: un errore sistematico del modello può essere sfuggito alla verifica e favorirlo nel confronto.
- Nessuno scontrino Eurospin o Coop: le catene presenti sono Lidl, Conad e Iperlando.
- Solo 10 scontrini: le percentuali per campo hanno un'incertezza ampia e differenze di pochi punti non sono significative.
- Le offerte dei volantini non sono incluse in questa misura.

## claude-haiku-5-5 (prompt scontrino-v2)

### Scontrini

Scontrini valutati: 10 su 10.
Le annotazioni senza predizione contano come estrazione vuota: offerte, righe e campi numerici annotati risultano mancanti, quindi pesano su recall, accuratezza e cifre errate.

Criteri: un valore conta se è identico all'annotazione. Le righe si allineano per sequenza sul testo normalizzato (maiuscole, spazi e punteggiatura non contano), ma `testo_grezzo` si confronta carattere per carattere: un refuso nel testo di una riga la fa contare come mancante più inventata.

| Metrica | Valore |
|---|---|
| Accuratezza `catena` | 100,0% |
| Accuratezza `data` | 90,0% |
| Accuratezza `ora` | 70,0% |
| Accuratezza `totale` | 100,0% |
| Accuratezza `testo_grezzo` | 94,9% |
| Accuratezza `quantita` | 94,9% |
| Accuratezza `prezzo` | 94,9% |
| Accuratezza `sconto` | 94,9% |
| Tasso di cifre errate | 9,4% |
| Costo totale (USD) | 0.0181445 |
| Costo medio per elemento (USD) | 0.001814 |
| Tempo medio per elemento (s) | 6.5 |
