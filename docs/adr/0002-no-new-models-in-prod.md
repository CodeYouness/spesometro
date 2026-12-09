# 0002 — Nessun modello uscito da meno di 30 giorni in produzione d'esame

**Contesto:** l'app deve restare affidabile nella finestra di valutazione 5–12 dicembre 2026; i modelli appena rilasciati non hanno storico di affidabilità.
**Decisione:** nessun modello uscito da meno di 30 giorni va in produzione d'esame: va nell'eval. Versioni dei modelli pinnate esplicitamente, mai `-latest`.
**Conseguenze:** un modello nuovo può diventare default solo dopo 30 giorni e solo se batte il default sul golden set, con motivazione nel README.

**Precisazione (9/12):** la finestra «5–12 dicembre» del contesto non vale più: la presentazione è il 19/12 (SPEC appendice D) e l'app deve restare raggiungibile senza interruzioni dal 16 al 19/12. La regola resta com'è fino alla presentazione: nessun cambio di modello in produzione dopo l'ultimo deploy di funzionalità del 17/12 (ADR 0011), e i modelli nuovi si confrontano solo nell'eval.
