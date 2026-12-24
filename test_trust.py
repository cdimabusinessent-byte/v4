import os
os.environ["ENVIRONMENT"]="development"
os.environ["OKX_HTTP_TRUST_ENV"]="false"
from app.config import get_settings
s = get_settings()
print("okx trust:", s.okx_http_trust_env)
