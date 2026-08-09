import logging
from datahub.ingestion.graph.client import DataHubGraph, DataHubGraphConfig
import datahub.emitter.mce_builder as builder

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

def main():
    graph = DataHubGraph(config=DataHubGraphConfig(server="http://localhost:8080"))
    
    dataset_urn = builder.make_dataset_urn(platform="postgres", name="public.user_events", env="PROD")
    
    log.info(f"Führe READ-Test aus: Lese Schema von {dataset_urn}")
    
    schema = graph.get_schema_metadata(entity_urn=dataset_urn)
    if schema:
        log.info(f"READ erfolgreich! Gefundene Felder:")
        for field in schema.fields:
            log.info(f" - {field.fieldPath}: {field.nativeDataType}")
    else:
        log.warning("Kein Schema gefunden.")

if __name__ == "__main__":
    main()
