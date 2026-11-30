# 0016 — Heartbeat del backup su healthchecks.io

**Contesto:** un backup che fallisce lo segnala GitHub per email, ma un workflow che non parte affatto (GitHub spegne gli `schedule` dopo 60 giorni di inattività del repo) non avvisa nessuno.
**Decisione:** a backup caricato il workflow fa un solo ping, senza corpo, a un controllo di healthchecks.io (periodo 7 giorni, tolleranza 1 giorno); nessun ping di fallimento.
**Conseguenze:** fornitore nuovo sul piano gratuito, fuori dalla tabella dei sub-processor perché il ping non porta dati; un secret in più (`HEALTHCHECKS_PING_URL`).
