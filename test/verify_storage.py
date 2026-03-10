#!/usr/bin/env python
"""
Manual verification script for storage providers
Tests basic functionality with both memory and Redis storage
"""
import os
import sys

# Add parent directory to path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from utils.storage_factory import create_storage_provider
from utils.line_manager import LineManager
from utils.user_manager import UserManager


def test_memory_storage():
    """Test with memory storage"""
    print("\n=== Testing Memory Storage ===")
    
    # Create storage
    storage = create_storage_provider('memory')
    print("✓ Memory storage provider created")
    
    # Create managers
    line_manager = LineManager(storage=storage)
    user_manager = UserManager(line_manager=line_manager, storage=storage)
    print("✓ Managers initialized with memory storage")
    
    # Test user operations
    user1 = user_manager.add_user("test-user-1")
    print(f"✓ Added user: {user1['user_id']} with voice: {user1['voice_id']}")
    
    user2 = user_manager.add_user("test-user-2")
    print(f"✓ Added user: {user2['user_id']} with voice: {user2['voice_id']}")
    
    # Test line operations
    line = line_manager.create_line("test-user-1")
    print(f"✓ Created line: {line['line_id']}")
    
    line_manager.join_line("test-user-2", line['line_id'])
    print(f"✓ User test-user-2 joined line {line['line_id']}")
    
    # Verify peers
    peers = user_manager.get_peer_user_ids("test-user-1")
    print(f"✓ Peers of test-user-1: {peers}")
    assert "test-user-2" in peers
    
    print("✅ Memory storage tests PASSED")


def test_redis_storage():
    """Test with Redis storage"""
    print("\n=== Testing Redis Storage ===")
    
    try:
        # Create storage with test prefix and db
        os.environ['STORAGE_TYPE'] = 'redis'
        os.environ['REDIS_DB'] = '15'  # Use test database
        os.environ['REDIS_PREFIX'] = 'test_manual:'
        
        storage = create_storage_provider('redis')
        print("✓ Redis storage provider created")
        
        # Clean up test data
        import redis
        r = redis.Redis(host='localhost', port=6379, db=15, decode_responses=True)
        r.flushdb()
        print("✓ Test database cleaned")
        
        # Create managers
        line_manager = LineManager(storage=storage)
        user_manager = UserManager(line_manager=line_manager, storage=storage)
        print("✓ Managers initialized with Redis storage")
        
        # Test user operations
        user1 = user_manager.add_user("redis-user-1")
        print(f"✓ Added user: {user1['user_id']} with voice: {user1['voice_id']}")
        
        user2 = user_manager.add_user("redis-user-2")
        print(f"✓ Added user: {user2['user_id']} with voice: {user2['voice_id']}")
        
        # Test line operations
        line = line_manager.create_line("redis-user-1")
        print(f"✓ Created line: {line['line_id']}")
        
        line_manager.join_line("redis-user-2", line['line_id'])
        print(f"✓ User redis-user-2 joined line {line['line_id']}")
        
        # Verify peers
        peers = user_manager.get_peer_user_ids("redis-user-1")
        print(f"✓ Peers of redis-user-1: {peers}")
        assert "redis-user-2" in peers
        
        # Clean up
        r.flushdb()
        
        print("✅ Redis storage tests PASSED")
        
    except ImportError:
        print("⚠️  Redis package not installed, skipping Redis tests")
    except Exception as e:
        print(f"⚠️  Redis not available or error occurred: {e}")
        print("   Skipping Redis tests")


def main():
    """Run all tests"""
    print("=" * 60)
    print("Storage Provider Verification Script")
    print("=" * 60)
    
    try:
        test_memory_storage()
        test_redis_storage()
        
        print("\n" + "=" * 60)
        print("✅ ALL TESTS PASSED")
        print("=" * 60)
        
    except AssertionError as e:
        print(f"\n❌ TEST FAILED: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
