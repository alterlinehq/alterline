"""
Test echo mode functionality
"""
from bridge_agent import BridgeAgent


def test_echo_mode_initialization():
    """Test that BridgeAgent initializes correctly with echo mode"""
    # Test with echo mode disabled (default)
    agent_no_echo = BridgeAgent(
        user_id="test_user",
        livekit_url="ws://localhost:7880",
        api_key="test_key",
        api_secret="test_secret",
        assemblyai_key="test_assemblyai",
        cartesia_key="test_cartesia",
        cartesia_voice="test_voice",
        echo_mode=False
    )
    
    assert agent_no_echo.echo_mode is False
    assert agent_no_echo.home_source is None
    assert agent_no_echo.home_track is None
    assert agent_no_echo.user_participant is None
    assert agent_no_echo.user_audio_publication is None
    print("✅ Agent with echo_mode=False initialized correctly")
    
    # Test with echo mode enabled
    agent_echo = BridgeAgent(
        user_id="test_user",
        livekit_url="ws://localhost:7880",
        api_key="test_key",
        api_secret="test_secret",
        assemblyai_key="test_assemblyai",
        cartesia_key="test_cartesia",
        cartesia_voice="test_voice",
        echo_mode=True
    )
    
    assert agent_echo.echo_mode is True
    assert agent_echo.home_source is None  # Will be created on connection
    assert agent_echo.home_track is None  # Will be created on connection
    assert agent_echo.user_participant is None  # Will be set when user track is subscribed
    assert agent_echo.user_audio_publication is None  # Will be set when user track is subscribed
    print("✅ Agent with echo_mode=True initialized correctly")


def test_echo_mode_attributes():
    """Test that echo mode attributes are properly set"""
    agent = BridgeAgent(
        user_id="alice",
        livekit_url="ws://localhost:7880",
        api_key="test_key",
        api_secret="test_secret",
        assemblyai_key="test_assemblyai",
        cartesia_key="test_cartesia",
        echo_mode=True
    )
    
    assert agent.user_id == "alice"
    assert agent.agent_identity == "agent:alice"
    assert agent.home_room_name == "user:alice"
    assert agent.echo_mode is True
    print("✅ Echo mode agent has correct identity and room names")


if __name__ == "__main__":
    print("Testing echo mode functionality...\n")
    try:
        test_echo_mode_initialization()
        test_echo_mode_attributes()
        print("\n✅ All echo mode tests passed!")
    except AssertionError as e:
        print(f"\n❌ Test failed: {e}")
        exit(1)
    except Exception as e:
        print(f"\n❌ Unexpected error: {e}")
        exit(1)
