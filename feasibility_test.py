import logging
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.metadata.schema_classes import (
    TagAssociationClass,
    GlobalTagsClass,
)

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

def main():
    # Wir nutzen den lokalen DataHub (Standard: http://localhost:8080)
    emitter = DataHubRestEmitter("http://localhost:8080")
    
    dataset_urn = "urn:li:dataset:(urn:li:dataPlatform:postgres,public.test_dataset,PROD)"
    
    log.info(f"Führe WRITE-Test aus: Setze Tag auf {dataset_urn}")
    
    # Einen "Guard-Blocked" Tag simulieren
    tag_urn = "urn:li:tag:GuardBlocked"
    tag_association = TagAssociationClass(tag=tag_urn)
    
    mcp = MetadataChangeProposalWrapper(
        entityUrn=dataset_urn,
        aspect=GlobalTagsClass(tags=[tag_association]),
    )
    
    try:
        emitter.emit(mcp)
        log.info("WRITE erfolgreich!")
    except Exception as e:
        log.error(f"WRITE fehlgeschlagen: {e}")
        return

if __name__ == "__main__":
    main()
