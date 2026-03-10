"""
Storage Factory - Creates storage providers based on configuration
"""
import os
import logging
from typing import Optional
from utils.storage_provider import StorageProvider
from utils.memory_storage import MemoryStorageProvider

logger = logging.getLogger(__name__)


def create_storage_provider(storage_type: Optional[str] = None) -> StorageProvider:
    """
    Create a storage provider based on configuration
    
    Args:
        storage_type: Type of storage ('memory' or 'redis'). 
                     If None, reads from STORAGE_TYPE environment variable.
                     Defaults to 'memory' if not specified.
    
    Returns:
        StorageProvider instance
    
    Raises:
        ImportError: If Redis is specified but redis package is not installed
        ValueError: If an unknown storage type is specified
    """
    if storage_type is None:
        storage_type = os.getenv('STORAGE_TYPE', 'memory').lower()
    
    storage_type = storage_type.lower()
    
    if storage_type == 'memory':
        logger.info("Using in-memory storage provider")
        return MemoryStorageProvider()
    
    elif storage_type == 'redis':
        # Import Redis storage provider only if needed
        try:
            from utils.redis_storage import RedisStorageProvider
        except ImportError:
            raise ImportError(
                "Redis storage provider requested but 'redis' package is not installed. "
                "Install it with: pip install redis"
            )
        
        # Get Redis configuration from environment variables
        redis_host = os.getenv('REDIS_HOST', 'localhost')
        redis_port = int(os.getenv('REDIS_PORT', '6379'))
        redis_db = int(os.getenv('REDIS_DB', '0'))
        redis_password = os.getenv('REDIS_PASSWORD')
        redis_prefix = os.getenv('REDIS_PREFIX', 'alterline:')
        
        logger.info(f"Using Redis storage provider at {redis_host}:{redis_port}")
        return RedisStorageProvider(
            host=redis_host,
            port=redis_port,
            db=redis_db,
            password=redis_password,
            prefix=redis_prefix
        )
    
    else:
        raise ValueError(
            f"Unknown storage type: {storage_type}. "
            f"Valid options are: 'memory', 'redis'"
        )
