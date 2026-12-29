# 0008 — Login lato server, niente JWKS

**Contesto:** la v1.3 verificava in FastAPI i JWT di Supabase Auth via JWKS. NiceGUI è renderizzato dal server e la sessione vive in `app.storage.user`: nessun client presenta token all'API; gli account sono due e la registrazione è chiusa.
**Decisione:** login dalla pagina NiceGUI con Supabase Auth (`sign_in_with_password`, lato server); a login riuscito `user_id` in `app.storage.user`; middleware che protegge le pagine. Nessuna verifica JWKS, nessuna gestione di refresh token.
**Conseguenze:** il ticket 03 cambia oggetto; `SUPABASE_JWKS_URL` esce da `.env.example`. Se nascerà un client esterno all'app, la verifica via JWKS si aggiunge allora.

**Precisazione (25/11):** un login riuscito su Supabase Auth non basta: il server ammette solo chi ha una riga `User` in `public`, creata a mano con un comando. La riga fa da lista degli ammessi anche se la registrazione su Supabase restasse aperta per errore; il login non la crea mai. In sessione restano `user_id`, email e istante del login; i token di Supabase vengono scartati.

**Precisazione (25/12):** un client esterno ora esiste, il connettore MCP (ADR 0038). La verifica via JWKS non serve lo stesso: i suoi token li emette l'app, sono opachi e si controllano sul database.

**Precisazione (28/12):** i tre dati della sessione stanno anche nella tabella `sessione_accesso`, che la ricrea dopo un deploy (ADR 0042).
