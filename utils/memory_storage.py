"""
In-Memory Storage Provider - Thread-safe in-memory storage implementation
"""
import threading
import json
from typing import Dict, Set, Optional, Any
from utils.storage_provider import StorageProvider


class MemoryStorageProvider(StorageProvider):
    """In-memory storage provider with thread safety and domain-specific operations"""
    
    def __init__(self):
        self._lines: Dict[str, Dict[str, Any]] = {}  # line_id -> line_data
        self._line_users: Dict[str, Set[str]] = {}  # line_id -> set of user_ids
        self._user_to_line: Dict[str, str] = {}  # user_id -> line_id
        self._users: Dict[str, Dict[str, Any]] = {}  # user_id -> user_data
        self._voice_assignments: Dict[str, str] = {}  # user_id -> voice_id
        self._lock = threading.Lock()
    
    # Line operations
    
    def create_line(self, line_id: str, line_data: Dict[str, Any]) -> bool:
        """Create a new line"""
        with self._lock:
            self._lines[line_id] = line_data.copy()
            self._line_users[line_id] = set()
            return True
    
    def get_line(self, line_id: str) -> Optional[Dict[str, Any]]:
        """Get line metadata by ID"""
        with self._lock:
            return self._lines.get(line_id, {}).copy() if line_id in self._lines else None
    
    def line_exists(self, line_id: str) -> bool:
        """Check if a line exists"""
        with self._lock:
            return line_id in self._lines
    
    def delete_line(self, line_id: str) -> bool:
        """Delete a line"""
        with self._lock:
            if line_id in self._lines:
                del self._lines[line_id]
                if line_id in self._line_users:
                    del self._line_users[line_id]
                return True
            return False
    
    def list_all_lines(self) -> Dict[str, Dict[str, Any]]:
        """List all lines"""
        with self._lock:
            return {lid: data.copy() for lid, data in self._lines.items()}
    
    def add_user_to_line(self, line_id: str, user_id: str) -> bool:
        """Add a user to a line"""
        with self._lock:
            if line_id not in self._line_users:
                self._line_users[line_id] = set()
            self._line_users[line_id].add(user_id)
            return True
    
    def remove_user_from_line(self, line_id: str, user_id: str) -> bool:
        """Remove a user from a line"""
        with self._lock:
            if line_id in self._line_users and user_id in self._line_users[line_id]:
                self._line_users[line_id].discard(user_id)
                # Clean up empty sets
                if len(self._line_users[line_id]) == 0:
                    del self._line_users[line_id]
                return True
            return False
    
    def get_line_users(self, line_id: str) -> Set[str]:
        """Get all users in a line"""
        with self._lock:
            return self._line_users.get(line_id, set()).copy()
    
    def get_user_line(self, user_id: str) -> Optional[str]:
        """Get the line ID that a user belongs to"""
        with self._lock:
            return self._user_to_line.get(user_id)
    
    def set_user_line(self, user_id: str, line_id: str) -> bool:
        """Map a user to a line"""
        with self._lock:
            self._user_to_line[user_id] = line_id
            return True
    
    def remove_user_line_mapping(self, user_id: str) -> bool:
        """Remove user's line mapping"""
        with self._lock:
            if user_id in self._user_to_line:
                del self._user_to_line[user_id]
                return True
            return False
    
    # User operations
    
    def create_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """Create a new user"""
        with self._lock:
            self._users[user_id] = user_data.copy()
            return True
    
    def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user data by ID"""
        with self._lock:
            return self._users.get(user_id, {}).copy() if user_id in self._users else None
    
    def update_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """Update user data"""
        with self._lock:
            if user_id in self._users:
                self._users[user_id] = user_data.copy()
                return True
            return False
    
    def user_exists(self, user_id: str) -> bool:
        """Check if a user exists"""
        with self._lock:
            return user_id in self._users
    
    def delete_user(self, user_id: str) -> bool:
        """Delete a user"""
        with self._lock:
            if user_id in self._users:
                del self._users[user_id]
                return True
            return False
    
    def list_all_users(self) -> Dict[str, Dict[str, Any]]:
        """List all users"""
        with self._lock:
            return {uid: data.copy() for uid, data in self._users.items()}
    
    # Voice assignment operations
    
    def get_voice_assignment(self, user_id: str) -> Optional[str]:
        """Get the voice assigned to a user"""
        with self._lock:
            return self._voice_assignments.get(user_id)
    
    def set_voice_assignment(self, user_id: str, voice_id: str) -> bool:
        """Assign a voice to a user"""
        with self._lock:
            self._voice_assignments[user_id] = voice_id
            return True
    
    def get_all_voice_assignments(self) -> Dict[str, str]:
        """Get all voice assignments"""
        with self._lock:
            return self._voice_assignments.copy()
