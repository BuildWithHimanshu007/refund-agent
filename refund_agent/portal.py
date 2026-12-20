"""Single-process customer portal; never expose the raw ADK session API."""
import asyncio
import os
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse
from types import SimpleNamespace
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from pymongo.errors import PyMongoError
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.agents import RunConfig
from google.genai import types
from .agent import root_agent
from .database.connection import get_db
from . import tools, adk_tools

PASSWORDS = PasswordHasher()
DUMMY_HASH = PASSWORDS.hash(secrets.token_urlsafe(32))
COOKIE = 'refund_session'
STATIC = Path(__file__).parent / 'static'

class Login(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)

class Chat(BaseModel):
    model_config = ConfigDict(extra='forbid')
    message: str = Field(min_length=1, max_length=2000)

class Order(BaseModel):
    model_config = ConfigDict(extra='forbid')
    order_id: str = Field(min_length=1, max_length=200)

@dataclass
class Session:
    customer: str
    username: str
    expires: float
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    calls: deque = field(default_factory=deque)

class Conversation:
    async def reply(self, customer, message):
        # Each request has an isolated ADK session, preventing stale authority/history.
        service = InMemorySessionService()
        session = await service.create_session(app_name='refund_agent', user_id=customer,
            state={'authenticated_customer_id': customer, 'confirmed_refund': None})
        runner = Runner(agent=root_agent, app_name='refund_agent', session_service=service)
        answer = ''
        try:
            async for event in runner.run_async(user_id=customer, session_id=session.id,
                    new_message=types.Content(role='user',parts=[types.Part(text=message)]),
                    run_config=RunConfig(max_llm_calls=5)):
                if event.is_final_response() and event.content:
                    answer = ''.join(p.text or '' for p in event.content.parts or [])
        finally:
            await runner.close()
        return answer or 'No response was returned. Please try again.'


def create_app(database=None, conversation=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    origin = os.getenv('APP_ORIGIN', 'http://127.0.0.1:8000').rstrip('/')
    parsed = urlparse(origin)
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('127.0.0.1','localhost')):
        raise ValueError('APP_ORIGIN must use HTTPS except on loopback')
    sessions = {}
    attempts = deque()
    chat = conversation or Conversation()
    def db():
        return database if database is not None else get_db()

    @app.middleware('http')
    async def boundary(request, call_next):
        if request.headers.get('host') != parsed.netloc:
            return JSONResponse({'detail':'Invalid host'},status_code=400)
        if request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('origin') != origin:
            return JSONResponse({'detail':'Invalid origin'},status_code=403)
        if request.method == 'POST':
            if request.headers.get('content-type','').split(';')[0] != 'application/json':
                return JSONResponse({'detail':'JSON required'},status_code=415)
            # Bound body size even for chunked requests, before Pydantic parses it.
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > 8192:
                    return JSONResponse({'detail':'Request too large'},status_code=413)
            request._body = bytes(body)
        try:
            response = await call_next(request)
        except (PyMongoError, ValueError):
            response = JSONResponse({'detail':'Service unavailable'},status_code=503)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
            'Referrer-Policy':'no-referrer', 'Content-Security-Policy':"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return response

    def current(request):
        token = request.cookies.get(COOKIE)
        session = sessions.get(token)
        if not session or session.expires <= time.monotonic():
            sessions.pop(token, None)
            raise HTTPException(401, 'Please sign in')
        account=db().portal_users.find_one({'_id':session.username, 'disabled':{'$ne':True}})
        if not account or account.get('customer_id') != session.customer:
            sessions.pop(token,None)
            raise HTTPException(401,'Please sign in')
        return session

    @app.post('/api/login')
    async def login(data: Login, request: Request, response: Response):
        now=time.monotonic()
        while attempts and attempts[0] < now-60: attempts.popleft()
        if len(attempts)>=20: raise HTTPException(429,'Try again in a minute')
        attempts.append(now)
        def verify():
            account=db().portal_users.find_one({'_id':data.username.strip().lower()})
            try:
                valid=PASSWORDS.verify(account.get('password_hash',DUMMY_HASH) if account else DUMMY_HASH,data.password)
            except (VerificationError,InvalidHashError): valid=False
            if not valid or not account or account.get('disabled') or not db().customers.find_one({'_id':account.get('customer_id')}):
                return None
            return account
        account=await run_in_threadpool(verify)
        if not account: raise HTTPException(401,'Invalid username or password')
        for key in list(sessions):
            if sessions[key].expires <= now: sessions.pop(key,None)
        if len(sessions)>=500: raise HTTPException(503,'Please try again later')
        sessions.pop(request.cookies.get(COOKIE),None)
        token=secrets.token_urlsafe(32)
        sessions[token]=Session(account['customer_id'],account['_id'],now+3600)
        response.set_cookie(COOKIE,token,httponly=True,secure=parsed.scheme=='https',samesite='strict',max_age=3600,path='/')
        return {'signed_in':True}

    @app.post('/api/logout')
    async def logout(request: Request,response: Response):
        sessions.pop(request.cookies.get(COOKIE),None)
        response.delete_cookie(COOKIE,path='/',secure=parsed.scheme=='https',httponly=True,samesite='strict')
        return {'signed_in':False}

    @app.get('/api/me')
    async def me(request: Request):
        session=await run_in_threadpool(current,request)
        return {'customer_id':session.customer}

    @app.post('/api/chat')
    async def message(data:Chat,request:Request):
        session=await run_in_threadpool(current,request)
        async with session.lock:
            await run_in_threadpool(current,request)
            now=time.monotonic()
            while session.calls and session.calls[0]<now-60: session.calls.popleft()
            if len(session.calls)>=10: raise HTTPException(429,'Please wait before sending another message')
            session.calls.append(now)
            try:
                answer=await asyncio.wait_for(chat.reply(session.customer,data.message),timeout=45)
            except Exception:
                # Provider exceptions can include credentials and prompts; do not return them.
                raise HTTPException(503,'The assistant is unavailable. Please try again later.') from None
            return {'reply':answer}

    @app.post('/api/eligibility')
    async def eligibility(data:Order,request:Request):
        session=await run_in_threadpool(current,request)
        return await run_in_threadpool(tools.check_refund_eligibility,data.order_id,session.customer)

    @app.post('/api/refunds/confirm')
    async def confirm(data:Order,request:Request):
        session=await run_in_threadpool(current,request)
        async with session.lock:
            await run_in_threadpool(current,request)
            # Only this explicit authenticated click constructs confirmation. Never chat text.
            ctx=SimpleNamespace(state={'authenticated_customer_id':session.customer,
                'confirmed_refund':{'order_id':data.order_id,'customer_id':session.customer}})
            return await run_in_threadpool(adk_tools.create_refund_request,data.order_id,ctx)

    app.mount('/static',StaticFiles(directory=STATIC),name='static')
    @app.get('/')
    async def index(): return FileResponse(STATIC/'index.html')
    return app

app=create_app()
