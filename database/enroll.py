"""Generate local demo enrollment material once, outside the application."""
import json
import secrets
from pathlib import Path

import pyotp
from argon2 import PasswordHasher
from cryptography.fernet import Fernet

DIRECTORY = Path(".echias_state/enrollment")


def enroll(db, directory=DIRECTORY):
    directory.mkdir(parents=True, exist_ok=True)
    key = directory / "otp.key"
    if not key.exists():
        if db.execute("SELECT 1 FROM accounts WHERE otp_secret IS NOT NULL").fetchone():
            raise RuntimeError("Restore the original enrollment/otp.key before starting")
        with key.open("xb") as file:
            file.write(Fernet.generate_key())
    cipher = Fernet(key.read_bytes())
    hasher = PasswordHasher()
    for account, role in db.execute("""SELECT id,role FROM accounts WHERE role IN ('super_admin','hospital')
                                      AND password_hash IS NULL FOR UPDATE""").fetchall():
        if not account.isascii() or not account.isalnum():
            raise ValueError("Invalid enrollment identifier")
        path = directory / f"{account}.json"
        if not path.exists():
            with path.open("x") as file:
                credentials = dict(password=secrets.token_urlsafe(18))
                if role == "super_admin":
                    credentials["otp"] = pyotp.random_base32()
                json.dump(credentials, file)
        data = json.loads(path.read_text())
        db.execute("UPDATE accounts SET password_hash=%s,otp_secret=%s WHERE id=%s",
                   (hasher.hash(data["password"]),
                    cipher.encrypt(data["otp"].encode()) if role == "super_admin" else None, account))
