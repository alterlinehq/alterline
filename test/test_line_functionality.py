"""
Tests for line functionality - grouping users together
"""
import pytest
import json
from line_manager import LineManager
from user_manager import UserManager


@pytest.fixture
def client():
    """Create a test client for the Flask app"""
    # Import app here to avoid circular imports and missing dependencies
    try:
        from app import app
        app.config['TESTING'] = True
        with app.test_client() as client:
            yield client
    except ImportError:
        pytest.skip("App dependencies not available")


@pytest.fixture
def fresh_line_manager():
    """Create a fresh line manager for each test"""
    return LineManager()


@pytest.fixture
def fresh_user_manager_with_lines():
    """Create a fresh user manager with line support"""
    lm = LineManager()
    um = UserManager(line_manager=lm)
    return um, lm


class TestLineManager:
    """Tests for the LineManager class"""
    
    def test_create_line(self, fresh_line_manager):
        """Test creating a new line"""
        line = fresh_line_manager.create_line("user1")
        
        assert 'line_id' in line
        assert line['creator'] == "user1"
        assert len(line['line_id']) == 8
        assert "user1" in line['users']
        assert 'created_at' in line
    
    def test_line_id_uniqueness(self, fresh_line_manager):
        """Test that line IDs are unique"""
        line1 = fresh_line_manager.create_line("user1")
        line2 = fresh_line_manager.create_line("user2")
        
        assert line1['line_id'] != line2['line_id']
    
    def test_join_line(self, fresh_line_manager):
        """Test joining an existing line"""
        # Create a line
        line = fresh_line_manager.create_line("user1")
        line_id = line['line_id']
        
        # Join the line
        success = fresh_line_manager.join_line("user2", line_id)
        assert success
        
        # Verify users in line
        users = fresh_line_manager.get_line_users(line_id)
        assert "user1" in users
        assert "user2" in users
        assert len(users) == 2
    
    def test_join_nonexistent_line(self, fresh_line_manager):
        """Test joining a line that doesn't exist"""
        success = fresh_line_manager.join_line("user1", "nonexistent")
        assert not success
    
    def test_get_line_peers(self, fresh_line_manager):
        """Test getting peers in the same line"""
        # Create a line with multiple users
        line = fresh_line_manager.create_line("user1")
        line_id = line['line_id']
        fresh_line_manager.join_line("user2", line_id)
        fresh_line_manager.join_line("user3", line_id)
        
        # Get peers for user1
        peers = fresh_line_manager.get_line_peers("user1")
        assert "user2" in peers
        assert "user3" in peers
        assert "user1" not in peers
        assert len(peers) == 2
    
    def test_remove_user_from_line(self, fresh_line_manager):
        """Test removing a user from a line"""
        # Create a line with two users
        line = fresh_line_manager.create_line("user1")
        line_id = line['line_id']
        fresh_line_manager.join_line("user2", line_id)
        
        # Remove user2
        success = fresh_line_manager.remove_user_from_line("user2")
        assert success
        
        # Verify user2 is not in line
        users = fresh_line_manager.get_line_users(line_id)
        assert "user2" not in users
        assert "user1" in users
    
    def test_line_deleted_when_empty(self, fresh_line_manager):
        """Test that a line is deleted when all users leave"""
        # Create a line
        line = fresh_line_manager.create_line("user1")
        line_id = line['line_id']
        
        assert fresh_line_manager.line_exists(line_id)
        
        # Remove the only user
        fresh_line_manager.remove_user_from_line("user1")
        
        # Line should be deleted
        assert not fresh_line_manager.line_exists(line_id)
    
    def test_user_switches_lines(self, fresh_line_manager):
        """Test that a user can switch from one line to another"""
        # Create two lines
        line1 = fresh_line_manager.create_line("user1")
        line1_id = line1['line_id']
        
        line2 = fresh_line_manager.create_line("user2")
        line2_id = line2['line_id']
        
        # User3 joins line1
        fresh_line_manager.join_line("user3", line1_id)
        assert "user3" in fresh_line_manager.get_line_users(line1_id)
        
        # User3 joins line2 (should automatically leave line1)
        fresh_line_manager.join_line("user3", line2_id)
        assert "user3" not in fresh_line_manager.get_line_users(line1_id)
        assert "user3" in fresh_line_manager.get_line_users(line2_id)
    
    def test_list_lines(self, fresh_line_manager):
        """Test listing all lines"""
        # Create multiple lines
        line1 = fresh_line_manager.create_line("user1")
        line2 = fresh_line_manager.create_line("user2")
        
        lines = fresh_line_manager.list_lines()
        assert len(lines) == 2
        assert line1['line_id'] in lines
        assert line2['line_id'] in lines
    
    def test_get_user_line(self, fresh_line_manager):
        """Test getting the line a user belongs to"""
        line = fresh_line_manager.create_line("user1")
        line_id = line['line_id']
        
        user_line = fresh_line_manager.get_user_line("user1")
        assert user_line == line_id
        
        # User not in any line
        assert fresh_line_manager.get_user_line("user2") is None


class TestUserManagerWithLines:
    """Tests for UserManager integration with LineManager"""
    
    def test_get_peer_user_ids_with_lines(self, fresh_user_manager_with_lines):
        """Test that get_peer_user_ids respects line boundaries"""
        um, lm = fresh_user_manager_with_lines
        
        # Add users
        um.add_user("user1")
        um.add_user("user2")
        um.add_user("user3")
        
        # Create lines
        line1 = lm.create_line("user1")
        line1_id = line1['line_id']
        lm.join_line("user2", line1_id)
        
        line2 = lm.create_line("user3")
        
        # User1 should only see user2 as peer (same line)
        peers1 = um.get_peer_user_ids("user1")
        assert "user2" in peers1
        assert "user3" not in peers1
        assert len(peers1) == 1
        
        # User3 should see no peers (alone in line)
        peers3 = um.get_peer_user_ids("user3")
        assert len(peers3) == 0
    
    def test_get_peer_user_ids_no_line(self, fresh_user_manager_with_lines):
        """Test that users not in a line have no peers"""
        um, lm = fresh_user_manager_with_lines
        
        # Add users but don't put them in lines
        um.add_user("user1")
        um.add_user("user2")
        
        # Users should have no peers
        peers1 = um.get_peer_user_ids("user1")
        assert len(peers1) == 0
        
        peers2 = um.get_peer_user_ids("user2")
        assert len(peers2) == 0


class TestLineAPI:
    """Tests for the line-related API endpoints"""
    
    def test_create_line_endpoint(self, client):
        """Test creating a line via API"""
        response = client.post(
            '/api/lines/create',
            data=json.dumps({"user_id": "test-user"}),
            content_type='application/json'
        )
        
        assert response.status_code == 201
        data = json.loads(response.data)
        assert 'line_id' in data
        assert data['creator'] == "test-user"
        assert 'created_at' in data
    
    def test_create_line_missing_user_id(self, client):
        """Test creating a line without user_id"""
        response = client.post(
            '/api/lines/create',
            data=json.dumps({}),
            content_type='application/json'
        )
        
        assert response.status_code == 400
        data = json.loads(response.data)
        assert 'error' in data
    
    def test_join_line_endpoint(self, client):
        """Test joining a line via API"""
        # First create a line
        create_response = client.post(
            '/api/lines/create',
            data=json.dumps({"user_id": "user1"}),
            content_type='application/json'
        )
        line_id = json.loads(create_response.data)['line_id']
        
        # Join the line
        join_response = client.post(
            f'/api/lines/{line_id}/join',
            data=json.dumps({"user_id": "user2"}),
            content_type='application/json'
        )
        
        assert join_response.status_code == 200
        data = json.loads(join_response.data)
        assert data['line_id'] == line_id
        assert data['user_id'] == "user2"
    
    def test_join_nonexistent_line_endpoint(self, client):
        """Test joining a nonexistent line via API"""
        response = client.post(
            '/api/lines/nonexistent/join',
            data=json.dumps({"user_id": "user1"}),
            content_type='application/json'
        )
        
        assert response.status_code == 404
        data = json.loads(response.data)
        assert 'error' in data
    
    def test_get_line_endpoint(self, client):
        """Test getting line info via API"""
        # Create a line
        create_response = client.post(
            '/api/lines/create',
            data=json.dumps({"user_id": "user1"}),
            content_type='application/json'
        )
        line_id = json.loads(create_response.data)['line_id']
        
        # Get line info
        get_response = client.get(f'/api/lines/{line_id}')
        
        assert get_response.status_code == 200
        data = json.loads(get_response.data)
        assert data['line_id'] == line_id
        assert data['creator'] == "user1"
        assert 'users' in data
    
    def test_list_lines_endpoint(self, client):
        """Test listing all lines via API"""
        # Create some lines
        client.post(
            '/api/lines/create',
            data=json.dumps({"user_id": "user1"}),
            content_type='application/json'
        )
        client.post(
            '/api/lines/create',
            data=json.dumps({"user_id": "user2"}),
            content_type='application/json'
        )
        
        # List lines
        response = client.get('/api/lines')
        
        assert response.status_code == 200
        data = json.loads(response.data)
        assert 'lines' in data
        assert 'count' in data
        assert data['count'] >= 2
