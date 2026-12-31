from werkzeug.security import generate_password_hash as h
from db import q
for n,m,r in [("Citizen","9000000001","user"),("Admin","9000000002","admin"),("Ravi","9000000003","serviceman"),("Sunil","9000000004","serviceman")]:
    q("INSERT INTO users(name,mobile,password_hash,role) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",(n,m,h("demo123"),r))
print("Seeded")
