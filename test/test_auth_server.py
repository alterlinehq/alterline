#!/usr/bin/env python
"""
Simple authentication server for testing the authentication URL feature.

This server can be configured to allow or deny user authentication.

Usage:
    # Allow all users
    python test_auth_server.py --allow

    # Deny all users
    python test_auth_server.py --deny

    # Allow specific users only
    python test_auth_server.py --allow-users user1,user2,user3
"""
import argparse
from flask import Flask, request, jsonify

app = Flask(__name__)

# Configuration
ALLOW_ALL = False
DENY_ALL = False
ALLOWED_USERS = set()


@app.route('/auth', methods=['POST'])
def authenticate():
    """
    Authentication endpoint that checks if a user can create a room.
    
    Expected request body:
    {
        "user_id": "user-id",
        "parameters": {
            "user_id": "user-id",
            "echo_mode": false,
            "streaming_mode": true
        }
    }
    
    Response:
    {
        "allowed": true/false,
        "message": "Optional message"
    }
    """
    data = request.get_json()
    
    if not data:
        return jsonify({
            'allowed': False,
            'message': 'Invalid request'
        }), 400
    
    user_id = data.get('user_id')
    parameters = data.get('parameters', {})
    
    print(f"Authentication request for user: {user_id}")
    print(f"Parameters: {parameters}")
    
    # Check authentication rules
    if DENY_ALL:
        print(f"❌ Denied: {user_id} (deny all mode)")
        return jsonify({
            'allowed': False,
            'message': 'Access denied'
        })
    
    if ALLOW_ALL:
        print(f"✓ Allowed: {user_id} (allow all mode)")
        return jsonify({
            'allowed': True
        })
    
    if user_id in ALLOWED_USERS:
        print(f"✓ Allowed: {user_id} (in allowed users list)")
        return jsonify({
            'allowed': True
        })
    else:
        print(f"❌ Denied: {user_id} (not in allowed users list)")
        return jsonify({
            'allowed': False,
            'message': f'User {user_id} is not authorized'
        })


@app.route('/')
def index():
    """Status endpoint"""
    mode = "ALLOW ALL" if ALLOW_ALL else "DENY ALL" if DENY_ALL else f"ALLOW SPECIFIC: {', '.join(ALLOWED_USERS)}"
    return jsonify({
        'service': 'Alterline Test Auth Server',
        'status': 'running',
        'mode': mode
    })


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Alterline Test Authentication Server')
    parser.add_argument('--allow', action='store_true', help='Allow all users')
    parser.add_argument('--deny', action='store_true', help='Deny all users')
    parser.add_argument('--allow-users', type=str, help='Comma-separated list of allowed users')
    parser.add_argument('--port', type=int, default=5001, help='Port to run on (default: 5001)')
    
    args = parser.parse_args()
    
    # Declare global variables
    global ALLOW_ALL, DENY_ALL, ALLOWED_USERS
    
    if args.allow:
        ALLOW_ALL = True
        print("Mode: ALLOW ALL USERS")
    elif args.deny:
        DENY_ALL = True
        print("Mode: DENY ALL USERS")
    elif args.allow_users:
        ALLOWED_USERS = set(args.allow_users.split(','))
        print(f"Mode: ALLOW SPECIFIC USERS: {', '.join(ALLOWED_USERS)}")
    else:
        print("No mode specified, defaulting to DENY ALL")
        DENY_ALL = True
    
    print(f"Starting test authentication server on port {args.port}...")
    app.run(host='0.0.0.0', port=args.port, debug=False)
