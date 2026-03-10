"""
Tests for the Alterline application
"""
import pytest
import json
import app as app_module
from app import app
from user_manager import UserManager


@pytest.fixture
def client():
    """Create a test client for the Flask app"""
    app.config['TESTING'] = True
    with app.test_client() as client:
        yield client


@pytest.fixture
def user_manager():
    """Create a fresh user manager for each test"""
    return UserManager()


class TestUserManager:
    """Tests for the UserManager class"""
    
    def test_add_user(self, user_manager):
        """Test adding a new user"""
        user = user_manager.add_user("test-user")
        
        assert user['user_id'] == "test-user"
        assert user['room_name'] == "user:test-user"
        assert user['agent_identity'] == "agent:test-user"
        assert 'voice_id' in user
        assert 'joined_at' in user
        assert 'last_seen' in user
    
    def test_user_exists(self, user_manager):
        """Test checking if a user exists"""
        assert not user_manager.user_exists("test-user")
        
        user_manager.add_user("test-user")
        assert user_manager.user_exists("test-user")
    
    def test_remove_user(self, user_manager):
        """Test removing a user"""
        user_manager.add_user("test-user")
        assert user_manager.user_exists("test-user")
        
        assert user_manager.remove_user("test-user")
        assert not user_manager.user_exists("test-user")
        
        # Removing non-existent user should return False
        assert not user_manager.remove_user("nonexistent")
    
    def test_get_peer_user_ids(self, user_manager):
        """Test getting peer user IDs"""
        user_manager.add_user("user1")
        user_manager.add_user("user2")
        user_manager.add_user("user3")
        
        peers = user_manager.get_peer_user_ids("user1")
        assert len(peers) == 2
        assert "user2" in peers
        assert "user3" in peers
        assert "user1" not in peers
    
    def test_list_users(self, user_manager):
        """Test listing all users"""
        user_manager.add_user("user1")
        user_manager.add_user("user2")
        
        users = user_manager.list_users()
        assert len(users) == 2
        assert "user1" in users
        assert "user2" in users
    
    def test_agent_running_status(self, user_manager):
        """Test agent running status"""
        user_manager.add_user("test-user")
        
        assert not user_manager.is_agent_running("test-user")
        
        user_manager.set_agent_running("test-user", True)
        assert user_manager.is_agent_running("test-user")
        
        user_manager.set_agent_running("test-user", False)
        assert not user_manager.is_agent_running("test-user")


class TestFlaskAPI:
    """Tests for the Flask API endpoints"""
    
    def test_index(self, client):
        """Test the health check endpoint"""
        response = client.get('/')
        data = json.loads(response.data)
        
        assert response.status_code == 200
        assert data['service'] == 'Alterline Voice Anonymization'
        assert data['architecture'] == 'Bridge Agents'
        assert data['status'] == 'running'
        assert 'active_users' in data

    def test_health_normal(self, client):
        """Test /health returns 200 when not draining"""
        original = app_module._draining
        try:
            app_module._draining = False
            response = client.get('/health')
            data = json.loads(response.data)
            assert response.status_code == 200
            assert data['status'] == 'healthy'
        finally:
            app_module._draining = original

    def test_health_draining(self, client):
        """Test /health returns 503 while in drain mode"""
        original = app_module._draining
        try:
            app_module._draining = True
            response = client.get('/health')
            data = json.loads(response.data)
            assert response.status_code == 503
            assert data['status'] == 'draining'
        finally:
            app_module._draining = original

    def test_connect_user_draining(self, client):
        """Test /api/users/connect returns 503 while in drain mode"""
        original = app_module._draining
        try:
            app_module._draining = True
            response = client.post('/api/users/connect',
                                   json={'user_id': 'test-user'},
                                   content_type='application/json')
            data = json.loads(response.data)
            assert response.status_code == 503
            assert 'error' in data
        finally:
            app_module._draining = original
    
    def test_connect_user_success(self, client):
        """Test successful user connection"""
        response = client.post('/api/users/connect',
                              json={'user_id': 'test-user'},
                              content_type='application/json')
        data = json.loads(response.data)
        
        assert response.status_code == 200
        assert data['user_id'] == 'test-user'
        assert data['room_name'] == 'user:test-user'
        assert data['agent_identity'] == 'agent:test-user'
        assert 'token' in data
        assert 'peer_users' in data
    
    def test_connect_user_invalid_id(self, client):
        """Test user connection with invalid user ID format"""
        # Test with special characters not allowed
        response = client.post('/api/users/connect',
                              json={'user_id': 'test@user!'},
                              content_type='application/json')
        assert response.status_code == 400
        
        # Test with too short ID
        response = client.post('/api/users/connect',
                              json={'user_id': 'ab'},
                              content_type='application/json')
        assert response.status_code == 400
        
        # Test with too long ID
        response = client.post('/api/users/connect',
                              json={'user_id': 'a' * 51},
                              content_type='application/json')
        assert response.status_code == 400
    
    def test_connect_user_missing_data(self, client):
        """Test user connection with missing data"""
        response = client.post('/api/users/connect',
                              json={},
                              content_type='application/json')
        
        assert response.status_code == 400
    
    def test_disconnect_user(self, client):
        """Test user disconnection"""
        # First connect a user
        client.post('/api/users/connect',
                   json={'user_id': 'test-user'},
                   content_type='application/json')
        
        # Then disconnect
        response = client.post('/api/users/test-user/disconnect')
        data = json.loads(response.data)
        
        assert response.status_code == 200
        assert data['user_id'] == 'test-user'
    
    def test_disconnect_nonexistent_user(self, client):
        """Test disconnecting a user that doesn't exist"""
        response = client.post('/api/users/nonexistent/disconnect')
        
        assert response.status_code == 404
    
    def test_list_users(self, client):
        """Test listing all users"""
        # Connect some users
        client.post('/api/users/connect',
                   json={'user_id': 'user1'},
                   content_type='application/json')
        client.post('/api/users/connect',
                   json={'user_id': 'user2'},
                   content_type='application/json')
        
        response = client.get('/api/users')
        data = json.loads(response.data)
        
        assert response.status_code == 200
        assert 'users' in data
        assert 'count' in data
        assert data['count'] >= 2
        
        # Check that users are in the list
        user_ids = [u['user_id'] for u in data['users']]
        assert 'user1' in user_ids
        assert 'user2' in user_ids
    
    def test_get_user_peers(self, client):
        """Test getting peer users"""
        # Connect multiple users
        client.post('/api/users/connect',
                   json={'user_id': 'user1'},
                   content_type='application/json')
        client.post('/api/users/connect',
                   json={'user_id': 'user2'},
                   content_type='application/json')
        client.post('/api/users/connect',
                   json={'user_id': 'user3'},
                   content_type='application/json')
        
        # Get peers for user1
        response = client.get('/api/users/user1/peers')
        data = json.loads(response.data)
        
        assert response.status_code == 200
        assert data['user_id'] == 'user1'
        assert 'peers' in data
        assert len(data['peers']) == 2
        assert 'user2' in data['peers']
        assert 'user3' in data['peers']
        assert 'user1' not in data['peers']
    
    def test_get_peers_nonexistent_user(self, client):
        """Test getting peers for a user that doesn't exist"""
        response = client.get('/api/users/nonexistent/peers')
        
        assert response.status_code == 404
