import os, socket, ssl, subprocess, threading

os.chdir("certs")
os.environ["OPENSSL_CONF"] = os.path.abspath("openssl.cnf")


def run(*args):
    subprocess.run(["openssl", *args], check=True, capture_output=True)


def issue(name, ca, ext):
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", name + ".key", "-out", name + ".csr", "-subj", "/CN=" + name)
    with open(name + ".ext", "w") as f:
        f.write(ext + "\nauthorityKeyIdentifier=keyid\n")
    run("x509", "-req", "-in", name + ".csr", "-CA", ca + ".crt", "-CAkey", ca + ".key",
        "-CAcreateserial", "-out", name + ".crt", "-days", "30", "-extfile", name + ".ext")


issue("test-server", "ca", "subjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth")
run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "rogue-ca.key", "-out", "rogue-ca.crt", "-days", "30", "-subj", "/CN=rogue-ca")
issue("rogue", "rogue-ca", "extendedKeyUsage=clientAuth")

server = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile="ca.crt")
server.verify_mode = ssl.CERT_REQUIRED
server.load_cert_chain("test-server.crt", "test-server.key")
sock = socket.create_server(("127.0.0.1", 0))
port = sock.getsockname()[1]


def serve():
    while True:
        conn, _ = sock.accept()
        try:
            with server.wrap_socket(conn, server_side=True) as s:
                s.recv(100)
                s.sendall(b"OK")
        except OSError as e:
            print("   serveur refuse :", getattr(e, "reason", e))


threading.Thread(target=serve, daemon=True).start()


def test(label, cert=None):
    print(label)
    ctx = ssl.create_default_context(cafile="ca.crt")
    if cert:
        ctx.load_cert_chain(cert + ".crt", cert + ".key")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as c:
            with ctx.wrap_socket(c, server_hostname="localhost") as s:
                s.sendall(b"ping")
                ok = s.recv(100) == b"OK"
                print("   resultat :", "ACCEPTE (" + s.version() + ")" if ok else "REFUSE")
    except OSError:
        print("   resultat : REFUSE")
    threading.Event().wait(0.5)


test("a. certificat client valide", "orders")
test("b. sans certificat client")
test("c. certificat client non fiable", "rogue")