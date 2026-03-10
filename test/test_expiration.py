"""
Test script to verify room expiration functionality
"""
import sys
import os
from datetime import datetime, timezone, timedelta

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.line_manager import LineManager
from utils.memory_storage import MemoryStorageProvider


def test_expiration():
    """Test that lines expire correctly"""
    print("Testing line expiration functionality...\n")
    
    # Create line manager with memory storage
    storage = MemoryStorageProvider()
    line_manager = LineManager(storage=storage)
    
    # Create a test line
    print("1. Creating a test line...")
    line = line_manager.create_line("test_user_1")
    line_id = line['line_id']
    print(f"   Created line: {line_id}")
    print(f"   Created at: {line['created_at']}")
    
    # Add more users to the line
    print("\n2. Adding users to the line...")
    line_manager.join_line("test_user_2", line_id)
    line_manager.join_line("test_user_3", line_id)
    users = line_manager.get_line_users(line_id)
    print(f"   Users in line: {users}")
    
    # Test expiration check with 0 hours (should be expired)
    print("\n3. Testing expiration check (0 hours - should expire)...")
    expired = line_manager.get_expired_lines(expiration_hours=0.0)
    print(f"   Expired lines: {expired}")
    
    if line_id in expired:
        print("   ✓ Line correctly identified as expired")
    else:
        print("   ✗ ERROR: Line should be expired but wasn't detected")
        return False
    
    # Test expiration check with 24 hours (should NOT be expired)
    print("\n4. Testing expiration check (24 hours - should NOT expire)...")
    not_expired = line_manager.get_expired_lines(expiration_hours=24.0)
    print(f"   Expired lines: {not_expired}")
    
    if line_id not in not_expired:
        print("   ✓ Line correctly identified as NOT expired")
    else:
        print("   ✗ ERROR: Line should not be expired yet")
        return False
    
    # Test removing all users
    print("\n5. Testing remove all users from line...")
    removed_users = line_manager.remove_all_users_from_line(line_id)
    print(f"   Removed users: {removed_users}")
    
    if len(removed_users) == 3 and removed_users == {"test_user_1", "test_user_2", "test_user_3"}:
        print("   ✓ All users removed correctly")
    else:
        print(f"   ✗ ERROR: Expected 3 users, got {len(removed_users)}")
        return False
    
    # Verify line no longer exists
    print("\n6. Verifying line was deleted...")
    line_exists = line_manager.line_exists(line_id)
    print(f"   Line exists: {line_exists}")
    
    if not line_exists:
        print("   ✓ Line correctly deleted after removing all users")
    else:
        print("   ✗ ERROR: Line should be deleted")
        return False
    
    # Test with artificially old line
    print("\n7. Testing with artificially old line...")
    line2 = line_manager.create_line("test_user_4")
    line_id_2 = line2['line_id']
    
    # Manually set created_at to 25 hours ago
    old_time = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    storage.lines[line_id_2]['created_at'] = old_time
    print(f"   Created line {line_id_2} with timestamp: {old_time}")
    
    expired_old = line_manager.get_expired_lines(expiration_hours=24.0)
    print(f"   Expired lines (24h threshold): {expired_old}")
    
    if line_id_2 in expired_old:
        print("   ✓ Old line correctly identified as expired")
    else:
        print("   ✗ ERROR: Old line should be expired")
        return False
    
    print("\n" + "="*50)
    print("✓ All tests passed!")
    print("="*50)
    return True


if __name__ == "__main__":
    try:
        success = test_expiration()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"\n✗ Test failed with exception: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
