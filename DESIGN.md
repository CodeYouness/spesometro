---
version: alpha
name: Scaffale
description: "Spesometro: l'offerta è un cartellino da scaffale, la lista è uno scontrino che approvi tu."
colors:
  banco: "#E4E5E2"
  carta: "#FFFFFF"
  inchiostro: "#16161A"
  inchiostro-2: "#56534C"
  riga: "#CFCBC1"
  giallo-offerta: "#FFD60A"
  rosso-prezzo: "#A1260D"
  grigio-stima: "#66625A"
  blu-penna: "#1B3FA6"
  demo-testo: "#7A5200"
  demo-fondo: "#FFF4C2"
  primary: "#16161A"
  secondary: "#1B3FA6"
  surface: "#FFFFFF"
  background: "#E4E5E2"
  error: "#A1260D"
typography:
  prezzo:
    fontFamily: Archivo
    fontSize: 56px
    fontWeight: 800
    lineHeight: 0.9
    fontStretch: 62%
  prezzo-telefono:
    fontFamily: Archivo
    fontSize: 40px
    fontWeight: 800
    lineHeight: 0.9
    fontStretch: 62%
  titolo-pagina:
    fontFamily: Archivo
    fontSize: 44px
    fontWeight: 800
    lineHeight: 0.95
    fontStretch: 62%
  titolo-telefono:
    fontFamily: Archivo
    fontSize: 32px
    fontWeight: 800
    lineHeight: 1
    fontStretch: 62%
  prezzo-riga:
    fontFamily: Archivo
    fontSize: 24px
    fontWeight: 800
    lineHeight: 1
    fontStretch: 62%
  titolo-sezione:
    fontFamily: Archivo
    fontSize: 20px
    fontWeight: 600
    lineHeight: 1.3
  testo:
    fontFamily: Archivo
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.5
  testo-piccolo:
    fontFamily: Archivo
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.5
  mono:
    fontFamily: Martian Mono
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.6
    fontStretch: 75%
  etichetta:
    fontFamily: Martian Mono
    fontSize: 11px
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: 0.08em
    fontStretch: 75%
rounded:
  none: 0px
  sm: 2px
spacing:
  "1": 4px
  "2": 8px
  "3": 12px
  "4": 16px
  "6": 24px
  "10": 40px
components:
  bottone-primario:
    backgroundColor: "{colors.inchiostro}"
    textColor: "{colors.carta}"
    rounded: "{rounded.sm}"
    typography: "{typography.testo-piccolo}"
    padding: 10px 16px
  bottone-secondario:
    backgroundColor: transparent
    textColor: "{colors.blu-penna}"
    typography: "{typography.testo-piccolo}"
  cartellino-conviene:
    backgroundColor: "{colors.giallo-offerta}"
    textColor: "{colors.inchiostro}"
    rounded: "{rounded.none}"
    padding: 16px
  cartellino:
    backgroundColor: "{colors.carta}"
    textColor: "{colors.inchiostro}"
    rounded: "{rounded.none}"
    padding: 16px
  scontrino:
    backgroundColor: "{colors.carta}"
    textColor: "{colors.inchiostro}"
    rounded: "{rounded.none}"
    padding: 16px
  etichetta-macchina:
    backgroundColor: "{colors.carta}"
    textColor: "{colors.grigio-stima}"
    typography: "{typography.etichetta}"
    rounded: "{rounded.none}"
  fascia-demo:
    backgroundColor: "{colors.demo-fondo}"
    textColor: "{colors.demo-testo}"
    typography: "{typography.etichetta}"
---

# DESIGN.md — «Scaffale»

Sistema visivo di Spesometro. Scelto da Youness l'8/12/2026 tra tre direzioni (ricerca e mockup in `.scratch/design-ui/`; ADR 0032). Il codice lo applica da `apps/web/src/spesometro_web/stile/`: token in `tema.py`, regole in `static/scaffale.css`. Se un valore cambia, cambia qui e lì nello stesso commit.

## Overview

L'offerta è un **cartellino da scaffale**: prezzo grande, prezzo al chilo piccolo, come per legge sugli scaffali italiani (Codice del consumo, artt. 14–15). La lista è uno **scontrino** per catena, che resta tratteggiato finché non lo approvi. Il magazzino e le offerte complete sono un **registro**: una riga per voce.

La frase guida del progetto («l'LLM serve per il linguaggio, il codice deterministico prende le decisioni; ogni numero porta una confidenza e una fonte») diventa una regola visiva:

- **nero stampato e tratteggio** = l'ha deciso la macchina e nessuno l'ha rivisto;
- **blu penna e bordo pieno** = l'hai confermato tu (o puoi agire: i link);
- **giallo** = conviene. Nient'altro è giallo.

Tono: asciutto, tipografico, come la grafica italiana della spesa (Albe Steiner per Coop, Noorda per la segnaletica). Due soli gesti fisici, il cartellino e lo scontrino; tutto il resto è piatto.

## Colors

- `banco` è il fondo della pagina, il piano su cui stanno le carte: il grigio freddo della lamiera dello scaffale, non un beige (il detector di Impeccable segnala il fondo crema come scelta di riflesso; cambiato l'8/12 da #ECE8DF); `carta` è il bianco di cartellini, scontrini e righe.
- `inchiostro` per testo, prezzi e bottoni primari; `inchiostro-2` per il testo secondario e «nella norma».
- `riga` solo per filetti e tratteggi, e per la parte «uguali» della barra di `/prezzi`; mai per testo.
- `giallo-offerta` **solo** come fondo del verdetto «conviene». Contare i gialli in una schermata: se uno non è un verdetto, va tolto.
- `rosso-prezzo` per «non conviene» ed errori.
- `grigio-stima` per «storico insufficiente», stime provvisorie e dati della macchina non rivisti. Mai come testo sul giallo (4,3:1, non passa AA).
- `blu-penna` per ciò che ha fatto o può fare una persona: link, approvato, rivisto.
- Le catene (Lidl, Eurospin, Coop) **non hanno colore**: nome in maiuscolo e posizione. Il giallo pieno ricorda i loro marchi e resta sul verdetto.

Contrasti (WCAG 2): inchiostro su carta 18,0; su banco 14,3; su giallo 12,8. Blu penna su carta 9,1. Rosso su carta 7,5. Grigio-stima su carta 6,1, su banco 4,8.

## Typography

- **Archivo** (variabile, larghezza 62–125, peso 100–900, SIL OFL): stretto e nero (larghezza 62, peso 800) per prezzi e titoli, normale per il testo.
- **Martian Mono** (variabile, larghezza 75–112,5, SIL OFL) a larghezza 75: scontrini, quantità, fonti, etichette.
- Font **nel repo** (`stile/static/fonts/`), mai da Google Fonts (privacy, ADR 0032). Roboto di Quasar sostituito ovunque.
- Cifre sempre tabulari, virgola decimale, «€» dopo il numero, unità sempre scritta (`€/kg`, `€/l`, «a confezione»).
- **Nessun testo funzionale sotto 11 px.** Le etichette mono maiuscole stanno a 11 px con spaziatura 0,08em; il maiuscolo solo su etichette brevi, mai su frasi.

## Layout

- Base 4 px; spazi 4, 8, 12, 16, 24, 40.
- Contenuto massimo 1200 px, margini 40 px su desktop, 16 px su telefono.
- Desktop: barra in alto bianca alta 56 px (logotipo, Offerte, Lista, Magazzino, Chat, «Carica scontrino», menu). Telefono (< 768 px): barra in basso fissa con Offerte, Lista, «Foto» al centro, Casa, Chat. «Foto» non è un link: apre la fotocamera da ogni pagina. Mentre la foto parte, una fascia nera «Invio la foto…» in cima allo schermo.
- Home: frase d'apertura dai dati, cartellini «conviene» in griglia a 3 colonne (1 su telefono), colonna «Da fare» a destra (sotto su telefono).
- Più di sei elementi omogenei sono **righe**, non card.

## Elevation & Depth

Niente ombre morbide, niente vetro, niente gradienti. Una sola ombra, dura: `0 1px 0 #CFCBC1` sotto carte e scontrini. La profondità la danno il banco e la carta.

## Shapes

- Raggio 0 su carta, cartellini, scontrini, righe, etichette; 2 px su campi e bottoni.
- Cartellino «conviene»: angolo in alto a destra tagliato (`clip-path`), come il cartellino infilato nella guida dello scaffale.
- Scontrino: bordo inferiore a zig-zag; filetti tratteggiati tra le sezioni.

## Components

- **Cartellino** (`sc-cartellino`): catena e validità in mono; nome; prezzo grande a sinistra, prezzo per unità piccolo a destra; filetto tratteggiato; verdetto con segno e scarto; fonte in mono («di solito 1,77 €/kg · 6 scontrini»).
- **Verdetto** (`sc-verdetto-*`): parola + segno + forma, il colore per ultimo.
  | Etichetta | Forma | Segno |
  |---|---|---|
  | conviene | fondo giallo pieno | ▼ e scarto |
  | nella norma | carta, bordo pieno 1 px inchiostro | = e scarto |
  | non conviene | carta, bordo 2 px rosso, testo rosso | ▲ e scarto |
  | storico insufficiente | carta, bordo tratteggiato grigio | ? |
- **Etichetta della macchina** (`sc-macchina`): «non rivisto», «abbinamento automatico», «stima provvisoria»: rettangolo con bordo tratteggiato, mono maiuscolo grigio. Mai un'azione.
- **Scontrino** (`sc-scontrino`): una catena, righe con quantità, gruppo, prezzo e motivo sotto in mono; totale in doppia altezza; tratteggiato da proposta, pieno da approvato con «Approvata da te» in blu penna.
- **Riga di registro** (`sc-registro`): una voce per riga, filetto tratteggiato tra le righe, numeri allineati a destra.
- **I tuoi prezzi** (`/prezzi`): percentuale e distanza nel titolo, registro «Aumentati», «Calati», «Uguali» con segno ▲ ▼ = in inchiostro (mai giallo né rosso: un rincaro non è un verdetto), prezzi di allora e di adesso in mono; «Da controllare» in un riquadro tratteggiato. Sotto il titolo una barra sola (`sc-barra-prezzi`) con le voci aumentate (nero pieno), uguali (grigio `riga`) e calate (bianco), tutte col bordo in inchiostro e la legenda con segno, numero e parola: da almeno 3 voci, anche senza percentuale.
- **Confidenza**: tacche ▮▮▮ alta, ▮▮▯ media, ▮▯▯ bassa, sempre con la parola accanto. Quantità con «≈» sotto il livello 2; al livello 0 in grigio, sottolineata a trattini.
- **Tasti della foto**: «Fai una foto» nero, «Scegli dalla galleria» link blu, sempre insieme nelle pagine degli scontrini.
- **Scontrino letto** (vista breve della bozza): catena, data e ora, righe e totale, «La somma delle righe torna con il totale.»; «Conferma» nero, «Correggi qualcosa» e «Scarta» link; sotto, le righe in sola lettura. Solo se la somma torna e data e ora ci sono.
- **I tuoi scontrini** (`/scontrini`): righe di registro intere come link, catena, data, stato e totale; lo stato è testo, mai un badge.
- **Mi confermi il formato?** (home): carta bianca in cima, tre domande alla volta; «Sì» nero, «No» e «Non lo so» link. Mai giallo: non è un verdetto.
- **Icona dell'app**: cartellino bianco con l'angolo tagliato su nero, senza lettere (`scripts/genera_icone.py`).
- **Bottoni**: primario nero pieno, testo normale (mai maiuscolo); secondari come link blu. Un'azione non è mai un badge («non è questo» è un link).
- **Fascia demo** (`sc-fascia-demo`): non più mostrata dal 18/12 (ADR 0028, seconda precisazione); lo stile resta nel CSS. Era la prima riga di ogni pagina della demo, come la striscia «copia non fiscale».
- **Accesso** (`/login`, `sc-accesso-*`): a sinistra logotipo, la frase «Ti dice se un'offerta conviene a te, non al volantino.», due righe su cosa fa l'app e un cartellino d'esempio con la legenda dei colori (solo desktop); a destra il riquadro bianco con i campi, «Accedi» nero a tutta larghezza, l'errore in rosso con filetto a sinistra. Nessun dato: la pagina è pubblica.
- **Fonti della chat**: piede mono dello scontrino-risposta, sotto un filetto tratteggiato.
- Un'unica animazione: lo scontrino approvato sale di 12 px in 200 ms (nessuna con `prefers-reduced-motion`).

## Do's and Don'ts

Fare:
- Ogni numero ha una fonte a non più di un tocco.
- Ogni dato non rivisto si riconosce in bianco e nero (tratteggio).
- I quattro verdetti si distinguono in scala di grigi.
- Stati vuoti e sotto soglia disegnati: «storico insufficiente», «sotto soglia di viaggio», «consumo non ancora stimabile».
- Testi come li direbbe un cassiere: «Tu lo paghi di solito 1,77 € al kg», «Tutto resta da Lidl».
- Prova a 3 metri (proiettore) e a 390 px (nessuna riga di scontrino va a capo male).

Non fare:
- Gradienti, sfocature, vetro, ombre morbide, emoji, illustrazioni, foto di cibo.
- Card tutte uguali in colonna, card dentro card, riquadri con icona sopra il titolo.
- `q-chip` e pillole; bottoni blu Quasar in maiuscolo.
- Inter, Roboto, Space Grotesk.
- Verde = bene e rosso = male come unico segnale.
- Percentuali di confidenza nude o barre colorate per la confidenza.
- «Powered by AI», scintille, «risparmia in modo intelligente».
