"""
Test that UserManager works with hardcoded voices
"""
from user_manager import UserManager


def test_default_hardcoded_voices():
    """Test that UserManager uses hardcoded voices by default"""
    manager = UserManager()  # No voices passed - should use hardcoded defaults
    
    # Check that the manager has the expected hardcoded voices
    expected_voices = [
        "a0e99841-438c-4a64-b679-ae501e7d6091",  # Voice 1: Classy British Man
        "79a125e8-cd45-4c13-8a67-188112f4dd22",  # Voice 2: Friendly Woman
        "694f9389-aac1-45b6-b726-9d9369183238",  # Voice 3: Pleasant Man
        "fb26447f-308b-471e-8b00-8e9f04284eb5",  # Voice 4: Professional Woman
    ]
    
    assert manager.available_voices == expected_voices, "Hardcoded voices don't match expected"
    print(f"✅ Hardcoded voices loaded correctly: {len(manager.available_voices)} voices")
    
    # Add users and verify they get assigned from the hardcoded voices
    user1 = manager.add_user("user1")
    user2 = manager.add_user("user2")
    user3 = manager.add_user("user3")
    user4 = manager.add_user("user4")
    
    assigned_voices = [user1['voice_id'], user2['voice_id'], user3['voice_id'], user4['voice_id']]
    print(f"✅ Assigned voices: {assigned_voices}")
    
    # All assigned voices should be from the hardcoded list
    for voice in assigned_voices:
        assert voice in expected_voices, f"Voice {voice} not in hardcoded list"
    
    print("✅ All users assigned hardcoded voices correctly!")
    return True


if __name__ == "__main__":
    print("Testing hardcoded voices in UserManager...\n")
    test_default_hardcoded_voices()
    print("\n✅ All tests passed!")
