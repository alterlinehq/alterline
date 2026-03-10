"""
Storage Provider Interface - Abstract base for storage backends
"""
from abc import ABC, abstractmethod
from typing import Dict, Set, Optional, List, Any


class StorageProvider(ABC):
    """Abstract base class for storage providers with domain-specific operations"""
    
    # Line operations
    
    @abstractmethod
    def create_line(self, line_id: str, line_data: Dict[str, Any]) -> bool:
        """
        Create a new line
        
        Args:
            line_id: Unique identifier for the line
            line_data: Line metadata (creator, created_at, etc.)
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def get_line(self, line_id: str) -> Optional[Dict[str, Any]]:
        """
        Get line metadata by ID
        
        Args:
            line_id: The line ID
            
        Returns:
            Line metadata dict, or None if not found
        """
        pass
    
    @abstractmethod
    def line_exists(self, line_id: str) -> bool:
        """
        Check if a line exists
        
        Args:
            line_id: The line ID
            
        Returns:
            True if line exists, False otherwise
        """
        pass
    
    @abstractmethod
    def delete_line(self, line_id: str) -> bool:
        """
        Delete a line
        
        Args:
            line_id: The line ID
            
        Returns:
            True if line was deleted, False if it didn't exist
        """
        pass
    
    @abstractmethod
    def list_all_lines(self) -> Dict[str, Dict[str, Any]]:
        """
        List all lines
        
        Returns:
            Dictionary mapping line_id -> line_data
        """
        pass
    
    @abstractmethod
    def add_user_to_line(self, line_id: str, user_id: str) -> bool:
        """
        Add a user to a line
        
        Args:
            line_id: The line ID
            user_id: The user ID
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def remove_user_from_line(self, line_id: str, user_id: str) -> bool:
        """
        Remove a user from a line
        
        Args:
            line_id: The line ID
            user_id: The user ID
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def get_line_users(self, line_id: str) -> Set[str]:
        """
        Get all users in a line
        
        Args:
            line_id: The line ID
            
        Returns:
            Set of user IDs in the line
        """
        pass
    
    @abstractmethod
    def get_user_line(self, user_id: str) -> Optional[str]:
        """
        Get the line ID that a user belongs to
        
        Args:
            user_id: The user ID
            
        Returns:
            Line ID or None if user is not in any line
        """
        pass
    
    @abstractmethod
    def set_user_line(self, user_id: str, line_id: str) -> bool:
        """
        Map a user to a line
        
        Args:
            user_id: The user ID
            line_id: The line ID
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def remove_user_line_mapping(self, user_id: str) -> bool:
        """
        Remove user's line mapping
        
        Args:
            user_id: The user ID
            
        Returns:
            True if mapping was removed, False if it didn't exist
        """
        pass
    
    # User operations
    
    @abstractmethod
    def create_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """
        Create a new user
        
        Args:
            user_id: Unique identifier for the user
            user_data: User metadata (room_name, voice_id, etc.)
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def get_user(self, user_id: str) -> Optional[Dict[str, Any]]:
        """
        Get user data by ID
        
        Args:
            user_id: The user ID
            
        Returns:
            User data dict, or None if not found
        """
        pass
    
    @abstractmethod
    def update_user(self, user_id: str, user_data: Dict[str, Any]) -> bool:
        """
        Update user data
        
        Args:
            user_id: The user ID
            user_data: Updated user data
            
        Returns:
            True if successful, False if user doesn't exist
        """
        pass
    
    @abstractmethod
    def user_exists(self, user_id: str) -> bool:
        """
        Check if a user exists
        
        Args:
            user_id: The user ID
            
        Returns:
            True if user exists, False otherwise
        """
        pass
    
    @abstractmethod
    def delete_user(self, user_id: str) -> bool:
        """
        Delete a user
        
        Args:
            user_id: The user ID
            
        Returns:
            True if user was deleted, False if it didn't exist
        """
        pass
    
    @abstractmethod
    def list_all_users(self) -> Dict[str, Dict[str, Any]]:
        """
        List all users
        
        Returns:
            Dictionary mapping user_id -> user_data
        """
        pass
    
    # Voice assignment operations
    
    @abstractmethod
    def get_voice_assignment(self, user_id: str) -> Optional[str]:
        """
        Get the voice assigned to a user
        
        Args:
            user_id: The user ID
            
        Returns:
            Voice ID or None if no assignment exists
        """
        pass
    
    @abstractmethod
    def set_voice_assignment(self, user_id: str, voice_id: str) -> bool:
        """
        Assign a voice to a user
        
        Args:
            user_id: The user ID
            voice_id: The voice ID
            
        Returns:
            True if successful
        """
        pass
    
    @abstractmethod
    def get_all_voice_assignments(self) -> Dict[str, str]:
        """
        Get all voice assignments
        
        Returns:
            Dictionary mapping user_id -> voice_id
        """
        pass
