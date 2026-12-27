import json, os, time, urllib.request, urllib.error
import jwt

KEY = os.environ["JWT_KEY"]
BASE = "http://localhost:8084/api/orders"


def token(sub, role="customer", exp=600):
    return jwt.encode({"sub": sub, "role": role, "exp": int(time.time()) + exp}, KEY, algorithm="HS256")


def call(name, tok=None, url=BASE + "?userId=u1", method="GET", body=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None)
    req.add_header("Content-Type", "application/json")
    if tok:
        req.add_header("Authorization", "Bearer " + tok)
    try:
        r = urllib.request.urlopen(req)
        print(name, "->", r.status, r.read().decode())
    except urllib.error.HTTPError as e:
        print(name, "->", e.code, e.read().decode())


call("a. sans token")
call("b. token invalide", "abc.def.ghi")
call("b. token expire", token("u1", exp=-60))
call("c. autre client", token("u2"))
call("c. client change statut", token("u1"), BASE + "/x/status", "PATCH", {"status": "PAID"})
call("d. proprietaire", token("u1"))
call("d. admin", token("a1", "admin"))