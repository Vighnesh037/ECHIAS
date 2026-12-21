from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend import auth
from backend.registry import affiliations
from backend.storage import connect

app = FastAPI(title="ECHIAS")
app.include_router(auth.router)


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


@app.get("/auth/me")
def profile(user=Depends(auth.current)):
    return user


@app.get("/doctor/profile")
def doctor_profile(user=Depends(auth.doctor)):
    return affiliations(user.account)[user.hospital]


@app.get("/admin/registry")
def overview(user=Depends(auth.admin)):
    with connect("registry") as db:
        doctors, hospitals = db.execute("""SELECT (SELECT count(*) FROM doctors),
                                           (SELECT count(*) FROM hospitals)""").fetchone()
        return dict(doctors=doctors, hospitals=hospitals)


@app.get("/admin/hpr")
def doctors(user=Depends(auth.admin)):
    with connect("registry") as db:
        rows = db.execute("""
            SELECT d.id,d.name,d.specialty,d.valid_until,
                   CASE WHEN d.suspended THEN 'suspended' WHEN d.valid_until<current_date
                        THEN 'expired' ELSE 'active' END,
                   ARRAY(SELECT hospital FROM affiliations WHERE doctor=d.id ORDER BY hospital)
            FROM doctors d ORDER BY d.id
        """)
        return [dict(id=i, name=n, specialty=s, valid_until=v, status=status, hospitals=h)
                for i, n, s, v, status, h in rows]


@app.get("/admin/hfr")
def hospitals(user=Depends(auth.admin)):
    with connect("registry") as db:
        rows = db.execute("""
            SELECT h.id,h.name,h.valid_until,count(a.doctor)
            FROM hospitals h LEFT JOIN affiliations a ON h.id=a.hospital
            GROUP BY h.id ORDER BY h.id
        """)
        return [dict(id=i, name=n, valid_until=v, affiliations=count) for i, n, v, count in rows]
