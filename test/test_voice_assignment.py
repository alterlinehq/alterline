"""
Test voice assignment functionality
"""
from user_manager import UserManager


def test_voice_assignment():
    """Test that voices are assigned correctly"""
    # Create user manager with 4 voices
    voices = ["voice1", "voice2", "voice3", "voice4"]
    manager = UserManager(available_voices=voices)
    
    # Add 4 users
    user1 = manager.add_user("user1")
    user2 = manager.add_user("user2")
    user3 = manager.add_user("user3")
    user4 = manager.add_user("user4")
    
    # Check that each got a different voice (round-robin)
    assigned_voices = [user1['voice_id'], user2['voice_id'], user3['voice_id'], user4['voice_id']]
    print(f"Assigned voices: {assigned_voices}")
    
    # All 4 voices should be used
    assert len(set(assigned_voices)) == 4, "All 4 voices should be assigned"
    assert set(assigned_voices) == set(voices), "All voices should be from the available list"
    
    # Add a 5th user - should reuse a voice
    user5 = manager.add_user("user5")
    print(f"5th user voice: {user5['voice_id']}")
    assert user5['voice_id'] in voices, "5th user should get one of the 4 voices"
    
    print("✅ All voice assignment tests passed!")
    return True


def test_voice_persistence():
    """Test that voice assignment persists for reconnecting users"""
    voices = ["voice1", "voice2", "voice3", "voice4"]
    manager = UserManager(available_voices=voices)
    
    # Add user
    user1 = manager.add_user("user1")
    first_voice = user1['voice_id']
    print(f"User1 first connection: {first_voice}")
    
    # Remove user
    manager.remove_user("user1")
    
    # Add same user again
    user1_again = manager.add_user("user1")
    second_voice = user1_again['voice_id']
    print(f"User1 reconnection: {second_voice}")
    
    # Voice should persist
    assert first_voice == second_voice, "Voice should persist after reconnection"
    
    print("✅ Voice persistence test passed!")
    return True


def test_voice_distribution():
    """Test that voices are distributed evenly"""
    voices = ["voice1", "voice2", "voice3", "voice4"]
    manager = UserManager(available_voices=voices)
    
    # Add 8 users
    users = [manager.add_user(f"user{i}") for i in range(8)]
    
    # Count voice usage
    voice_counts = {}
    for user in users:
        voice = user['voice_id']
        voice_counts[voice] = voice_counts.get(voice, 0) + 1
    
    print(f"Voice distribution: {voice_counts}")
    
    # Each voice should be used twice (8 users / 4 voices = 2)
    for voice in voices:
        assert voice_counts[voice] == 2, f"Voice {voice} should be used exactly twice"
    
    print("✅ Voice distribution test passed!")
    return True


if __name__ == "__main__":
    print("Testing voice assignment functionality...\n")
    test_voice_assignment()
    print()
    test_voice_persistence()
    print()
    test_voice_distribution()
    print("\n✅ All tests passed!")
