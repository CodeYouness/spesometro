# Come è stato scritto il codice con un assistente AI

Il codice di Spesometro è scritto con Claude Code, un solo assistente per il codice (SPEC §10). Le commit lo dichiarano con `Co-Authored-By`. Questa pagina descrive il metodo, non i risultati: quelli stanno in `BACKLOG.md`, negli ADR e nei report dell'eval. Un esempio completo, con i file veri di una feature (grill, spec, ticket), è in [esempio-feature/lista-ottimizzata/](esempio-feature/lista-ottimizzata/).

## Il ciclo di una feature

1. **Grill.** Prima di scrivere una specifica, l'assistente interroga l'autore una domanda alla volta finché ogni scelta ha una risposta (skill `grilling`). Le domande e le risposte restano in `.scratch/<feature>/grill.md`. La SPEC stessa nasce da un grill di 46 domande e da una revisione ostile (SPEC, «Storia»).
2. **Spec.** Una specifica breve per la feature in `.scratch/<feature>/spec.md`, che non riapre le decisioni già prese in `SPEC.md` e negli ADR. Le decisioni nuove diventano un ADR di poche righe in `docs/adr/`; i termini nuovi vanno in `GLOSSARY.md` (skill `domain-modeling`).
3. **Ticket.** La spec si spezza in ticket piccoli, ognuno con stima in ore, dipendenze e criteri di accettazione, in `.scratch/<feature>/issues/` (fuori da git, `docs/agents/issue-tracker.md`). Il riepilogo che deve restare va in `BACKLOG.md`.
4. **Implementazione.** Un ticket alla volta, test prima del codice dove la regola è deterministica (skill `tdd`): funzioni pure in `packages/core`, cassette registrate per le chiamate ai modelli, test d'integrazione su un Postgres usa e getta. Ogni commit cita il ticket tra parentesi.
5. **Code review.** A fine feature una revisione del diff su due assi, in parallelo: rispetto degli standard del repo (`CLAUDE.md`) e aderenza alla spec e ai ticket (skill `code-review`). Le correzioni vanno in una commit a parte; ciò che non si corregge subito va tra i «Seguiti» di `BACKLOG.md`.
6. **Verifica sul deploy.** L'ultimo ticket di ogni feature è una verifica a mano sull'app in produzione, fatta dall'autore; l'esito si scrive nel BACKLOG.

## Revisioni con un secondo modello

Nei punti di svolta (SPEC v1.4, prima del freeze) lo stato del progetto è stato riletto da revisori indipendenti, cioè altre sessioni con un modello diverso da quello che aveva scritto il codice, ognuna su un tema: sito provato nel browser, codice, eval, demo, documenti. I loro rilievi passano dall'autore, che decide cosa si fa; le scelte diventano ticket o precisazioni datate negli ADR, mai riscritture delle decisioni.

## Sotto-sessioni

Il lavoro è diviso in sessioni separate, una per feature o per tema (per esempio documenti, eval, interfaccia), ognuna sul proprio branch e con la propria pull request in bozza dal primo commit. Una sessione di coordinamento assegna i compiti e raccoglie gli esiti. Ogni sessione parte rileggendo `SPEC.md` e `CLAUDE.md`; in caso di conflitto tra un ticket e la SPEC o un ADR si ferma e chiede.

## Deploy raggruppati

Ogni merge su `main` va in produzione e, finché la sessione di NiceGUI vive su file nel container, fa uscire tutti gli utenti (BACKLOG, «Seguiti»). Per questo le pull request pronte non si uniscono una alla volta: si raccolgono e si uniscono insieme in un solo deploy, con l'ok dell'autore, seguito dalla verifica sul deploy. L'ultimo deploy di funzionalità è il 17/12 sera; dal 18/12 il deploy automatico è spento e si fanno solo hotfix manuali (ADR 0011).

## Cosa non fa l'assistente

- Non decide da solo le scelte irreversibili: le propone con le alternative, e l'autore sceglie (regola dei 30 minuti, SPEC §10).
- Non tocca lo schema del database fuori da Alembic e non scrive dati di produzione dagli strumenti MCP, che sono in sola lettura.
- Non mette nel repo credenziali, immagini di scontrini reali o contenuti di terzi (ADR 0011).
