"""
Test script to verify AssemblyAI and Cartesia integrations
"""
import os
import sys

def test_imports():
    """Test that required modules can be imported"""
    print("Testing imports...")
    
    try:
        import assemblyai as aai
        print("✅ AssemblyAI import successful")
    except ImportError as e:
        print(f"❌ AssemblyAI import failed: {e}")
        return False
    
    try:
        from cartesia import Cartesia
        print("✅ Cartesia import successful")
    except ImportError as e:
        print(f"❌ Cartesia import failed: {e}")
        return False
    
    try:
        from bridge_agent import AssemblyAISpeechRecognizer, CartesiaSpeechSynthesizer
        print("✅ Bridge agent classes import successful")
    except ImportError as e:
        print(f"❌ Bridge agent classes import failed: {e}")
        return False
    
    return True

def test_stt_initialization():
    """Test AssemblyAI initialization"""
    print("\nTesting AssemblyAI initialization...")
    
    from bridge_agent import AssemblyAISpeechRecognizer
    
    # Test with dummy key
    try:
        stt = AssemblyAISpeechRecognizer(api_key="test_key", sample_rate=16000)
        print("✅ AssemblyAI initialized (with test key)")
        
        # Test that the new timeout configuration is properly initialized
        assert hasattr(stt, 'partial_timeout_seconds'), "Missing partial_timeout_seconds attribute"
        assert stt.partial_timeout_seconds == 3.0, f"Expected default timeout of 3.0, got {stt.partial_timeout_seconds}"
        assert hasattr(stt, 'last_partial_time'), "Missing last_partial_time attribute"
        assert hasattr(stt, 'current_partial_text'), "Missing current_partial_text attribute"
        print(f"✅ STT timeout configuration verified (timeout: {stt.partial_timeout_seconds}s)")
        
        return True
    except ValueError as e:
        # Expected if no key provided
        print(f"✅ AssemblyAI validation works: {e}")
        return True
    except AssertionError as e:
        print(f"❌ Configuration validation failed: {e}")
        return False
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        return False

def test_tts_initialization():
    """Test Cartesia initialization"""
    print("\nTesting Cartesia initialization...")
    
    from bridge_agent import CartesiaSpeechSynthesizer
    
    # Test with dummy key
    try:
        tts = CartesiaSpeechSynthesizer(
            api_key="test_key",
            voice_id="a0e99841-438c-4a64-b679-ae501e7d6091",
            sample_rate=48000
        )
        print("✅ Cartesia initialized (with test key)")
        return True
    except ValueError as e:
        # Expected if no key provided
        print(f"✅ Cartesia validation works: {e}")
        return True
    except Exception as e:
        print(f"❌ Unexpected error: {e}")
        return False

def test_bridge_agent_signature():
    """Test that BridgeAgent accepts the new parameters"""
    print("\nTesting BridgeAgent signature...")
    
    from bridge_agent import BridgeAgent
    import inspect
    
    sig = inspect.signature(BridgeAgent.__init__)
    params = list(sig.parameters.keys())
    
    expected_params = ['self', 'user_id', 'livekit_url', 'api_key', 'api_secret', 
                      'assemblyai_key', 'cartesia_key', 'cartesia_voice']
    
    missing = set(expected_params) - set(params)
    if missing:
        print(f"❌ Missing parameters: {missing}")
        return False
    
    print(f"✅ BridgeAgent has correct signature: {params}")
    return True

def main():
    print("=" * 60)
    print("Testing AssemblyAI and Cartesia Integration")
    print("=" * 60)
    
    all_passed = True
    
    all_passed &= test_imports()
    all_passed &= test_stt_initialization()
    all_passed &= test_tts_initialization()
    all_passed &= test_bridge_agent_signature()
    
    print("\n" + "=" * 60)
    if all_passed:
        print("✅ All integration tests passed!")
        return 0
    else:
        print("❌ Some integration tests failed")
        return 1

if __name__ == "__main__":
    sys.exit(main())
