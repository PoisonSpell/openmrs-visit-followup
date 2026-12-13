"""测试环境：关闭真实模型调用，保证接口测试离线、确定、可复现。"""

import os

os.environ.setdefault("LLM_ENABLED", "0")
