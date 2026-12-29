"""Modelli SQLAlchemy. Ogni tabella ha `user_id` (tranne `app_user`), vedi `user_id_column`."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from spesometro_core import (
    Attributo,
    Catena,
    CondizioneOfferta,
    Fonte,
    LivelloConfidenza,
    RuoloChat,
    StatoJob,
    StatoListaSpesa,
    StatoProvenienza,
    TipoDurata,
    TipoEsclusione,
    TipoFeedback,
    TipoVolantino,
    UnitaBase,
    UnitaDiVendita,
)
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from spesometro_db.base import (
    DIMENSIONI_EMBEDDING,
    USER_TABLE,
    Base,
    VettoreEmbedding,
    check_array_in,
    check_in,
    fk_stesso_utente,
    unico_utente_id,
    user_id_column,
)


def _uuid_ref(*, nullable: bool = False) -> Mapped[uuid.UUID]:
    """Colonna UUID che punta a un'altra riga dello stesso utente (vedi `fk_stesso_utente`)."""
    return mapped_column(UUID(as_uuid=True), nullable=nullable)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


class Provenienza:
    """Mixin delle cinque colonne di provenienza (ADR 0014).

    Solo su Offer, ReceiptLine, ProductAlias, Product, GroupAlternative. I CHECK si aggiungono
    con `vincoli_provenienza()` in `__table_args__`. `fonte_id` non ha chiave esterna: punta
    a un volantino o a uno scontrino a seconda della `fonte`.
    """

    fonte: Mapped[str] = mapped_column(Text, nullable=False)
    fonte_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    acquisito_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    confidenza: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    stato: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text(f"'{StatoProvenienza.AUTO.value}'")
    )


def vincoli_provenienza() -> tuple[CheckConstraint, ...]:
    return (
        check_in("fonte", Fonte),
        check_in("stato", StatoProvenienza),
        CheckConstraint("confidenza >= 0 AND confidenza <= 1", name="confidenza"),
    )


class User(Base):
    """Stesso UUID dell'utente Supabase Auth; nessuna chiave esterna verso `auth`."""

    __tablename__ = USER_TABLE
    __table_args__ = (
        check_array_in("carte_fedelta", Catena),
        check_in("catena_abituale", Catena),
        CheckConstraint(
            "scorta_sconto_minimo > 0 AND scorta_sconto_minimo < 1", name="scorta_sconto_minimo"
        ),
        CheckConstraint("scorta_budget >= 0", name="scorta_budget"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    carte_fedelta: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    catena_abituale: Mapped[str | None] = mapped_column(Text)
    insegna_coop: Mapped[str | None] = mapped_column(Text)
    risparmio_minimo_per_negozio: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False, server_default=text("5")
    )
    max_negozi: Mapped[int] = mapped_column(nullable=False, server_default=text("2"))
    # Scorta extra (SPEC §2.3, ADR 0026): sconto minimo sul prezzo di riferimento e tetto per lista.
    scorta_sconto_minimo: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, server_default=text("0.20")
    )
    scorta_budget: Mapped[Decimal] = mapped_column(
        Numeric(8, 2), nullable=False, server_default=text("15")
    )
    # Stato del conto (S5-16): bloccato non entra e i suoi lavori non si eseguono (`conti`).
    bloccato_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    eliminazione_chiesta_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Exclusion(Base):
    __tablename__ = "exclusion"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "attributo"),
        check_in("attributo", Attributo),
        check_in("tipo", TipoEsclusione),
    )

    user_id: Mapped[uuid.UUID] = user_id_column()
    attributo: Mapped[str] = mapped_column(Text)
    tipo: Mapped[str] = mapped_column(Text, nullable=False)


class ProductGroup(Base):
    """Il bisogno su cui lavorano magazzino, lista e confronto prezzi (ADR 0005)."""

    __tablename__ = "product_group"
    __table_args__ = (
        unico_utente_id(),
        check_in("unita_base", UnitaBase),
        check_in("tipo_durata", TipoDurata),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    nome: Mapped[str] = mapped_column(Text, nullable=False)
    categoria: Mapped[str | None] = mapped_column(Text)
    unita_base: Mapped[str] = mapped_column(Text, nullable=False)
    # Formato normalizzato di riferimento, espresso in `unita_base`.
    formato_riferimento: Mapped[Decimal | None] = mapped_column(Numeric)
    tipo_durata: Mapped[str] = mapped_column(Text, nullable=False)
    durata_tipica_giorni: Mapped[int | None] = mapped_column()
    # «Non lo compro più» (ADR 0029): fuori dalla lista finché un acquisto non è più recente.
    non_lo_compro_piu_dal: Mapped[date | None] = mapped_column(Date)


class Product(Provenienza, Base):
    __tablename__ = "product"
    __table_args__ = (
        unico_utente_id(),
        fk_stesso_utente("group_id", "product_group", set_null=True),
        check_in("unita_base", UnitaBase),
        check_in("unita_di_vendita", UnitaDiVendita),
        check_array_in("attributi", Attributo),
        CheckConstraint("dimensione_base > 0", name="dimensione_base_positiva"),
        *vincoli_provenienza(),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    nome: Mapped[str] = mapped_column(Text, nullable=False)
    marca: Mapped[str | None] = mapped_column(Text)
    group_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    unita_di_vendita: Mapped[str] = mapped_column(Text, nullable=False)
    # Dimensione come stampata (unita libera) e normalizzata in `unita_base`.
    dimensione_originale_quantita: Mapped[Decimal | None] = mapped_column(Numeric)
    dimensione_originale_unita: Mapped[str | None] = mapped_column(Text)
    dimensione_base: Mapped[Decimal | None] = mapped_column(Numeric)
    unita_base: Mapped[str | None] = mapped_column(Text)
    attributi: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    attributi_verificati: Mapped[bool] = mapped_column(nullable=False, server_default=text("false"))
    # Formato proposto dal modello, non letto dalla riga: il suo prezzo unitario resta fuori
    # da `price_observation` finché una persona non lo conferma (ADR 0021, punto 2).
    dimensione_stimata: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class ProductAlias(Provenienza, Base):
    __tablename__ = "product_alias"
    __table_args__ = (
        fk_stesso_utente("product_id", "product"),
        check_in("catena", Catena),
        *vincoli_provenienza(),
        # Una stringa grezza per catena punta a un solo Product valido; i rifiutati restano.
        Index(
            "uq_product_alias_user_id_catena_testo_grezzo",
            "user_id",
            "catena",
            "testo_grezzo",
            unique=True,
            postgresql_where=text(f"stato <> '{StatoProvenienza.RIFIUTATO.value}'"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    testo_grezzo: Mapped[str] = mapped_column(Text, nullable=False)
    # Il testo grezzo dopo la normalizzazione del dominio, scritto alla creazione: i trigrammi
    # lo confrontano in SQL, dove la normalizzazione Python non arriva (ADR 0021, punto 8).
    testo_normalizzato: Mapped[str] = mapped_column(Text, nullable=False)
    catena: Mapped[str] = mapped_column(Text, nullable=False)
    product_id: Mapped[uuid.UUID] = _uuid_ref()


class GroupAlternative(Provenienza, Base):
    """`group_b` e alternativa di `group_a`, in questo verso (la regola non si inverte da sola)."""

    __tablename__ = "group_alternative"
    __table_args__ = (
        UniqueConstraint("user_id", "group_a", "group_b"),
        fk_stesso_utente("group_a", "product_group"),
        fk_stesso_utente("group_b", "product_group"),
        CheckConstraint("group_a <> group_b", name="gruppi_diversi"),
        *vincoli_provenienza(),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    group_a: Mapped[uuid.UUID] = _uuid_ref()
    group_b: Mapped[uuid.UUID] = _uuid_ref()


class Flyer(Base):
    """Volantino. Lo stesso file (`sha256`) non entra due volte per lo stesso utente."""

    __tablename__ = "flyer"
    __table_args__ = (
        unico_utente_id(),
        UniqueConstraint("user_id", "sha256"),
        check_in("catena", Catena),
        check_in("tipo", TipoVolantino),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    catena: Mapped[str] = mapped_column(Text, nullable=False)
    insegna: Mapped[str | None] = mapped_column(Text)
    zona: Mapped[str | None] = mapped_column(Text)
    validita_da: Mapped[date] = mapped_column(Date, nullable=False)
    validita_a: Mapped[date] = mapped_column(Date, nullable=False)
    # `catalogo` = listino: i suoi prezzi non sono promozioni (vista PriceObservation).
    tipo: Mapped[str] = mapped_column(Text, nullable=False)
    numero_pagine: Mapped[int | None] = mapped_column()
    url_origine: Mapped[str | None] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    incluso: Mapped[bool] = mapped_column(nullable=False, server_default=text("true"))


class Offer(Provenienza, Base):
    __tablename__ = "offer"
    __table_args__ = (
        fk_stesso_utente("flyer_id", "flyer"),
        fk_stesso_utente("product_id", "product", set_null=True),
        fk_stesso_utente("group_id", "product_group", set_null=True),
        fk_stesso_utente("gruppo_rifiutato_id", "product_group", set_null=True),
        check_in("condizione", CondizioneOfferta),
        check_in("unita", UnitaBase),
        check_in("confezione_unita", UnitaBase),
        CheckConstraint("confezione_quantita > 0", name="confezione_quantita_positiva"),
        *vincoli_provenienza(),
        # Letture di `/offerte` e della riprova delle offerte valide.
        Index("ix_offer_user_id_validita_a", "user_id", "validita_a"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    flyer_id: Mapped[uuid.UUID] = _uuid_ref()
    pagina: Mapped[int | None] = mapped_column()
    testo_grezzo: Mapped[str] = mapped_column(Text, nullable=False)
    product_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    prezzo_confezione: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    # Prezzo per `unita`; con `multi_acquisto` è quello effettivo a `quantita_minima`.
    prezzo_unitario: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    unita: Mapped[str | None] = mapped_column(Text)
    prezzo_barrato: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    sconto_dichiarato: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    validita_da: Mapped[date | None] = mapped_column(Date)
    validita_a: Mapped[date | None] = mapped_column(Date)
    condizione: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text(f"'{CondizioneOfferta.NESSUNA.value}'")
    )
    quantita_minima: Mapped[int | None] = mapped_column()
    limite_pezzi: Mapped[int | None] = mapped_column()
    # Il gruppo a cui l'offerta è abbinata (ADR 0023): `product_id` c'è solo per un alias esatto.
    group_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    # Il gruppo a cui l'utente ha detto «non è questo»: l'abbinamento non lo ripropone.
    gruppo_rifiutato_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    marca: Mapped[str | None] = mapped_column(Text)
    # Dimensione della confezione come letta dal volantino, nell'unità `confezione_unita`.
    confezione_quantita: Mapped[Decimal | None] = mapped_column(Numeric)
    confezione_unita: Mapped[str | None] = mapped_column(Text)
    # Embedding `mistral-embed` del testo dell'offerta (ADR 0031), per `cerca_nei_volantini`
    # della chat; scansione esatta, nessun indice (ADR 0010). `None` finché non è calcolato.
    embedding: Mapped[list[float] | None] = mapped_column(VettoreEmbedding(DIMENSIONI_EMBEDDING))


class Receipt(Base):
    """Scontrino. Data e ora come stampate (senza fuso); chiave naturale per non duplicarlo."""

    __tablename__ = "receipt"
    __table_args__ = (
        unico_utente_id(),
        UniqueConstraint("user_id", "catena", "data_ora", "totale"),
        check_in("catena", Catena),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    data_ora: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    catena: Mapped[str] = mapped_column(Text, nullable=False)
    totale: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    impronta: Mapped[str | None] = mapped_column(Text)
    estrazione_grezza: Mapped[dict | None] = mapped_column(JSONB)
    # Lista di oggetti `descrizione` e `importo` (ADR 0020): nessuna regola li interroga.
    sconti_scontrino: Mapped[list[dict]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )


class ReceiptLine(Provenienza, Base):
    """Riga di scontrino. Il prezzo unitario non si salva: lo calcola la vista."""

    __tablename__ = "receipt_line"
    __table_args__ = (
        fk_stesso_utente("receipt_id", "receipt"),
        fk_stesso_utente("product_id", "product", set_null=True),
        CheckConstraint("quantita > 0", name="quantita_positiva"),
        *vincoli_provenienza(),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    receipt_id: Mapped[uuid.UUID] = _uuid_ref()
    testo_grezzo: Mapped[str] = mapped_column(Text, nullable=False)
    # Pezzi o kg (peso variabile).
    quantita: Mapped[Decimal] = mapped_column(Numeric(10, 3), nullable=False)
    # Totale di riga prima dello sconto; `sconto` è un importo (positivo).
    prezzo: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    sconto: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, server_default=text("0")
    )
    product_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    # Sacchetto, cauzione, vuoto a rendere: riconosciuta per regola, non si abbina (ADR 0021).
    # Riga da abbinare = `product_id` vuoto e `non_prodotto` falso.
    non_prodotto: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # L'utente ha detto «è un prodotto» di una riga messa da parte: la regola del «non prodotto»
    # non vale più per lei, il matching la abbina come le altre.
    prodotto_forzato: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )


class InventoryItem(Base):
    """Stima di quanto resta in casa di un gruppo: una sola riga per (utente, gruppo)."""

    __tablename__ = "inventory_item"
    __table_args__ = (
        UniqueConstraint("user_id", "group_id"),
        fk_stesso_utente("group_id", "product_group"),
        CheckConstraint("livello IN (0, 1, 2)", name="livello"),
        check_in("livello_confidenza", LivelloConfidenza),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    group_id: Mapped[uuid.UUID] = _uuid_ref()
    data_ultimo_acquisto: Mapped[date | None] = mapped_column(Date)
    # In `unita_base` del gruppo.
    quantita_ultimo_acquisto: Mapped[Decimal | None] = mapped_column(Numeric(10, 3))
    # `unita_base` al giorno; NULL ai livelli bassi (stima dalla durata tipica).
    tasso_consumo: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    durata_stimata_giorni: Mapped[int | None] = mapped_column()
    # Scadenza reale inserita a mano (gruppi `scadenza_reale`).
    scadenza_reale: Mapped[date | None] = mapped_column(Date)
    probabilmente_finito: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    livello: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    livello_confidenza: Mapped[str] = mapped_column(Text, nullable=False)
    # «È finito» sul lotto corrente (ADR 0029): probabilmente finito da questo giorno.
    finito_il: Mapped[date | None] = mapped_column(Date)
    # «Ne ho ancora» sul lotto corrente + 7 (ADR 0029): in casa e fuori lista fino a questo giorno
    # escluso.
    in_casa_fino_al: Mapped[date | None] = mapped_column(Date)


class InventoryFeedback(Base):
    """«Ne ho ancora» o «È finito» su un gruppo (ADR 0029): consumo osservato che sopravvive al
    ricalcolo del magazzino."""

    __tablename__ = "inventory_feedback"
    __table_args__ = (
        fk_stesso_utente("group_id", "product_group"),
        check_in("tipo", TipoFeedback),
        Index("ix_inventory_feedback_user_id_group_id_giorno", "user_id", "group_id", "giorno"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    group_id: Mapped[uuid.UUID] = _uuid_ref()
    # Giorno italiano del feedback.
    giorno: Mapped[date] = mapped_column(Date, nullable=False)
    tipo: Mapped[str] = mapped_column(Text, nullable=False)
    creato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Job(Base):
    """Lavoro in background con stato, tentativi e lease (la coda arriva in un altro ticket)."""

    __tablename__ = "job"
    __table_args__ = (
        check_in("stato", StatoJob),
        # Il worker cerca ogni 2 secondi il prossimo `Job` e i lease scaduti (S5-17).
        Index(
            "ix_job_da_prendere",
            "creato_il",
            "id",
            postgresql_where=text(f"stato = '{StatoJob.PENDING.value}'"),
        ),
        Index(
            "ix_job_in_corso",
            "lease_scade_il",
            postgresql_where=text(f"stato = '{StatoJob.RUNNING.value}'"),
        ),
        Index("ix_job_user_id_creato_il", "user_id", "creato_il"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    tipo: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONB)
    stato: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text(f"'{StatoJob.PENDING.value}'")
    )
    tentativi: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))
    lease_scade_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Per un Job di estrazione: la bozza dello scontrino e il suo esito (ADR 0020).
    risultato: Mapped[dict | None] = mapped_column(JSONB)
    errore: Mapped[str | None] = mapped_column(Text)
    # Ordina la coda (il più vecchio per primo) e fa partire la scadenza delle bozze.
    creato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ShoppingList(Base):
    """Una lista della spesa del grafo (ADR 0026): la proposta aperta (`thread_id` del grafo =
    `id`), poi approvata o scartata. Righe, totali e spiegazione si salvano all'approvazione."""

    __tablename__ = "shopping_list"
    __table_args__ = (
        check_in("stato", StatoListaSpesa),
        Index("ix_shopping_list_user_id_stato_creata_il", "user_id", "stato", "creata_il"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    stato: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text(f"'{StatoListaSpesa.PROPOSTA.value}'")
    )
    creata_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    approvata_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    righe: Mapped[list | None] = mapped_column(JSONB)
    totale: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    risparmio: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    spiegazione: Mapped[list | None] = mapped_column(JSONB)
    testo: Mapped[str | None] = mapped_column(Text)


class ChatConversation(Base):
    """Conversazione della chat (ADR 0031): al più una aperta (non archiviata) per utente;
    «Nuova conversazione» la archivia."""

    __tablename__ = "chat_conversation"
    __table_args__ = (
        unico_utente_id(),
        Index(
            "uq_chat_conversation_user_id_aperta",
            "user_id",
            unique=True,
            postgresql_where=text("archiviata_il IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    creata_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    archiviata_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChatMessage(Base):
    """Una domanda (redatta, ADR 0007) o una risposta della chat, con fonti, token e costo.

    I risultati intermedi dei tool non si salvano. `costo_usd` è la somma di tutte le chiamate
    della domanda (chat ed embedding) e conta nella spesa del giorno dei guardrail.
    """

    __tablename__ = "chat_message"
    __table_args__ = (
        fk_stesso_utente("conversation_id", "chat_conversation"),
        check_in("ruolo", RuoloChat),
        Index("ix_chat_message_user_id_creato_il", "user_id", "creato_il"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    conversation_id: Mapped[uuid.UUID] = _uuid_ref()
    ruolo: Mapped[str] = mapped_column(Text, nullable=False)
    testo: Mapped[str] = mapped_column(Text, nullable=False)
    # Fonti strutturate della risposta, costruite dal codice dai risultati dei tool.
    fonti: Mapped[list | None] = mapped_column(JSONB)
    errore: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    token_ingresso: Mapped[int | None] = mapped_column()
    token_uscita: Mapped[int | None] = mapped_column()
    costo_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    modello: Mapped[str | None] = mapped_column(Text)
    creato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class McpClient(Base):
    """Un assistente registrato da solo (RFC 7591, ADR 0038): client pubblico, nessun segreto.

    È l'unica tabella senza `user_id` oltre a `app_user`: alla registrazione l'utente non c'è
    ancora. `usato_il` è l'ultimo consenso dato: i client mai usati si eliminano."""

    __tablename__ = "mcp_client"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    nome: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uris: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    creato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    usato_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class McpCollegamento(Base):
    """Un assistente collegato ai dati di un utente (ADR 0038). Nessun token nel database: il
    token contiene id, generazione e un MAC calcolato con la chiave del server e `sale`."""

    __tablename__ = "mcp_collegamento"
    __table_args__ = (Index("ix_mcp_collegamento_user_id", "user_id"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = user_id_column()
    client_id: Mapped[str] = mapped_column(
        Text, ForeignKey("mcp_client.id", ondelete="CASCADE"), nullable=False
    )
    risorsa: Mapped[str] = mapped_column(Text, nullable=False)
    sale: Mapped[str] = mapped_column(Text, nullable=False)
    generazione: Mapped[int] = mapped_column(nullable=False, server_default=text("1"))
    ruotato_il: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    creato_il: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ultimo_uso_il: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chiamate: Mapped[int] = mapped_column(nullable=False, server_default=text("0"))


class CatalogoConsegna(Base):
    """Un volantino del catalogo comune già consegnato a un utente (ADR 0039). La riga resta
    anche se l'utente elimina il volantino, che così non rinasce; `flyer_id` è `NULL` anche
    quando l'utente aveva già lo stesso file per conto suo."""

    __tablename__ = "catalogo_consegna"
    __table_args__ = (
        PrimaryKeyConstraint("user_id", "sha256"),
        fk_stesso_utente("flyer_id", "flyer", set_null=True),
    )

    user_id: Mapped[uuid.UUID] = user_id_column()
    sha256: Mapped[str] = mapped_column(Text)
    flyer_id: Mapped[uuid.UUID | None] = _uuid_ref(nullable=True)
    consegnato_il: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class SessioneAccesso(Base):
    """Una sessione aperta nell'app (ADR 0042): serve a ricrearla quando il container è nuovo.
    `impronta` è lo SHA-256 dell'id di sessione: chi legge la tabella non può usarla per entrare."""

    __tablename__ = "sessione_accesso"
    __table_args__ = (Index("ix_sessione_accesso_user_id", "user_id"),)

    impronta: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[uuid.UUID] = user_id_column()
    email: Mapped[str] = mapped_column(Text, nullable=False)
    login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
