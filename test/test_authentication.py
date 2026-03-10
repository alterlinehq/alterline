"""
Tests for the authentication URL feature
"""
import pytest
from unittest.mock import patch, MagicMock
import sys

# Mock the bridge_agent module before importing app
sys.modules['bridge_agent'] = MagicMock()


def test_check_authentication_no_url():
    """Test authentication when no URL is configured"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', ''):
        is_allowed, error_msg = check_authentication('test-user', None, {})
        assert is_allowed is True
        assert error_msg == ''


def test_check_authentication_allowed():
    """Test authentication when URL returns allowed: true"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'allowed': True}
            mock_post.return_value.raise_for_status = MagicMock()
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is True
            assert error_msg == ''


def test_check_authentication_denied():
    """Test authentication when URL returns allowed: false"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {
                'allowed': False,
                'message': 'Access denied'
            }
            mock_post.return_value.raise_for_status = MagicMock()
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is False
            assert error_msg == 'Access denied'


def test_check_authentication_missing_allowed():
    """Test authentication when response doesn't have 'allowed' field"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'status': 'ok'}
            mock_post.return_value.raise_for_status = MagicMock()
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is False
            assert 'Authentication failed' in error_msg


def test_check_authentication_parameters():
    """Test that authentication request includes correct parameters"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'allowed': True}
            mock_post.return_value.raise_for_status = MagicMock()
            
            params = {
                'user_id': 'test-user',
                'echo_mode': True,
                'streaming_mode': False
            }
            is_allowed, error_msg = check_authentication('test-user', None, params)
            
            # Check that post was called with correct arguments
            call_args = mock_post.call_args
            assert call_args[0][0] == 'http://test.com/auth'
            assert call_args[1]['json']['user_id'] == 'test-user'
            assert call_args[1]['json']['parameters'] == params
            assert call_args[1]['timeout'] == 5


def test_check_authentication_timeout():
    """Test authentication when request times out"""
    from app import check_authentication
    import requests
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.side_effect = requests.exceptions.Timeout()
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is False
            assert 'timeout' in error_msg.lower()


def test_check_authentication_request_error():
    """Test authentication when request fails"""
    from app import check_authentication
    import requests
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.side_effect = requests.exceptions.RequestException('Connection error')
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is False
            assert 'service error' in error_msg.lower()


def test_check_authentication_invalid_json():
    """Test authentication when response is not valid JSON"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.side_effect = ValueError('Invalid JSON')
            mock_post.return_value.raise_for_status = MagicMock()
            
            is_allowed, error_msg = check_authentication('test-user', None, {})
            assert is_allowed is False
            assert 'Invalid authentication response' in error_msg


def test_check_authentication_with_user_token():
    """Test that authentication request includes user_token when provided"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'allowed': True}
            mock_post.return_value.raise_for_status = MagicMock()
            
            user_token = 'test-token-12345'
            params = {
                'user_id': 'test-user',
                'echo_mode': False
            }
            is_allowed, error_msg = check_authentication('test-user', user_token, params)
            
            # Check that post was called with correct arguments including user_token
            call_args = mock_post.call_args
            assert call_args[0][0] == 'http://test.com/auth'
            assert call_args[1]['json']['user_id'] == 'test-user'
            assert call_args[1]['json']['user_token'] == user_token
            assert call_args[1]['json']['parameters'] == params
            assert is_allowed is True


def test_check_authentication_without_user_token():
    """Test that authentication request works correctly without user_token"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'allowed': True}
            mock_post.return_value.raise_for_status = MagicMock()
            
            params = {
                'user_id': 'test-user',
                'echo_mode': False
            }
            is_allowed, error_msg = check_authentication('test-user', None, params)
            
            # Check that user_token is not included when not provided
            call_args = mock_post.call_args
            assert 'user_token' not in call_args[1]['json']
            assert call_args[1]['json']['user_id'] == 'test-user'
            assert call_args[1]['json']['parameters'] == params
            assert is_allowed is True


def test_check_authentication_with_empty_user_token():
    """Test that authentication request excludes empty string user_token"""
    from app import check_authentication
    
    with patch('app.AUTHENTICATION_URL', 'http://test.com/auth'):
        with patch('app.requests.post') as mock_post:
            mock_post.return_value.json.return_value = {'allowed': True}
            mock_post.return_value.raise_for_status = MagicMock()
            
            params = {
                'user_id': 'test-user',
                'echo_mode': False
            }
            is_allowed, error_msg = check_authentication('test-user', '', params)
            
            # Check that empty user_token is not included
            call_args = mock_post.call_args
            assert 'user_token' not in call_args[1]['json']
            assert call_args[1]['json']['user_id'] == 'test-user'
            assert call_args[1]['json']['parameters'] == params
            assert is_allowed is True
