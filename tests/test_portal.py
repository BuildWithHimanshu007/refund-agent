import pytest
import mongomock
from fastapi.testclient import TestClient
from refund_agent import portal, tools

class FakeChat:
    def __init__(self): self.calls=[]
    async def reply(self,customer,message):
        self.calls.append((customer,message));return 'Your order is being checked.'

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('APP_ORIGIN','http://testserver')
    # The portal requires HTTPS on non-loopback hosts.
    monkeypatch.setenv('APP_ORIGIN','http://127.0.0.1:8000')
    db=mongomock.MongoClient().db
    db.customers.insert_one({'_id':'C1'})
    db.portal_users.insert_one({'_id':'alice','customer_id':'C1','password_hash':portal.PASSWORDS.hash('test-only-password')})
    fake=FakeChat()
    app=portal.create_app(db,fake)
    with TestClient(app,base_url='http://127.0.0.1:8000',headers={'Origin':'http://127.0.0.1:8000'}) as c:
        c.db=db;c.fake=fake
        yield c

def login(c):  # Synthetic test fixture; never valid against a deployed database.
    return c.post('/api/login',json={'username':'alice','password':'test-only-password'})  # pragma: allowlist secret

def test_login_cookie_logout(client):
    assert client.get('/api/me').status_code==401
    r=login(client);assert r.status_code==200
    assert 'HttpOnly' in r.headers['set-cookie'] and 'SameSite=strict' in r.headers['set-cookie']
    assert client.get('/api/me').json()=={'customer_id':'C1'}
    assert client.post('/api/logout',json={}).status_code==200
    assert client.get('/api/me').status_code==401

@pytest.mark.parametrize('username,password',[('alice','wrong'),('missing','wrong')])
def test_bad_login(client,username,password):
    r=client.post('/api/login',json={'username':username,'password':password})
    assert r.status_code==401 and r.json()['detail']=='Invalid username or password'

def test_csrf_and_host(client):
    assert client.post('/api/login',json={},headers={'Origin':'https://evil.example'}).status_code==403
    assert client.get('/',headers={'Host':'evil.example'}).status_code==400

def test_model_identity_cannot_be_supplied(client):
    login(client)
    r=client.post('/api/chat',json={'message':'hello','customer_id':'C2'})
    assert r.status_code==422
    assert client.post('/api/chat',json={'message':'hello'}).status_code==200
    assert client.fake.calls==[('C1','hello')]

def test_confirm_binds_identity(client,monkeypatch):
    login(client);seen=[]
    def create(order,ctx):
        seen.append(ctx.state);return {'status':'success'}
    monkeypatch.setattr(portal.adk_tools,'create_refund_request',create)
    assert client.post('/api/refunds/confirm',json={'order_id':'O1','customer_id':'C2'}).status_code==422
    assert client.post('/api/refunds/confirm',json={'order_id':'O1'}).status_code==200
    assert seen==[{'authenticated_customer_id':'C1','confirmed_refund':{'order_id':'O1','customer_id':'C1'}}]

def test_disable_revokes_session(client):
    login(client);client.db.portal_users.update_one({}, {'$set':{'disabled':True}})
    assert client.post('/api/chat',json={'message':'hello'}).status_code==401

def test_limits(client):
    login(client)
    assert client.post('/api/chat',json={'message':'x'*9000}).status_code==413
    assert client.post('/api/chat',content='text',headers={'Content-Type':'text/plain'}).status_code==415

def test_rate_limit(client):
    for _ in range(20): client.post('/api/login',json={'username':'missing','password':'wrong'})
    assert login(client).status_code==429

def test_secure_origin(monkeypatch):
    monkeypatch.setenv('APP_ORIGIN','http://public.example')
    with pytest.raises(ValueError):portal.create_app()

def test_static(client):
    r=client.get('/');assert r.status_code==200
    assert "frame-ancestors 'none'" in r.headers['content-security-policy']
    assert client.get('/static/app.js').status_code==200
    assert client.get('/docs').status_code==404

def test_expired_session(client,monkeypatch):
    login(client)
    now=portal.time.monotonic()
    monkeypatch.setattr(portal.time,'monotonic',lambda:now+3601)
    assert client.get('/api/me').status_code==401

def test_provider_failure_is_redacted(client):
    login(client)
    async def fail(*a):raise RuntimeError('secret-token upstream error')
    client.fake.reply=fail
    result=client.post('/api/chat',json={'message':'hello'})
    assert result.status_code==503
    assert 'secret-token' not in result.text

def test_identity_remap_revokes_session(client):
    login(client)
    client.db.portal_users.update_one({}, {'$set':{'customer_id':'C2'}})
    assert client.get('/api/me').status_code==401

def test_chat_limit(client):
    login(client)
    for _ in range(10):assert client.post('/api/chat',json={'message':'hello'}).status_code==200
    assert client.post('/api/chat',json={'message':'hello'}).status_code==429

def test_missing_origin(client):
    request=client.build_request('POST','/api/login',json={'username':'alice','password':'test-only-password'})
    del request.headers['origin']
    assert client.send(request).status_code==403
