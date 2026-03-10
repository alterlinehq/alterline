"""
Test LiveKit Cloud participant forwarding functionality
"""
import sys
import os

# Add agents directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'agents'))

from bridge_agent import is_livekit_cloud


def test_is_livekit_cloud_detection():
    """Test that LiveKit Cloud URLs are correctly detected"""
    # LiveKit Cloud URLs should return True
    assert is_livekit_cloud("wss://my-project.livekit.cloud") is True
    assert is_livekit_cloud("wss://my-project.livekit.cloud:443") is True
    assert is_livekit_cloud("ws://test.livekit.cloud") is True
    assert is_livekit_cloud("https://example.livekit.cloud") is True
    print("✅ LiveKit Cloud URLs correctly detected")
    
    # Non-LiveKit Cloud URLs should return False
    assert is_livekit_cloud("ws://localhost:7880") is False
    assert is_livekit_cloud("wss://my-self-hosted.example.com") is False
    assert is_livekit_cloud("http://192.168.1.100:7880") is False
    assert is_livekit_cloud("wss://livekit.mycompany.com") is False
    print("✅ Non-LiveKit Cloud URLs correctly identified")
    
    # Edge cases
    assert is_livekit_cloud("") is False
    assert is_livekit_cloud(None) is False
    print("✅ Edge cases handled correctly")


def test_is_livekit_cloud_case_insensitive():
    """Test that detection is case-insensitive"""
    assert is_livekit_cloud("wss://my-project.LIVEKIT.CLOUD") is True
    assert is_livekit_cloud("wss://my-project.LiveKit.Cloud") is True
    print("✅ Case-insensitive detection works correctly")


def test_token_grants_for_forwarding():
    """Test that tokens include room_admin and destination_room for LiveKit Cloud"""
    from livekit import api
    
    # Test LiveKit Cloud scenario with grants
    line_room = "line:abc123"
    home_room = "user:test"
    
    grants_kwargs = {
        'room_join': True,
        'room': home_room,
        'can_publish': True,
        'can_subscribe': True,
        'room_admin': True,
        'destination_room': line_room
    }
    
    grants = api.VideoGrants(**grants_kwargs)
    assert grants.room_admin is True
    assert grants.destination_room == line_room
    print("✅ VideoGrants correctly includes room_admin and destination_room")
    
    # Test token generation
    token = api.AccessToken('test_key', 'test_secret') \
        .with_identity('agent:test:home') \
        .with_name('Bridge Agent for test') \
        .with_grants(grants)
    
    jwt = token.to_jwt()
    assert len(jwt) > 0
    print("✅ AccessToken with forwarding grants created successfully")
    
    # Test without forwarding grants (self-hosted scenario)
    grants_no_forward = api.VideoGrants(
        room_join=True,
        room=home_room,
        can_publish=False,
        can_subscribe=True
    )
    
    assert grants_no_forward.room_admin is None
    assert grants_no_forward.destination_room is None
    print("✅ VideoGrants without forwarding grants works correctly")


def test_grant_conditions():
    """Test the conditions for adding room_admin and destination_room grants"""
    from livekit import api
    
    line_room = "line:abc123"
    home_room = "user:test"
    
    # Scenario 1: LiveKit Cloud + can_publish=True + line_room exists
    # Should have forwarding grants
    use_forwarding = True
    can_publish = True
    line_room_name = line_room
    
    grants_kwargs = {
        'room_join': True,
        'room': home_room,
        'can_publish': can_publish,
        'can_subscribe': True
    }
    
    if use_forwarding and line_room_name and can_publish:
        grants_kwargs['room_admin'] = True
        grants_kwargs['destination_room'] = line_room_name
    
    grants = api.VideoGrants(**grants_kwargs)
    assert grants.room_admin is True, "Should have room_admin when all conditions met"
    assert grants.destination_room == line_room, "Should have destination_room when all conditions met"
    print("✅ Grants added when all conditions met (LiveKit Cloud + publish + line room)")
    
    # Scenario 2: LiveKit Cloud + can_publish=False (preview mode without line)
    # Should NOT have forwarding grants
    can_publish = False
    grants_kwargs = {
        'room_join': True,
        'room': home_room,
        'can_publish': can_publish,
        'can_subscribe': True
    }
    
    if use_forwarding and line_room_name and can_publish:
        grants_kwargs['room_admin'] = True
        grants_kwargs['destination_room'] = line_room_name
    
    grants = api.VideoGrants(**grants_kwargs)
    assert grants.room_admin is None, "Should NOT have room_admin when can_publish=False"
    assert grants.destination_room is None, "Should NOT have destination_room when can_publish=False"
    print("✅ Grants NOT added when can_publish=False (preview without forwarding)")
    
    # Scenario 3: Self-hosted (no forwarding) + can_publish=True
    # Should NOT have forwarding grants
    use_forwarding = False
    can_publish = True
    grants_kwargs = {
        'room_join': True,
        'room': home_room,
        'can_publish': can_publish,
        'can_subscribe': True
    }
    
    if use_forwarding and line_room_name and can_publish:
        grants_kwargs['room_admin'] = True
        grants_kwargs['destination_room'] = line_room_name
    
    grants = api.VideoGrants(**grants_kwargs)
    assert grants.room_admin is None, "Should NOT have room_admin on self-hosted"
    assert grants.destination_room is None, "Should NOT have destination_room on self-hosted"
    print("✅ Grants NOT added for self-hosted deployment")
    
    # Scenario 4: LiveKit Cloud but no line_room_name
    # Should NOT have forwarding grants
    use_forwarding = True
    line_room_name = None
    grants_kwargs = {
        'room_join': True,
        'room': home_room,
        'can_publish': can_publish,
        'can_subscribe': True
    }
    
    if use_forwarding and line_room_name and can_publish:
        grants_kwargs['room_admin'] = True
        grants_kwargs['destination_room'] = line_room_name
    
    grants = api.VideoGrants(**grants_kwargs)
    assert grants.room_admin is None, "Should NOT have room_admin when no line room"
    assert grants.destination_room is None, "Should NOT have destination_room when no line room"
    print("✅ Grants NOT added when line_room_name is None")


if __name__ == "__main__":
    print("Testing LiveKit Cloud participant forwarding...\n")
    try:
        test_is_livekit_cloud_detection()
        test_is_livekit_cloud_case_insensitive()
        test_token_grants_for_forwarding()
        test_grant_conditions()
        print("\n✅ All participant forwarding tests passed!")
    except AssertionError as e:
        print(f"\n❌ Test failed: {e}")
        exit(1)
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        exit(1)
