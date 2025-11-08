# configuration.py
import os
from typing import Optional
print("entered configuration file ")
class Configuration:
    """Configuration settings for the PLC coding system"""
    
    def __init__(self):
        # API Keys
        self.groq_api_key: Optional[str] = os.getenv("GROQ_API_KEY")
        self.google_api_key: Optional[str] = os.getenv("GOOGLE_API_KEY") 
        self.openai_api_key: Optional[str] = os.getenv("OPENAI_API_KEY")
        self.tavily_api_key: Optional[str] = os.getenv("TAVILY_API_KEY")
        
        # System settings
        self.debug_mode: bool = os.getenv("DEBUG", "False").lower() == "true"
        self.log_level: str = os.getenv("LOG_LEVEL", "INFO")
        
    def validate(self) -> bool:
        """Check if required API keys are present"""
        required_keys = [self.google_api_key]  # At minimum, need Google API
        return all(key is not None for key in required_keys)

# Global configuration instance
config = Configuration()

# Legacy support - in case code expects direct access
GROQ_API_KEY = config.groq_api_key
GOOGLE_API_KEY = config.google_api_key
OPENAI_API_KEY = config.openai_api_key
TAVILY_API_KEY = config.tavily_api_key
