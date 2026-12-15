# Skill di Matt Pocock

Copiate da https://github.com/mattpocock/skills (commit `f72828b`, 5/12/2026), licenza MIT in
`LICENSE-mattpocock-skills`: vale solo per questi file, non per il repo (ADR 0025).

Stanno nel repo così ogni sessione di Claude Code su Spesometro, sul Mac o nel cloud, le vede
e si invocano con lo slash command. Sono 13 cartelle:

- ciclo di una feature: `/grill-with-docs` (cioè `/grilling` più `/domain-modeling`; `/grill-me`
  è il solo grilling), `/to-spec`, `/to-tickets`, `/implement-spec` (tutta la spec su un branch,
  con sotto-sessioni; `/implement` fa un pezzo di lavoro nella sessione corrente), `/code-review`;
- di supporto: `/tdd`, `/domain-modeling` (glossario e ADR), `/diagnosing-bugs`, `/triage`,
  `/handoff`.

Il metodo che ne risulta è descritto in `docs/ai-workflow.md`. La configurazione per questo repo
è in `docs/agents/` (issue tracker, etichette, documenti di dominio).

I file `agents/openai.yaml` dentro ogni cartella sono metadati della copia originale per un altro
assistente: qui non sono usati (il progetto usa solo Claude Code) e restano perché la copia è
integrale. Per aggiornare le skill: ricopiare le cartelle dal repo originale e cambiare il commit qui.
