"""
User Manager - Manages active users and their private rooms for bridge agent architecture
"""
import threading
from typing import Dict, Set, Optional, List
from datetime import datetime, timezone
from utils.storage_provider import StorageProvider
from utils.memory_storage import MemoryStorageProvider


class UserManager:
    """Manages active users in the bridge agent system"""
    
    def __init__(self, available_voices: List[str] = None, line_manager=None, 
                 storage: Optional[StorageProvider] = None):
        """
        Initialize UserManager
        
        Args:
            available_voices: List of voice IDs to use
            line_manager: Optional LineManager for grouping users
            storage: Storage provider to use (default: in-memory)
        """
        self.storage = storage or MemoryStorageProvider()
        self._lock = threading.Lock()
        self.line_manager = line_manager  # Optional LineManager for grouping users
        
        # Voice assignment - up to 4 different voices
        self.available_voices = available_voices or [
            "a0e99841-438c-4a64-b679-ae501e7d6091",  # Voice 1: Classy British Man
            "79a125e8-cd45-4c13-8a67-188112f4dd22",  # Voice 2: Friendly Woman
            "694f9389-aac1-45b6-b726-9d9369183238",  # Voice 3: Pleasant Man
            "fb26447f-308b-471e-8b00-8e9f04284eb5",  # Voice 4: Professional Woman
        ]
    
    def _assign_voice(self, user_id: str, line_id: str = None) -> str:
        """
        Assign a voice to a user, ensuring no two users in the same line share a voice.
        Falls back to least-used globally if all voices are taken within the line.

        Args:
            user_id: The user ID
            line_id: Optional line ID — voices already used in this line are avoided

        Returns:
            The assigned voice ID
        """
        # Check if user already has a voice assigned (and it's still valid)
        existing_voice = self.storage.get_voice_assignment(user_id)
        if existing_voice and existing_voice in self.available_voices:
            return existing_voice

        # Collect voices already used by peers in the same line
        line_voices: set = set()
        if line_id and self.line_manager:
            line_info = self.line_manager.get_line(line_id)
            if line_info:
                for peer_id in line_info.get('users', []):
                    if peer_id != user_id:
                        peer_voice = self.storage.get_voice_assignment(peer_id)
                        if peer_voice:
                            line_voices.add(peer_voice)

        # Prefer voices not used in this line
        candidates = [v for v in self.available_voices if v not in line_voices]
        if not candidates:
            # All voices taken in this line — fall back to full list
            candidates = list(self.available_voices)

        # Among candidates, pick the least-used globally for even distribution
        all_assignments = self.storage.get_all_voice_assignments()
        voice_counts = {voice: 0 for voice in candidates}
        for assigned_voice in all_assignments.values():
            if assigned_voice in voice_counts:
                voice_counts[assigned_voice] += 1

        assigned_voice = min(voice_counts.items(), key=lambda x: x[1])[0]
        self.storage.set_voice_assignment(user_id, assigned_voice)

        return assigned_voice
    
    def add_user(self, user_id: str, line_id: str = None) -> dict:
        """
        Add a new user to the system

        Args:
            user_id: Unique identifier for the user
            line_id: Optional line ID — used to avoid duplicate voices within a line

        Returns:
            The created user object
        """
        with self._lock:
            # Check if user already exists
            existing_user = self.storage.get_user(user_id)
            if existing_user:
                # User already exists, just update last_seen
                existing_user['last_seen'] = datetime.now(timezone.utc).isoformat()
                self.storage.update_user(user_id, existing_user)
                return existing_user

            # Assign a voice to the user (line-aware to avoid duplicates within a line)
            voice_id = self._assign_voice(user_id, line_id=line_id)
            
            user = {
                'user_id': user_id,
                'room_name': f"user:{user_id}",
                'agent_identity': f"agent:{user_id}",
                'voice_id': voice_id,
                'joined_at': datetime.now(timezone.utc).isoformat(),
                'last_seen': datetime.now(timezone.utc).isoformat(),
                'agent_running': False,
                'connection_state': 'preview'  # preview or connected
            }
            
            self.storage.create_user(user_id, user)
            return user
    
    def remove_user(self, user_id: str) -> bool:
        """
        Remove a user from the system
        
        Args:
            user_id: The user ID to remove
            
        Returns:
            True if user was removed, False if user didn't exist
        """
        with self._lock:
            return self.storage.delete_user(user_id)
    
    def get_user(self, user_id: str) -> Optional[dict]:
        """
        Get user information
        
        Args:
            user_id: The user ID
            
        Returns:
            User object (copy) or None if not found
        """
        with self._lock:
            return self.storage.get_user(user_id)
    
    def user_exists(self, user_id: str) -> bool:
        """Check if a user exists"""
        with self._lock:
            return self.storage.user_exists(user_id)
    
    def list_users(self) -> Dict[str, dict]:
        """
        List all active users
        
        Returns:
            Dictionary of user_id -> user_info (deep copy)
        """
        with self._lock:
            return self.storage.list_all_users()
    
    def get_peer_user_ids(self, user_id: str) -> Set[str]:
        """
        Get all other user IDs (peers) for a given user.
        If line_manager is set, only returns users in the same line.
        
        Args:
            user_id: The user ID
            
        Returns:
            Set of peer user IDs (all users except the given user, filtered by line if applicable)
        """
        with self._lock:
            # If line_manager is set, use line-based filtering
            if self.line_manager:
                return self.line_manager.get_line_peers(user_id)
            
            # Otherwise, return all users (global context - old behavior)
            users_data = self.storage.list_all_users()
            return {uid for uid in users_data.keys() if uid != user_id}
    
    def set_agent_running(self, user_id: str, running: bool) -> bool:
        """
        Set the agent running status for a user
        
        Args:
            user_id: The user ID
            running: Whether the agent is running
            
        Returns:
            True if status was set, False if user doesn't exist
        """
        with self._lock:
            user_data = self.storage.get_user(user_id)
            if not user_data:
                return False
            
            user_data['agent_running'] = running
            return self.storage.update_user(user_id, user_data)
    
    def is_agent_running(self, user_id: str) -> bool:
        """
        Check if the agent is running for a user
        
        Args:
            user_id: The user ID
            
        Returns:
            True if agent is running, False otherwise
        """
        with self._lock:
            user_data = self.storage.get_user(user_id)
            if not user_data:
                return False
            
            return user_data.get('agent_running', False)
    
    def get_active_count(self) -> int:
        """Get count of active users"""
        with self._lock:
            users_data = self.storage.list_all_users()
            return len(users_data)
    
    def get_voice_id(self, user_id: str) -> Optional[str]:
        """
        Get the assigned voice ID for a user
        
        Args:
            user_id: The user ID
            
        Returns:
            The voice ID or None if user doesn't exist
        """
        with self._lock:
            user_data = self.storage.get_user(user_id)
            if not user_data:
                return None
            return user_data.get('voice_id')
    
    def get_voice_assignments(self) -> Dict[str, str]:
        """
        Get all voice assignments
        
        Returns:
            Dictionary of user_id -> voice_id
        """
        with self._lock:
            return self.storage.get_all_voice_assignments()
    
    def set_connection_state(self, user_id: str, state: str) -> bool:
        """
        Set the connection state for a user
        
        Args:
            user_id: The user ID
            state: Connection state - 'preview' or 'connected'
            
        Returns:
            True if state was set, False if user doesn't exist
        """
        with self._lock:
            user_data = self.storage.get_user(user_id)
            if not user_data:
                return False
            
            if state not in ['preview', 'connected']:
                raise ValueError(f"Invalid connection state: {state}. Must be 'preview' or 'connected'")
            
            user_data['connection_state'] = state
            return self.storage.update_user(user_id, user_data)
    
    def get_connection_state(self, user_id: str) -> Optional[str]:
        """
        Get the connection state for a user
        
        Args:
            user_id: The user ID
            
        Returns:
            The connection state ('preview' or 'connected') or None if user doesn't exist
        """
        with self._lock:
            user_data = self.storage.get_user(user_id)
            if not user_data:
                return None
            return user_data.get('connection_state', 'preview')  # Default to preview for backward compatibility
