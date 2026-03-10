"""
Room Manager - In-memory storage for rooms and participants
"""
import hashlib
import bcrypt
from datetime import datetime, timezone
import threading
from typing import Dict, Optional, List


class RoomManager:
    """Manages rooms in memory with key-based access and password authentication"""
    
    def __init__(self):
        self.rooms: Dict[str, dict] = {}
        self._lock = threading.Lock()  # Thread safety for concurrent access
    
    def create_room(self, room_key: str, password: str) -> dict:
        """
        Create a new room with a key and password
        
        Args:
            room_key: Unique identifier for the room
            password: Password to access the room
            
        Returns:
            The created room object
        """
        with self._lock:
            if room_key in self.rooms:
                raise ValueError(f"Room with key '{room_key}' already exists")
            
            # Hash the password for storage using bcrypt
            password_hash = self._hash_password(password)
            
            room = {
                'key': room_key,
                'password_hash': password_hash,
                'participants': [],
                'created_at': datetime.now(timezone.utc).isoformat(),
                'agent_running': False,
                'echo_mode': False  # Echo mode for single-user testing
            }
            
            self.rooms[room_key] = room
            return room
    
    def room_exists(self, room_key: str) -> bool:
        """Check if a room exists"""
        with self._lock:
            return room_key in self.rooms
    
    def verify_room(self, room_key: str, password: str) -> bool:
        """
        Verify that a room exists and the password is correct
        
        Args:
            room_key: The room key to verify
            password: The password to check
            
        Returns:
            True if room exists and password matches, False otherwise
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            room = self.rooms[room_key]
            return self._verify_password(password, room['password_hash'])
    
    def add_participant(self, room_key: str, participant_id: str) -> bool:
        """
        Add a participant to a room
        
        Args:
            room_key: The room key
            participant_id: Unique identifier for the participant
            
        Returns:
            True if participant was added, False if room doesn't exist
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            room = self.rooms[room_key]
            
            if participant_id not in room['participants']:
                room['participants'].append(participant_id)
            
            return True
    
    def remove_participant(self, room_key: str, participant_id: str) -> bool:
        """
        Remove a participant from a room
        
        Args:
            room_key: The room key
            participant_id: Unique identifier for the participant
            
        Returns:
            True if participant was removed, False if room doesn't exist
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            room = self.rooms[room_key]
            
            if participant_id in room['participants']:
                room['participants'].remove(participant_id)
            
            return True
    
    def get_room(self, room_key: str) -> Optional[dict]:
        """
        Get room information (without password hash)
        
        Args:
            room_key: The room key
            
        Returns:
            Room object without sensitive data, or None if not found
        """
        with self._lock:
            if room_key not in self.rooms:
                return None
            
            room = self.rooms[room_key].copy()
            # Don't expose password hash
            room.pop('password_hash', None)
            
            return room
    
    def list_rooms(self) -> Dict[str, dict]:
        """
        List all rooms (without password hashes)
        
        Returns:
            Dictionary of room_key -> room_info
        """
        with self._lock:
            return {
                key: {
                    'key': room['key'],
                    'participants': room['participants'],
                    'created_at': room['created_at'],
                    'agent_running': room['agent_running']
                }
                for key, room in self.rooms.items()
            }
    
    def set_echo_mode(self, room_key: str, echo_mode: bool) -> bool:
        """
        Set the echo mode for a room
        
        Args:
            room_key: The room key
            echo_mode: Whether echo mode is enabled
            
        Returns:
            True if status was set, False if room doesn't exist
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            self.rooms[room_key]['echo_mode'] = echo_mode
            return True
    
    def is_echo_mode(self, room_key: str) -> bool:
        """
        Check if echo mode is enabled for a room
        
        Args:
            room_key: The room key
            
        Returns:
            True if echo mode is enabled, False otherwise
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            return self.rooms[room_key].get('echo_mode', False)
    
    def set_agent_running(self, room_key: str, running: bool) -> bool:
        """
        Set the agent running status for a room
        
        Args:
            room_key: The room key
            running: Whether the agent is running
            
        Returns:
            True if status was set, False if room doesn't exist
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            self.rooms[room_key]['agent_running'] = running
            return True
    
    def is_agent_running(self, room_key: str) -> bool:
        """
        Check if the agent is running for a room
        
        Args:
            room_key: The room key
            
        Returns:
            True if agent is running, False otherwise
        """
        with self._lock:
            if room_key not in self.rooms:
                return False
            
            return self.rooms[room_key].get('agent_running', False)
    
    @staticmethod
    def _hash_password(password: str) -> str:
        """
        Hash a password using bcrypt
        
        Args:
            password: Plain text password
            
        Returns:
            Bcrypt hash string
        """
        return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    @staticmethod
    def _verify_password(password: str, password_hash: str) -> bool:
        """
        Verify a password against its bcrypt hash
        
        Args:
            password: Plain text password to verify
            password_hash: Bcrypt hash to check against
            
        Returns:
            True if password matches, False otherwise
        """
        return bcrypt.checkpw(password.encode('utf-8'), password_hash.encode('utf-8'))
