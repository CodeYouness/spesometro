# 0034 — L'app su `spesometro.younesslijassi.com`

**Contesto:** il dominio `younesslijassi.com` (DNS su Spaceship) ospiterà il portfolio di Youness; l'app d'esame stava solo su `spesometro-production-f65f707a.up.railway.app`.
**Decisione:** dominio personalizzato `spesometro.younesslijassi.com` sul servizio Railway (porta 8080), dichiarato in `.railway/railway.ts` (ADR 0013); su Spaceship un CNAME `spesometro` verso il target di Railway e il TXT `_railway-verify.spesometro`. Nessun proxy Cloudflare davanti (il limite dei tentativi di login usa l'IP del client). Il dominio generato resta attivo. Nessuna modifica al codice: il login è a password lato server (ADR 0008) e non usa redirect di Supabase.
**Conseguenze:** il cookie di sessione vale per un solo host, quindi chi passa da un URL all'altro rifà il login: slide, documento di consegna e segnalibri usano solo il nuovo URL. UptimeRobot controlla `/health` su tutti e due gli URL fino alla consegna. Se un giorno si aggiunge un record CAA sul dominio, deve includere `letsencrypt.org`; il portfolio non deve usare HSTS `preload`.

**Precisazione (31/12):** il dominio resta, il CNAME punterà a Render (ADR 0048), che ha Cloudflare davanti: l'indirizzo del client arriva da `CF-Connecting-IP`.
