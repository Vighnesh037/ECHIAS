from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def service(name):
    app = FastAPI(title=name)

    @app.middleware("http")
    async def private(request: Request, call_next):
        if request.method not in ("GET", "HEAD") and request.headers.get("x-echias") != "1":
            return JSONResponse({"detail": "Missing request header"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid input"}, status_code=422)

    return app
