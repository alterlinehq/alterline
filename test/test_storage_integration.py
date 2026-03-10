"""
Tests for LineManager and UserManager with storage providers
"""
import pytest
import sys
import os

# Add parent directory to path for imports
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from utils.line_manager import LineManager
from utils.user_manager import UserManager
from utils.memory_storage import MemoryStorageProvider


@pytest.fixture
def memory_storage():
    """Create a fresh memory storage provider"""
    return MemoryStorageProvider()


@pytest.fixture
def line_manager_with_memory(memory_storage):
    """Create a LineManager with memory storage"""
    return LineManager(storage=memory_storage)


@pytest.fixture
def user_manager_with_memory(memory_storage):
    """Create a UserManager with memory storage"""
    return UserManager(storage=memory_storage)


@pytest.fixture
def user_manager_with_lines(memory_storage):
    """Create UserManager with LineManager support"""
    lm = LineManager(storage=memory_storage)
    um = UserManager(line_manager=lm, storage=memory_storage)
    return um, lm


class TestLineManagerWithStorage:
    """Tests for LineManager with storage provider"""
    
    def test_create_line(self, line_manager_with_memory):
        """Test creating a line"""
        line = line_manager_with_memory.create_line("user1")
        
        assert 'line_id' in line
        assert line['creator'] == "user1"
        assert len(line['line_id']) == 8
        assert "user1" in line['users']
        assert 'created_at' in line
    
    def test_join_line(self, line_manager_with_memory):
        """Test joining a line"""
        line = line_manager_with_memory.create_line("user1")
        line_id = line['line_id']
        
        success = line_manager_with_memory.join_line("user2", line_id)
        assert success
        
        users = line_manager_with_memory.get_line_users(line_id)
        assert "user1" in users
        assert "user2" in users
        assert len(users) == 2
    
    def test_remove_user_from_line(self, line_manager_with_memory):
        """Test removing a user from a line"""
        line = line_manager_with_memory.create_line("user1")
        line_id = line['line_id']
        line_manager_with_memory.join_line("user2", line_id)
        
        success = line_manager_with_memory.remove_user_from_line("user2")
        assert success
        
        users = line_manager_with_memory.get_line_users(line_id)
        assert "user1" in users
        assert "user2" not in users
    
    def test_get_line_peers(self, line_manager_with_memory):
        """Test getting peers in a line"""
        line = line_manager_with_memory.create_line("user1")
        line_id = line['line_id']
        line_manager_with_memory.join_line("user2", line_id)
        line_manager_with_memory.join_line("user3", line_id)
        
        peers = line_manager_with_memory.get_line_peers("user1")
        assert "user2" in peers
        assert "user3" in peers
        assert "user1" not in peers
        assert len(peers) == 2
    
    def test_list_lines(self, line_manager_with_memory):
        """Test listing all lines"""
        line1 = line_manager_with_memory.create_line("user1")
        line2 = line_manager_with_memory.create_line("user2")
        
        lines = line_manager_with_memory.list_lines()
        assert len(lines) == 2
        assert line1['line_id'] in lines
        assert line2['line_id'] in lines
    
    def test_line_exists(self, line_manager_with_memory):
        """Test checking if a line exists"""
        line = line_manager_with_memory.create_line("user1")
        line_id = line['line_id']
        
        assert line_manager_with_memory.line_exists(line_id)
        assert not line_manager_with_memory.line_exists("nonexistent")
    
    def test_empty_line_cleanup(self, line_manager_with_memory):
        """Test that empty lines are cleaned up"""
        line = line_manager_with_memory.create_line("user1")
        line_id = line['line_id']
        
        # Remove the only user
        line_manager_with_memory.remove_user_from_line("user1")
        
        # Line should be deleted
        assert not line_manager_with_memory.line_exists(line_id)


class TestUserManagerWithStorage:
    """Tests for UserManager with storage provider"""
    
    def test_add_user(self, user_manager_with_memory):
        """Test adding a user"""
        user = user_manager_with_memory.add_user("test-user")
        
        assert user['user_id'] == "test-user"
        assert user['room_name'] == "user:test-user"
        assert user['agent_identity'] == "agent:test-user"
        assert 'voice_id' in user
        assert 'joined_at' in user
    
    def test_user_exists(self, user_manager_with_memory):
        """Test checking if user exists"""
        assert not user_manager_with_memory.user_exists("test-user")
        
        user_manager_with_memory.add_user("test-user")
        assert user_manager_with_memory.user_exists("test-user")
    
    def test_remove_user(self, user_manager_with_memory):
        """Test removing a user"""
        user_manager_with_memory.add_user("test-user")
        assert user_manager_with_memory.user_exists("test-user")
        
        assert user_manager_with_memory.remove_user("test-user")
        assert not user_manager_with_memory.user_exists("test-user")
    
    def test_get_user(self, user_manager_with_memory):
        """Test getting user info"""
        user_manager_with_memory.add_user("test-user")
        user = user_manager_with_memory.get_user("test-user")
        
        assert user is not None
        assert user['user_id'] == "test-user"
    
    def test_list_users(self, user_manager_with_memory):
        """Test listing all users"""
        user_manager_with_memory.add_user("user1")
        user_manager_with_memory.add_user("user2")
        
        users = user_manager_with_memory.list_users()
        assert len(users) == 2
        assert "user1" in users
        assert "user2" in users
    
    def test_voice_assignment(self, user_manager_with_memory):
        """Test that voices are assigned to users"""
        user1 = user_manager_with_memory.add_user("user1")
        user2 = user_manager_with_memory.add_user("user2")
        
        assert 'voice_id' in user1
        assert 'voice_id' in user2
        # Voices should be from the available list
        assert user1['voice_id'] in user_manager_with_memory.available_voices
        assert user2['voice_id'] in user_manager_with_memory.available_voices
    
    def test_get_peer_user_ids_without_lines(self, user_manager_with_memory):
        """Test getting peers without line manager"""
        user_manager_with_memory.add_user("user1")
        user_manager_with_memory.add_user("user2")
        user_manager_with_memory.add_user("user3")
        
        peers = user_manager_with_memory.get_peer_user_ids("user1")
        assert "user2" in peers
        assert "user3" in peers
        assert "user1" not in peers
        assert len(peers) == 2
    
    def test_get_peer_user_ids_with_lines(self, user_manager_with_lines):
        """Test getting peers with line manager (should only return peers in same line)"""
        um, lm = user_manager_with_lines
        
        # Add users
        um.add_user("user1")
        um.add_user("user2")
        um.add_user("user3")
        
        # Create a line with user1 and user2
        line = lm.create_line("user1")
        lm.join_line("user2", line['line_id'])
        
        # user3 is not in any line
        
        # Peers of user1 should only be user2 (in same line)
        peers = um.get_peer_user_ids("user1")
        assert "user2" in peers
        assert "user3" not in peers
        assert len(peers) == 1
    
    def test_agent_running_status(self, user_manager_with_memory):
        """Test setting and checking agent running status"""
        user_manager_with_memory.add_user("test-user")
        
        assert not user_manager_with_memory.is_agent_running("test-user")
        
        user_manager_with_memory.set_agent_running("test-user", True)
        assert user_manager_with_memory.is_agent_running("test-user")
        
        user_manager_with_memory.set_agent_running("test-user", False)
        assert not user_manager_with_memory.is_agent_running("test-user")


# Test with Redis if available
try:
    from utils.redis_storage import RedisStorageProvider
    import redis
    
    @pytest.fixture
    def redis_storage():
        """Create a Redis storage provider for testing"""
        try:
            storage = RedisStorageProvider(
                host='localhost',
                port=6379,
                db=15,
                prefix='test_alterline:'
            )
            storage.redis.flushdb()
            yield storage
            storage.redis.flushdb()
        except redis.ConnectionError:
            pytest.skip("Redis not available")
    
    @pytest.fixture
    def line_manager_with_redis(redis_storage):
        """Create a LineManager with Redis storage"""
        return LineManager(storage=redis_storage)
    
    @pytest.fixture
    def user_manager_with_redis(redis_storage):
        """Create a UserManager with Redis storage"""
        return UserManager(storage=redis_storage)
    
    class TestLineManagerWithRedis:
        """Test LineManager with Redis storage"""
        
        def test_create_and_join_line_redis(self, line_manager_with_redis):
            """Test creating and joining a line with Redis"""
            line = line_manager_with_redis.create_line("user1")
            assert 'line_id' in line
            
            line_id = line['line_id']
            success = line_manager_with_redis.join_line("user2", line_id)
            assert success
            
            users = line_manager_with_redis.get_line_users(line_id)
            assert len(users) == 2
    
    class TestUserManagerWithRedis:
        """Test UserManager with Redis storage"""
        
        def test_add_and_remove_user_redis(self, user_manager_with_redis):
            """Test adding and removing a user with Redis"""
            user = user_manager_with_redis.add_user("test-user")
            assert user['user_id'] == "test-user"
            
            assert user_manager_with_redis.user_exists("test-user")
            
            user_manager_with_redis.remove_user("test-user")
            assert not user_manager_with_redis.user_exists("test-user")

except ImportError:
    pass
