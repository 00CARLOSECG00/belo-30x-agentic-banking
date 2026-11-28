class McpBeloError(Exception):
    """Error base para el módulo mcp_belo."""


MCPBeloError = McpBeloError


class PriceFetchError(McpBeloError):
    """Error al consultar o parsear cotizaciones de precios."""


class UnsupportedRouteError(McpBeloError):
    """La ruta, par, red o puente solicitado no está soportado."""


class UnauthorizedExecutionError(McpBeloError):
    """Intento de ejecutar una operación de escritura sin aprobación válida."""


class MCPClientError(McpBeloError):
    """Error de comunicación o respuesta inválida del servidor MCP."""


McpClientError = MCPClientError
