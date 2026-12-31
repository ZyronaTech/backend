import getpass, re
from db import q, create_admin

name = input("Admin name: ").strip()
mobile = input("Mobile (10 digits): ").strip()
email = input("Email: ").strip().lower()
password = getpass.getpass("Password (8+ characters, typing is hidden): ")
if not name or not re.fullmatch(r"[6-9]\d{9}", mobile) or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(password) < 8:
    raise SystemExit("Invalid details, try again")
if q("SELECT id FROM users WHERE mobile=%s OR email=%s", (mobile, email), True):
    raise SystemExit("That mobile or email is already registered")
create_admin(name, mobile, email, password)
print("Admin created")
