"""Two authenticated accounts, isolated manual rates, shared offline history.
PYTHONPATH=src SPECTER_REAL_INTEGRATION=1 python tests/two_user_isolation_probe.py
"""
import os
import re
import socket
import sqlite3
import tempfile
from multiprocessing import get_context
from pathlib import Path
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch
from cryptoadvance.specter.config import DevelopmentConfig
from cryptoadvance.specter.server import create_app, init_app
from cryptoadvance.specter.user import User
from cryptoadvance.specter.util.password import hash_password
from al_munazzim.specterext.realized_price.account_rates import account_rate_db
from al_munazzim.specterext.realized_price.coinmetrics_series import FIRST_DAY, SERIES
from al_munazzim.specterext.realized_price.history_import import CONVENTION
from al_munazzim.specterext.realized_price.display_consent import display_enabled

if os.environ.get("SPECTER_REAL_INTEGRATION") != "1":
    raise SystemExit("requires installed Specter")


class Config(DevelopmentConfig):
    SERVICES_LOAD_FROM_CWD = False
    EXTENSION_LIST = ["al_munazzim.specterext.realized_price.service"]
    SERVICES_DEVSTATUS_THRESHOLD = "alpha"
    ENABLE_SCHEDULER = False
    SESSION_PROTECTION = None
    LOGIN_DISABLED = False


def run(data, snapshot, yesterday, restored):
    Config.SPECTER_DATA_FOLDER = data
    app = create_app(Config)
    with app.app_context():
        init_app(app)
        specter = app.specter
        specter.config["auth"]["method"] = "usernamepassword"
        app.config["LOGIN_DISABLED"] = False
        midnight = datetime.combine(yesterday, datetime.min.time(), timezone.utc)
        for name in ("alice", "bob"):
            if restored:
                user = specter.user_manager.get_user_by_username(name)
                assert user is not None and user.id == name
            else:
                user = User(name, name, hash_password(name + "-test-pass"), {}, specter)
                specter.user_manager.add_user(user)
            user.wallet_manager.wallets["demo"] = SimpleNamespace(
                alias="demo", name="Demo", full_utxo=[{"txid": "local", "vout": 0,
                "amount": 1.0, "confirmations": 1, "blocktime": 1704067200}])
            outputs = user.wallet_manager.wallets["demo"].full_utxo
            outputs.append({**outputs[0], "txid": "new-day", "blocktime": int(midnight.timestamp())})
            user.wallet_manager.wallets["archive"] = SimpleNamespace(
                alias="archive", name="Archive", full_utxo=list(outputs))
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
        archive = url.replace("/demo/", "/archive/")

        def check_views(base_price, added):
            for client, private in ((a, 43), (b, 99)):
                page = client.get(url).data
                assert f'Manual override (Coin Metrics: {base_price}.00)'.encode() in page
                assert f'data-rp="value">{private + added}.00<'.encode() in page
                assert (b'<small>Coin Metrics</small>' in page) == bool(added)
            local = b.get(archive).data
            assert b'Manual override (Imported: test-local: 10.00)' in local
            assert b'data-rp="value">99.00<' in local

        if restored:
            check_views(2, 0)
            for name in ("alice", "bob"):
                assert display_enabled(data, name, "demo")
            assert a.post(url, data={"action": "display", "enabled": "off", "csrf_token": at}).status_code == 200
            assert not display_enabled(data, "alice", "demo") and display_enabled(data, "bob", "demo")
            assert not attempts, attempts
            return

        base = {"history_csv": "day,currency,rate\n2024-01-01,USD,10\n",
                "history_source": "test-local", "history_provenance": "synthetic",
                "history_license": "synthetic", "history_convention": CONVENTION}
        p = a.post(url, data={**base, "action": "preview_history", "csrf_token": at})
        assert p.status_code == 200, p.status_code
        token = re.search(rb'name="history_token" value="([^"]+)"', p.data).group(1).decode()
        assert a.post(url, data={**base, "action": "confirm_history", "history_token": token, "csrf_token": at}).status_code == 200
        # Simulate a pre-upgrade shared manual row; neither account may inherit it.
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
            assert b'data-rp="value">10.00<' in client.get(url).data
        assert a.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,42\n", "csrf_token": at}).status_code == 200
        assert b'data-rp="value">42.00<' in a.get(url).data
        assert b'data-rp="value">10.00<' in b.get(url).data
        # Unauthorized preview, overwrite, and signed confirmation all fail closed.
        assert b.post(url, data={"action": "preview_correction", "day": "2024-01-01", "rate": "99", "csrf_token": bt}).status_code == 409
        assert b.post(url, data={"rates_csv": "currency,day,rate\nUSD,2024-01-01,99\n", "csrf_token": bt}).status_code == 200
        assert b'data-rp="value">99.00<' in b.get(url).data
        assert b'data-rp="value">42.00<' in a.get(url).data
        p = a.post(url, data={"action": "preview_correction", "day": "2024-01-01", "rate": "43", "csrf_token": at})
        assert p.status_code == 200
        token = re.search(rb'name="correction_token" value="([^"]+)"', p.data).group(1).decode()
        assert b.post(url, data={"action": "confirm_correction", "correction_token": token, "csrf_token": bt}).status_code == 409
        assert a.post(url, data={"action": "confirm_correction", "correction_token": token, "csrf_token": at}).status_code == 200
        assert b'data-rp="value">43.00<' in a.get(url).data
        assert b'data-rp="value">99.00<' in b.get(url).data
        # Alice confirms a shared revision; Bob does not need to reselect or refresh.
        for fields in ({"action": "select_series", "series": choice},
                       {"action": "display", "enabled": "on"}):
            assert b.post(archive, data={**fields, "csrf_token": bt}).status_code == 200

        def preview_form(client, csrf_token, csv):
            with patch("al_munazzim.specterext.realized_price.controller.download_coinmetrics",
                       return_value=csv) as fetch:
                preview = client.post(url, data={"action": "preview_coinmetrics", "csrf_token": csrf_token})
                assert preview.status_code == 200
                signed = re.search(rb'name="coinmetrics_token" value="([^"]+)"', preview.data)
                assert signed is not None
                fetch.assert_called_once()
                return {"action": "confirm_coinmetrics", "csrf_token": csrf_token,
                        "coinmetrics_token": signed.group(1).decode(), "coinmetrics_csv": csv}

        def publish(csv):
            assert a.post(url, data=preview_form(a, at, csv)).status_code == 200

        start = date.fromisoformat(FIRST_DAY)
        initial = "time,PriceUSD\n" + "".join(
            f"{start + timedelta(days=i)},2\n" for i in range((yesterday - start).days))
        publish(initial)
        # Snapshot only the shared store, before either wallet selects it.
        snapshot.touch(mode=0o600, exist_ok=False)

        copy_store(shared, snapshot)
        for client, csrf_token in ((a, at), (b, bt)):
            assert client.post(url, data={"action": "select_series", "series": json.dumps(SERIES),
                                          "csrf_token": csrf_token}).status_code == 200

        check_views(2, 0)
        # Bob reviews a different revision before Alice commits hers.
        pending = preview_form(b, bt, initial.replace("2024-01-01,2\n", "2024-01-01,3\n"))
        clock = "itsdangerous.TimestampSigner.get_timestamp"
        issued = int(datetime.now(timezone.utc).timestamp())
        with patch(clock, return_value=issued):
            revision = preview_form(a, at, initial.replace("2024-01-01,2\n", "2024-01-01,5\n")
                                    + f"{yesterday},7\n")
        assert a.post(url, data=revision).status_code == 200
        check_views(5, 7)
        stale = b.post(url, data=pending)
        assert stale.status_code == 409, stale.status_code
        assert b"Invalid or stale Coin Metrics preview" in stale.data
        check_views(5, 7)
        # Fail after DELETE and a real partial replacement, not during preview.
        retry = preview_form(b, bt, initial.replace("2024-01-01,2\n", "2024-01-01,8\n")
                             + f"{yesterday},9\n")
        partial = []

        class FailingWrite(sqlite3.Connection):
            def executemany(self, sql, rows):
                if not sql.startswith("INSERT INTO history_daily_rates"):
                    return super().executemany(sql, rows)
                self.execute(sql, next(iter(rows)))
                partial.append(self.execute(
                    "SELECT count(*) FROM history_daily_rates WHERE source=?", SERIES[:1]
                ).fetchone()[0])
                raise sqlite3.OperationalError("simulated write failure")

        def shared_state():
            with closing(sqlite3.connect(shared)) as db:
                return tuple(db.iterdump())

        before = shared_state()
        real_connect = sqlite3.connect

        def connect(path, *args, **kwargs):
            if Path(path) == shared:
                kwargs["factory"] = FailingWrite
            return real_connect(path, *args, **kwargs)

        with patch.object(sqlite3, "connect", connect):
            failed = b.post(url, data=retry)
        assert partial == [1], partial
        assert failed.status_code == 503, failed.status_code
        assert b"local update unavailable; existing rates unchanged" in failed.data
        assert shared_state() == before
        check_views(5, 7)

        # Isolate expiry from restart/session changes in this disposable store.
        # Restoring the snapshot removes the consumed nonce and resets the base.
        copy_store(snapshot, shared)
        restored_state = shared_state()
        with patch(clock, return_value=issued + 601):
            expired = a.post(url, data=revision)
        assert expired.status_code == 409, expired.status_code
        assert b"Invalid or stale Coin Metrics preview" in expired.data
        assert shared_state() == restored_state
        check_views(2, 0)
        # Positive control: the identical form still works at the inclusive limit.
        with patch(clock, return_value=issued + 600):
            assert a.post(url, data=revision).status_code == 200
        check_views(5, 7)

    assert not attempts, attempts
    alice_db = account_rate_db(data, "realized_price", "alice")
    bob_db = account_rate_db(data, "realized_price", "bob")
    assert alice_db != bob_db
    with sqlite3.connect(alice_db) as conn:
        assert conn.execute("select rate from manual_daily_rates").fetchone()[0] == "43"
        assert conn.execute("select actor from manual_rate_audit").fetchone()[0] == "alice"
    with sqlite3.connect(bob_db) as conn:
        assert conn.execute("select rate from manual_daily_rates").fetchone()[0] == "99"


def copy_store(source, target):
    for path in (source, target):
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.stat().st_uid == os.getuid()
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(target)) as dst:
        assert src.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        src.backup(dst)
        assert dst.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="realized-multi-") as root:
        data = str(Path(root) / "specter")
        snapshot = Path(root) / "before-update.sqlite3"
        shared = Path(data) / "extensions/realized_price/manual-rates/rates.sqlite3"
        yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
        for restored in (False, True):
            if restored:
                copy_store(snapshot, shared)
            worker = get_context("spawn").Process(target=run, args=(data, snapshot, yesterday, restored))
            worker.start()
            worker.join()
            if worker.exitcode != 0:
                raise SystemExit(f"Specter probe failed: restored={restored}, exit={worker.exitcode}")
        assert shared.stat().st_mode & 0o777 == 0o600
        print("Specter process restart: shared base 2 -> 5 -> 2; private 43/99; archive 10; display isolated")
