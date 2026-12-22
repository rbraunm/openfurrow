# SPDX-License-Identifier: Apache-2.0
"""What the web service lets in: whose pages, whose address, how many tries; and how it serves HTTPS."""

import datetime
import ssl
import threading
import time
import urllib.request

import pytest

from openfurrow import Workspace
from openfurrow.config import OpenFurrowConfig
from openfurrow.identity import RoleAssignment
from openfurrow.service import ServiceError, createApp, makeServer
from openfurrow.service.site import SignInThrottle

password = "correct horse battery"


def config(**service) -> OpenFurrowConfig:
  return OpenFurrowConfig.model_validate({"service": service})


@pytest.fixture
def location(newStore):
  location = newStore("site")
  Workspace.create(location)
  return location


@pytest.fixture
def withAccounts(location):
  workspace = Workspace.open(location)
  workspace.createAccount("ana", "Ana", password=password)
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ana"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  return location


def testAnotherSitesPageCannotChangeAStoreWithoutSignIn(location):
  client = createApp(location).test_client()
  form = {"parent": "", "code": "north", "name": "North"}
  for foreign in ({"Origin": "https://evil.example"}, {"Referer": "https://evil.example/page"}, {"Sec-Fetch-Site": "cross-site"}):
    assert client.post("/places", data=form, headers=foreign).status_code == 403
    assert client.post("/api/v1/trials", data=b"{}", headers=foreign).status_code == 403
  assert Workspace.open(location).places() == []
  assert client.post("/places", data=form, headers={"Origin": "http://localhost"}).status_code in (200, 302)
  assert client.post("/api/v1/trials", data=b"{}").status_code == 400


def testANameThatOnlyPointsAtThisMachineIsRefused(location, withAccounts):
  rebound = createApp(location, config(publicAddress="https://trials.example.edu")).test_client()
  assert rebound.get("/signin", headers={"Host": "evil.example"}).status_code == 421
  assert rebound.get("/signin", headers={"Host": "trials.example.edu"}).status_code == 200
  assert rebound.get("/health", headers={"Host": "10.1.2.3"}).status_code == 200


def testAStoreWithoutSignInAnswersOnlyToThisMachinesNames(location):
  client = createApp(location).test_client()
  assert client.get("/", headers={"Host": "evil.example"}).status_code == 421
  for name in ("localhost:8420", "127.0.0.1:8420", "[::1]:8420"):
    assert client.get("/", headers={"Host": name}).status_code == 200


@pytest.mark.parametrize("service", [{"host": "0.0.0.0"}, {"publicAddress": "https://trials.example.edu"}])
def testAStoreWithoutSignInIsServedToANetworkOnlyWhenTheConfigSaysSo(location, service):
  with pytest.raises(ServiceError, match="the store has no sign-in"):
    createApp(location, config(**service))
  open_ = createApp(location, config(**service, openToNetwork=True)).test_client()
  assert open_.get("/", headers={"Host": "trials.example.edu"}).status_code == 200


def testSignInSwitchedOffWhileServingANetworkStopsTheService(withAccounts):
  client = createApp(withAccounts, config(host="0.0.0.0")).test_client()
  assert client.get("/signin").status_code == 200
  Workspace.open(withAccounts).setSetting("server", "identity.signInMode", "open")
  refused = client.get("/")
  assert refused.status_code == 503 and "this store has no sign-in" in refused.get_data(as_text=True)


def testBehindAProxyTheCookieIsSecureAndTheOriginIsThePublicOne(withAccounts):
  client = createApp(withAccounts, config(publicAddress="https://trials.example.edu")).test_client()
  form = {"userName": "ana", "password": password}
  assert client.post("/signin", data=form, headers={"Origin": "http://localhost"}).status_code == 403
  signedIn = client.post("/signin", data=form, headers={"Origin": "https://trials.example.edu"})
  assert signedIn.status_code == 302
  cookie = signedIn.headers["Set-Cookie"]
  assert "; Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
  assert signedIn.headers["Strict-Transport-Security"] == "max-age=31536000"


def testEveryAnswerCarriesTheProtectiveHeaders(location):
  client = createApp(location).test_client()
  for path in ("/", "/health", "/static/openfurrow.css"):
    headers = client.get(path).headers
    assert "script" not in headers["Content-Security-Policy"] and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert (headers["X-Content-Type-Options"], headers["Referrer-Policy"]) == ("nosniff", "same-origin")
  assert client.get("/").headers["Cache-Control"] == "private, no-cache"
  assert "Strict-Transport-Security" not in client.get("/").headers


def testTooManyFailuresMakeTheNextTryWait(withAccounts):
  client = createApp(withAccounts).test_client()
  headers = {"Origin": "http://localhost"}
  for _ in range(5):
    assert client.post("/signin", data={"userName": "ana", "password": "wrong password!"}, headers=headers).status_code == 401
  held = client.post("/signin", data={"userName": "Ana ", "password": password}, headers=headers)
  assert held.status_code == 429 and int(held.headers["Retry-After"]) > 800
  assert "Too many tries. Wait 15 minutes" in held.get_data(as_text=True)


def testTheThrottleForgetsWithTimeAndHoldsAnAddressThatTriesManyNames():
  now = [0.0]
  throttle = SignInThrottle(failures=3, failuresFromAddress=5, seconds=100, clock=lambda: now[0])
  for name in ("a", "b", "c", "d"):
    throttle.failed(name, "1.2.3.4")
  assert throttle.waitFor("e", "1.2.3.4") == 0
  throttle.failed("e", "1.2.3.4")
  assert throttle.waitFor("f", "1.2.3.4") == 101 and throttle.waitFor("f", "5.6.7.8") == 0
  now[0] = 100.0
  assert throttle.waitFor("f", "1.2.3.4") == 0


@pytest.mark.parametrize("forwarded, seen", [("9.9.9.9", "9.9.9.9"), ("6.6.6.6, 9.9.9.9", "9.9.9.9"), ("6.6.6.6, 10.0.0.7", "6.6.6.6")])
def testAForwardedAddressIsBelievedOnlyFromATrustedProxy(withAccounts, forwarded, seen):
  from flask import request
  application = createApp(withAccounts, config(trustedProxies=["10.0.0.0/8"]))
  site = application.extensions["openfurrowSite"]
  with application.test_request_context("/", headers={"X-Forwarded-For": forwarded}, environ_base={"REMOTE_ADDR": "10.0.0.5"}):
    assert site.clientAddress(request) == seen
  with application.test_request_context("/", headers={"X-Forwarded-For": forwarded}, environ_base={"REMOTE_ADDR": "8.8.8.8"}):
    assert site.clientAddress(request) == "8.8.8.8"


def certificate(folder, name: str) -> tuple[str, str]:
  x509 = pytest.importorskip("cryptography.x509")
  from cryptography.hazmat.primitives import hashes, serialization
  from cryptography.hazmat.primitives.asymmetric import ec
  key = ec.generate_private_key(ec.SECP256R1())
  subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
  now = datetime.datetime.now(datetime.UTC)
  made = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
          .not_valid_after(now + datetime.timedelta(days=30))
          .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False).sign(key, hashes.SHA256()))
  paths = folder / "server.pem", folder / "server.key"
  paths[0].write_bytes(made.public_bytes(serialization.Encoding.PEM))
  paths[1].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
  return tuple(str(path) for path in paths)


def testHTTPSServesARenewedCertificateWithoutARestart(location, tmp_path):
  certificateFile, privateKeyFile = certificate(tmp_path, "first")
  server = makeServer(createApp(location), config(port=freePort(), tls={
    "enabled": True, "certificateFile": certificateFile, "privateKeyFile": privateKeyFile}))
  serving = threading.Thread(target=server.run, daemon=True)
  serving.start()
  try:
    def presented() -> str:
      pem = ssl.get_server_certificate(("127.0.0.1", server.port), timeout=10)
      x509 = pytest.importorskip("cryptography.x509")
      return x509.load_pem_x509_certificate(pem.encode()).subject.rfc4514_string()

    context = ssl.create_default_context(cafile=certificateFile)
    with urllib.request.urlopen(f"https://localhost:{server.port}/health", timeout=10, context=context) as answer:
      assert answer.status == 200 and answer.headers["Strict-Transport-Security"] is None
    assert presented() == "CN=first"
    time.sleep(0.05)
    certificate(tmp_path, "second")
    assert presented() == "CN=second"
    with open(privateKeyFile, "w", encoding="ascii") as key:
      key.write("not a key")
    assert presented() == "CN=second"
  finally:
    server.stop()
    serving.join(20)
  assert not serving.is_alive()


def freePort() -> int:
  import socket
  with socket.socket() as probe:
    probe.bind(("127.0.0.1", 0))
    return probe.getsockname()[1]


def testAnAddressInUseAndABrokenCertificateAreNamedAtTheStart(location, tmp_path):
  first = makeServer(createApp(location), config(port=freePort()))
  with pytest.raises(ServiceError, match="cannot listen on"):
    makeServer(createApp(location), config(port=first.port))
  first._listener.close()
  broken = tmp_path / "broken.pem"
  broken.write_text("nothing", encoding="ascii")
  with pytest.raises(ServiceError, match="cannot be used"):
    makeServer(createApp(location), config(port=freePort(), tls={"enabled": True, "certificateFile": str(broken), "privateKeyFile": str(broken)}))
