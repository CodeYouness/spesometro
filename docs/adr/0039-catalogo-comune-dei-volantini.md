# 0039 — Catalogo comune dei volantini, spento

**Contesto:** oggi ognuno deve procurarsi e caricare i PDF. Per essere usabile da tutti, le offerte devono essere già pronte. Precisa ADR 0036, che riusa la lettura solo se l'utente carica lo stesso file.
**Decisione:** un account raccoglie i volantini (`CATALOGO_USER_ID`) e, con `CATALOGO_CONDIVISO=acceso`, la passata oraria del worker consegna agli altri le offerte dei volantini inclusi, letti per intero e non scaduti: al più 20 copie a passata e una per utente, mai alla demo. Si copiano solo i dati, con le stesse colonne del riuso; l'abbinamento resta di ogni utente. `catalogo_consegna` lega la consegna al file: un volantino eliminato non rinasce, e chi lo aveva già per conto suo non riceve copie. La consegna si ferma ai tetti di spesa: è un'eccezione ad ADR 0030, perché accoda un abbinamento che l'utente non ha chiesto.
**Quando si accende:** Youness ha scelto (25/12) di pubblicare i soli dati senza aspettare un permesso delle catene né un parere legale, assumendosi il rischio di una diffida. Resta un passo: vedere cosa diventa pubblico e dare il via. Fino ad allora è spento.
**Cautele:**
- Prima di accenderlo cambia la frase di `/privacy` sul riuso, che oggi parla solo dello stesso file caricato da un altro account.
- Solo prodotto, formato, prezzo, condizioni e date: mai pagine, foto, grafica o loghi. Il file si elimina dopo la lettura, come sempre.
- Alla conferma del volantino si scrive l'indirizzo di quello ufficiale, che accompagna ogni offerta letta dall'assistente e fa fede. «Non affiliato alle catene» è scritto nel connettore.
- I volantini si prendono a mano; per Eurospin quelli di carta, perché le condizioni del sito vietano la copia.
- Nessuna esportazione in blocco: 100 righe per risultato.
- Se una catena protesta: `python -m spesometro_db.catalogo_comune ritira-catena <catena>` toglie i suoi volantini dal catalogo e tutte le copie consegnate; poi si sente un legale. `ritira <sha256>` toglie un volantino solo.

**Conseguenze:** l'abbinamento si paga per ogni utente e ogni volantino: va misurato con pochi invitati prima di aprire a tanti. OpenAI chiede contenuti propri o autorizzati, quindi col catalogo acceso il rifiuto di ChatGPT è probabile. Scartate le offerte globali con una tabella ponte (opzione C di ADR 0036): riaprirebbero ADR 0014 e sposterebbero dati veri.
