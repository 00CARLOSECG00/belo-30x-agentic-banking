class MCPBeloError(Exception):
    """Error base para el módulo mcp_belo."""


class PriceFetchError(MCPBeloError):
    """Error al consultar o parsear cotizaciones de precios."""


class UnsupportedRouteError(MCPBeloError):
    """La ruta, par, red o puente solicitado no está soportado."""


class UnauthorizedExecutionError(MCPBeloError):
    """Intento de ejecutar una operación de escritura sin aprobación válida."""


class MCPClientError(MCPBeloError):
    """Error de comunicación o respuesta inválida del servidor MCP."""