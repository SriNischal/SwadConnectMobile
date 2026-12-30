"""Read-only restore verification. Returns aggregate counts, not personal data."""
import json
from .db import transaction,one,verify_schema,shutdown
from .field_crypto import decrypt_document

def main():
    verify_schema()
    with transaction() as db:
        counts={table:one(db,"SELECT count(*) n FROM "+table)["n"] for table in ("users","restaurants","dishes","orders","catalogue_photos","payment_intents")}
        sample=one(db,"SELECT restaurant_id,kind,image,image_encrypted FROM restaurant_verification_documents WHERE image_encrypted LIMIT 1")
        if sample:
            assert decrypt_document(sample["image"],sample["image_encrypted"],sample["restaurant_id"],sample["kind"])
        checks={"counts":counts,"encrypted_document": "verified" if sample else "no_fixture"}
    print(json.dumps(checks))
    shutdown()
if __name__=="__main__":main()
