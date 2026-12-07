"""Run with installed Specter: two password logins, shared manual rates, no egress.

Uses disposable state and in-memory wallet stubs; not a regtest/browser test.
PYTHONPATH=src SPECTER_REAL_INTEGRATION=1 python tests/two_user_isolation_probe.py
"""
import os, re, socket, sqlite3, tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from cryptoadvance.specter.config import DevelopmentConfig
from cryptoadvance.specter.server import create_app, init_app
from cryptoadvance.specter.user import User
from cryptoadvance.specter.util.password import hash_password

if os.environ.get('SPECTER_REAL_INTEGRATION') != '1':
    raise SystemExit('Set SPECTER_REAL_INTEGRATION=1 with installed Specter')

with tempfile.TemporaryDirectory(prefix='realized-multi-') as data:
    class Config(DevelopmentConfig):
        SPECTER_DATA_FOLDER = data
        SERVICES_LOAD_FROM_CWD = False
        EXTENSION_LIST = ['al_munazzim.specterext.realized_price.service']
        SERVICES_DEVSTATUS_THRESHOLD = 'alpha'
        ENABLE_SCHEDULER = False
        SESSION_PROTECTION = None
        LOGIN_DISABLED = False
    globals()['Config'] = Config
    app = create_app(Config)
    with app.app_context():
        init_app(app)
        specter = app.specter
        specter.config['auth']['method'] = 'usernamepassword'
        app.config['LOGIN_DISABLED'] = False
        for name in ('alice','bob'):
            user = User(name, name, hash_password(name+'-test-pass'), {}, specter)
            specter.user_manager.add_user(user)
            user.wallet_manager.wallets['demo'] = SimpleNamespace(alias='demo', name='Demo', full_utxo=[{'txid':'local', 'vout':0,'amount':1.0,'confirmations':1,'blocktime':1704067200}])
            user.check_wallet_manager = lambda: None  # in-memory wallet stub: no node in this integration test
    assert app.config['WTF_CSRF_ENABLED'] and not app.config['LOGIN_DISABLED']
    url = '/svc/realized_price/wallet/demo/realized-price'
    a,b=app.test_client(), app.test_client()
    # Instrument all socket connections after Specter initializes; login, import,
    # correction and wallet views must work even when network egress is forbidden.
    attempted_connections = []
    def reject_connect(sock, address):
        attempted_connections.append(address)
        raise AssertionError('unexpected egress')
    with patch.object(socket.socket, 'connect', reject_connect):
        for client,name in ((a,'alice'),(b,'bob')):
            response=client.post('/auth/login', data={'username':name,'password':name+'-test-pass'})
            assert response.status_code==302 and response.location.endswith('/'), (name,response.status_code,response.location)
        def csrf(client):
            response=client.get(url)
            assert response.status_code==200, response.status_code
            match = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
            assert match is not None
            return match.group(1).decode()
        at,bt=csrf(a),csrf(b)
        assert a.post(url,data={'csrf_token':at,'rates_csv':'currency,day,rate\nUSD,2024-01-01,42\n'}).status_code==200
        # Bob's display stays off, but he can see and correct Alice's shared rate.
        assert b'Enable local display preference' in b.get(url).data
        preview=b.post(url,data={'csrf_token':bt,'action':'preview_correction','day':'2024-01-01','rate':'99','note':'bob test'})
        assert preview.status_code==200, preview.status_code
        assert b'old 42 USD/BTC' in preview.data
        match = re.search(rb'name="correction_token" value="([^"]+)"', preview.data)
        assert match is not None
        token=match.group(1).decode()
        assert a.post(url,data={'csrf_token':at,'action':'confirm_correction','correction_token':token}).status_code==409
        assert b.post(url,data={'csrf_token':bt,'action':'confirm_correction','correction_token':token}).status_code==200
        assert a.post(url,data={'csrf_token':at,'action':'display','enabled':'on'}).status_code==200
        assert b'Partial realized value: 99 USD' in a.get(url).data
        assert b'Enable local display preference' in b.get(url).data
    assert not attempted_connections, attempted_connections
    from al_munazzim.specterext.realized_price.display_consent import display_enabled
    assert display_enabled(data,'alice','demo') and not display_enabled(data,'bob','demo')
    db=Path(data)/'extensions/realized_price/manual-rates/rates.sqlite3'
    with sqlite3.connect(db) as conn:
        print('RATE',conn.execute('select source,currency,day,rate from manual_daily_rates').fetchall())
        print('AUDIT',conn.execute('select actor,old_rate,new_rate from manual_rate_audit').fetchall())
    print('LOGIN=two users; CSRF=enabled; shared correction=visible; display=per user; socket egress=forbidden')
