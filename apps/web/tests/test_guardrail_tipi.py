"""L'elenco dei tipi di `Job` LLM dei guardrail (ADR 0030) coincide con i `Job` che chiamano un
`Provider`: gli esecutori del worker che ricevono un provider."""

from spesometro_core.guardrail import TIPI_CARICAMENTO, TIPI_JOB_LLM
from spesometro_core.provider.finto import IncorporatoreFinto, ProviderFinto
from spesometro_db.embedding import TIPO_EMBEDDING_OFFERTE
from spesometro_db.magazzino import TIPO_RICALCOLO_MAGAZZINO
from spesometro_db.volantini import (
    TIPO_MATCHING_OFFERTE_VALIDE,
    TIPO_MATCHING_VOLANTINO,
    TIPO_PAGINA,
    TIPO_PREPARAZIONE,
)
from spesometro_web.matching import TIPO_MATCHING
from spesometro_web.salvataggio import crea_worker
from spesometro_web.salvataggio.esecuzione import TIPO_ESTRAZIONE
from spesometro_web.storage import StorageFinto


def test_i_tipi_llm_sono_le_costanti_dei_job_che_chiamano_un_provider() -> None:
    assert {
        TIPO_ESTRAZIONE,
        TIPO_MATCHING,
        TIPO_PREPARAZIONE,
        TIPO_PAGINA,
        TIPO_MATCHING_VOLANTINO,
        TIPO_MATCHING_OFFERTE_VALIDE,
        TIPO_EMBEDDING_OFFERTE,
    } == TIPI_JOB_LLM
    assert {TIPO_ESTRAZIONE, TIPO_PREPARAZIONE} == TIPI_CARICAMENTO


def test_ogni_esecutore_del_worker_che_riceve_un_modello_e_un_tipo_llm() -> None:
    worker = crea_worker(
        session_factory=None,  # type: ignore[arg-type]
        storage=StorageFinto(),
        provider=ProviderFinto([]),
        provider_testo=ProviderFinto([]),
        orologio=lambda: None,  # type: ignore[arg-type,return-value]
        storage_volantini=StorageFinto(),
        incorporatore=IncorporatoreFinto(),
    )
    con_provider = {
        tipo
        for tipo, esecutore in worker._esecutori.items()
        if {"provider", "incorporatore"} & set(getattr(esecutore, "keywords", {}))
    }

    assert con_provider == TIPI_JOB_LLM
    assert set(worker._esecutori) - TIPI_JOB_LLM == {TIPO_RICALCOLO_MAGAZZINO}
