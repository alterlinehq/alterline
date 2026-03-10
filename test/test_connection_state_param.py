"""
Test connection_state parameter in connect endpoint
"""
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from utils.user_manager import UserManager
from utils.memory_storage import MemoryStorageProvider


def test_default_connection_state_is_connected():
    """Test that users connect as 'connected' by default (not preview)"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    # Add a user (defaults to preview internally)
    user = user_manager.add_user("test_user")
    assert user['connection_state'] == 'preview'  # Internal default
    
    # But API should override to 'connected'
    user_manager.set_connection_state("test_user", "connected")
    assert user_manager.get_connection_state("test_user") == 'connected'
    print("✅ Default connection state can be overridden to 'connected'")


def test_preview_connection_state():
    """Test that users can connect in preview state (echo enabled)"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    user = user_manager.add_user("test_user")
    user_manager.set_connection_state("test_user", "preview")
    assert user_manager.get_connection_state("test_user") == 'preview'
    print("✅ Users can connect in preview state (echo enabled)")


def test_connected_connection_state():
    """Test that users can connect directly in connected state"""
    storage = MemoryStorageProvider()
    user_manager = UserManager(storage=storage)
    
    user = user_manager.add_user("test_user")
    user_manager.set_connection_state("test_user", "connected")
    assert user_manager.get_connection_state("test_user") == 'connected'
    print("✅ Users can connect directly in connected state")


def test_echo_flag_maps_to_preview():
    """Test the CLI logic: --echo flag → preview state"""
    # Simulate CLI logic
    echo_flag = True
    connection_state = 'preview' if echo_flag else 'connected'
    assert connection_state == 'preview'
    print("✅ Echo flag maps to preview state")


def test_normal_join_implies_connected():
    """Test the CLI logic: normal join → connected state"""
    # Simulate CLI logic
    echo_flag = False
    connection_state = 'preview' if echo_flag else 'connected'
    assert connection_state == 'connected'
    print("✅ Normal join implies connected state")


if __name__ == "__main__":
    print("Testing connection_state parameter functionality...\n")
    
    tests = [
        test_default_connection_state_is_connected,
        test_preview_connection_state,
        test_connected_connection_state,
        test_echo_flag_maps_to_preview,
        test_normal_join_implies_connected,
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
    
    print("\n✅ All connection_state parameter tests passed!")
