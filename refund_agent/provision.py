"""Operator-only provisioning: passwords are prompted, never command arguments."""
import argparse
from getpass import getpass
from argon2 import PasswordHasher
from .agent import root_agent  # loads local environment
from .database.connection import get_db

def main():
    p=argparse.ArgumentParser()
    p.add_argument('username'); p.add_argument('customer_id')
    args=p.parse_args()
    database=get_db()
    if not database.customers.find_one({'_id':args.customer_id}):
        raise SystemExit('Customer does not exist; verify the identity mapping first.')
    password=getpass('New password (at least 12 characters): ')
    if len(password)<12 or len(password)>256 or password!=getpass('Repeat password: '):
        raise SystemExit('Password length or confirmation invalid.')
    database.portal_users.insert_one({'_id':args.username.strip().lower(),
        'customer_id':args.customer_id,'password_hash':PasswordHasher().hash(password),'disabled':False})
    print('Account created. No plaintext password was stored.')

if __name__=='__main__': main()
