import os
from pathlib import Path

# Base directories
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
CACHE_DIR = DATA_DIR / "cache"

DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Environment variables
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

COINGECKO_API_KEY = os.getenv("COINGECKO_API_KEY", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
ETHERSCAN_API_KEY = os.getenv("ETHERSCAN_API_KEY", "")
BUBBLEMAPS_API_KEY = os.getenv("BUBBLEMAPS_API_KEY", "")

# Telegram notifications (optional)
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID", "")

# DefiLlama Endpoints (Free, no API key required)
DEFILLAMA_PROTOCOLS_URL = "https://api.llama.fi/protocols"
DEFILLAMA_FEES_URL = "https://api.llama.fi/overview/fees"
DEFILLAMA_CHAINS_URL = "https://api.llama.fi/v2/chains"

# CoinGecko Endpoints
COINGECKO_BASE_URL = "https://api.coingecko.com/api/v3"
COINGECKO_TRENDING_URL = "https://api.coingecko.com/api/v3/search/trending"

# Deribit Public API Endpoints (Free, no account/key required for public market data)
DERIBIT_BASE_URL = "https://www.deribit.com/api/v2"
DERIBIT_CACHE_TTL = int(os.getenv("DERIBIT_CACHE_TTL_MINUTES", "15")) * 60

# DexScreener & Bubblemaps Endpoints
DEXSCREENER_BASE_URL = "https://api.dexscreener.com"
BUBBLEMAPS_API_URL = "https://api.bubblemaps.io/v0"

# CryptoPanic & Market Sentiment Settings
CRYPTOPANIC_API_KEY = os.getenv("CRYPTOPANIC_API_KEY", "")
CRYPTOPANIC_ENABLED = os.getenv("CRYPTOPANIC_ENABLED", "true").lower() == "true"
CRYPTOPANIC_BASE_URL = "https://cryptopanic.com/api/v1/posts/"

# Cache TTL in seconds (default: 4 hours)
CACHE_TTL = int(os.getenv("CACHE_TTL_HOURS", "4")) * 3600
