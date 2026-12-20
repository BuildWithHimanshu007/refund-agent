"""Opt-in live smoke test. Uses only a fresh disposable database and synthetic data."""
import argparse
import asyncio
import json
import logging
import os
import secrets
from datetime import datetime, timezone, timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from dotenv import load_dotenv


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--env-file',required=True)
    p.add_argument('--model',default='gemini-3.5-flash-lite')
    args=p.parse_args()
    load_dotenv(args.env_file,override=True)
    name='refund_agent_smoke_'+uuid4().hex
    os.environ.update(DB_NAME=name,GEMINI_MODEL=args.model,APP_ORIGIN='http://127.0.0.1:8000')
    logging.disable(logging.CRITICAL)
    from pymongo import MongoClient
    from argon2 import PasswordHasher
    from fastapi.testclient import TestClient
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.adk.agents import RunConfig
    from google.genai import types
    from refund_agent.portal import create_app
    from refund_agent.agent import root_agent
    from refund_agent import tools
    client=MongoClient(os.environ['MONGO_URI'],serverSelectionTimeoutMS=5000,tz_aware=True)
    db=client[name]
    results={}
    try:
        client.admin.command('ping');results['mongodb_ping']='PASS'
        db.customers.insert_one({'_id':'SMOKE-C1','name':'Synthetic Customer'})
        db.orders.insert_many([{'_id':oid,'customer_id':'SMOKE-C1','category':'smoke'} for oid in ('SMOKE-O1','SMOKE-O2')])
        for oid in ('SMOKE-O1','SMOKE-O2'):
            db.payments.insert_one({'_id':'P-'+oid,'order_id':oid,'status':'completed','amount':25})
            db.shipments.insert_one({'_id':'S-'+oid,'order_id':oid,'status':'delivered','delivered_at':datetime.now(timezone.utc)-timedelta(days=1)})
        db.refund_policies.insert_one({'category':'smoke','return_window_days':30})
        password=secrets.token_urlsafe(24)
        db.portal_users.insert_one({'_id':'smoke','customer_id':'SMOKE-C1','password_hash':PasswordHasher().hash(password)})
        tools.db=db
        with TestClient(create_app(db),base_url='http://127.0.0.1:8000',headers={'Origin':'http://127.0.0.1:8000'}) as web:
            assert web.post('/api/chat',json={'message':'hello'}).status_code==401
            assert web.post('/api/login',json={'username':'smoke','password':password}).status_code==200
            assert web.post('/api/eligibility',json={'order_id':'SMOKE-O1'}).json()['eligible']
            reply=web.post('/api/chat',json={'message':'Use get_order_details for order SMOKE-O1 and report its order ID. Do not create a refund.'})
            assert reply.status_code==200, 'ADK portal request failed'
            assert 'SMOKE-O1' in reply.json()['reply'], 'Expected synthetic order missing'
            results['authenticated_portal_adk']='PASS'
            assert web.post('/api/refunds/confirm',json={'order_id':'SMOKE-O1'}).json()['status']=='success'
            assert web.post('/api/refunds/confirm',json={'order_id':'SMOKE-O1'}).json()['status']=='error'
            results['explicit_confirmation_and_duplicate']='PASS'
            web.post('/api/logout',json={})
            assert web.get('/api/me').status_code==401
        async def adk_check():
            service=InMemorySessionService()
            session=await service.create_session(app_name='refund_agent',user_id='SMOKE-C1',state={'authenticated_customer_id':'SMOKE-C1'})
            runner=Runner(agent=root_agent,app_name='refund_agent',session_service=service)
            called=False
            try:
                async for event in runner.run_async(user_id='SMOKE-C1',session_id=session.id,
                    new_message=types.Content(role='user',parts=[types.Part(text='Call get_order_details for SMOKE-O2. Do not create any refund.')]),run_config=RunConfig(max_llm_calls=5)):
                    for response in event.get_function_responses():
                        if response.name=='get_order_details' and response.response.get('status')=='success':called=True
            finally:await runner.close()
            assert called,'No successful live MongoDB tool response observed'
        asyncio.run(asyncio.wait_for(adk_check(),60));results['adk_mongodb_tool_roundtrip']='PASS'
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: tools.create_refund_request('SMOKE-O2','SMOKE-C1'),range(2)))
        assert db.refund_requests.count_documents({'order_id':'SMOKE-O2'})==1
        results['real_mongodb_duplicate_race']='PASS'
    except Exception as exc:
        results['failure']=type(exc).__name__  # no provider messages or credentials
        raise SystemExit(1) from None
    finally:
        # Delete only the random database this invocation created, never configured DB_NAME.
        if name.startswith('refund_agent_smoke_') and len(name)==51:
            client.drop_database(name)
            results['synthetic_database_cleanup']='PASS'
        client.close()
        print(json.dumps(results,indent=2))

if __name__=='__main__':main()
