"""
Redis Storage Provider - Redis-backed storage implementation
"""
import json
import logging
from typing import Dict, Set, Optional, Any
from utils.storage_provider import StorageProvider
import os
logger = logging.getLogger(__name__)


class RedisStorageProvider(StorageProvider):
    """Redis storage provider with domain-specific operations"""
    
    def __init__(self, host: str = 'localhost', port: int = 6379, db: int = 0, 
                 password: Optional[str] = None, prefix: str = 'alterline:'):
        """
        Initialize Redis storage provider
        
        Args:
            host: Redis host
            port: Redis port
            db: Redis database number
            password: Redis password (optional)
            prefix: Key prefix for all keys (default: 'alterline:')
        """
        try:
            import redis
        except ImportError:
            raise ImportError(
                "Redis package is not installed. Install it with: pip install redis"
            )
        
        self.prefix = prefix
        self.redis = redis.Redis.from_url(os.getenv('REDIS_URL'), decode_responses=True)

        # Test connection
        try:
            self.redis.ping()
            logger.info(f"Connected to Redis")
        except redis.ConnectionError as e:
            logger.error(f"Failed to connect to Redis: {e}")
            raise
    
    def _make_key(self, key: str) -> str:
        """Add prefix to key"""
        return f"{self.prefix}{key}"
    
    # Line operations
    
    def create_line(self, line_id: str, line_data: Dict[str, Any]) -> bool:
        """Create a new line"""
        logger.info("Creating line %s", line_id)
        key = self._make_key(f"line:{line_id}")
        serialized = json.dumps(line_data)
        return self.redis.set(key, serialized)
    
    def get_line(self, line_id: str) -> Optional[Dict[str, Any]]:
        """Get line metadata by ID"""
        key = self._make_key(f"line:{line_id}")
        value = self.redis.get(key)
        if value is None:
            return None
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
    
    def line_exists(self, line_id: str) -> bool:
        """Check if a line exists"""
        key = self._make_key(f"line:{line_id}")
        return self.redis.exists(key) > 0
    
    def delete_line(self, line_id: str) -> bool:
        """Delete a line and its associated user set"""
        logger.info("Deleting line %s", line_id)
        key = self._make_key(f"line:{line_id}")
        users_key = self._make_key(f"line:{line_id}:users")
        self.redis.delete(users_key)
        return self.redis.delete(key) > 0
    
    def list_all_lines(self) -> Dict[str, Dict[str, Any]]:
        """List all lines"""
        pattern = self._make_key("line:*")
        keys = self.redis.keys(pattern)
        result = {}
        prefix_len = len(self._make_key("line:"))

        for key in keys:
            # Skip sub-keys like line:{id}:users
            suffix = key[prefix_len:]
            if ':' in suffix:
                continue

            try:
                value = self.redis.get(key)
                if value:
                    result[suffix] = json.loads(value)
            except (json.JSONDecodeError, TypeError):
                pass

        return result
    
    def add_user_to_line(self, line_id: str, user_id: str) -> bool:
        """Add a user to a line"""
        key = self._make_key(f"line:{line_id}:users")
        return self.redis.sadd(key, user_id) >= 0
    
    def remove_user_from_line(self, line_id: str, user_id: str) -> bool:
        """Remove a user from a line"""
        key = self._make_key(f"line:{line_id}:users")
        return self.redis.srem(key, user_id) > 0
    
    def get_line_users(self, line_id: str) -> Set[str]:
        """Get all users in a line"""
        key = self._make_key(f"line:{line_id}:users")
        members = self.redis.smembers(key)
        return set(members) if members else set()
    
    def get_user_line(self, user_id: str) -> Optional[str]:
        """Get the line ID that a user belongs to"""
        key = self._make_key(f"user_to_line:{user_id}")
        return self.redis.get(key)
    
    def set_user_line(self, user_id: str, line_id: str) -> bool:
        """Map a user to a line"""
        key = self._make_key(f"user_to_line:{user_id}")
        return self.redis.set(key, line_id)
    
    def remove_user_line_mapping(self, user_id: str) -> bool:
        """Remove user's line mapping"""
        key = self._make_key(f"user_to_line:{user_id}")
        return self.redis.delete(key) > 0
    
    # User operations
    
    def create_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """Create a new user"""
        key = self._make_key(f"user:{user_id}")
        serialized = json.dumps(user_data)
        return self.redis.set(key, serialized)
    
    def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Get user data by ID"""
        key = self._make_key(f"user:{user_id}")
        value = self.redis.get(key)
        if value is None:
            return None
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return None
    
    def update_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """Update user data"""
        key = self._make_key(f"user:{user_id}")
        if not self.redis.exists(key):
            return False
        serialized = json.dumps(user_data)
        return self.redis.set(key, serialized)
    
    def user_exists(self, user_id: str) -> bool:
        """Check if a user exists"""
        key = self._make_key(f"user:{user_id}")
        return self.redis.exists(key) > 0
    
    def delete_user(self, user_id: str) -> bool:
        """Delete a user"""
        key = self._make_key(f"user:{user_id}")
        return self.redis.delete(key) > 0
    
    def list_all_users(self) -> Dict[str, Dict[str, Any]]:
        """List all users"""
        pattern = self._make_key("user:*")
        keys = self.redis.keys(pattern)
        result = {}
        prefix_len = len(self._make_key("user:"))
        
        for key in keys:
            user_id = key[prefix_len:]
            value = self.redis.get(key)
            if value:
                try:
                    result[user_id] = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    pass
        
        return result
    
    # Voice assignment operations
    
    def get_voice_assignment(self, user_id: str) -> Optional[str]:
        """Get the voice assigned to a user"""
        key = self._make_key(f"voice:{user_id}")
        return self.redis.get(key)
    
    def set_voice_assignment(self, user_id: str, voice_id: str) -> bool:
        """Assign a voice to a user"""
        key = self._make_key(f"voice:{user_id}")
        return self.redis.set(key, voice_id)
    
    def get_all_voice_assignments(self) -> Dict[str, str]:
        """Get all voice assignments"""
        pattern = self._make_key("voice:*")
        keys = self.redis.keys(pattern)
        result = {}
        prefix_len = len(self._make_key("voice:"))
        
        for key in keys:
            user_id = key[prefix_len:]
            value = self.redis.get(key)
            if value:
                result[user_id] = value
        
        return result
