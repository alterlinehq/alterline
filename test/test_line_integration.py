#!/usr/bin/env python3
"""
Simple integration test for line functionality without external dependencies
"""
import sys
import os

# Add utils and agents to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'utils'))

from line_manager import LineManager
from user_manager import UserManager


def test_line_workflow():
    """Test a complete line workflow"""
    print("🧪 Testing Line Functionality\n")
    
    # Initialize managers
    line_mgr = LineManager()
    user_mgr = UserManager(line_manager=line_mgr)
    
    # Scenario 1: User creates a line
    print("📝 Scenario 1: Alice creates a line")
    line = line_mgr.create_line("alice")
    line_id = line['line_id']
    print(f"   ✅ Line created: {line_id}")
    print(f"   Creator: {line['creator']}")
    print(f"   Users: {line['users']}")
    
    # Scenario 2: Bob joins the line
    print("\n📝 Scenario 2: Bob joins the line")
    success = line_mgr.join_line("bob", line_id)
    assert success, "Bob should be able to join the line"
    line = line_mgr.get_line(line_id)
    print(f"   ✅ Bob joined line {line_id}")
    print(f"   Users in line: {line['users']}")
    
    # Scenario 3: Add users to system and verify peer isolation
    print("\n📝 Scenario 3: Add users to system")
    user_mgr.add_user("alice")
    user_mgr.add_user("bob")
    user_mgr.add_user("charlie")
    
    # Charlie creates their own line
    line2 = line_mgr.create_line("charlie")
    line2_id = line2['line_id']
    print(f"   ✅ Charlie created separate line: {line2_id}")
    
    # Scenario 4: Verify peer isolation
    print("\n📝 Scenario 4: Verify peer isolation")
    alice_peers = user_mgr.get_peer_user_ids("alice")
    bob_peers = user_mgr.get_peer_user_ids("bob")
    charlie_peers = user_mgr.get_peer_user_ids("charlie")
    
    print(f"   Alice's peers: {alice_peers}")
    assert "bob" in alice_peers, "Alice should see Bob as peer"
    assert "charlie" not in alice_peers, "Alice should NOT see Charlie (different line)"
    print("   ✅ Alice sees Bob but not Charlie")
    
    print(f"   Bob's peers: {bob_peers}")
    assert "alice" in bob_peers, "Bob should see Alice as peer"
    assert "charlie" not in bob_peers, "Bob should NOT see Charlie (different line)"
    print("   ✅ Bob sees Alice but not Charlie")
    
    print(f"   Charlie's peers: {charlie_peers}")
    assert len(charlie_peers) == 0, "Charlie should have no peers (alone in line)"
    print("   ✅ Charlie has no peers (alone in line)")
    
    # Scenario 5: User switches lines
    print("\n📝 Scenario 5: Bob switches to Charlie's line")
    line_mgr.join_line("bob", line2_id)
    
    alice_peers = user_mgr.get_peer_user_ids("alice")
    bob_peers = user_mgr.get_peer_user_ids("bob")
    charlie_peers = user_mgr.get_peer_user_ids("charlie")
    
    print(f"   Alice's peers: {alice_peers}")
    assert "bob" not in alice_peers, "Alice should NOT see Bob (Bob left)"
    print("   ✅ Alice no longer sees Bob")
    
    print(f"   Bob's peers: {bob_peers}")
    assert "charlie" in bob_peers, "Bob should see Charlie (same line)"
    assert "alice" not in bob_peers, "Bob should NOT see Alice (different line)"
    print("   ✅ Bob now sees Charlie but not Alice")
    
    print(f"   Charlie's peers: {charlie_peers}")
    assert "bob" in charlie_peers, "Charlie should see Bob (same line)"
    print("   ✅ Charlie now sees Bob")
    
    # Scenario 6: List all lines
    print("\n📝 Scenario 6: List all lines")
    lines = line_mgr.list_lines()
    print(f"   Active lines: {len(lines)}")
    for lid, line in lines.items():
        print(f"      - {lid}: {len(line['users'])} user(s) - {line['users']}")
    
    # Scenario 7: User disconnects and line cleanup
    print("\n📝 Scenario 7: Test line cleanup")
    # Alice is alone in line 1, remove her
    line_mgr.remove_user_from_line("alice")
    
    # Check if line1 was deleted (should be, since it's empty)
    assert not line_mgr.line_exists(line_id), "Line 1 should be deleted (empty)"
    print(f"   ✅ Line {line_id} deleted (was empty)")
    
    # Line 2 still exists with Bob and Charlie
    assert line_mgr.line_exists(line2_id), "Line 2 should still exist"
    line2 = line_mgr.get_line(line2_id)
    assert len(line2['users']) == 2, "Line 2 should have 2 users"
    print(f"   ✅ Line {line2_id} still active with {len(line2['users'])} users")
    
    print("\n✅ All tests passed!")


if __name__ == "__main__":
    try:
        test_line_workflow()
    except AssertionError as e:
        print(f"\n❌ Test failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
