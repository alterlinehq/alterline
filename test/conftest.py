"""
Pytest configuration for Alterline tests
"""
import sys
import os

# Add utils directory to path so imports work
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'utils'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'agents'))
