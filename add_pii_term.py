import logging
from datahub.emitter.rest_emitter import DatahubRestEmitter
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
    GlossaryTermInfoClass,
    GlossaryTermsClass,
    GlossaryTermAssociationClass,
    AuditStampClass,
    EditableSchemaMetadataClass,
    EditableSchemaFieldInfoClass
)
import time

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

def add_pii_term():
    emitter = DatahubRestEmitter(gms_server="http://localhost:8080")
    
    # 1. Create a Glossary Term for PII
    term_urn = "urn:li:glossaryTerm:PII"
    term_mcp = MetadataChangeProposalWrapper(
        entityUrn=term_urn,
        aspect=GlossaryTermInfoClass(
            definition="Personally Identifiable Information",
            name="PII",
            termSource="INTERNAL"
        )
    )
    emitter.emit(term_mcp)
    log.info(f"Created Glossary Term: {term_urn}")
    
    # 2. Attach the term to the email column of fiction-retail.customers
    # Must match the URN the sqlalchemy ingestion source emits
    # (<platform_instance>.<schema>.<table>), otherwise the term lands on a
    # phantom entity that has no schema and no lineage.
    dataset_urn = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"
    
    # We must provide the required AuditStamp
    now = int(time.time() * 1000)
    stamp = AuditStampClass(time=now, actor="urn:li:corpuser:datahub")

    # Create the editable schema metadata aspect
    schema_metadata = EditableSchemaMetadataClass(
        created=stamp,
        lastModified=AuditStampClass(time=0, actor="urn:li:corpuser:unknown"),
        editableSchemaFieldInfo=[
            EditableSchemaFieldInfoClass(
                fieldPath="email",
                description="Customer email address",
                glossaryTerms=GlossaryTermsClass(
                    terms=[
                        GlossaryTermAssociationClass(urn=term_urn)
                    ],
                    auditStamp=stamp
                )
            )
        ]
    )
    
    schema_metadata_mcp = MetadataChangeProposalWrapper(
        entityUrn=dataset_urn,
        aspect=schema_metadata
    )
    
    emitter.emit(schema_metadata_mcp)
    log.info(f"Attached {term_urn} to {dataset_urn} field 'email'")

if __name__ == "__main__":
    add_pii_term()
