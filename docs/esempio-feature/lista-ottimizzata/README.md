# Una feature dall'inizio alla fine: la lista ottimizzata

Questa cartella mostra il ciclo descritto in [docs/ai-workflow.md](../../ai-workflow.md) su una feature vera: la lista della spesa divisa per catena, con soglia di viaggio, scorta extra e approvazione nel grafo LangGraph (S3-3 del [BACKLOG](../../../BACKLOG.md), 5 dicembre 2026).

I file sono quelli usati durante il lavoro, copiati senza ritocchi di contenuto. Di norma grill, spec e ticket restano note locali in `.scratch/`, fuori da git (SPEC §10): questa è l'unica feature pubblicata, come esempio.

| Passo | File | Cosa contiene |
|---|---|---|
| 1. Grill | [grill.md](grill.md) | Le otto domande a cui l'autore ha risposto prima della specifica, con la risposta scelta |
| 2. Spec | [spec.md](spec.md) | Problema, soluzione, 16 user story, decisioni di implementazione, test, fuori perimetro |
| 3. Decisione | [ADR 0026](../../adr/0026-lista-ottimizzata.md) | Ciò che del grill deve restare nel repo, con le alternative scartate |
| 4. Ticket | [issues/](issues/) | Otto ticket con stima, dipendenze e criteri di accettazione; l'ultimo è la verifica a mano sul deploy |
| 5. Codice | [`packages/core/.../lista.py`](../../../packages/core/src/spesometro_core/lista.py), [`apps/web/.../lista/grafo.py`](../../../apps/web/src/spesometro_web/lista/grafo.py) | Regole pure in `core`, grafo con `interrupt()` e checkpoint in `web` |

Come leggere i ticket:

- `Status` segue le etichette di [docs/agents/triage-labels.md](../../agents/triage-labels.md); `Blocked by` dà l'ordine di lavoro.
- Le caselle spuntate sono i criteri di accettazione chiusi dall'assistente. Il ticket 08 è rimasto `ready-for-human` nel file perché la verifica sul deploy la fa l'autore: è stata fatta il 5/12 (migrazione 0006 applicata, proposta e approvazione in produzione) e l'esito è scritto nel BACKLOG.
- I percorsi `.scratch/...` citati nei file sono quelli locali di allora.

Il grill aveva fissato un tetto di 20 ore e un ordine di taglio; i ticket ne stimano 18. Il codice è arrivato con la pull request #19.
