import logging
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DataHubRestEmitter
from datahub.metadata.schema_classes import (
    SchemaMetadataClass,
    SchemaFieldClass,
    SchemaFieldDataTypeClass,
    NumberTypeClass,
    StringTypeClass,
    AuditStampClass,
    OtherSchemaClass
)
import datahub.emitter.mce_builder as builder

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

def main():
    emitter = DataHubRestEmitter("http://localhost:8080")
    
    dataset_urn = builder.make_dataset_urn(platform="postgres", name="public.user_events", env="PROD")
    
    # Schema Metadata erstellen
    schema_metadata = SchemaMetadataClass(
        schemaName="public.user_events",
        platform=builder.make_data_platform_urn("postgres"),
        version=0,
        hash="",
        platformSchema=OtherSchemaClass(rawSchema=""),
        fields=[
            SchemaFieldClass(
                fieldPath="event_id",
                type=SchemaFieldDataTypeClass(type=StringTypeClass()),
                nativeDataType="VARCHAR(255)",
                description="Unique identifier for the event",
            ),
            SchemaFieldClass(
                fieldPath="user_age",
                type=SchemaFieldDataTypeClass(type=NumberTypeClass()),
                nativeDataType="INT",
                description="Age of the user (Critical for ML Model)",
            )
        ],
        created=AuditStampClass(time=1600000000000, actor="urn:li:corpuser:datahub"),
        lastModified=AuditStampClass(time=1600000000000, actor="urn:li:corpuser:datahub")
    )
    
    mcp = MetadataChangeProposalWrapper(
        entityUrn=dataset_urn,
        aspect=schema_metadata
    )
    
    try:
        emitter.emit(mcp)
        log.info("Schema für public.user_events erfolgreich geschrieben!")
    except Exception as e:
        log.error(f"Fehler: {e}")

if __name__ == "__main__":
    main()
