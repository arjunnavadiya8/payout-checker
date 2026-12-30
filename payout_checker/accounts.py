"""Logins: passwords, sessions, and a pause after repeated wrong passwords."""
import functools
import hashlib
import hmac
import secrets

SESSION_HOURS = 12
MAX_FAILURES, LOCK_MINUTES = 5, 15
MIN_PASSWORD, MAX_PASSWORD = 10, 200


COST = dict(n=2**14, r=8, p=5)      # slow on purpose, to make guessing expensive. Changing it makes saved passwords stop working


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, **COST)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}:{_scrypt(password, salt).hex()}"


def password_matches(password: str, saved: str) -> bool:
    salt, digest = map(bytes.fromhex, saved.split(":"))
    return hmac.compare_digest(_scrypt(password, salt), digest)


@functools.cache
def nobody() -> str:
    """Checked for unknown emails, so they take as long as known ones."""
    return hash_password(secrets.token_hex())


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def set_login(db, cafe_id: int, email: str, password: str) -> None:
    """Create a login, or change its password and end its sessions."""
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError("That is not an email address.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"The password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    user = db.execute("SELECT id, cafe_id FROM users WHERE email = %s", [email]).fetchone()
    if user and user["cafe_id"] != cafe_id:
        raise ValueError("That email already belongs to another cafe.")
    db.execute("""INSERT INTO users (cafe_id, email, password_hash) VALUES (%s, %s, %s) ON CONFLICT (email) DO UPDATE
                  SET password_hash = excluded.password_hash, failed_logins = 0, locked_until = NULL""",
               [cafe_id, email, hash_password(password)])
    if user:
        db.execute("DELETE FROM sessions WHERE user_id = %s", [user["id"]])


def log_in(db, email: str, password: str) -> str | None:
    """Return a session token, or None. The caller must let the transaction finish so failures are counted."""
    if len(password) > MAX_PASSWORD or "\0" in email:
        return None
    user = db.execute("""SELECT id, password_hash, coalesce(locked_until > now(), false) AS locked
                         FROM users WHERE email = %s FOR UPDATE""", [email.strip().lower()]).fetchone()
    right = password_matches(password, user["password_hash"] if user else nobody())
    if not user or user["locked"]:
        return None
    if not right:
        db.execute("""UPDATE users SET
                        locked_until = CASE WHEN failed_logins + 1 >= %s THEN now() + make_interval(mins => %s) END,
                        failed_logins = CASE WHEN failed_logins + 1 >= %s THEN 0 ELSE failed_logins + 1 END
                      WHERE id = %s""", [MAX_FAILURES, LOCK_MINUTES, MAX_FAILURES, user["id"]])
        return None
    db.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = %s", [user["id"]])
    return new_session(db, user["id"])


def new_session(db, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM sessions WHERE expires_at < now()")
    db.execute("INSERT INTO sessions VALUES (%s, %s, now() + make_interval(hours => %s))",
               [_token_hash(token), user_id, SESSION_HOURS])
    return token


def user_for_session(db, token: str) -> dict | None:
    return db.execute("""SELECT u.id, u.cafe_id, u.email, c.name AS cafe_name, c.demo_today FROM sessions s
                         JOIN users u ON u.id = s.user_id JOIN cafes c ON c.id = u.cafe_id
                         WHERE s.token_hash = %s AND s.expires_at > now()""", [_token_hash(token)]).fetchone()


def log_out(db, token: str) -> None:
    db.execute("DELETE FROM sessions WHERE token_hash = %s", [_token_hash(token)])
