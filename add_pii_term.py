#!/usr/bin/env python3
"""
Attach (or detach) the PII glossary term on customers.email.

    python add_pii_term.py             # attach PII to the column
    python add_pii_term.py --remove    # detach it again

The --remove form exists for the demo: strip the term, re-run the guard, and
the governance paragraph disappears from its report while the verdict stays
BLOCKED. Same code, different graph — which is the point. Doing it through the
DataHub UI works identically; this is just the reliable way to do it on camera.
"""

import argparse
import logging
import time

from datahub.emitter.mcp import MetadataChangeProposalWrapper
from datahub.emitter.rest_emitter import DatahubRestEmitter
from datahub.metadata.schema_classes import (
    AuditStampClass,
    EditableSchemaFieldInfoClass,
    EditableSchemaMetadataClass,
    GlossaryTermAssociationClass,
    GlossaryTermInfoClass,
    GlossaryTermsClass,
)

log = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(message)s")

DATAHUB_SERVER = "http://localhost:8080"
TERM_URN = "urn:li:glossaryTerm:PII"
FIELD = "email"

# Must match the URN the sqlalchemy ingestion source emits
# (<platform_instance>.<schema>.<table>), otherwise the term lands on a
# phantom entity that has no schema and no lineage.
DATASET_URN = "urn:li:dataset:(urn:li:dataPlatform:sqlite,fiction-retail.main.customers,PROD)"


def set_pii_term(attach: bool) -> None:
    emitter = DatahubRestEmitter(gms_server=DATAHUB_SERVER)
    now = int(time.time() * 1000)
    stamp = AuditStampClass(time=now, actor="urn:li:corpuser:datahub")

    if attach:
        emitter.emit(
            MetadataChangeProposalWrapper(
                entityUrn=TERM_URN,
                aspect=GlossaryTermInfoClass(
                    definition="Personally Identifiable Information",
                    name="PII",
                    termSource="INTERNAL",
                ),
            )
        )
        log.info(f"Created glossary term: {TERM_URN}")

    terms = [GlossaryTermAssociationClass(urn=TERM_URN)] if attach else []

    emitter.emit(
        MetadataChangeProposalWrapper(
            entityUrn=DATASET_URN,
            aspect=EditableSchemaMetadataClass(
                created=stamp,
                lastModified=stamp,
                editableSchemaFieldInfo=[
                    EditableSchemaFieldInfoClass(
                        fieldPath=FIELD,
                        description="Customer email address",
                        glossaryTerms=GlossaryTermsClass(terms=terms, auditStamp=stamp),
                    )
                ],
            ),
        )
    )

    if attach:
        log.info(f"Attached {TERM_URN} to {FIELD}")
        log.info("The guard will now report a governance finding on this column.")
    else:
        log.info(f"Removed {TERM_URN} from {FIELD}")
        log.info("The guard will still BLOCK - the feature and model impact are")
        log.info("unchanged - but the governance paragraph will be gone.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Attach or detach the PII term")
    parser.add_argument("--remove", action="store_true", help="detach instead of attach")
    args = parser.parse_args()
    set_pii_term(attach=not args.remove)


if __name__ == "__main__":
    main()
