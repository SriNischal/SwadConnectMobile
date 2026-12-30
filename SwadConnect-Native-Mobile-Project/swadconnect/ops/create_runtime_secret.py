"""Generate a NEW local secret file or preserve existing cryptographic keys.
Output file is written mode 0600 and must remain outside the repository.
"""
import argparse, base64, json, os, secrets
from pathlib import Path

p=argparse.ArgumentParser()
p.add_argument("--out",required=True)
p.add_argument("--existing-handover-file")
p.add_argument("--existing-field-key-file",help="File containing current base64 field key only")
p.add_argument("--new-install",action="store_true")
a=p.parse_args()
if a.new_install:
    if a.existing_handover_file or a.existing_field_key_file:p.error("Choose new install OR preserve existing keys")
    key=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    handover=secrets.token_bytes(32)
else:
    if not a.existing_handover_file or not a.existing_field_key_file:p.error("Existing migration requires matching handover and encryption keys")
    key=Path(a.existing_field_key_file).read_text().strip()
    handover=Path(a.existing_handover_file).read_bytes()
    if len(base64.b64decode(key,altchars=b"-_",validate=True))!=32 or len(handover)<32:
        p.error("Existing keys invalid")
target=Path(a.out).resolve()
repo=Path(__file__).resolve().parents[1]
if target.is_relative_to(repo):p.error("Write secrets outside Git repository")
with os.fdopen(os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
    json.dump({"SWAD_FIELD_ENCRYPTION_KEY":key,"SWAD_HANDOVER_KEY_BASE64":base64.b64encode(handover).decode()},f)
print("Private secret file created; upload to Secrets Manager securely, then remove local copy if backed up.")
