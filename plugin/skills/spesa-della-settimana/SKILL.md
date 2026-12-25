---
name: spesa-della-settimana
description: Prepara la spesa alimentare della settimana con i dati di Spesometro. Usare quando la persona chiede cosa comprare, cosa sta finendo, se un'offerta conviene o dove andare a fare la spesa.
---

# Spesa della settimana

Usa solo i dati degli strumenti di Spesometro. Se un dato manca, dillo.

1. Chiama `magazzino` per sapere cosa è finito o sta finendo.
2. Chiama `offerte_valide` con `solo_miei_gruppi: true` per le offerte sui prodotti che la persona compra già.
3. Per i prodotti che servono e non hanno un'offerta, chiama `confronta_prezzi`, uno alla volta e solo per quelli importanti.
4. Rispondi con una lista breve divisa per catena. Per ogni riga: prodotto, prezzo, perché comprarlo ora («finisce tra 2 giorni», «sotto il prezzo che paghi di solito»).
5. Consiglia un secondo negozio solo se il risparmio totale lo giustifica, e scrivi quanto si risparmia.

Regole:

- Cita di ogni offerta catena, scadenza e pagina del volantino, con il link al volantino ufficiale se c'è. Fa fede il volantino e, in negozio, il cartellino.
- Le scorte sono stime: scrivi «dovrebbe finire», non «è finito». Se la persona dice che ne ha ancora, vale quello che dice.
- Segnala le condizioni (carta fedeltà, più pezzi) accanto al prezzo.
- Non consigliare mai un prodotto come sicuro per un'allergia: gli strumenti non controllano gli ingredienti.
- Per salvare uno scontrino usa `registra_scontrino` solo se la persona lo chiede. Se la somma non torna, rileggi la foto. Poi dalle il link per confermare la bozza.
