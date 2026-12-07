"""Chat sui dati (ADR 0031): regole pure, senza web né DB.

Il testo con cui un'offerta si incorpora per la ricerca nei volantini.
"""


def da_incorporare(
    testo_grezzo: str, *, marca: str | None = None, nome_gruppo: str | None = None
) -> str:
    """Marca, testo grezzo del volantino e nome del gruppo se abbinata, separati da « | ».

    La marca e il gruppo si omettono se il testo grezzo li contiene già. Spazi ripuliti; le parti
    vuote non compaiono. Il testo non cambia se l'offerta è riabbinata dopo: l'embedding non si
    ricalcola (accettato, spec della chat).
    """
    testo = " ".join(testo_grezzo.split())
    parti: list[str] = []
    marca = " ".join((marca or "").split())
    if marca and marca.casefold() not in testo.casefold():
        parti.append(marca)
    if testo:
        parti.append(testo)
    gruppo = " ".join((nome_gruppo or "").split())
    if gruppo and gruppo.casefold() not in testo.casefold():
        parti.append(gruppo)
    return " | ".join(parti)
