"""service 层业务异常：由 API 层映射为对应的 HTTP 状态码。"""


class KbExistsError(Exception):
    """知识库重名。"""


class KbNotFoundError(Exception):
    """知识库不存在。"""

class IngestError(Exception):
    "向量初始化失败"

class McpExistsError(Exception):
    """MCP 连接重名。"""