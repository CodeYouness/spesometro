# Plugin di Spesometro

Collega Claude Code o Cowork al server MCP di Spesometro e aggiunge la skill «spesa della settimana». Serve un account Spesometro: per ora si entra solo su invito.

Prova da una copia del repo:

```bash
claude --plugin-dir plugin
```

Poi `/mcp`, `spesometro`, e autorizza nel browser. Su claude.ai il plugin non serve: si aggiunge un connettore personalizzato con l'indirizzo mostrato in «Assistenti collegati» dell'app.

Il plugin non è pubblicato in nessuna directory. Chi usa un'altra installazione cambia l'indirizzo in `.claude-plugin/plugin.json`.
