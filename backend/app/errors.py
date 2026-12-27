"""One error type for every business rule, so REST, MCP and the agent all report it the same way."""
import json


class TwiggyError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code, self.message, self.status, self.details = code, message, status, details

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.details}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)
