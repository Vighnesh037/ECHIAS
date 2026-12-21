"""Generate local demo enrollment material once, outside the application."""
import json
import secrets
from pathlib import Path

import pyotp
from argon2 import PasswordHasher
from cryptography.fernet import Fernet

DIRECTORY = Path(".echias_state/enrollment")


def enroll(db):
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    key = DIRECTORY / "otp.key"
    if not key.exists():
        if db.execute("SELECT 1 FROM accounts WHERE otp_secret IS NOT NULL").fetchone():
            raise RuntimeError("Restore the original enrollment/otp.key before starting")
        with key.open("xb") as file:
            file.write(Fernet.generate_key())
    cipher = Fernet(key.read_bytes())
    hasher = PasswordHasher()
    for account, in db.execute("""SELECT id FROM accounts WHERE role='super_admin'
                                  AND password_hash IS NULL FOR UPDATE""").fetchall():
        path = DIRECTORY / f"{account}.json"
        if not path.exists():
            with path.open("x") as file:
                json.dump(dict(password=secrets.token_urlsafe(18), otp=pyotp.random_base32()), file)
        data = json.loads(path.read_text())
        db.execute("UPDATE accounts SET password_hash=%s,otp_secret=%s WHERE id=%s",
                   (hasher.hash(data["password"]), cipher.encrypt(data["otp"].encode()), account))
