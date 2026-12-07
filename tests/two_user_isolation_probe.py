"""Two authenticated accounts, isolated manual rates, shared offline history.
PYTHONPATH=src SPECTER_REAL_INTEGRATION=1 python tests/two_user_isolation_probe.py
"""
import os
import re
import socket
import sqlite3
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from cryptoadvance.specter.config import DevelopmentConfig
from cryptoadvance.specter.server import create_app, init_app
from cryptoadvance.specter.user import User
from cryptoadvance.specter.util.password import hash_password
from al_munazzim.specterext.realized_price.account_rates import account_rate_db
from al_munazzim.specterext.realized_price.history_import import CONVENTION
from al_munazzim.specterext.realized_price.display_consent import display_enabled

if os.environ.get("SPECTER_REAL_INTEGRATION") != "1":
    raise SystemExit("requires installed Specter")
with tempfile.TemporaryDirectory(prefix="realized-multi-") as data:
    class Config(DevelopmentConfig):
        SPECTER_DATA_FOLDER = data
        SERVICES_LOAD_FROM_CWD = False
        EXTENSION_LIST = ["al_munazzim.specterext.realized_price.service"]
        SERVICES_DEVSTATUS_THRESHOLD = "alpha"
        ENABLE_SCHEDULER = False
        SESSION_PROTECTION = None
        LOGIN_DISABLED = False
    globals()["Config"] = Config
    app = create_app(Config)
    with app.app_context():
        init_app(app)
        specter = app.specter
        specter.config["auth"]["method"] = "usernamepassword"
        app.config["LOGIN_DISABLED"] = False
        for name in ("alice", "bob"):
            user = User(name, name, hash_password(name + "-test-pass"), {}, specter)
            specter.user_manager.add_user(user)
            user.wallet_manager.wallets["demo"] = SimpleNamespace(
                alias="demo", name="Demo", full_utxo=[{"txid": "local", "vout": 0,
                "amount": 1.0, "confirmations": 1, "blocktime": 1704067200}])
            user.check_wallet_manager = lambda: None
    assert app.config["WTF_CSRF_ENABLED"] and not app.config["LOGIN_DISABLED"]
    url = "/svc/realized_price/wallet/demo/realized-price"
    a, b = app.test_client(), app.test_client()
    attempts = []
    def reject_connect(sock, address):
        attempts.append(address)
        raise AssertionError("unexpected network egress")
    with patch.object(socket.socket, "connect", reject_connect):
        for client, name in ((a, "alice"), (b, "bob")):
            response = client.post("/auth/login", data={"username": name, "password": name + "-test-pass"})
            assert response.status_code == 302, (name, response.status_code)
        def csrf(client):
            response = client.get(url)
            assert response.status_code == 200, response.status_code
            return re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()
        at, bt = csrf(a), csrf(b)
        base = {"history_csv": "day,currency,rate\n2024-01-01,USD,10\n",
                "history_source": "test-local", "history_provenance": "synthetic",
                "history_license": "synthetic", "history_convention": CONVENTION}
        p = a.post(url, data={**base, "action": "preview_history", "csrf_token": at})
        assert p.status_code == 200, p.status_code
        token = re.search(rb'name="history_token" value="([^"]+)"', p.data).group(1).decode()
        assert a.post(url, data={**base, "action": "confirm_history", "history_token": token, "csrf_token": at}).status_code == 200
        # Simulate a pre-upgrade shared manual row; neither account may inherit it.
        from pathlib import Path
        shared = Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3"
        with sqlite3.connect(shared) as conn:
            conn.execute("CREATE TABLE manual_daily_rates (source TEXT, currency TEXT, day TEXT, rate TEXT, schema_version INTEGER)")
            conn.execute("INSERT INTO manual_daily_rates VALUES ('manual','USD','2024-01-01','777',1)")
        # Bob can select and read the shared history without reading Alice's manual edits.
        import json
        choice = json.dumps(["test-local", "USD", CONVENTION])
        for client, csrf_token in ((a, at), (b, bt)):
            assert client.post(url, data={"action": "select_series", "series": choice, "csrf_token": csrf_token}).status_code == 200
            assert client.post(url, data={"action": "display", "enabled": "on", "csrf_token": csrf_token}).status_code == 200
            assert b"Partial realized value: 10 USD" in client.get(url).data
        assert a.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n", "csrf_token": at}).status_code == 200
        assert b"Partial realized value: 42 USD" in a.get(url).data
        assert b"Partial realized value: 10 USD" in b.get(url).data
        # Unauthorized preview, overwrite, and signed confirmation all fail closed.
        assert b.post(url, data={"action": "preview_correction", "day": "2024-01-01", "rate": "99", "csrf_token": bt}).status_code == 409
        assert b.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,99\n", "csrf_token": bt}).status_code == 200
        assert b"Partial realized value: 99 USD" in b.get(url).data
        assert b"Partial realized value: 42 USD" in a.get(url).data
        p = a.post(url, data={"action": "preview_correction", "day": "2024-01-01", "rate": "43", "csrf_token": at})
        assert p.status_code == 200
        token = re.search(rb'name="correction_token" value="([^"]+)"', p.data).group(1).decode()
        assert b.post(url, data={"action": "confirm_correction", "correction_token": token, "csrf_token": bt}).status_code == 409
        assert a.post(url, data={"action": "confirm_correction", "correction_token": token, "csrf_token": at}).status_code == 200
        assert b"Partial realized value: 43 USD" in a.get(url).data
        assert b"Partial realized value: 99 USD" in b.get(url).data
        assert a.post(url, data={"action": "display", "enabled": "off", "csrf_token": at}).status_code == 200
        assert not display_enabled(data, "alice", "demo") and display_enabled(data, "bob", "demo")
    assert not attempts, attempts
    alice_db = account_rate_db(data, "realized_price", "alice")
    bob_db = account_rate_db(data, "realized_price", "bob")
    assert alice_db != bob_db
    with sqlite3.connect(alice_db) as conn:
        assert conn.execute("select rate from manual_daily_rates").fetchone()[0] == "43"
        assert conn.execute("select actor from manual_rate_audit").fetchone()[0] == "alice"
    with sqlite3.connect(bob_db) as conn:
        assert conn.execute("select rate from manual_daily_rates").fetchone()[0] == "99"
    print("two password logins; shared history=10; manual Alice=43 Bob=99; correction token user-bound; display per-user; socket egress=none")
