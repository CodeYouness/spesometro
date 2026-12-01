# 0017 — Retry Mistral approssimati con un tempo massimo

**Contesto:** l'SDK Mistral non ha un numero di retry (`RetryConfig` si ferma per tempo trascorso, `max_elapsed_time`), mentre la spec vuole "2 retry con backoff" come per Anthropic; Mistral non ha nemmeno un motivo di arresto `refusal`.
**Decisione:** backoff 0,5 s / 1 s senza jitter e `max_elapsed_time` 1,4 s, che con errori veloci (429, 5xx) dà esattamente 2 retry; con errori lenti (timeout) ne dà meno. Nessun ciclo di retry scritto a mano; un rifiuto arriva come `stop` con JSON non valido e lo gestisce la validazione.
**Conseguenze:** se in produzione serve il conteggio esatto, un ciclo esplicito attorno alla chiamata; `ProviderMistral` espone `MotivoArresto` con lo stesso vocabolario di Anthropic (`stop` → COMPLETA, `length`/`model_length` → TRONCATA, il resto → ALTRO).
