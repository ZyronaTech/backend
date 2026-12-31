import os, sqlite3, datetime as dt
from werkzeug.security import generate_password_hash
from config import DATABASE_URL as URL, HERE, env

FILE = os.path.join(HERE, "app.db")
DEPARTMENTS = ["Sanitation", "Roads", "Electrical", "Water Supply", "Drainage", "General"]
# columns added after the first version, for databases that already exist
ADDED = [("users", "email", "VARCHAR(120)"), ("users", "department_id", "INT"), ("users", "active", "BOOLEAN DEFAULT TRUE"),
         ("complaints", "department_confirmed", "BOOLEAN DEFAULT FALSE"), ("complaints", "ai_department", "VARCHAR(40)"), ("complaints", "deleted", "BOOLEAN DEFAULT FALSE")]

sqlite3.register_adapter(dt.datetime, lambda d: d.isoformat(" "))
sqlite3.register_converter("TIMESTAMP", lambda b: dt.datetime.fromisoformat(b.decode()))
pool = None
if URL:
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(URL, min_size=1, max_size=5, open=True, check=ConnectionPool.check_connection,
                          kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None})

def _sqlite():
    c = sqlite3.connect(FILE, detect_types=sqlite3.PARSE_DECLTYPES, isolation_level=None, timeout=10)
    c.row_factory = lambda cur, row: {d[0]: v for d, v in zip(cur.description, row)}
    return c

def q(sql, args=(), one=False):
    verb = sql.lstrip().upper()
    if verb.startswith("INSERT"):
        sql += " RETURNING id"
    if pool:
        with pool.connection() as c:
            return _result(c.execute(sql, args), verb, one)
    c = _sqlite()
    try:
        return _result(c.execute(sql.replace("%s", "?"), args), verb, one)
    finally:
        c.close()

def _result(cur, verb, one):
    if verb.startswith("SELECT"):
        return cur.fetchone() if one else cur.fetchall()
    if verb.startswith("INSERT"):
        rows = cur.fetchall()
        return rows[0]["id"] if rows else None

def setup():
    """Creates and upgrades tables. Safe to run on every start."""
    with open(os.path.join(HERE, "schema.sql"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    tables = [l for l in lines if l.startswith("CREATE")]
    if pool:
        with pool.connection() as c:
            for sql in tables:
                c.execute(sql)
            for table, col, kind in ADDED:
                c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {kind}")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email)")
            for sql in lines:
                if sql.startswith("ALTER"):
                    c.execute(sql)
    else:
        c = sqlite3.connect(FILE)
        for sql in tables:
            c.execute(sql.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT"))
        for table, col, kind in ADDED:
            if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        c.commit()
        c.close()
    if not q("SELECT COUNT(*) AS n FROM departments", one=True)["n"]:
        for name in DEPARTMENTS:
            q("INSERT INTO departments(name) VALUES(%s) ON CONFLICT DO NOTHING", (name,))
    first_admin()

def create_admin(name, mobile, email, password):
    q("INSERT INTO users(name,mobile,email,password_hash,role) VALUES(%s,%s,%s,%s,'admin')",
      (name, mobile, email.lower(), generate_password_hash(password)))

def first_admin():
    """For hosting without a shell: set ADMIN_MOBILE, ADMIN_EMAIL, ADMIN_PASSWORD once."""
    if q("SELECT id FROM users WHERE role='admin'", one=True):
        return
    mobile, email, password = env("ADMIN_MOBILE"), env("ADMIN_EMAIL"), env("ADMIN_PASSWORD")
    if mobile and email and len(password) >= 8:
        create_admin("Admin", mobile, email, password)
        print("First admin created from environment variables")
    else:
        print("No admin account yet. Run: python create_admin.py")

setup()
print("Database:", "Postgres" if URL else "local file app.db")
