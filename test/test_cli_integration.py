"""
Test CLI integration with new multi-room architecture
"""
import sys
import pytest
from unittest.mock import Mock, patch, MagicMock

# Mock the audio dependencies before importing CLI
sys.modules['sounddevice'] = MagicMock()
sys.modules['numpy'] = MagicMock()
sys.modules['livekit'] = MagicMock()
sys.modules['livekit.rtc'] = MagicMock()

from alterline import AlterlineCLI


@pytest.fixture
def cli():
    """Create CLI instance for testing"""
    return AlterlineCLI(server_url="http://localhost:5000")


@patch('alterline.requests.post')
def test_connect_user_success(mock_post, cli):
    """Test successful user connection"""
    # Mock the API response
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        'message': 'Connected successfully',
        'user_id': 'test-user',
        'room_name': 'user:test-user',
        'agent_identity': 'agent:test-user',
        'voice_id': 'some-voice-id',
        'echo_mode': False,
        'token': 'fake-token',
        'livekit_url': 'ws://localhost:7880',
        'peer_users': [],
        'peer_count': 0
    }
    mock_post.return_value = mock_response
    
    # Call connect_user
    result = cli.connect_user('test-user', echo=False)
    
    # Verify the request was made correctly
    mock_post.assert_called_once_with(
        'http://localhost:5000/api/users/connect',
        json={'user_id': 'test-user', 'echo_mode': False},
        headers={'Content-Type': 'application/json'}
    )
    
    # Verify the result
    assert result['user_id'] == 'test-user'
    assert result['room_name'] == 'user:test-user'
    assert result['echo_mode'] == False


@patch('alterline.requests.post')
def test_connect_user_with_echo(mock_post, cli):
    """Test user connection with echo mode"""
    # Mock the API response
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        'message': 'Connected successfully',
        'user_id': 'echo-user',
        'room_name': 'user:echo-user',
        'agent_identity': 'agent:echo-user',
        'voice_id': 'some-voice-id',
        'echo_mode': True,
        'token': 'fake-token',
        'livekit_url': 'ws://localhost:7880',
        'peer_users': [],
        'peer_count': 0
    }
    mock_post.return_value = mock_response
    
    # Call connect_user with echo mode
    result = cli.connect_user('echo-user', echo=True)
    
    # Verify the request was made with echo_mode=True
    mock_post.assert_called_once_with(
        'http://localhost:5000/api/users/connect',
        json={'user_id': 'echo-user', 'echo_mode': True},
        headers={'Content-Type': 'application/json'}
    )
    
    # Verify echo mode is enabled in response
    assert result['echo_mode'] == True


@patch('alterline.requests.post')
def test_connect_user_failure(mock_post, cli):
    """Test user connection failure"""
    # Mock a failed API response
    mock_response = Mock()
    mock_response.status_code = 400
    mock_response.text = 'Invalid user ID'
    mock_post.return_value = mock_response
    
    # Verify exception is raised
    with pytest.raises(Exception) as exc_info:
        cli.connect_user('invalid-user')
    
    assert 'Failed to connect' in str(exc_info.value)


@patch('alterline.requests.post')
def test_api_endpoint_changed(mock_post, cli):
    """Verify CLI uses new /api/users/connect endpoint (not old /api/rooms)"""
    # Mock the API response
    mock_response = Mock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        'message': 'Connected successfully',
        'user_id': 'test-user',
        'room_name': 'user:test-user',
        'token': 'fake-token',
        'livekit_url': 'ws://localhost:7880'
    }
    mock_post.return_value = mock_response
    
    # Call connect_user
    cli.connect_user('test-user')
    
    # Verify the correct endpoint is used
    call_args = mock_post.call_args
    url = call_args[0][0]
    assert '/api/users/connect' in url
    assert '/api/rooms' not in url


def test_random_user_id_generation():
    """Test that random user ID generation creates valid IDs"""
    import random
    import string
    
    # Test multiple generated IDs to ensure consistency
    for _ in range(10):
        # Generate ID using same logic as main()
        random_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
        user_id = f"user_{random_id}"
        
        # Verify format matches expected pattern (alphanumeric with underscore, 3-50 chars)
        assert len(user_id) >= 3
        assert len(user_id) <= 50
        assert user_id.startswith('user_')
        # Check that the random part is lowercase alphanumeric only
        random_part = user_id[5:]  # Skip "user_" prefix
        assert len(random_part) == 8
        assert all(c in string.ascii_lowercase + string.digits for c in random_part)
