from fastapi.responses import JSONResponse
from pydantic import BaseModel


def respond(status_code: int, response: BaseModel) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=response.model_dump(mode="json"))
