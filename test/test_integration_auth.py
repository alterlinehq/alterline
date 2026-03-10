#!/usr/bin/env python
"""
Integration test script for authentication URL feature.

This script demonstrates the authentication feature by making requests
to the Alterline API with different authentication configurations.
"""
import sys
import json
import requests
import time
from subprocess import Popen, PIPE
import signal
import os

API_URL = "http://localhost:5000"
AUTH_SERVER_URL = "http://localhost:5001"


def test_without_auth_url():
    """Test 1: Connect without authentication URL (should succeed)"""
    print("\n" + "="*60)
    print("Test 1: Connect without authentication URL")
    print("="*60)
    
    try:
        response = requests.post(
            f"{API_URL}/api/users/connect",
            json={"user_id": "test-user-1"},
            timeout=5
        )
        
        if response.status_code == 200:
            print("✓ SUCCESS: User connected without authentication")
            data = response.json()
            print(f"  User ID: {data['user_id']}")
            print(f"  Room: {data['room_name']}")
            return True
        else:
            print(f"✗ FAILED: {response.status_code} - {response.text}")
            return False
    except Exception as e:
        print(f"✗ ERROR: {str(e)}")
        return False


def test_with_auth_allowed():
    """Test 2: Connect with authentication URL that allows the request"""
    print("\n" + "="*60)
    print("Test 2: Connect with authentication URL (allowed)")
    print("="*60)
    print("Note: This test requires authentication server running in allow mode")
    print("Start auth server with: python test_auth_server.py --allow")
    
    # Check if auth server is running
    try:
        auth_status = requests.get(f"{AUTH_SERVER_URL}/", timeout=2)
        print(f"Auth server status: {auth_status.json()}")
    except requests.exceptions.RequestException:
        print("⚠ Auth server not running, skipping test")
        return False
    
    try:
        response = requests.post(
            f"{API_URL}/api/users/connect",
            json={"user_id": "test-user-2"},
            timeout=5
        )
        
        if response.status_code == 200:
            print("✓ SUCCESS: User connected with authentication (allowed)")
            data = response.json()
            print(f"  User ID: {data['user_id']}")
            print(f"  Room: {data['room_name']}")
            return True
        else:
            print(f"✗ FAILED: {response.status_code} - {response.text}")
            return False
    except Exception as e:
        print(f"✗ ERROR: {str(e)}")
        return False


def test_with_auth_denied():
    """Test 3: Connect with authentication URL that denies the request"""
    print("\n" + "="*60)
    print("Test 3: Connect with authentication URL (denied)")
    print("="*60)
    print("Note: This test requires authentication server running in deny mode")
    print("Start auth server with: python test_auth_server.py --deny")
    
    # Check if auth server is running
    try:
        auth_status = requests.get(f"{AUTH_SERVER_URL}/", timeout=2)
        print(f"Auth server status: {auth_status.json()}")
    except requests.exceptions.RequestException:
        print("⚠ Auth server not running, skipping test")
        return False
    
    try:
        response = requests.post(
            f"{API_URL}/api/users/connect",
            json={"user_id": "test-user-3"},
            timeout=5
        )
        
        if response.status_code == 403:
            print("✓ SUCCESS: User was denied by authentication")
            data = response.json()
            print(f"  Error: {data.get('error')}")
            return True
        else:
            print(f"✗ FAILED: Expected 403, got {response.status_code} - {response.text}")
            return False
    except Exception as e:
        print(f"✗ ERROR: {str(e)}")
        return False


def check_api_status():
    """Check if the Alterline API is running"""
    try:
        response = requests.get(f"{API_URL}/", timeout=2)
        data = response.json()
        print(f"API Status: {data['status']}")
        print(f"Service: {data['service']}")
        print(f"Version: {data['version']}")
        return True
    except Exception as e:
        print(f"API not reachable: {str(e)}")
        return False


if __name__ == '__main__':
    print("Alterline Authentication Feature Integration Test")
    print("="*60)
    
    # Check if API is running
    print("\nChecking API status...")
    if not check_api_status():
        print("\n⚠ ERROR: Alterline API is not running!")
        print("Start the API with: python app.py")
        sys.exit(1)
    
    # Run tests
    results = []
    
    # Test 1: No auth URL
    print("\nTo test without authentication URL, ensure AUTHENTICATION_URL is not set in .env")
    results.append(("Without Auth URL", test_without_auth_url()))
    
    # Test 2 & 3 require manual setup
    print("\n" + "="*60)
    print("Manual Tests (require test auth server)")
    print("="*60)
    print("\nTo run tests with authentication:")
    print("1. Set AUTHENTICATION_URL=http://localhost:5001/auth in .env")
    print("2. Restart the Alterline API")
    print("3. Start test auth server in allow mode:")
    print("   python test_auth_server.py --allow")
    print("4. Test that connections are allowed")
    print("5. Stop auth server and restart in deny mode:")
    print("   python test_auth_server.py --deny")
    print("6. Test that connections are denied")
    
    # Summary
    print("\n" + "="*60)
    print("Test Summary")
    print("="*60)
    for name, result in results:
        status = "✓ PASSED" if result else "✗ FAILED"
        print(f"{name}: {status}")
