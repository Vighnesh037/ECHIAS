from fastapi import Depends

from backend import auth, emergency, identification
from backend.web import service
from backend.registry import affiliations
from backend.storage import connect

app = service("ECHIAS")
app.include_router(auth.router)
app.include_router(emergency.router)
app.include_router(identification.router)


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
