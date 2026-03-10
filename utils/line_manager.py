"""
Line Manager - Manages lines (groups) of users
"""
import os
import threading
import secrets
import string
from typing import Dict, Set, Optional, List
from datetime import datetime, timezone, timedelta
from utils.storage_provider import StorageProvider
from utils.memory_storage import MemoryStorageProvider


class LineManager:
    """Manages lines (groups) of users for voice communication"""
    
    def __init__(self, storage: Optional[StorageProvider] = None):
        """
        Initialize LineManager
        
        Args:
            storage: Storage provider to use (default: in-memory)
        """
        self.storage = storage or MemoryStorageProvider()
        self._lock = threading.Lock()
    
    def _generate_line_id(self) -> str:
        """Generate a unique line ID"""
        # Generate a 8-character alphanumeric ID
        while True:
            line_id = ''.join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(8))
            if not self.storage.line_exists(line_id):
                return line_id
    
    def create_line(self, creator_user_id: str, expires_at: Optional[str] = None, client_stt: bool = False, room_type: str = 'rvc', max_participants: Optional[int] = None) -> dict:
        """
        Create a new line

        Args:
            creator_user_id: The user ID creating the line
            expires_at: Optional ISO format timestamp when the line expires
            client_stt: If True, use client-side speech recognition instead of server-side
            room_type: Voice pipeline to use for all participants — 'rvc' or 'stt'
            max_participants: Optional maximum number of participants allowed in the line

        Returns:
            The created line object
        """
        with self._lock:
            # If user is already in a line, remove them first
            old_line_id = self.storage.get_user_line(creator_user_id)
            if old_line_id:
                self._remove_user_from_line_unlocked(creator_user_id, old_line_id)

            line_id = self._generate_line_id()
            line_data = {
                'line_id': line_id,
                'creator': creator_user_id,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'client_stt': client_stt,
                'room_type': room_type,
            }

            if max_participants is not None:
                line_data['max_participants'] = max_participants

            # Add expires_at if provided
            if expires_at:
                line_data['expires_at'] = expires_at
            
            # Create the line
            self.storage.create_line(line_id, line_data)
            
            # Add creator to line users
            self.storage.add_user_to_line(line_id, creator_user_id)
            
            # Map user to line
            self.storage.set_user_line(creator_user_id, line_id)
            
            # Return line with users as set
            result = line_data.copy()
            result['users'] = {creator_user_id}
            return result
    
    def join_line(self, user_id: str, line_id: str) -> tuple[bool, Optional[str]]:
        """
        Join an existing line

        Args:
            user_id: The user ID joining the line
            line_id: The line ID to join

        Returns:
            (True, None) if successful, (False, error_message) otherwise
        """
        with self._lock:
            if not self.storage.line_exists(line_id):
                return False, 'Line does not exist'

            line_data = self.storage.get_line(line_id)
            max_participants = line_data.get('max_participants') if line_data else None
            if max_participants is not None:
                current_users = self.storage.get_line_users(line_id)
                # Don't count the joining user if they're already in the line
                if user_id not in current_users and len(current_users) >= max_participants:
                    return False, f'Line is full ({max_participants} participants maximum)'

            # If user is already in a different line, remove them first
            old_line_id = self.storage.get_user_line(user_id)
            if old_line_id and old_line_id != line_id:
                self._remove_user_from_line_unlocked(user_id, old_line_id)

            # Add user to the new line
            self.storage.add_user_to_line(line_id, user_id)
            self.storage.set_user_line(user_id, line_id)

            return True, None
    
    def _remove_user_from_line_unlocked(self, user_id: str, line_id: str):
        """
        Remove a user from a line (internal helper, must be called with lock held)
        
        Args:
            user_id: The user ID to remove
            line_id: The line ID to remove from
        """
        if self.storage.line_exists(line_id):
            # Remove user from line users
            self.storage.remove_user_from_line(line_id, user_id)
        
        # Remove user to line mapping
        current_line = self.storage.get_user_line(user_id)
        if current_line == line_id:
            self.storage.remove_user_line_mapping(user_id)
    
    def remove_user_from_line(self, user_id: str) -> bool:
        """
        Remove a user from their current line
        
        Args:
            user_id: The user ID to remove
            
        Returns:
            True if user was removed, False if user wasn't in any line
        """
        with self._lock:
            line_id = self.storage.get_user_line(user_id)
            if not line_id:
                return False
            
            self._remove_user_from_line_unlocked(user_id, line_id)
            
            return True
    
    def get_line(self, line_id: str) -> Optional[dict]:
        """
        Get line information
        
        Args:
            line_id: The line ID
            
        Returns:
            Line object (copy) or None if not found
        """
        with self._lock:
            line_data = self.storage.get_line(line_id)
            if not line_data:
                return None
            
            # Get users in the line
            users = self.storage.get_line_users(line_id)
            
            # Return a copy with users as a list
            line_copy = line_data.copy()
            line_copy['users'] = list(users)
            return line_copy
    
    def get_user_line(self, user_id: str) -> Optional[str]:
        """
        Get the line ID that a user belongs to
        
        Args:
            user_id: The user ID
            
        Returns:
            Line ID or None if user is not in any line
        """
        with self._lock:
            return self.storage.get_user_line(user_id)
    
    def get_line_users(self, line_id: str) -> Set[str]:
        """
        Get all users in a line
        
        Args:
            line_id: The line ID
            
        Returns:
            Set of user IDs in the line
        """
        with self._lock:
            if not self.storage.line_exists(line_id):
                return set()
            return self.storage.get_line_users(line_id)
    
    def get_line_peers(self, user_id: str) -> Set[str]:
        """
        Get all peer users in the same line as the given user
        
        Args:
            user_id: The user ID
            
        Returns:
            Set of peer user IDs (all users in same line except the given user)
        """
        with self._lock:
            line_id = self.storage.get_user_line(user_id)
            if not line_id:
                return set()
            
            if not self.storage.line_exists(line_id):
                return set()
            
            # Return all users in the line except the given user
            users = self.storage.get_line_users(line_id)
            return {uid for uid in users if uid != user_id}
    
    def list_lines(self) -> Dict[str, dict]:
        """
        List all active lines
        
        Returns:
            Dictionary of line_id -> line_info (with users as lists)
        """
        with self._lock:
            lines_data = self.storage.list_all_lines()
            result = {}
            
            for line_id, line_data in lines_data.items():
                # Get users in the line
                users = self.storage.get_line_users(line_id)
                
                line_copy = line_data.copy()
                line_copy['users'] = list(users)
                result[line_id] = line_copy
            
            return result
    
    def get_line_count(self) -> int:
        """Get count of active lines"""
        with self._lock:
            lines_data = self.storage.list_all_lines()
            return len(lines_data)
    
    def line_exists(self, line_id: str) -> bool:
        """Check if a line exists"""
        with self._lock:
            return self.storage.line_exists(line_id)
    
    def get_expired_lines(self, expiration_hours: float = 24.0) -> List[str]:
        """
        Get list of line IDs that have expired
        
        Args:
            expiration_hours: Default expiration hours (only used if expires_at not set)
            
        Returns:
            List of expired line IDs
        """
        with self._lock:
            expired_lines = []
            lines_data = self.storage.list_all_lines()
            now = datetime.now(timezone.utc)
            
            for line_id, line_data in lines_data.items():
                # Check if line has explicit expires_at timestamp
                expires_at_str = line_data.get('expires_at')
                if expires_at_str:
                    try:
                        expires_at = datetime.fromisoformat(expires_at_str)
                        # Ensure expires_at has timezone info
                        if expires_at.tzinfo is None:
                            expires_at = expires_at.replace(tzinfo=timezone.utc)
                        
                        if now >= expires_at:
                            expired_lines.append(line_id)
                    except (ValueError, TypeError):
                        # If we can't parse the date, consider it expired
                        expired_lines.append(line_id)
                else:
                    # Fall back to calculating from created_at if no expires_at
                    created_at_str = line_data.get('created_at')
                    if created_at_str:
                        try:
                            created_at = datetime.fromisoformat(created_at_str)
                            if created_at.tzinfo is None:
                                created_at = created_at.replace(tzinfo=timezone.utc)
                            
                            age = now - created_at
                            if age > timedelta(hours=expiration_hours):
                                expired_lines.append(line_id)
                        except (ValueError, TypeError):
                            expired_lines.append(line_id)
            
            return expired_lines
    
    def remove_all_users_from_line(self, line_id: str) -> Set[str]:
        """
        Remove all users from a line and delete the line
        
        Args:
            line_id: The line ID to clear
            
        Returns:
            Set of user IDs that were removed
        """
        with self._lock:
            if not self.storage.line_exists(line_id):
                return set()
            
            # Get all users in the line
            users = self.storage.get_line_users(line_id).copy()
            
            # Remove each user from the line
            for user_id in users:
                self._remove_user_from_line_unlocked(user_id, line_id)
            
            # Ensure the line is deleted
            if self.storage.line_exists(line_id):
                self.storage.delete_line(line_id)
            
            return users
