"""
Test phased room joining functionality (preview vs connected state)
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from utils.user_manager import UserManager
from utils.memory_storage import MemoryStorageProvider


def test_user_starts_in_preview_state():
    """Test that new users start in preview state"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add a new user
    user = user_manager.add_user("test_user")
    
    # Should default to preview state
    assert user['connection_state'] == 'preview'
    assert user_manager.get_connection_state("test_user") == 'preview'
    print("✅ New users start in preview state")


def test_transition_to_connected_state():
    """Test transitioning from preview to connected state"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add a user in preview state
    user_manager.add_user("test_user")
    assert user_manager.get_connection_state("test_user") == 'preview'
    
    # Transition to connected
    success = user_manager.set_connection_state("test_user", "connected")
    assert success is True
    assert user_manager.get_connection_state("test_user") == 'connected'
    print("✅ User can transition from preview to connected")


def test_invalid_state_raises_error():
    """Test that invalid states are rejected"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    user_manager.add_user("test_user")
    
    # Try to set invalid state
    try:
        user_manager.set_connection_state("test_user", "invalid_state")
        assert False, "Should have raised ValueError"
    except ValueError as e:
        assert "Invalid connection state" in str(e)
    
    # State should remain unchanged
    assert user_manager.get_connection_state("test_user") == 'preview'
    print("✅ Invalid states are rejected")


def test_state_for_nonexistent_user():
    """Test state operations on non-existent user"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Get state for non-existent user
    state = user_manager.get_connection_state("nonexistent")
    assert state is None
    
    # Set state for non-existent user
    success = user_manager.set_connection_state("nonexistent", "connected")
    assert success is False
    print("✅ Operations on non-existent users handled correctly")


def test_connection_state_persists():
    """Test that connection state persists across get operations"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add user
    user_manager.add_user("test_user")
    user_manager.set_connection_state("test_user", "connected")
    
    # Get user multiple times
    for _ in range(3):
        state = user_manager.get_connection_state("test_user")
        assert state == "connected"
    
    print("✅ Connection state persists correctly")


def test_multiple_users_independent_states():
    """Test that multiple users can have independent states"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add multiple users
    user_manager.add_user("user1")
    user_manager.add_user("user2")
    user_manager.add_user("user3")
    
    # Set different states
    user_manager.set_connection_state("user1", "connected")
    user_manager.set_connection_state("user2", "preview")
    user_manager.set_connection_state("user3", "connected")
    
    # Verify states are independent
    assert user_manager.get_connection_state("user1") == "connected"
    assert user_manager.get_connection_state("user2") == "preview"
    assert user_manager.get_connection_state("user3") == "connected"
    print("✅ Multiple users have independent states")


def test_connection_state_in_user_object():
    """Test that connection state is included in user object"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add user
    user = user_manager.add_user("test_user")
    assert 'connection_state' in user
    assert user['connection_state'] == 'preview'
    
    # Transition state
    user_manager.set_connection_state("test_user", "connected")
    
    # Get user and verify state
    updated_user = user_manager.get_user("test_user")
    assert updated_user['connection_state'] == 'connected'
    print("✅ Connection state is in user object")


if __name__ == "__main__":
    print("Testing phased room joining functionality...\n")
    
    tests = [
        test_user_starts_in_preview_state,
        test_transition_to_connected_state,
        test_invalid_state_raises_error,
        test_state_for_nonexistent_user,
        test_connection_state_persists,
        test_multiple_users_independent_states,
        test_connection_state_in_user_object,
    ]
    
    for test in tests:
        try:
            test()
        except AssertionError as e:
            print(f"\n❌ Test failed: {test.__name__}")
            print(f"   {e}")
            sys.exit(1)
        except Exception as e:
            print(f"\n❌ Unexpected error in {test.__name__}: {e}")
            import traceback
            traceback.print_exc()
            sys.exit(1)
    
    print("\n✅ All phased joining tests passed!")

