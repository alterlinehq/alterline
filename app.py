"""
Alterline - Voice Anonymization Service with Flask and LiveKit
Bridge Agent Architecture: Each user gets a private room with STT->TTS bridging
"""
import os
import secrets
import re
import logging
import requests
import threading
import time
from typing import Optional
from flask import Flask, request, jsonify
from flask_cors import CORS
from dotenv import load_dotenv
from livekit import api
from utils.user_manager import UserManager
from agents.bridge_agent import start_bridge_agent, stop_bridge_agent, notify_agents_new_peer
from utils.line_manager import LineManager
from utils.storage_factory import create_storage_provider
from utils.latency_tracer import tracer as latency_tracer

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Graceful-shutdown state
# This flag is set to True when the process receives SIGTERM (via the
# gunicorn post_worker_init hook in gunicorn.conf.py).  While draining:
#   - /health returns 503 so the load-balancer stops routing new traffic here
#   - /api/users/connect returns 503 so clients reconnect to the new instance
# ---------------------------------------------------------------------------
_draining = False

# Load environment variables
load_dotenv()

# Initialize Flask app
app = Flask(__name__)
app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', secrets.token_hex(32))

# Configure CORS - in production, specify allowed origins
allowed_origins = os.getenv('CORS_ORIGINS', '*')
if allowed_origins == '*':
    CORS(app)
else:
    CORS(app, origins=allowed_origins.split(','))

# LiveKit configuration
LIVEKIT_URL = os.getenv('LIVEKIT_URL', 'ws://localhost:7880')
LIVEKIT_API_KEY = os.getenv('LIVEKIT_API_KEY', '')
LIVEKIT_API_SECRET = os.getenv('LIVEKIT_API_SECRET', '')

# STT/TTS configuration
ASSEMBLYAI_API_KEY = os.getenv('ASSEMBLYAI_API_KEY', '')
CARTESIA_API_KEY = os.getenv('CARTESIA_API_KEY', '')

# RVC configuration
RVC_MODE = os.getenv('RVC_MODE', 'false').lower() == 'true'
RVC_PITCH_SHIFT = int(os.getenv('RVC_PITCH_SHIFT', '0'))
# URL of the rvc_service sidecar, e.g. "http://localhost:8001" locally
# or "http://rvc-service.internal:8001" on a private network
RVC_SERVICE_URL = os.getenv('RVC_SERVICE_URL', '')
# Optional discovery endpoint that returns {"url": "<rvc-service-url>"}.
# When set, the static RVC_SERVICE_URL is ignored and the URL is resolved
# fresh for every session.
RVC_DISCOVERY_URL = os.getenv('RVC_DISCOVERY_URL', '')

# Per-session resolved RVC URLs: user_id -> rvc_service_url
_user_rvc_urls: dict = {}
_user_rvc_urls_lock = threading.Lock()


def _resolve_rvc_url() -> tuple[str, str | None]:
    """Return (rvc_service_url, error_message).

    If RVC_DISCOVERY_URL is set, hit it to get the URL dynamically.
    Otherwise fall back to the static RVC_SERVICE_URL.
    """
    if RVC_DISCOVERY_URL:
        try:
            resp = requests.get(RVC_DISCOVERY_URL, timeout=5)
            resp.raise_for_status()
            url = resp.json().get('url', '').rstrip('/')
            if not url:
                return '', 'Discovery endpoint returned no URL'
            return url, None
        except requests.RequestException as e:
            return '', f'RVC discovery failed: {e}'
    return RVC_SERVICE_URL, None

# Cartesia voice IDs used for STT rooms (fallback when RVC voice names are assigned)
_CARTESIA_VOICES = [
    "a0e99841-438c-4a64-b679-ae501e7d6091",  # Classy British Man
    "79a125e8-cd45-4c13-8a67-188112f4dd22",  # Friendly Woman
    "694f9389-aac1-45b6-b726-9d9369183238",  # Pleasant Man
    "fb26447f-308b-471e-8b00-8e9f04284eb5",  # Professional Woman
]

# Authentication configuration
AUTHENTICATION_URL = os.getenv('AUTHENTICATION_URL', '')

# Line expiration configuration (in hours)
LINE_EXPIRATION_HOURS = float(os.getenv('LINE_EXPIRATION_HOURS', '24'))

# Cleanup check interval (in seconds)
CLEANUP_CHECK_INTERVAL = int(os.getenv('CLEANUP_CHECK_INTERVAL', '180'))  # Default: 3 minutes

# Default room duration in seconds
DEFAULT_ROOM_DURATION_SECONDS = int(os.getenv('DEFAULT_ROOM_DURATION_SECONDS', '1800'))  # 30 minutes

# Initialize storage provider
storage = create_storage_provider()

# Initialize line manager and user manager with shared storage
line_manager = LineManager(storage=storage)

# In RVC mode, discover available voices from the RVC service.
_user_manager_voices = None  # None → UserManager uses its built-in Cartesia defaults
if RVC_MODE:
    if not RVC_SERVICE_URL and not RVC_DISCOVERY_URL:
        raise RuntimeError("RVC_MODE=true but neither RVC_SERVICE_URL nor RVC_DISCOVERY_URL is set.")
    _startup_rvc_url, _startup_rvc_err = _resolve_rvc_url()
    if _startup_rvc_err:
        logger.warning(f"{_startup_rvc_err} — starting without RVC voices.")
    elif _startup_rvc_url:
        try:
            _health = requests.get(f"{_startup_rvc_url}/health", timeout=10)
            _health.raise_for_status()
            _user_manager_voices = _health.json().get("voices", [])
            if not _user_manager_voices:
                logger.warning(f"RVC service at {_startup_rvc_url} reports no loaded voices — RVC unavailable.")
            else:
                logger.info(f"RVC voices from service: {_user_manager_voices}")
        except requests.RequestException as e:
            logger.warning(f"Could not reach RVC service at {_startup_rvc_url}: {e} — starting without RVC voices.")

user_manager = UserManager(available_voices=_user_manager_voices, line_manager=line_manager, storage=storage)

# User ID validation pattern (alphanumeric, hyphens, underscores, 3-50 characters)
USER_ID_PATTERN = re.compile(r'^[a-zA-Z0-9_-]{3,50}$')


def cleanup_expired_lines():
    """
    Background task that periodically checks for and removes expired lines.
    Stops bridge agents, removes LiveKit rooms, and cleans up all resources.
    """
    logger.info(f"Starting line expiration cleanup task (checking every {CLEANUP_CHECK_INTERVAL}s, expiration: {LINE_EXPIRATION_HOURS}h)")

    while True:
        try:
            time.sleep(CLEANUP_CHECK_INTERVAL)

            # Get expired lines
            expired_lines = line_manager.get_expired_lines(LINE_EXPIRATION_HOURS)

            if expired_lines:
                logger.info(f"Found {len(expired_lines)} expired line(s): {expired_lines}")

                for line_id in expired_lines:
                    # Get all users in the expired line
                    removed_users = line_manager.remove_all_users_from_line(line_id)

                    if removed_users:
                        logger.info(f"Line {line_id} expired - kicked out {len(removed_users)} user(s): {list(removed_users)}")

                        for user_id in removed_users:
                            try:
                                # Stop the bridge agent — the on_disconnect callback
                                # handles removing the user from lines and storage
                                stop_bridge_agent(user_id)
                            except Exception as e:
                                logger.error(f"Error stopping agent for user {user_id}: {e}")
                    else:
                        logger.info(f"Line {line_id} expired but had no users")

        except Exception as e:
            logger.error(f"Error in cleanup_expired_lines: {e}", exc_info=True)




# Start cleanup thread
cleanup_thread = threading.Thread(target=cleanup_expired_lines, daemon=True, name="LineCleanup")
cleanup_thread.start()


def validate_user_id(user_id: str) -> tuple[bool, str]:
    """
    Validate user ID format
    
    Args:
        user_id: The user ID to validate
        
    Returns:
        Tuple of (is_valid, error_message)
    """
    if not user_id:
        return False, "User ID cannot be empty"
    
    if not USER_ID_PATTERN.match(user_id):
        return False, "User ID must be 3-50 characters, alphanumeric with hyphens and underscores only"
    
    return True, ""


def check_authentication(user_id: str, user_token: str | None, parameters: dict) -> tuple[bool, str]:
    """
    Check if a user is allowed to create a room via external authentication URL
    
    Args:
        user_id: The user ID attempting to create a room
        user_token: Optional authentication token for the user
        parameters: Additional parameters from the request
        
    Returns:
        Tuple of (is_allowed, error_message)
    """
    # If no authentication URL is configured, allow by default
    if not AUTHENTICATION_URL:
        return True, ""
    
    try:
        # Prepare the payload
        payload = {
            "user_id": user_id,
            "parameters": parameters
        }
        
        # Add user_token if provided and not empty
        if user_token:
            payload["user_token"] = user_token
        
        # Make POST request to the authentication URL
        response = requests.post(
            AUTHENTICATION_URL,
            json=payload,
            timeout=5  # 5 second timeout
        )
        
        # Check if the request was successful
        response.raise_for_status()
        
        # Parse the response
        response_data = response.json()
        
        # Check if "allowed" is explicitly set to true
        if response_data.get('allowed') is True:
            return True, ""
        else:
            # If "allowed" is false or not true, deny the request
            error_message = response_data.get('message', 'Authentication failed')
            return False, error_message
            
    except requests.exceptions.Timeout:
        logger.error(f"Authentication request timed out for user {user_id}")
        return False, "Authentication service timeout"
    except requests.exceptions.RequestException as e:
        logger.error(f"Authentication request failed for user {user_id}: {str(e)}")
        return False, "Authentication service error"
    except (ValueError, KeyError) as e:
        logger.error(f"Invalid authentication response for user {user_id}: {str(e)}")
        return False, "Invalid authentication response"


@app.route('/')
def index():
    """Health check endpoint"""
    return jsonify({
        'service': 'Alterline Voice Anonymization',
        'architecture': 'Bridge Agents',
        'status': 'running',
        'version': '2.0.0',
        'active_users': user_manager.get_active_count()
    })


@app.route('/health')
def health():
    """Dedicated health check endpoint for monitoring/load balancers"""
    if _draining:
        return jsonify({
            'status': 'draining',
            'service': 'alterline'
        }), 503
    return jsonify({
        'status': 'healthy',
        'service': 'alterline'
    }), 200


@app.route('/api/users/connect', methods=['POST'])
def connect_user():
    """
    Connect a user to the system.
    Creates a private room for the user and starts their bridge agent.
    
    Expected JSON body:
    {
        "user_id": "unique-user-id",
        "user_token": "optional-auth-token",  // Optional: token to verify user identity
        "line_id": "optional-line-id",  // Optional: line to join (if not provided, user is in no line)
        "streaming_mode": true,  // Optional: enable streaming TTS (starts TTS during speech for lower latency)
        "connection_state": "connected"  // Optional: 'preview' (echo enabled) or 'connected' (default: 'connected')
    }
    
    Returns connection information including:
    - User's private room name (user:{user_id})
    - LiveKit token for the user's room
    - List of peer users (in same line)
    """
    if _draining:
        return jsonify({'error': 'Service is restarting, please reconnect momentarily'}), 503

    data = request.get_json()
    
    if not data or 'user_id' not in data:
        return jsonify({'error': 'user_id is required'}), 400
    
    user_id = data['user_id']
    user_token = data.get('user_token')  # Optional user token for authentication
    line_id = data.get('line_id')  # Optional line ID to join
    streaming_mode = data.get('streaming_mode', True)  # Default to True (lower latency)
    connection_state = data.get('connection_state', 'connected')  # Default to 'connected' for normal joins
    
    # Validate user ID format
    is_valid, error_msg = validate_user_id(user_id)
    if not is_valid:
        return jsonify({'error': error_msg}), 400
    
    # Check authentication if authentication URL is configured
    is_allowed, auth_error = check_authentication(user_id, user_token, data)
    if not is_allowed:
        logger.warning(f"Authentication failed for user {user_id}: {auth_error}")
        return jsonify({'error': auth_error}), 403
    
    # If line_id is provided, join it (atomically checks existence inside the lock)
    client_stt = False
    room_type = 'rvc' if RVC_MODE else 'stt'  # default; overridden by line settings below
    if line_id:
        joined, join_error = line_manager.join_line(user_id, line_id)
        if not joined:
            status = 403 if join_error and 'full' in join_error else 404
            return jsonify({'error': join_error or f'Line {line_id} does not exist'}), status

        # Get client_stt and room_type from line (line is the authority on pipeline type).
        # If the line was deleted between join and get, fall back to defaults set above.
        line_info = line_manager.get_line(line_id)
        if line_info:
            client_stt = line_info.get('client_stt', False)
            room_type = line_info.get('room_type', 'rvc' if RVC_MODE else 'stt')

        logger.info(f"User {user_id} joined line {line_id}")
    
    # Validate connection_state
    if connection_state not in ['preview', 'connected']:
        return jsonify({'error': f"Invalid connection_state: {connection_state}. Must be 'preview' or 'connected'"}), 400
    
    # Add user to the system (voice is automatically assigned, line-aware to avoid duplicates)
    user = user_manager.add_user(user_id, line_id=line_id)
    room_name = user['room_name']  # user:{user_id}
    assigned_voice = user['voice_id']  # Get assigned voice
    
    # Override the default connection_state from user data with the requested state
    user_manager.set_connection_state(user_id, connection_state)
    
    # Calculate token TTL based on line expiration if user is in a line
    token_ttl = None
    if line_id:
        line_info = line_manager.get_line(line_id)
        if line_info and 'expires_at' in line_info:
            try:
                from datetime import datetime, timezone
                expires_at = datetime.fromisoformat(line_info['expires_at'].replace('Z', '+00:00'))
                if expires_at.tzinfo is None:
                    expires_at = expires_at.replace(tzinfo=timezone.utc)
                now = datetime.now(timezone.utc)
                ttl = (expires_at - now).total_seconds()
                if ttl > 0:
                    token_ttl = int(ttl)
                    logger.info(f"Token for user {user_id} will expire in {token_ttl} seconds (line expiration)")
            except (ValueError, AttributeError) as e:
                logger.warning(f"Failed to parse line expiration for token TTL: {e}")
    
    # Generate LiveKit token for the user with optional TTL
    token = generate_user_token(user_id, ttl_seconds=token_ttl)
    
    # Get list of peer users (for client information) - filtered by line if applicable
    peer_user_ids = user_manager.get_peer_user_ids(user_id)
    
    # Generate line room token if user is in a line
    line_token = None
    if line_id:
        line_token = generate_line_token(user_id, line_id)
    
    # Start bridge agent for this user with assigned voice
    # Log the actual state that will be used
    if connection_state == 'preview':
        mode_msg = " (PREVIEW - Echo enabled)"
    elif connection_state == 'connected':
        mode_msg = " (CONNECTED - Bridging to line)"
    else:
        mode_msg = f" ({connection_state.upper()})"
    
    stream_msg = " [STREAMING]" if streaming_mode else " [COMPLETE UTTERANCES]"
    line_msg = f" in line {line_id}" if line_id else " (no line)"
    logger.info(f"Starting bridge agent for user {user_id} with voice {assigned_voice}{mode_msg}{stream_msg}{line_msg}")
    def on_user_disconnected():
        """Called when the user disconnects from LiveKit (agent thread exit)."""
        line_manager.remove_user_from_line(user_id)
        if user_manager.user_exists(user_id):
            user_manager.remove_user(user_id)
        with _user_rvc_urls_lock:
            _user_rvc_urls.pop(user_id, None)
        logger.info(f"Cleaned up user {user_id} after LiveKit disconnect")

    if room_type == 'rvc':
        rvc_url, rvc_err = _resolve_rvc_url()
        if rvc_err or not rvc_url:
            return jsonify({'error': 'RVC server is not available' + (f': {rvc_err}' if rvc_err else '')}), 503
        with _user_rvc_urls_lock:
            _user_rvc_urls[user_id] = rvc_url
        start_bridge_agent(
            user_id, line_id,
            LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET,
            streaming_mode=streaming_mode, connection_state=connection_state,
            on_disconnect=on_user_disconnected,
            rvc_mode=True, rvc_service_url=rvc_url,
            rvc_voice_name=assigned_voice, rvc_pitch_shift=RVC_PITCH_SHIFT,
        )
    else:
        # assigned_voice may be an RVC name (e.g. "voice_1") — map to a real Cartesia UUID
        stt_voice = assigned_voice if assigned_voice in _CARTESIA_VOICES \
            else _CARTESIA_VOICES[hash(user_id) % len(_CARTESIA_VOICES)]
        start_bridge_agent(
            user_id, line_id,
            LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET,
            ASSEMBLYAI_API_KEY, CARTESIA_API_KEY, stt_voice, streaming_mode, connection_state,
            on_disconnect=on_user_disconnected,
            client_stt=client_stt,
        )
    
    
    response_data = {
        'message': 'Connected successfully',
        'user_id': user_id,
        'room_name': room_name,
        'agent_identity': user['agent_identity'],
        'voice_id': assigned_voice,
        'streaming_mode': streaming_mode,
        'connection_state': connection_state,
        'client_stt': client_stt,
        'token': token,
        'livekit_url': LIVEKIT_URL,
        'peer_users': list(peer_user_ids),
        'peer_count': len(peer_user_ids)
    }
    
    # Add line info if user is in a line
    if line_id:
        response_data['line_id'] = line_id
        response_data['line_room_name'] = f"line:{line_id}"
        response_data['line_token'] = line_token
    
    return jsonify(response_data), 200


@app.route('/api/lines/create', methods=['POST'])
def create_line():
    """
    Create a new line for grouping users.
    
    Expected JSON body:
    {
        "user_id": "user-creating-line",
        "user_token": "optional-auth-token",
        "room_duration_seconds": 3600  // Optional: duration in seconds (e.g., 3600 = 1 hour)
    }
    
    Returns:
    {
        "line_id": "generated-line-id",
        "creator": "user-id",
        "created_at": "timestamp",
        "expires_at": "timestamp",
        "room_duration_seconds": 3600,
        "message": "Line created successfully"
    }
    """
    data = request.get_json()
    
    if not data or 'user_id' not in data:
        return jsonify({'error': 'user_id is required'}), 400
    
    user_id = data['user_id']
    user_token = data.get('user_token')
    room_duration_seconds = data.get('room_duration_seconds', DEFAULT_ROOM_DURATION_SECONDS)  # Optional duration in seconds
    
    # Validate user ID format
    is_valid, error_msg = validate_user_id(user_id)
    if not is_valid:
        return jsonify({'error': error_msg}), 400
    
    # Validate and calculate expires_at from room_duration_seconds if provided
    expires_at = None
    if room_duration_seconds is not None:
        try:
            duration = int(room_duration_seconds)
            if duration <= 0:
                return jsonify({'error': 'room_duration_seconds must be a positive integer'}), 400
            
            from datetime import datetime, timezone, timedelta
            expires_at = (datetime.now(timezone.utc) + timedelta(seconds=duration)).isoformat()
        except (ValueError, TypeError):
            return jsonify({'error': 'room_duration_seconds must be a valid integer'}), 400
    
    # Check authentication with room_duration_seconds in parameters
    auth_params = data.copy()
    is_allowed, auth_error = check_authentication(user_id, user_token, auth_params)
    if not is_allowed:
        logger.warning(f"Authentication failed for line creation by user {user_id}: {auth_error}")
        return jsonify({'error': auth_error}), 403

    # Parse client_stt, room_type and max_participants parameters
    client_stt = data.get('client_stt', False)
    room_type = data.get('room_type', 'rvc')
    max_participants = data.get('max_participants', 2)
    if max_participants is not None:
        try:
            max_participants = int(max_participants)
            if max_participants < 1:
                return jsonify({'error': 'max_participants must be a positive integer'}), 400
        except (ValueError, TypeError):
            return jsonify({'error': 'max_participants must be a valid integer'}), 400

    # Create the line
    line = line_manager.create_line(user_id, expires_at=expires_at, client_stt=client_stt, room_type=room_type, max_participants=max_participants)
    logger.info(f"Line {line['line_id']} created by user {user_id}" + 
                (f" with duration {room_duration_seconds}s (expires at {expires_at})" if room_duration_seconds else ""))
    
    response = {
        'message': 'Line created successfully',
        'line_id': line['line_id'],
        'creator': line['creator'],
        'max_participants': line['max_participants'],
        'created_at': line['created_at'],
        'client_stt': client_stt
    }

    if expires_at:
        response['expires_at'] = expires_at
        response['room_duration_seconds'] = room_duration_seconds

    return jsonify(response), 201


@app.route('/api/lines/<line_id>/join', methods=['POST'])
def join_line(line_id):
    """
    Join an existing line.
    
    Expected JSON body:
    {
        "user_id": "user-joining-line"
    }
    
    Returns:
    {
        "message": "Joined line successfully",
        "line_id": "line-id",
        "user_id": "user-id"
    }
    """
    data = request.get_json()
    
    if not data or 'user_id' not in data:
        return jsonify({'error': 'user_id is required'}), 400
    
    user_id = data['user_id']
    
    # Validate user ID format
    is_valid, error_msg = validate_user_id(user_id)
    if not is_valid:
        return jsonify({'error': error_msg}), 400
    
    # Join the line (atomically checks existence inside the lock)
    success, join_error = line_manager.join_line(user_id, line_id)
    if not success:
        status = 403 if join_error and 'full' in join_error else 404
        return jsonify({'error': join_error or f'Line {line_id} does not exist'}), status
    
    logger.info(f"User {user_id} joined line {line_id}")
    
    return jsonify({
        'message': 'Joined line successfully',
        'line_id': line_id,
        'user_id': user_id
    }), 200


@app.route('/api/lines/<line_id>', methods=['GET'])
def get_line(line_id):
    """
    Get information about a specific line.
    
    Returns:
    {
        "line_id": "line-id",
        "creator": "creator-user-id",
        "users": ["user1", "user2"],
        "created_at": "timestamp"
    }
    """
    line = line_manager.get_line(line_id)
    
    if not line:
        return jsonify({'error': f'Line {line_id} not found'}), 404
    
    return jsonify(line), 200


@app.route('/api/lines', methods=['GET'])
def list_lines():
    """
    List all active lines.
    
    Returns:
    {
        "lines": [...],
        "count": n
    }
    """
    lines = line_manager.list_lines()
    
    return jsonify({
        'lines': list(lines.values()),
        'count': len(lines)
    }), 200



@app.route('/api/users', methods=['GET'])
def list_users():
    """List all active users (without sensitive information)"""
    users = user_manager.list_users()
    
    return jsonify({
        'users': [
            {
                'user_id': user_id,
                'room_name': user['room_name'],
                'joined_at': user['joined_at'],
                'agent_running': user['agent_running']
            }
            for user_id, user in users.items()
        ],
        'count': len(users)
    }), 200


@app.route('/api/users/<user_id>/enter-room', methods=['POST'])
def enter_room(user_id):
    """
    Transition a user from preview to connected state.
    This stops echo mode and starts bridging to the line room.
    
    Expected JSON body:
    {}  (no body required)
    
    Returns:
    {
        "message": "Entered room successfully",
        "user_id": "user-id",
        "connection_state": "connected"
    }
    """
    if not user_manager.user_exists(user_id):
        return jsonify({'error': 'User not found'}), 404
    
    # Check current state
    current_state = user_manager.get_connection_state(user_id)
    if current_state == 'connected':
        return jsonify({
            'message': 'Already in connected state',
            'user_id': user_id,
            'connection_state': 'connected'
        }), 200
    
    # Update user state
    user_manager.set_connection_state(user_id, 'connected')
    
    # Notify the bridge agent to transition
    from agents.bridge_agent import transition_agent_to_connected
    success = transition_agent_to_connected(user_id)
    
    if not success:
        logger.warning(f"Failed to notify agent for user {user_id} about state transition")
        # Still return success as the state was updated
    
    logger.info(f"User {user_id} entered room (transitioned to connected state)")
    
    return jsonify({
        'message': 'Entered room successfully',
        'user_id': user_id,
        'connection_state': 'connected'
    }), 200


@app.route('/api/users/<user_id>/peers', methods=['GET'])
def get_user_peers(user_id):
    """Get list of peer users for a given user"""
    if not user_manager.user_exists(user_id):
        return jsonify({'error': 'User not found'}), 404
    
    peer_user_ids = user_manager.get_peer_user_ids(user_id)
    
    return jsonify({
        'user_id': user_id,
        'peers': list(peer_user_ids),
        'count': len(peer_user_ids)
    }), 200


@app.route('/api/latency', methods=['GET'])
def get_latency_stats():
    """
    Return aggregate latency statistics across all completed utterances.

    Query params:
      recent (int): also include the last N individual utterance reports (default 0)

    Response fields:
      count               - total completed utterances measured
      stt_latency_ms      - speech_start → transcript ready
      queue_wait_ms       - transcript ready → TTS start (broadcast queue drain)
      tts_ttfb_ms         - TTS start → first audio frame sent to LiveKit
      e2e_server_ms       - speech_start → first audio frame sent (primary metric)
      e2e_full_ms         - speech_start → client received first frame (if reported)

    Each metric object: {count, avg, p50, p95, p99, min, max} (all in ms)
    """
    stats = latency_tracer.stats()
    n_recent = request.args.get('recent', 0, type=int)
    if n_recent > 0:
        stats['recent'] = latency_tracer.recent(n_recent)
    return jsonify(stats), 200


def generate_user_token(user_id: str, ttl_seconds: Optional[int] = None) -> str:
    """
    Generate a LiveKit access token for a user to join their private room
    
    Args:
        user_id: The user ID
        ttl_seconds: Optional time-to-live in seconds for the token
        
    Returns:
        JWT token string, or empty string if LiveKit is not configured
    
    Note:
        User can publish and subscribe in their own room.
        They will only hear audio from bridge agents, not from other users.
    """
    if not LIVEKIT_API_KEY or not LIVEKIT_API_SECRET:
        return ""
    
    room_name = f"user:{user_id}"
    
    grants = api.VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=True,     # Can publish their microphone
        can_subscribe=True,   # Can subscribe to agent audio
        can_publish_data=True
    )
    
    token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity(user_id) \
        .with_name(user_id) \
        .with_grants(grants) \
        .with_metadata('{"role": "user"}')

    
    if ttl_seconds is not None:
        from datetime import timedelta
        token.with_ttl(timedelta(seconds=ttl_seconds))
    
    return token.to_jwt()


def generate_line_token(user_id: str, line_id: str) -> str:
    """
    Generate a LiveKit access token for a user to join a line room (subscribe-only)
    
    Args:
        user_id: The user ID
        line_id: The line ID
        
    Returns:
        JWT token string, or empty string if LiveKit is not configured
    
    Note:
        User can only subscribe in the line room (cannot publish).
        This prevents users from exposing their real voice.
    """
    if not LIVEKIT_API_KEY or not LIVEKIT_API_SECRET:
        return ""
    
    room_name = f"line:{line_id}"
    
    grants = api.VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=False,     # CRITICAL: Cannot publish in line room
        can_subscribe=True,    # Can subscribe to agent audio
        can_publish_data=True,
        can_update_own_metadata=True  # Needed to set display_name attribute
    )
    
    token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity(user_id) \
        .with_name(user_id) \
        .with_grants(grants) \
        .with_metadata('{"role": "user", "room_type": "line"}')
    
    return token.to_jwt()


def generate_agent_token_home(user_id: str) -> str:
    """
    Generate a LiveKit token for an agent to join a user's home room (listen-only)
    
    Args:
        user_id: The user ID
        
    Returns:
        JWT token string
    """
    if not LIVEKIT_API_KEY or not LIVEKIT_API_SECRET:
        return ""
    
    room_name = f"user:{user_id}"
    agent_identity = f"agent:{user_id}"
    
    grants = api.VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=False,   # CRITICAL: Cannot publish in home room
        can_subscribe=True   # CRITICAL: Can only subscribe in home room
    )
    
    token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity(agent_identity) \
        .with_name(f"Bridge Agent for {user_id}") \
        .with_grants(grants) \
        .with_metadata('{"role": "bridge_agent", "type": "home"}')
    
    return token.to_jwt()


def generate_agent_token_remote(agent_user_id: str, target_user_id: str) -> str:
    """
    Generate a LiveKit token for an agent to join a remote user's room (speak-only)
    
    Args:
        agent_user_id: The agent's user ID
        target_user_id: The target user ID whose room to join
        
    Returns:
        JWT token string
    """
    if not LIVEKIT_API_KEY or not LIVEKIT_API_SECRET:
        return ""
    
    room_name = f"user:{target_user_id}"
    agent_identity = f"agent:{agent_user_id}"
    
    grants = api.VideoGrants(
        room_join=True,
        room=room_name,
        can_publish=True,    # CRITICAL: Can only publish in remote room
        can_subscribe=False  # CRITICAL: Cannot subscribe in remote room
    )
    
    token = api.AccessToken(LIVEKIT_API_KEY, LIVEKIT_API_SECRET) \
        .with_identity(agent_identity) \
        .with_name(f"Bridge from {agent_user_id}") \
        .with_grants(grants) \
        .with_metadata('{"role": "bridge_agent", "type": "remote"}')
    
    return token.to_jwt()


if __name__ == '__main__':
    host = os.getenv('HOST', '0.0.0.0')
    port = int(os.getenv('PORT', 5000))
    debug = os.getenv('FLASK_ENV') == 'development'
    
    print(f"Starting Alterline server on {host}:{port}")
    print(f"LiveKit URL: {LIVEKIT_URL}")
    if RVC_MODE:
        print(f"RVC mode enabled — service URL: {RVC_SERVICE_URL or '(not set)'}")
    
    app.run(host=host, port=port, debug=debug)
