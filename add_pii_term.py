import logging
from datahub.emitter.rest_emitter import DatahubRestEmitter
from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.metadata.schema_classes import (
    GlossaryTermInfoClass,
    GlossaryTermsClass,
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
    dataset_urn = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.customers,PROD)"
    
    # We must patch the schema field. The cleanest way is using EditableSchemaMetadata
    # Wait, using EditableSchemaMetadata replaces all manual edits. Let's just create one for email.
    field_info = EditableSchemaFieldInfoClass(
        fieldPath="email",
        description="Customer email address",
        globalTags=None,
        glossaryTerms=GlossaryTermsClass(
            terms=[
                "urn:li:glossaryTerm:PII"
            ],
            auditStamp=AuditStampClass(time=int(time.time() * 1000), actor="urn:li:corpuser:datahub")
        )
    )
    
    schema_metadata_mcp = MetadataChangeProposalWrapper(
        entityUrn=dataset_urn,
        aspect=EditableSchemaMetadataClass(
            editableSchemaFieldInfo=[field_info],
            created=AuditStampClass(time=int(time.time() * 1000), actor="urn:li:corpuser:datahub")
        )
    )
    
    emitter.emit(schema_metadata_mcp)
    log.info(f"Attached {term_urn} to {dataset_urn} field 'email'")

if __name__ == "__main__":
    add_pii_term()
